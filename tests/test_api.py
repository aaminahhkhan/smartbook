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
