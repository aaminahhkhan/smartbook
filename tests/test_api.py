"""End-to-end tests for the FastAPI + PWA server."""

from io import BytesIO
import time
from pathlib import Path

import pymupdf
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from smartbook.api import create_app
from smartbook.sample_pdf import create_sample_scanned_pdf


def test_pwa_assets_and_health(tmp_path: Path):
    client = TestClient(create_app(storage_root=tmp_path))

    assert client.get("/api/health").json()["status"] == "ok"
    assert client.get("/").status_code == 200

    manifest_res = client.get("/manifest.webmanifest")
    assert manifest_res.status_code == 200
    assert manifest_res.json()["short_name"] == "SmartBook"

    sw_res = client.get("/sw.js")
    assert sw_res.status_code == 200
    assert "smartbook-shell" in sw_res.text


def test_upload_mark_preview_and_export_flow(tmp_path: Path):
    client = TestClient(create_app(storage_root=tmp_path / "storage"))

    # Create a real scanned PDF to upload.
    sample_path = create_sample_scanned_pdf(tmp_path / "book.pdf", num_pages=25)
    original_bytes = sample_path.read_bytes()

    # 1. Upload PDF
    upload_res = client.post(
        "/api/books/upload",
        files={"file": ("physics_9th.pdf", original_bytes, "application/pdf")},
    )
    assert upload_res.status_code == 200
    book = upload_res.json()
    session_id = book["session_id"]
    assert book["page_count"] == 25
    assert book["has_text_layer"] is False

    # 2. Add rule: exclude pages 10 to 20 with cross
    rule_res = client.post(
        f"/api/books/{session_id}/rules",
        json={
            "scope": "page_range",
            "page_spec": "10-20",
            "target": "Excluded Chapter 2",
            "mark_style": "cross",
            "opacity": 0.4,
            "thickness": 3.0,
        },
    )
    assert rule_res.status_code == 200
    assert rule_res.json()["marked_pages"] == list(range(10, 21))
    rule_id = rule_res.json()["rule"]["id"]

    # 3. Preview page 12 returns PNG
    preview_res = client.get(f"/api/books/{session_id}/pages/12?zoom=1.0")
    assert preview_res.status_code == 200
    assert preview_res.headers["content-type"] == "image/png"
    assert preview_res.content.startswith(b"\x89PNG")

    # 4. Add a partial-page region rule on page 2
    reg_res = client.post(
        f"/api/books/{session_id}/rules",
        json={
            "scope": "region",
            "target": "Diagram question",
            "regions": [{"page": 2, "x0": 0.1, "y0": 0.2, "x1": 0.8, "y1": 0.5}],
            "mark_style": "highlight",
        },
    )
    assert reg_res.status_code == 200
    assert 2 in reg_res.json()["marked_pages"]

    # 5. Export marked PDF (annotation layer)
    exp_res = client.post(f"/api/books/{session_id}/export", json={"flatten": False})
    assert exp_res.status_code == 200
    export_id = exp_res.json()["export_id"]

    # Wait briefly for background export thread to complete
    status_data = {}
    for _ in range(50):
        status_data = client.get(
            f"/api/books/{session_id}/exports/{export_id}/status"
        ).json()
        if status_data["status"] != "running":
            break
        time.sleep(0.05)

    assert status_data["status"] == "done"
    assert status_data["original_verified"] is True
    assert status_data["total_marks"] == 12

    # 6. Download marked copy and inspect PDF annotations
    marked_dl = client.get(status_data["download_url"])
    assert marked_dl.status_code == 200
    with pymupdf.open(stream=marked_dl.content, filetype="pdf") as marked_doc:
        assert len(marked_doc) == 25
        assert len(list(marked_doc[1].annots() or [])) == 1  # page 2 region
        assert len(list(marked_doc[9].annots() or [])) == 1  # page 10 cross
        assert len(list(marked_doc[0].annots() or [])) == 0  # page 1 clean

    # 7. Download untouched original and confirm exact byte equality
    orig_dl = client.get(f"/api/books/{session_id}/original")
    assert orig_dl.status_code == 200
    assert orig_dl.content == original_bytes

    # 8. Delete rule works
    del_res = client.delete(f"/api/books/{session_id}/rules/{rule_id}")
    assert del_res.status_code == 200
    assert del_res.json()["marked_pages"] == [2]


def _make_syllabus_png(lines: list[str]) -> bytes:
    img = Image.new("RGB", (700, 300), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", size=24)
    except OSError:
        font = ImageFont.load_default()
    y = 35
    for line in lines:
        draw.text((35, y), line, fill=(10, 10, 10), font=font)
        y += 45
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_text_upload_image_syllabus_json_and_report_endpoints(tmp_path: Path):
    client = TestClient(create_app(storage_root=tmp_path / "storage"))
    sample_path = create_sample_scanned_pdf(tmp_path / "book.pdf", num_pages=25)

    upload_res = client.post(
        "/api/books/upload",
        files={"file": ("textbook.pdf", sample_path.read_bytes(), "application/pdf")},
    )
    assert upload_res.status_code == 200
    session_id = upload_res.json()["session_id"]

    # 1. Typed text rule (pure page range -> fast immediate path)
    text_res = client.post(
        f"/api/books/{session_id}/syllabus/text",
        json={"text": "Pages 10 to 12 not included", "action": "exclude"},
    )
    assert text_res.status_code == 200
    assert text_res.json()["status"] == "done"
    assert text_res.json()["marked_pages"] == [10, 11, 12]

    # 2. Upload .txt syllabus in include mode -> green highlight + safety warning
    txt_res = client.post(
        f"/api/books/{session_id}/syllabus/upload",
        files={"file": ("include.txt", b"Include pages 2-3\n", "text/plain")},
        data={"action": "include"},
    )
    assert txt_res.status_code == 200
    job_id = txt_res.json()["job_id"]
    job_data = {}
    for _ in range(60):
        job_data = client.get(f"/api/books/{session_id}/jobs/{job_id}").json()
        if job_data["status"] != "running":
            break
        time.sleep(0.05)
    assert job_data["status"] == "done"
    assert any("Include-only mode" in w for w in job_data["warnings"])
    inc_rule = next(r for r in job_data["rules"] if r["action"] == "include")
    assert inc_rule["mark_style"] == "highlight"

    # 3. Upload PNG image syllabus -> RapidOCR reads "Pages 20 to 21 not included"
    png_bytes = _make_syllabus_png(["Exclude pages 20 to 21"])
    img_res = client.post(
        f"/api/books/{session_id}/syllabus/upload",
        files={"file": ("syllabus.png", png_bytes, "image/png")},
        data={"action": "exclude"},
    )
    assert img_res.status_code == 200
    job_id2 = img_res.json()["job_id"]
    for _ in range(120):
        job_data2 = client.get(f"/api/books/{session_id}/jobs/{job_id2}").json()
        if job_data2["status"] != "running":
            break
        time.sleep(0.05)
    assert job_data2["status"] == "done"
    assert 20 in job_data2["marked_pages"] and 21 in job_data2["marked_pages"]

    # 4. Patch rule style & approve-all
    rule_id = job_data2["rules"][0]["id"]
    patch_res = client.patch(
        f"/api/books/{session_id}/rules/{rule_id}",
        json={"mark_style": "box"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["rule"]["mark_style"] == "box"

    approve_res = client.post(f"/api/books/{session_id}/rules/approve-all")
    assert approve_res.status_code == 200

    # 5. Export JSON & re-import JSON into a fresh session
    json_export = client.get(f"/api/books/{session_id}/rules/export-json")
    assert json_export.status_code == 200
    exported_rules = json_export.json()["rules"]
    assert len(exported_rules) >= 3

    upload2 = client.post(
        "/api/books/upload",
        files={"file": ("textbook2.pdf", sample_path.read_bytes(), "application/pdf")},
    ).json()
    session2 = upload2["session_id"]
    imp_res = client.post(
        f"/api/books/{session2}/rules/import-json",
        json={"rules": exported_rules},
    )
    assert imp_res.status_code == 200
    assert len(imp_res.json()["rules"]) == len(exported_rules)

    # 6. Verification report (JSON and HTML)
    rep_json = client.get(f"/api/books/{session_id}/report")
    assert rep_json.status_code == 200
    assert rep_json.json()["summary"]["total_rules"] == len(exported_rules)

    rep_html = client.get(f"/api/books/{session_id}/report?format=html")
    assert rep_html.status_code == 200
    assert "SmartBook Syllabus Marking Report" in rep_html.text


def test_load_book_and_syllabus_from_url(tmp_path: Path, monkeypatch):
    from smartbook.remote_fetch import RemoteFile, normalize_remote_url

    sample_path = create_sample_scanned_pdf(tmp_path / "remote_book.pdf", num_pages=25)
    book_bytes = sample_path.read_bytes()
    syllabus_png = _make_syllabus_png(["Exclude pages 5 to 7"])

    def fake_download(raw_url: str, expected: str = "pdf", max_bytes: int = 0, transport=None, progress=None):
        normalize_remote_url(raw_url)
        if expected == "pdf":
            assert "1BookFileId12345" in raw_url
            if progress is not None:
                progress(len(book_bytes) // 2, len(book_bytes))
                progress(len(book_bytes), len(book_bytes))
            return RemoteFile(
                filename="remote_physics.pdf",
                content=book_bytes,
                content_type="application/pdf",
                final_url=raw_url,
            )
        assert "1SylImageId12345" in raw_url
        if progress is not None:
            progress(len(syllabus_png), len(syllabus_png))
        return RemoteFile(
            filename="syllabus_page.png",
            content=syllabus_png,
            content_type="image/png",
            final_url=raw_url,
        )

    monkeypatch.setattr("smartbook.api.download_remote_file", fake_download)
    client = TestClient(create_app(storage_root=tmp_path / "storage"))

    # Folder URL rejected immediately with 400
    bad_book = client.post(
        "/api/books/from-url",
        json={"url": "https://drive.google.com/drive/folders/1FolderId12345"},
    )
    assert bad_book.status_code == 400
    assert "folder" in bad_book.json()["detail"].lower()

    # Load textbook from Google Drive link
    book_res = client.post(
        "/api/books/from-url",
        json={"url": "https://drive.google.com/file/d/1BookFileId12345/view?usp=sharing"},
    )
    assert book_res.status_code == 200
    book_data = book_res.json()
    session_id = book_data["session_id"]
    assert book_data["filename"] == "remote_physics.pdf"
    assert book_data["page_count"] == 25

    preview = client.get(f"/api/books/{session_id}/pages/1?zoom=1.0")
    assert preview.status_code == 200
    assert preview.content.startswith(b"\x89PNG")

    orig = client.get(f"/api/books/{session_id}/original")
    assert orig.status_code == 200
    assert orig.content == book_bytes

    # Reject invalid syllabus link immediately
    bad_syl = client.post(
        f"/api/books/{session_id}/syllabus/from-url",
        json={"url": "https://drive.google.com/drive/folders/1FolderId12345", "action": "exclude"},
    )
    assert bad_syl.status_code == 400

    # Load syllabus image from Google Drive link -> OCRs "Exclude pages 5 to 7"
    syl_res = client.post(
        f"/api/books/{session_id}/syllabus/from-url",
        json={"url": "https://drive.google.com/file/d/1SylImageId12345/view", "action": "exclude"},
    )
    assert syl_res.status_code == 200
    job_id = syl_res.json()["job_id"]
    job_data = {}
    for _ in range(120):
        job_data = client.get(f"/api/books/{session_id}/jobs/{job_id}").json()
        if job_data["status"] != "running":
            break
        time.sleep(0.05)
    assert job_data["status"] == "done"
    assert job_data["marked_pages"] == [5, 6, 7]

    # Async textbook download job (/api/books/from-url/start + /api/books/downloads/{job_id})
    bad_start = client.post(
        "/api/books/from-url/start",
        json={"url": "https://drive.google.com/drive/folders/1FolderId12345"},
    )
    assert bad_start.status_code == 400

    dl_start = client.post(
        "/api/books/from-url/start",
        json={"url": "https://drive.google.com/file/d/1BookFileId12345/view"},
    )
    assert dl_start.status_code == 200
    dl_id = dl_start.json()["job_id"]
    dl_status = {}
    for _ in range(60):
        dl_status = client.get(f"/api/books/downloads/{dl_id}").json()
        if dl_status["status"] != "running":
            break
        time.sleep(0.05)
    assert dl_status["status"] == "done"
    assert dl_status["total_bytes"] == len(book_bytes)
    assert dl_status["downloaded_bytes"] == len(book_bytes)
    assert dl_status["book"]["filename"] == "remote_physics.pdf"


def test_saved_books_library_and_url_cache_persistence(tmp_path: Path, monkeypatch):
    from smartbook.remote_fetch import RemoteFile

    storage_dir = tmp_path / "storage"
    sample_path = create_sample_scanned_pdf(tmp_path / "persisted_book.pdf", num_pages=25)
    book_bytes = sample_path.read_bytes()
    syllabus_png = _make_syllabus_png(["Exclude pages 8 to 9"])
    calls = {"book": 0, "syllabus": 0}

    def counting_download(raw_url: str, expected: str = "pdf", max_bytes: int = 0, transport=None, progress=None):
        if expected == "pdf":
            calls["book"] += 1
            if progress:
                progress(len(book_bytes), len(book_bytes))
            return RemoteFile(
                filename="saved_physics_book.pdf",
                content=book_bytes,
                content_type="application/pdf",
                final_url=raw_url,
            )
        calls["syllabus"] += 1
        if progress:
            progress(len(syllabus_png), len(syllabus_png))
        return RemoteFile(
            filename="saved_syllabus.png",
            content=syllabus_png,
            content_type="image/png",
            final_url=raw_url,
        )

    monkeypatch.setattr("smartbook.api.download_remote_file", counting_download)

    book_url = "https://drive.google.com/file/d/1PersistBook12345/view?usp=sharing"
    syl_url = "https://drive.google.com/file/d/1PersistSyl123456/view?usp=sharing"

    # Server instance #1: load book & syllabus by link
    client1 = TestClient(create_app(storage_root=storage_dir))
    r1 = client1.post("/api/books/from-url", json={"url": book_url})
    assert r1.status_code == 200
    s1 = r1.json()["session_id"]

    syl1 = client1.post(f"/api/books/{s1}/syllabus/from-url", json={"url": syl_url, "action": "exclude"})
    assert syl1.status_code == 200
    jid1 = syl1.json()["job_id"]
    for _ in range(120):
        jd1 = client1.get(f"/api/books/{s1}/jobs/{jid1}").json()
        if jd1["status"] != "running":
            break
        time.sleep(0.05)
    assert jd1["marked_pages"] == [8, 9]
    assert calls == {"book": 1, "syllabus": 1}

    saved_list = client1.get("/api/books/saved").json()["books"]
    assert len(saved_list) == 1
    book_id = saved_list[0]["book_id"]
    assert saved_list[0]["filename"] == "saved_physics_book.pdf"
    assert saved_list[0]["from_link"] is True

    # Simulate server restart (fresh FastAPI app pointing at same storage_dir)
    client2 = TestClient(create_app(storage_root=storage_dir))
    saved_after_restart = client2.get("/api/books/saved").json()["books"]
    assert len(saved_after_restart) == 1
    assert saved_after_restart[0]["book_id"] == book_id

    # Loading same book URL + same syllabus URL hits local library & cache (no extra downloads!)
    r2 = client2.post("/api/books/from-url", json={"url": "https://drive.google.com/open?id=1PersistBook12345"})
    assert r2.status_code == 200
    s2 = r2.json()["session_id"]
    syl2 = client2.post(
        f"/api/books/{s2}/syllabus/from-url",
        json={"url": "https://drive.google.com/open?id=1PersistSyl123456", "action": "exclude"},
    )
    assert syl2.status_code == 200
    jid2 = syl2.json()["job_id"]
    for _ in range(120):
        jd2 = client2.get(f"/api/books/{s2}/jobs/{jid2}").json()
        if jd2["status"] != "running":
            break
        time.sleep(0.05)
    assert jd2["marked_pages"] == [8, 9]
    assert calls == {"book": 1, "syllabus": 1}

    # Instant open from Saved Books endpoint preserves exact original bytes
    reopen = client2.post(f"/api/books/saved/{book_id}/open")
    assert reopen.status_code == 200
    s3 = reopen.json()["session_id"]
    assert client2.get(f"/api/books/{s3}/original").content == book_bytes

    # Deleting removes from Saved Books
    deleted = client2.delete(f"/api/books/saved/{book_id}")
    assert deleted.status_code == 200
    assert deleted.json()["books"] == []
    assert client2.get("/api/books/saved").json()["books"] == []


def test_upload_multiple_syllabus_images_and_reject_mixed_batch(tmp_path: Path):
    client = TestClient(create_app(storage_root=tmp_path / "storage"))
    sample_path = create_sample_scanned_pdf(tmp_path / "book.pdf", num_pages=25)

    up_book = client.post(
        "/api/books/upload",
        files={"file": ("book.pdf", sample_path.read_bytes(), "application/pdf")},
    )
    assert up_book.status_code == 200
    session_id = up_book.json()["session_id"]

    img1 = _make_syllabus_png(["Exclude pages 2 to 3"])
    img2 = _make_syllabus_png(["Exclude pages 6 to 7"])
    img3 = _make_syllabus_png(["Exclude pages 10 to 11"])

    multi_res = client.post(
        f"/api/books/{session_id}/syllabus/upload",
        files=[
            ("files", ("pasted_1.png", img1, "image/png")),
            ("files", ("pasted_2.png", img2, "image/png")),
            ("files", ("pasted_3.png", img3, "image/png")),
        ],
        data={"action": "exclude"},
    )
    assert multi_res.status_code == 200
    job_id = multi_res.json()["job_id"]
    job_data = {}
    for _ in range(150):
        job_data = client.get(f"/api/books/{session_id}/jobs/{job_id}").json()
        if job_data["status"] != "running":
            break
        time.sleep(0.05)
    assert job_data["status"] == "done"
    assert job_data["marked_pages"] == [2, 3, 6, 7, 10, 11]

    # Mixed image + PDF batch should return 400 clearly
    mixed_res = client.post(
        f"/api/books/{session_id}/syllabus/upload",
        files=[
            ("files", ("pasted_1.png", img1, "image/png")),
            ("files", ("notes.txt", b"Exclude page 4", "text/plain")),
        ],
        data={"action": "exclude"},
    )
    assert mixed_res.status_code == 400
    assert "multiple syllabus images" in mixed_res.json()["detail"].lower()
