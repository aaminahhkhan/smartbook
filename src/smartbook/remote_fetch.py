"""Resolve and stream remote textbook PDFs and syllabus files (including Google Drive links)."""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlparse, urlunparse

import httpx

SUPPORTED_SYLLABUS_EXTENSIONS = {
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
    ".txt",
    ".md",
    ".csv",
    ".json",
}

_GENERIC_URL_SEGMENTS = {
    "",
    "download",
    "uc",
    "view",
    "edit",
    "preview",
    "open",
    "export",
    "file",
}

_GDRIVE_FILE_RE = re.compile(r"/(?:file/(?:u/\d+/)?d|d)/([A-Za-z0-9_-]{10,})(?:/|$)")
_GDOC_RE = re.compile(r"/(document|spreadsheets|presentation)/(?:u/\d+/)?d/([A-Za-z0-9_-]{10,})(?:/|$)")
_FORM_RE = re.compile(r"<form\b([^>]*)>(.*?)</form>", re.I | re.S)
_INPUT_RE = re.compile(r"<input\b([^>]*)/?>", re.I | re.S)
_ATTR_RE = re.compile(r"""([A-Za-z_:][\w:.-]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))""")

_GOOGLE_WORKSPACE_EXPORT = {
    "document": "google_doc.pdf",
    "spreadsheets": "google_sheet.pdf",
    "presentation": "google_slides.pdf",
}

_CANONICAL_SYNONYMS = {
    ".jpg": {".jpg", ".jpeg"},
    ".tif": {".tif", ".tiff"},
}


@dataclass
class RemoteFile:
    """Downloaded remote file with inferred filename and HTTP metadata."""

    filename: str
    content: bytes
    content_type: str
    final_url: str


def _parse_attrs(tag_attrs: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for m in _ATTR_RE.finditer(tag_attrs):
        key = m.group(1).lower()
        val = m.group(2) if m.group(2) is not None else (m.group(3) if m.group(3) is not None else m.group(4) or "")
        attrs[key] = html.unescape(val)
    return attrs


def normalize_remote_url(raw_url: str) -> tuple[str, str | None, bool]:
    """Normalize a Google Drive / Docs / Dropbox / direct link into `(download_url, hint, is_google_drive)`."""
    url = raw_url.strip()
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()

    if scheme not in {"http", "https"} or not host:
        raise ValueError("Please enter a valid http:// or https:// link.")

    if host == "169.254.169.254" or host.startswith("169.254."):
        raise ValueError("Access to cloud metadata / link-local addresses is not allowed.")

    qs = dict(parse_qsl(parsed.query, keep_blank_values=True))

    if host == "drive.google.com":
        if re.search(r"/drive/(?:u/\d+/)?folders/", parsed.path):
            raise ValueError(
                "This is a Google Drive folder link. Open the folder and copy the link to a specific PDF or image file instead."
            )
        m_file = _GDRIVE_FILE_RE.search(parsed.path)
        file_id = m_file.group(1) if m_file else qs.get("id", "").strip()
        if file_id and (m_file or parsed.path.rstrip("/") in {"/open", "/uc"}):
            params: dict[str, str] = {"id": file_id, "export": "download", "confirm": "t"}
            if qs.get("resourcekey"):
                params["resourcekey"] = qs["resourcekey"]
            return f"https://drive.usercontent.google.com/download?{urlencode(params)}", None, True
        return url, None, True

    if host == "drive.usercontent.google.com":
        file_id = qs.get("id", "").strip()
        if file_id:
            params = dict(qs)
            params["id"] = file_id
            params["export"] = "download"
            params["confirm"] = "t"
            return urlunparse(parsed._replace(query=urlencode(params))), None, True
        return url, None, True

    if host == "docs.google.com":
        m_doc = _GDOC_RE.search(parsed.path)
        if m_doc:
            kind, doc_id = m_doc.group(1), m_doc.group(2)
            hint = _GOOGLE_WORKSPACE_EXPORT[kind]
            return f"https://docs.google.com/{kind}/d/{doc_id}/export?format=pdf", hint, True
        m_file = _GDRIVE_FILE_RE.search(parsed.path)
        if m_file:
            file_id = m_file.group(1)
            params = {"id": file_id, "export": "download", "confirm": "t"}
            if qs.get("resourcekey"):
                params["resourcekey"] = qs["resourcekey"]
            return f"https://drive.usercontent.google.com/download?{urlencode(params)}", None, True
        return url, None, True

    if host == "dropbox.com" or host.endswith(".dropbox.com"):
        params = dict(qs)
        params["dl"] = "1"
        return urlunparse(parsed._replace(query=urlencode(params))), None, False

    return url, None, False


def _parse_gdrive_confirm_form(html_text: str, base_url: str) -> str | None:
    """Extract the confirmed download GET URL from Google Drive's virus-scan warning page."""
    for form_attrs_raw, form_body in _FORM_RE.findall(html_text):
        form_attrs = _parse_attrs(form_attrs_raw)
        action = form_attrs.get("action", "")
        form_id = form_attrs.get("id", "")
        if form_id == "download-form" or "drive.usercontent.google.com/download" in action or "drive.google.com/uc" in action:
            target = urljoin(base_url, action or base_url)
            parsed = urlparse(target)
            merged: dict[str, str] = dict(parse_qsl(parsed.query, keep_blank_values=True))
            for inp_raw in _INPUT_RE.findall(form_body):
                inp = _parse_attrs(inp_raw)
                name = inp.get("name", "").strip()
                inp_type = inp.get("type", "text").lower()
                if name and inp_type == "hidden":
                    merged[name] = inp.get("value", "")
            if merged:
                return urlunparse(parsed._replace(query=urlencode(merged)))
            return target
    return None


def _is_html_response(content_type: str, data: bytes) -> bool:
    ctype = content_type.split(";")[0].strip().lower()
    if ctype in {"text/html", "application/xhtml+xml"}:
        return True
    head = data[:512].lstrip().lower()
    return head.startswith(b"<!doctype html") or head.startswith(b"<html")


def _detect_magic_extension(data: bytes, content_type: str) -> str | None:
    head = data[:1024]
    if b"%PDF-" in head:
        return ".pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data.startswith(b"BM"):
        return ".bmp"
    if data.startswith((b"II*\x00", b"MM\x00*")):
        return ".tif"

    ctype = content_type.split(";")[0].strip().lower()
    if ctype in {"application/json", "text/json"}:
        return ".json"
    if head.lstrip()[:1] in {b"{", b"["}:
        try:
            obj = json.loads(data.decode("utf-8"))
            if isinstance(obj, (dict, list)):
                return ".json"
        except Exception:
            pass
    if ctype == "text/markdown":
        return ".md"
    if ctype == "text/csv":
        return ".csv"
    if ctype == "text/plain":
        return ".txt"
    return None


def _extract_cd_filename(content_disposition: str) -> str | None:
    if not content_disposition:
        return None
    m_star = re.search(r"filename\*\s*=\s*(?:utf-8|UTF-8)''([^;\r\n]+)", content_disposition)
    if m_star:
        return unquote(m_star.group(1).strip(" \"'"))
    m_plain = re.search(r'filename\s*=\s*(?:"([^"]+)"|([^;\r\n]+))', content_disposition)
    if m_plain:
        raw = m_plain.group(1) if m_plain.group(1) is not None else m_plain.group(2)
        return raw.strip(" \"'")
    return None


def _infer_filename(
    url: str,
    final_url: str,
    content_disposition: str,
    content_type: str,
    data: bytes,
    hint: str | None,
    fallback_stem: str,
) -> str:
    raw_name = _extract_cd_filename(content_disposition)
    if not raw_name and hint:
        raw_name = hint
    if not raw_name:
        for candidate_url in (final_url, url):
            seg = unquote(urlparse(candidate_url).path.rstrip("/").split("/")[-1])
            if seg and seg.lower() not in _GENERIC_URL_SEGMENTS:
                raw_name = seg
                break

    clean_name = Path((raw_name or fallback_stem).replace("\\", "/")).name.strip()
    if not clean_name or clean_name in {".", ".."}:
        clean_name = fallback_stem

    detected_ext = _detect_magic_extension(data, content_type)
    cur_ext = Path(clean_name).suffix.lower()
    if detected_ext:
        allowed_synonyms = _CANONICAL_SYNONYMS.get(detected_ext, {detected_ext})
        if not cur_ext:
            clean_name = f"{clean_name}{detected_ext}"
        elif cur_ext not in allowed_synonyms and not (detected_ext == ".txt" and cur_ext in {".txt", ".md", ".csv"}):
            clean_name = f"{Path(clean_name).stem}{detected_ext}"

    return clean_name


def format_transfer_progress(downloaded: int, total: int | None) -> str:
    """Format byte counters into a human-friendly download status string."""
    if total and total > 0:
        pct = min(100, int(downloaded * 100 / total))
        if total >= 1024 * 1024:
            return f"Downloading {downloaded / (1024 * 1024):.1f} / {total / (1024 * 1024):.1f} MB ({pct}%)..."
        return f"Downloading {max(0, downloaded // 1024)} / {max(1, total // 1024)} KB ({pct}%)..."
    if downloaded >= 1024 * 1024:
        return f"Downloading {downloaded / (1024 * 1024):.1f} MB..."
    if downloaded > 0:
        return f"Downloading {max(1, downloaded // 1024)} KB..."
    return "Connecting to link..."


def _stream_once(
    client: httpx.Client,
    req_url: str,
    max_bytes: int,
    progress: Callable[[int, int | None], None] | None = None,
) -> tuple[bytes, str, str, str]:
    with client.stream("GET", req_url) as resp:
        if resp.status_code in {401, 403}:
            raise ValueError(
                "Access denied by the remote server. If this is a Google Drive link, set sharing to 'Anyone with the link' (Viewer) and try again."
            )
        if resp.status_code == 404:
            raise ValueError("The linked file was not found (HTTP 404). Check that the URL is complete and public.")
        if resp.status_code >= 400:
            raise ValueError(f"Download failed with HTTP {resp.status_code}.")

        content_len_raw = resp.headers.get("content-length")
        total_bytes = int(content_len_raw) if (content_len_raw and content_len_raw.isdigit()) else None
        if total_bytes is not None and total_bytes > max_bytes:
            mb = max_bytes // (1024 * 1024)
            raise ValueError(f"Remote file exceeds the {mb} MB limit.")

        if progress is not None:
            progress(0, total_bytes)

        chunks: list[bytes] = []
        total = 0
        last_reported = 0
        for chunk in resp.iter_bytes(chunk_size=65536):
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                mb = max_bytes // (1024 * 1024)
                raise ValueError(f"Remote file exceeds the {mb} MB limit.")
            chunks.append(chunk)
            if progress is not None and total - last_reported >= 131072:
                last_reported = total
                progress(total, total_bytes)

        if progress is not None and total != last_reported:
            progress(total, total_bytes)

        data = b"".join(chunks)
        if not data:
            raise ValueError("The linked file is empty.")

        return (
            data,
            resp.headers.get("content-type", ""),
            resp.headers.get("content-disposition", ""),
            str(resp.url),
        )


def download_remote_file(
    raw_url: str,
    expected: Literal["pdf", "syllabus"] = "pdf",
    max_bytes: int = 250 * 1024 * 1024,
    transport: httpx.BaseTransport | None = None,
    progress: Callable[[int, int | None], None] | None = None,
) -> RemoteFile:
    """Download and validate a textbook PDF or syllabus file from a Google Drive or direct URL."""
    download_url, hint, is_google_drive = normalize_remote_url(raw_url)
    timeout = httpx.Timeout(connect=15.0, read=120.0, write=15.0, pool=15.0)
    headers = {"User-Agent": "SmartBook/2.0"}

    with httpx.Client(
        follow_redirects=True,
        timeout=timeout,
        headers=headers,
        transport=transport,
    ) as client:
        data, content_type, content_disposition, final_url = _stream_once(
            client, download_url, max_bytes, progress=progress
        )
        if _is_html_response(content_type, data) and is_google_drive:
            confirm_url = _parse_gdrive_confirm_form(data.decode("utf-8", errors="replace"), final_url)
            if confirm_url:
                data, content_type, content_disposition, final_url = _stream_once(
                    client, confirm_url, max_bytes, progress=progress
                )

    if _is_html_response(content_type, data):
        html_lower = data[:4096].decode("utf-8", errors="replace").lower()
        if is_google_drive and (
            "accounts.google.com" in final_url.lower()
            or "sign in" in html_lower
            or "you need access" in html_lower
            or "request access" in html_lower
        ):
            raise ValueError(
                "This Google Drive file is private or requires sign-in. Set sharing to 'Anyone with the link' (Viewer) and try again."
            )
        raise ValueError(
            "That link returned a web page instead of a downloadable file. Paste a direct PDF/image URL or a public Google Drive link."
        )

    if expected == "pdf" and b"%PDF-" not in data[:1024]:
        raise ValueError("The linked file is not a valid PDF document.")

    fallback_stem = "textbook" if expected == "pdf" else "syllabus"
    filename = _infer_filename(
        url=download_url,
        final_url=final_url,
        content_disposition=content_disposition,
        content_type=content_type,
        data=data,
        hint=hint,
        fallback_stem=fallback_stem,
    )

    if expected == "syllabus" and Path(filename).suffix.lower() not in SUPPORTED_SYLLABUS_EXTENSIONS:
        raise ValueError(
            "Unsupported syllabus file format from URL. Expected a PDF, image (PNG/JPG/WEBP/BMP/TIFF), TXT, or JSON file."
        )

    return RemoteFile(
        filename=filename,
        content=data,
        content_type=content_type,
        final_url=final_url,
    )
