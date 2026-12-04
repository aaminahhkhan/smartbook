"""Offline unit tests for remote_fetch (Google Drive, Docs, Dropbox, direct URLs)."""

import httpx
import pytest

from smartbook.remote_fetch import download_remote_file, format_transfer_progress, normalize_remote_url


def test_normalize_remote_url_variants_and_rejections():
    # Google Drive file links (standard, /file/u/0/d, /open, /uc, resourcekey)
    u1, hint1, gd1 = normalize_remote_url(
        "https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQr/view?usp=sharing"
    )
    assert gd1 is True
    assert hint1 is None
    assert u1 == "https://drive.usercontent.google.com/download?id=1AbCdEfGhIjKlMnOpQr&export=download&confirm=t"

    u2, _, gd2 = normalize_remote_url(
        "https://drive.google.com/file/u/0/d/1AbCdEfGhIjKlMnOpQr/view?resourcekey=0-xyz"
    )
    assert gd2 is True
    assert "id=1AbCdEfGhIjKlMnOpQr" in u2
    assert "resourcekey=0-xyz" in u2
    assert "confirm=t" in u2

    u3, _, gd3 = normalize_remote_url("https://drive.google.com/open?id=1AbCdEfGhIjKlMnOpQr")
    assert gd3 is True
    assert "id=1AbCdEfGhIjKlMnOpQr" in u3

    u4, _, gd4 = normalize_remote_url("https://drive.google.com/uc?export=download&id=1AbCdEfGhIjKlMnOpQr")
    assert gd4 is True
    assert "id=1AbCdEfGhIjKlMnOpQr" in u4

    # Google Docs / Sheets / Slides -> /export?format=pdf
    doc_u, doc_h, doc_gd = normalize_remote_url("https://docs.google.com/document/d/1DocId123456789/edit")
    assert doc_gd is True
    assert doc_h == "google_doc.pdf"
    assert doc_u == "https://docs.google.com/document/d/1DocId123456789/export?format=pdf"

    sh_u, sh_h, sh_gd = normalize_remote_url("https://docs.google.com/spreadsheets/d/1SheetId123456/edit#gid=0")
    assert sh_gd is True
    assert sh_h == "google_sheet.pdf"
    assert sh_u == "https://docs.google.com/spreadsheets/d/1SheetId123456/export?format=pdf"

    sl_u, sl_h, sl_gd = normalize_remote_url("https://docs.google.com/presentation/d/1SlideId123456/edit")
    assert sl_gd is True
    assert sl_h == "google_slides.pdf"
    assert sl_u == "https://docs.google.com/presentation/d/1SlideId123456/export?format=pdf"

    # Dropbox dl=0 -> dl=1
    db_u, _, db_gd = normalize_remote_url("https://www.dropbox.com/s/abc123/book.pdf?dl=0")
    assert db_gd is False
    assert "dl=1" in db_u

    # Direct URL passthrough
    direct_u, direct_h, direct_gd = normalize_remote_url("https://example.org/files/physics_10.pdf")
    assert direct_gd is False
    assert direct_h is None
    assert direct_u == "https://example.org/files/physics_10.pdf"

    # Rejections: folder, file://, metadata IP
    with pytest.raises(ValueError, match="folder link"):
        normalize_remote_url("https://drive.google.com/drive/folders/1FolderId12345")

    with pytest.raises(ValueError, match="http:// or https://"):
        normalize_remote_url("file:///C:/books/test.pdf")

    with pytest.raises(ValueError):
        normalize_remote_url("http://169.254.169.254/latest/meta-data/")


def test_gdrive_confirm_interstitial_and_pdf_download():
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF"
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if request.url.params.get("uuid") == "tok999":
            return httpx.Response(
                200,
                headers={
                    "content-type": "application/pdf",
                    "content-disposition": 'attachment; filename="physics_10th.pdf"',
                },
                content=pdf_bytes,
            )
        html_page = (
            '<!doctype html><html><body>'
            '<form id="download-form" action="https://drive.usercontent.google.com/download?id=1AbCdEfGhIjKlMnOpQr&amp;export=download" method="get">'
            '<input type="hidden" name="confirm" value="t">'
            '<input type="hidden" name="uuid" value="tok999">'
            "</form></body></html>"
        )
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, content=html_page.encode())

    remote = download_remote_file(
        "https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQr/view?usp=sharing",
        expected="pdf",
        transport=httpx.MockTransport(handler),
    )
    assert len(seen_urls) == 2
    assert "uuid=tok999" in seen_urls[1]
    assert remote.filename == "physics_10th.pdf"
    assert remote.content == pdf_bytes


def test_gdrive_private_link_and_generic_html_errors():
    def private_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            content=b"<html><body><h1>You need access</h1><p>Sign in to continue</p></body></html>",
        )

    with pytest.raises(ValueError, match="Anyone with the link"):
        download_remote_file(
            "https://drive.google.com/file/d/1PrivateFileId123/view",
            expected="pdf",
            transport=httpx.MockTransport(private_handler),
        )

    def generic_html_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            content=b"<!DOCTYPE html><html><body>Hello viewer page</body></html>",
        )

    with pytest.raises(ValueError, match="web page instead of a downloadable file"):
        download_remote_file(
            "https://example.org/book-viewer",
            expected="pdf",
            transport=httpx.MockTransport(generic_html_handler),
        )


def test_magic_byte_extension_detection_and_size_limit():
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    txt_bytes = b"Exclude pages 10 to 12\n"
    pdf_bytes = b"%PDF-1.5\n..."

    def png_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={
                "content-type": "application/octet-stream",
                "content-disposition": 'attachment; filename="../weird/scan_page"',
            },
            content=png_bytes,
        )

    r_png = download_remote_file(
        "https://example.org/download",
        expected="syllabus",
        transport=httpx.MockTransport(png_handler),
    )
    assert r_png.filename == "scan_page.png"

    def txt_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/plain; charset=utf-8"},
            content=txt_bytes,
        )

    r_txt = download_remote_file(
        "https://example.org/download",
        expected="syllabus",
        transport=httpx.MockTransport(txt_handler),
    )
    assert r_txt.filename == "syllabus.txt"

    def pdf_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "application/octet-stream"},
            content=pdf_bytes,
        )

    r_pdf = download_remote_file(
        "https://example.org/download",
        expected="pdf",
        transport=httpx.MockTransport(pdf_handler),
    )
    assert r_pdf.filename == "textbook.pdf"

    # Reject non-PDF when expected="pdf"
    with pytest.raises(ValueError, match="not a valid PDF"):
        download_remote_file(
            "https://example.org/download",
            expected="pdf",
            transport=httpx.MockTransport(png_handler),
        )

    # Size limit check
    def big_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "application/pdf", "content-length": str(10 * 1024 * 1024)},
            content=pdf_bytes,
        )

    with pytest.raises(ValueError, match="limit"):
        download_remote_file(
            "https://example.org/big.pdf",
            expected="pdf",
            max_bytes=1024 * 1024,
            transport=httpx.MockTransport(big_handler),
        )


def test_streaming_progress_callback_and_formatter():
    assert format_transfer_progress(0, None) == "Connecting to link..."
    assert "KB" in format_transfer_progress(512 * 1024, 900 * 1024)
    assert format_transfer_progress(5 * 1024 * 1024, 10 * 1024 * 1024) == "Downloading 5.0 / 10.0 MB (50%)..."
    assert format_transfer_progress(3 * 1024 * 1024, None) == "Downloading 3.0 MB..."

    payload = b"%PDF-1.5\n" + (b"0" * (420 * 1024))

    def stream_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "application/pdf", "content-length": str(len(payload))},
            content=payload,
        )

    events: list[tuple[int, int | None]] = []
    remote = download_remote_file(
        "https://example.org/chunked.pdf",
        expected="pdf",
        transport=httpx.MockTransport(stream_handler),
        progress=lambda d, t: events.append((d, t)),
    )
    assert len(remote.content) == len(payload)
    assert events[0] == (0, len(payload))
    assert events[-1] == (len(payload), len(payload))
    assert len(events) >= 3
    assert [e[0] for e in events] == sorted(e[0] for e in events)
