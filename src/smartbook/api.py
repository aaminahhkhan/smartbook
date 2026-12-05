"""FastAPI backend for SmartBook v2 (Manual, Typed, OCR, Image & PDF Syllabus Marker)."""

from __future__ import annotations

import json
import os
import threading
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Literal

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
import httpx
import pymupdf
from pydantic import BaseModel, Field

from .ai_syllabus import AiSyllabusConfig, DEFAULT_OLLAMA_URL, parse_syllabus_with_ai

from .locator import BookIndex, build_index, locate_rules
from .marker import ExportResult, PdfInfo, export_marked_pdf, get_pdf_info, render_page_preview_png
from .models import MarkStyle, Region, Rule, RuleAction, RuleConfidence, RuleScope
from .ocr import extract_pdf_lines
from .page_parser import format_page_list, parse_page_selection
from .report import build_report, render_report_html
from .remote_fetch import download_remote_file, format_transfer_progress, normalize_remote_url
from .sample_pdf import create_sample_scanned_pdf
from .storage import (
    DEFAULT_STORAGE_ROOT,
    SavedBookRecord,
    StoredBook,
    build_export_path,
    delete_saved_book,
    discover_legacy_books,
    file_sha256,
    find_saved_book_by_url,
    get_cached_remote_file,
    list_saved_books,
    open_saved_book,
    save_book_to_library,
    save_cached_remote_file,
    save_uploaded_pdf,
)
from .syllabus_ingest import IMAGE_EXTENSIONS, ingest_syllabus_file, ingest_syllabus_images
from .text_parser import parse_text_rules

# Locate the project's `static/` directory relative to this file (`src/smartbook/api.py`).
STATIC_DIR = Path(__file__).resolve().parents[2] / "static"


@dataclass
class ExportJob:
    """Tracks progress and output of a marked PDF export."""

    export_id: str
    flattened: bool
    include_needs_review: bool = False
    status: Literal["running", "done", "error"] = "running"
    current_page: int = 0
    total_pages: int = 0
    error: str | None = None
    result: ExportResult | None = None
    original_verified: bool = False


@dataclass
class SyllabusJob:
    """Tracks progress of syllabus OCR/parsing and book indexing/locating."""

    job_id: str
    status: Literal["running", "done", "error"] = "running"
    stage: str = "starting"
    current: int = 0
    total: int = 0
    message: str = "Preparing..."
    warnings: list[str] = field(default_factory=list)
    added_count: int = 0
    confirmed_count: int = 0
    needs_review_count: int = 0
    detected_format: str = ""
    error: str | None = None


@dataclass
class BookDownloadJob:
    """Tracks live progress of downloading and opening a remote textbook PDF."""

    job_id: str
    status: Literal["running", "done", "error"] = "running"
    downloaded_bytes: int = 0
    total_bytes: int | None = None
    message: str = "Connecting to link..."
    book: dict | None = None
    error: str | None = None


@dataclass
class BookSession:
    """In-memory state for a single uploaded textbook session."""

    book: StoredBook
    info: PdfInfo
    rules: list[Rule] = field(default_factory=list)
    next_rule_num: int = 1
    exports: dict[str, ExportJob] = field(default_factory=dict)
    jobs: dict[str, SyllabusJob] = field(default_factory=dict)
    book_index: BookIndex | None = None
    warnings: list[str] = field(default_factory=list)

    def marked_pages(self) -> list[int]:
        pages: set[int] = set()
        for rule in self.rules:
            pages.update(rule.matched_pages)
            pages.update(reg.page for reg in rule.matched_regions)
        return sorted(pages)


class RegionInput(BaseModel):
    page: int = Field(..., ge=1)
    x0: float = Field(..., ge=0.0, le=1.0)
    y0: float = Field(..., ge=0.0, le=1.0)
    x1: float = Field(..., ge=0.0, le=1.0)
    y1: float = Field(..., ge=0.0, le=1.0)
    label: str = ""


class CreateRuleRequest(BaseModel):
    action: RuleAction = "exclude"
    scope: RuleScope = "page_range"
    target: str = ""
    page_spec: str = ""
    regions: list[RegionInput] = Field(default_factory=list)
    mark_style: MarkStyle = "cross"
    chapter_banner: bool = False
    opacity: float = Field(default=0.35, ge=0.08, le=0.95)
    thickness: float = Field(default=2.5, ge=0.5, le=12.0)


class PatchRuleRequest(BaseModel):
    confidence: RuleConfidence | None = None
    mark_style: MarkStyle | None = None
    opacity: float | None = Field(default=None, ge=0.08, le=0.95)
    thickness: float | None = Field(default=None, ge=0.5, le=12.0)
    chapter_banner: bool | None = None


class TextSyllabusRequest(BaseModel):
    text: str
    action: RuleAction = "exclude"
    ai_mode: Literal["auto", "ai", "offline"] = "auto"
    ai_provider: Literal["gemini", "ollama"] = "gemini"
    ai_api_key: str = ""
    ai_model: str = ""
    ai_base_url: str = DEFAULT_OLLAMA_URL


class UrlBookRequest(BaseModel):
    url: str


class UrlSyllabusRequest(BaseModel):
    url: str
    action: RuleAction = "exclude"
    ai_mode: Literal["auto", "ai", "offline"] = "auto"
    ai_provider: Literal["gemini", "ollama"] = "gemini"
    ai_api_key: str = ""
    ai_model: str = ""
    ai_base_url: str = DEFAULT_OLLAMA_URL


class ExportRequest(BaseModel):
    flatten: bool = False
    include_needs_review: bool = False


def _serialize_rule(rule: Rule) -> dict:
    data = rule.to_dict()
    pages = sorted(set(rule.matched_pages) | {r.page for r in rule.matched_regions})
    data["pages_summary"] = format_page_list(pages)
    return data


def _needs_book_locating(rules: list[Rule]) -> bool:
    """Return True if any rule still needs to be located in the textbook."""
    for r in rules:
        if r.matched_pages or r.matched_regions:
            continue
        if (
            r.extra.get("section_no")
            or r.extra.get("question_no")
            or r.extra.get("exercise_no")
            or r.extra.get("printed_pages")
            or r.extra.get("chapter")
            or r.extra.get("title")
        ):
            return True
    return False


def create_app(storage_root: Path = DEFAULT_STORAGE_ROOT) -> FastAPI:
    """Build and configure the FastAPI application."""
    app = FastAPI(title="SmartBook v2", version="0.3.0")
    sessions: dict[str, BookSession] = {}
    book_downloads: dict[str, BookDownloadJob] = {}
    sessions_lock = threading.Lock()
    index_locks: dict[str, threading.Lock] = {}

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    def _inspect_pdf_path(path: Path) -> tuple[int, bool]:
        info = get_pdf_info(path)
        return info.page_count, info.has_text_layer

    discover_legacy_books(storage_root, _inspect_pdf_path)

    def _serialize_saved_book(rec: SavedBookRecord) -> dict:
        return {
            "book_id": rec.book_id,
            "filename": rec.filename,
            "page_count": rec.page_count,
            "size_bytes": rec.size_bytes,
            "has_text_layer": rec.has_text_layer,
            "from_link": bool(rec.source_urls),
            "last_used": rec.last_used,
        }

    def _get_session(session_id: str) -> BookSession:
        with sessions_lock:
            session = sessions.get(session_id)
        if session is None:
            raise HTTPException(
                status_code=404,
                detail="Book session not found. Please upload a PDF again.",
            )
        return session

    def _ensure_book_index(
        session: BookSession,
        progress_cb: Callable[[int, int], None] | None = None,
    ) -> BookIndex:
        with sessions_lock:
            lock = index_locks.setdefault(session.book.session_id, threading.Lock())
        with lock:
            if session.book_index is None:
                pages = extract_pdf_lines(
                    session.book.original_path,
                    dpi=130,
                    storage_root=storage_root,
                    progress=progress_cb,
                )
                session.book_index = build_index(pages)
            return session.book_index

    def _append_rules_with_ids(session: BookSession, new_rules: list[Rule]) -> None:
        with sessions_lock:
            for r in new_rules:
                r.id = f"R-{session.next_rule_num:03d}"
                session.next_rule_num += 1
                session.rules.append(r)

    def _session_summary_payload(session: BookSession) -> dict:
        confirmed = sum(1 for r in session.rules if r.confidence == "confirmed")
        needs_review = sum(1 for r in session.rules if r.confidence == "needs_review")
        unlocated = sum(
            1 for r in session.rules if not r.matched_pages and not r.matched_regions
        )
        return {
            "session_id": session.book.session_id,
            "filename": session.book.original_filename,
            "sha256": session.book.sha256,
            "original_unchanged": file_sha256(session.book.original_path) == session.book.sha256,
            "page_count": session.info.page_count,
            "title": session.info.title,
            "first_page_width": session.info.first_page_width,
            "first_page_height": session.info.first_page_height,
            "has_text_layer": session.info.has_text_layer,
            "rules": [_serialize_rule(r) for r in session.rules],
            "marked_pages": session.marked_pages(),
            "warnings": list(session.warnings),
            "counts": {
                "total": len(session.rules),
                "confirmed": confirmed,
                "needs_review": needs_review,
                "unlocated": unlocated,
            },
        }

    def _register_book(
        pdf_bytes: bytes,
        filename: str,
        *,
        persist_to_library: bool = True,
        source_url: str | None = None,
    ) -> dict:
        if persist_to_library:
            try:
                with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
                    page_count = len(doc)
                    if page_count == 0:
                        raise ValueError("PDF has no pages.")
                    has_text = any(
                        bool(doc[i].get_text("text").strip()) for i in range(min(5, page_count))
                    )
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"Could not read PDF: {exc}") from exc

            with sessions_lock:
                stored, _ = save_book_to_library(
                    pdf_bytes,
                    filename,
                    page_count=page_count,
                    has_text_layer=has_text,
                    storage_root=storage_root,
                    source_url=source_url,
                )
        else:
            stored = save_uploaded_pdf(pdf_bytes, filename, storage_root=storage_root)

        try:
            info = get_pdf_info(stored.original_path)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Could not read PDF: {exc}") from exc

        session = BookSession(book=stored, info=info)
        with sessions_lock:
            sessions[stored.session_id] = session

        return _session_summary_payload(session)

    def _open_saved_book_session(book_id: str) -> dict:
        with sessions_lock:
            opened = open_saved_book(book_id, storage_root=storage_root)
        if opened is None:
            raise HTTPException(status_code=404, detail="Saved book was not found on disk.")
        stored, _ = opened
        try:
            info = get_pdf_info(stored.original_path)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Could not read saved PDF: {exc}") from exc

        session = BookSession(book=stored, info=info)
        with sessions_lock:
            sessions[stored.session_id] = session

        return _session_summary_payload(session)

    # --- Static & PWA entrypoints ---

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def serve_manifest() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "manifest.webmanifest",
            media_type="application/manifest+json",
        )

    @app.get("/sw.js", include_in_schema=False)
    def serve_sw() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "sw.js",
            media_type="application/javascript",
            headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
        )

    @app.get("/api/health")
    def health() -> dict:
        return {
            "status": "ok",
            "phase": 3,
            "ocr_ready": True,
            "gemini_env_configured": bool(os.getenv("GEMINI_API_KEY", "").strip()),
        }

    # --- Book upload & sample loader ---

    @app.post("/api/books/upload")
    async def upload_book(file: UploadFile = File(...)) -> dict:
        filename = file.filename or "textbook.pdf"
        if not filename.lower().endswith(".pdf"):
            raise HTTPException(status_code=400, detail="Please upload a PDF file (.pdf).")
        pdf_bytes = await file.read()
        if not pdf_bytes:
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")
        return _register_book(pdf_bytes, filename)

    @app.post("/api/books/from-url")
    def load_book_from_url(payload: UrlBookRequest) -> dict:
        url = payload.url.strip()
        if not url:
            raise HTTPException(status_code=400, detail="Please enter a link to a PDF file.")
        try:
            canonical_url, _, _ = normalize_remote_url(url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        with sessions_lock:
            cached_rec = find_saved_book_by_url(canonical_url, storage_root=storage_root)
        if cached_rec is not None:
            return _open_saved_book_session(cached_rec.book_id)

        try:
            remote = download_remote_file(url, expected="pdf", max_bytes=250 * 1024 * 1024)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=502, detail=f"Could not download PDF from link: {exc}") from exc
        return _register_book(remote.content, remote.filename, source_url=canonical_url)

    @app.post("/api/books/from-url/start")
    def start_book_download_from_url(payload: UrlBookRequest) -> dict:
        url = payload.url.strip()
        if not url:
            raise HTTPException(status_code=400, detail="Please enter a link to a PDF file.")
        try:
            canonical_url, _, _ = normalize_remote_url(url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        with sessions_lock:
            cached_rec = find_saved_book_by_url(canonical_url, storage_root=storage_root)
        if cached_rec is not None:
            summary = _open_saved_book_session(cached_rec.book_id)
            job_id = uuid.uuid4().hex[:10]
            job = BookDownloadJob(
                job_id=job_id,
                status="done",
                downloaded_bytes=cached_rec.size_bytes,
                total_bytes=cached_rec.size_bytes,
                message="Loaded from saved library!",
                book=summary,
            )
            with sessions_lock:
                book_downloads[job_id] = job
            return {"job_id": job_id, "status": job.status}

        job_id = uuid.uuid4().hex[:10]
        job = BookDownloadJob(job_id=job_id)
        with sessions_lock:
            book_downloads[job_id] = job

        def _worker() -> None:
            try:
                def _on_prog(done: int, total: int | None) -> None:
                    job.downloaded_bytes = done
                    job.total_bytes = total
                    job.message = format_transfer_progress(done, total)

                remote = download_remote_file(
                    url, expected="pdf", max_bytes=250 * 1024 * 1024, progress=_on_prog
                )
                job.message = "Saving & opening PDF..."
                job.book = _register_book(remote.content, remote.filename, source_url=canonical_url)
                job.status = "done"
            except Exception as exc:
                job.error = str(exc)
                job.status = "error"

        threading.Thread(target=_worker, daemon=True).start()
        return {"job_id": job_id, "status": job.status}

    @app.get("/api/books/downloads/{job_id}")
    def get_book_download_status(job_id: str) -> dict:
        with sessions_lock:
            job = book_downloads.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Download job not found.")
        return asdict(job)

    @app.get("/api/books/saved")
    def get_saved_books() -> dict:
        with sessions_lock:
            records = list_saved_books(storage_root=storage_root)
        return {"books": [_serialize_saved_book(r) for r in records]}

    @app.post("/api/books/saved/{book_id}/open")
    def open_saved_book_endpoint(book_id: str) -> dict:
        return _open_saved_book_session(book_id)

    @app.delete("/api/books/saved/{book_id}")
    def delete_saved_book_endpoint(book_id: str) -> dict:
        with sessions_lock:
            deleted = delete_saved_book(book_id, storage_root=storage_root)
            if not deleted:
                raise HTTPException(status_code=404, detail="Saved book not found.")
            records = list_saved_books(storage_root=storage_root)
        return {"deleted": True, "books": [_serialize_saved_book(r) for r in records]}

    @app.post("/api/books/sample")
    def load_sample_book() -> dict:
        sample_dir = storage_root / "_samples"
        sample_path = sample_dir / "sample_scanned_textbook_25p.pdf"
        if not sample_path.exists():
            create_sample_scanned_pdf(sample_path, num_pages=25, include_rotated_page=False)
        return _register_book(
            sample_path.read_bytes(),
            "sample_scanned_textbook_25p.pdf",
            persist_to_library=False,
        )

    @app.get("/api/books/{session_id}")
    def get_book_state(session_id: str) -> dict:
        session = _get_session(session_id)
        return _session_summary_payload(session)

    @app.get("/api/books/{session_id}/original")
    def download_original_book(session_id: str) -> FileResponse:
        session = _get_session(session_id)
        return FileResponse(
            path=session.book.original_path,
            media_type="application/pdf",
            filename=session.book.original_filename,
        )

    # --- On-demand page preview ---

    @app.get("/api/books/{session_id}/pages/{page_number}")
    def get_page_preview(
        session_id: str,
        page_number: int,
        zoom: float = Query(default=1.35, ge=0.4, le=2.8),
    ) -> Response:
        session = _get_session(session_id)
        if page_number < 1 or page_number > session.info.page_count:
            raise HTTPException(
                status_code=400,
                detail=f"Page {page_number} is out of range (1 to {session.info.page_count}).",
            )
        png_bytes = render_page_preview_png(
            session.book.original_path,
            page_number=page_number,
            rules=list(session.rules),
            zoom=zoom,
        )
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={"Cache-Control": "no-store"},
        )

    # --- Manual rule management (Phase 1) ---

    @app.post("/api/books/{session_id}/rules")
    def add_rule(session_id: str, payload: CreateRuleRequest) -> dict:
        session = _get_session(session_id)
        total_pages = session.info.page_count

        matched_pages: list[int] = []
        matched_regions: list[Region] = []

        if payload.regions:
            for reg_in in payload.regions:
                if reg_in.page > total_pages:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Region page {reg_in.page} exceeds total pages ({total_pages}).",
                    )
                try:
                    matched_regions.append(
                        Region(
                            page=reg_in.page,
                            x0=reg_in.x0,
                            y0=reg_in.y0,
                            x1=reg_in.x1,
                            y1=reg_in.y1,
                            label=reg_in.label,
                        )
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
            matched_pages = sorted({r.page for r in matched_regions})
        else:
            try:
                matched_pages = parse_page_selection(payload.page_spec, total_pages)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        pages_summary = format_page_list(matched_pages)
        target = payload.target.strip()
        if not target:
            if payload.scope == "chapter":
                target = f"Chapter (Pages {pages_summary})"
            elif payload.scope == "region":
                target = f"Selected area on page {pages_summary}"
            else:
                target = f"Pages {pages_summary}"

        verb = "Include" if payload.action == "include" else "Exclude"
        source_text = f"Manual: {verb} {target} (pages {pages_summary})"

        with sessions_lock:
            rule_id = f"R-{session.next_rule_num:03d}"
            session.next_rule_num += 1
            rule = Rule(
                id=rule_id,
                action=payload.action,
                scope=payload.scope,
                target=target,
                source_text=source_text,
                matched_pages=matched_pages,
                matched_regions=matched_regions,
                confidence="confirmed",
                mark_style="highlight" if payload.action == "include" else payload.mark_style,
                chapter_banner=payload.chapter_banner if payload.scope == "chapter" else False,
                opacity=payload.opacity,
                thickness=payload.thickness,
            )
            session.rules.append(rule)

        state = _session_summary_payload(session)
        state["rule"] = _serialize_rule(rule)
        return state

    @app.patch("/api/books/{session_id}/rules/{rule_id}")
    def update_rule(session_id: str, rule_id: str, payload: PatchRuleRequest) -> dict:
        session = _get_session(session_id)
        with sessions_lock:
            rule = next((r for r in session.rules if r.id == rule_id), None)
            if rule is None:
                raise HTTPException(status_code=404, detail=f"Rule {rule_id} not found.")
            if payload.confidence == "confirmed" and not rule.matched_pages and not rule.matched_regions:
                raise HTTPException(
                    status_code=400,
                    detail="Cannot confirm a rule that has not been located on any page yet.",
                )
            if payload.confidence is not None:
                rule.confidence = payload.confidence
            if payload.mark_style is not None:
                rule.mark_style = payload.mark_style
            if payload.opacity is not None:
                rule.opacity = payload.opacity
            if payload.thickness is not None:
                rule.thickness = payload.thickness
            if payload.chapter_banner is not None and rule.scope == "chapter":
                rule.chapter_banner = payload.chapter_banner

        state = _session_summary_payload(session)
        state["rule"] = _serialize_rule(rule)
        return state

    @app.post("/api/books/{session_id}/rules/approve-all")
    def approve_all_located(session_id: str) -> dict:
        session = _get_session(session_id)
        approved = 0
        with sessions_lock:
            for rule in session.rules:
                if rule.confidence == "needs_review" and (rule.matched_pages or rule.matched_regions):
                    rule.confidence = "confirmed"
                    approved += 1
        state = _session_summary_payload(session)
        state["approved_count"] = approved
        return state

    @app.delete("/api/books/{session_id}/rules/{rule_id}")
    def delete_rule(session_id: str, rule_id: str) -> dict:
        session = _get_session(session_id)
        with sessions_lock:
            before = len(session.rules)
            session.rules = [r for r in session.rules if r.id != rule_id]
            if len(session.rules) == before:
                raise HTTPException(status_code=404, detail=f"Rule {rule_id} not found.")

        return _session_summary_payload(session)

    # --- JSON rule list import / export (Phase 2) ---

    @app.get("/api/books/{session_id}/rules/export-json")
    def export_rules_json(session_id: str) -> Response:
        session = _get_session(session_id)
        stem = Path(session.book.original_filename).stem
        payload = {
            "book": session.book.original_filename,
            "page_count": session.info.page_count,
            "rules": [r.to_dict() for r in session.rules],
        }
        return Response(
            content=json.dumps(payload, indent=2, ensure_ascii=False),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{stem}_rules.json"'},
        )

    @app.post("/api/books/{session_id}/rules/import-json")
    async def import_rules_json(
        session_id: str,
        request: Request,
        replace: bool = Query(default=False),
    ) -> dict:
        session = _get_session(session_id)
        ctype = (request.headers.get("content-type") or "").lower()
        try:
            if "multipart/form-data" in ctype:
                form = await request.form()
                upload = form.get("file")
                if upload is None or not hasattr(upload, "read"):
                    raise HTTPException(status_code=400, detail="Missing JSON file.")
                raw_bytes = await upload.read()
                data = json.loads(raw_bytes.decode("utf-8"))
            else:
                data = await request.json()
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid JSON input: {exc}") from exc

        raw_rules = data.get("rules", data) if isinstance(data, dict) else data
        if not isinstance(raw_rules, list):
            raise HTTPException(status_code=400, detail="Expected a JSON list of rules or {'rules': [...]}.")

        try:
            imported = [Rule.from_dict(item) for item in raw_rules]
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid rule entry: {exc}") from exc

        if replace:
            with sessions_lock:
                session.rules = []
                session.next_rule_num = 1
        _append_rules_with_ids(session, imported)
        return _session_summary_payload(session)

    # --- Syllabus ingestion (PDF / Image / Text file) & Typed Text ---

    def _run_locating_pipeline(
        session: BookSession,
        job: SyllabusJob,
        new_rules: list[Rule],
        initial_warnings: list[str],
    ) -> None:
        all_warnings = list(initial_warnings)
        if _needs_book_locating(new_rules):
            job.stage = "indexing_book"
            job.current = 0
            job.total = session.info.page_count
            job.message = (
                "Using cached book scan..."
                if session.book_index is not None
                else f"Scanning textbook pages (0/{session.info.page_count})..."
            )

            def _on_book_prog(done: int, total: int) -> None:
                job.current = done
                job.total = total
                job.message = f"Scanning textbook page {done}/{total}..."

            idx = _ensure_book_index(session, progress_cb=_on_book_prog)
            job.stage = "locating"
            job.message = f"Matching {len(new_rules)} rule(s) to textbook..."
            loc_warnings = locate_rules(new_rules, idx)
            all_warnings.extend(loc_warnings)

        _append_rules_with_ids(session, new_rules)
        with sessions_lock:
            for w in all_warnings:
                if w not in session.warnings:
                    session.warnings.append(w)

        job.warnings = all_warnings
        job.added_count = len(new_rules)
        job.confirmed_count = sum(1 for r in new_rules if r.confidence == "confirmed")
        job.needs_review_count = sum(1 for r in new_rules if r.confidence == "needs_review")
        job.stage = "done"
        job.message = (
            f"Added {job.added_count} rule(s): {job.confirmed_count} confirmed, "
            f"{job.needs_review_count} need review."
        )
        job.status = "done"

    def _ingest_syllabus_and_locate(
        session: BookSession,
        job: SyllabusJob,
        filename: str,
        raw_bytes: bytes,
        action: RuleAction,
        ai_config: AiSyllabusConfig | None = None,
    ) -> None:
        def _on_syl_prog(done: int, total: int) -> None:
            job.current = done
            job.total = total
            job.message = f"Reading syllabus page {done}/{total}..."

        new_rules, warnings, detected_fmt = ingest_syllabus_file(
            filename=filename,
            raw_bytes=raw_bytes,
            storage_root=storage_root,
            default_action=action,
            start_num=session.next_rule_num,
            total_book_pages=session.info.page_count,
            progress=_on_syl_prog,
            ai_config=ai_config,
        )
        job.detected_format = detected_fmt
        _run_locating_pipeline(session, job, new_rules, warnings)

    def _normalize_upload_name(filename: str | None, content_type: str | None, index: int) -> str:
        raw = (filename or "").strip()
        ctype = (content_type or "").lower()
        if raw and Path(raw).suffix:
            return raw
        if "png" in ctype:
            ext = ".png"
        elif "webp" in ctype:
            ext = ".webp"
        elif "bmp" in ctype:
            ext = ".bmp"
        elif "tiff" in ctype:
            ext = ".tiff"
        elif "jpeg" in ctype or "jpg" in ctype:
            ext = ".jpg"
        elif "pdf" in ctype:
            ext = ".pdf"
        else:
            ext = ".png"
        stem = Path(raw).stem if raw else f"syllabus_page_{index}"
        return f"{stem}{ext}"

    def _is_image_upload(filename: str, content_type: str | None) -> bool:
        return Path(filename).suffix.lower() in IMAGE_EXTENSIONS or (content_type or "").lower().startswith("image/")

    @app.post("/api/books/{session_id}/syllabus/upload")
    async def upload_syllabus(
        session_id: str,
        file: UploadFile | None = File(default=None),
        files: list[UploadFile] | None = File(default=None),
        action: RuleAction = Form(default="exclude"),
        ai_mode: Literal["auto", "ai", "offline"] = Form(default="auto"),
        ai_provider: Literal["gemini", "ollama"] = Form(default="gemini"),
        ai_api_key: str = Form(default=""),
        ai_model: str = Form(default=""),
        ai_base_url: str = Form(default=DEFAULT_OLLAMA_URL),
    ) -> dict:
        session = _get_session(session_id)
        uploads = ([file] if file is not None else []) + (files or [])
        if not uploads:
            raise HTTPException(status_code=400, detail="Please upload at least one syllabus file.")
        if len(uploads) > 20:
            raise HTTPException(status_code=400, detail="You can upload up to 20 syllabus images at once.")

        ai_cfg = AiSyllabusConfig(
            mode=ai_mode,
            provider=ai_provider,
            api_key=ai_api_key,
            model=ai_model,
            base_url=ai_base_url,
        )

        if len(uploads) == 1:
            up = uploads[0]
            filename = _normalize_upload_name(up.filename, up.content_type, 1)
            raw_bytes = await up.read()
            if not raw_bytes:
                raise HTTPException(status_code=400, detail="Uploaded syllabus file is empty.")

            job_id = uuid.uuid4().hex[:10]
            job = SyllabusJob(job_id=job_id, stage="reading_syllabus", message="Reading syllabus file...")
            with sessions_lock:
                session.jobs[job_id] = job

            def _worker() -> None:
                try:
                    _ingest_syllabus_and_locate(session, job, filename, raw_bytes, action, ai_cfg)
                except Exception as exc:
                    job.error = str(exc)
                    job.status = "error"

            threading.Thread(target=_worker, daemon=True).start()
            return {"job_id": job_id, "status": job.status}

        image_batch: list[tuple[str, bytes]] = []
        total_bytes = 0
        for idx_up, up in enumerate(uploads, start=1):
            fname = _normalize_upload_name(up.filename, up.content_type, idx_up)
            if not _is_image_upload(fname, up.content_type):
                raise HTTPException(
                    status_code=400,
                    detail="Upload either one PDF/text file, or multiple syllabus images.",
                )
            data_bytes = await up.read()
            if not data_bytes:
                raise HTTPException(status_code=400, detail=f"Uploaded image #{idx_up} is empty.")
            total_bytes += len(data_bytes)
            if total_bytes > 50 * 1024 * 1024:
                raise HTTPException(status_code=400, detail="Total uploaded images exceed 50 MB limit.")
            image_batch.append((fname, data_bytes))

        job_id = uuid.uuid4().hex[:10]
        job = SyllabusJob(
            job_id=job_id,
            stage="reading_syllabus",
            current=0,
            total=len(image_batch),
            message=f"Reading syllabus image 0/{len(image_batch)}...",
        )
        with sessions_lock:
            session.jobs[job_id] = job

        def _batch_worker() -> None:
            try:
                def _on_img_prog(done: int, total: int) -> None:
                    job.current = done
                    job.total = total
                    job.message = f"Reading syllabus image {done}/{total}..."

                new_rules, warnings, detected_fmt = ingest_syllabus_images(
                    images=image_batch,
                    storage_root=storage_root,
                    default_action=action,
                    start_num=session.next_rule_num,
                    total_book_pages=session.info.page_count,
                    progress=_on_img_prog,
                    ai_config=ai_cfg,
                )
                job.detected_format = detected_fmt
                _run_locating_pipeline(session, job, new_rules, warnings)
            except Exception as exc:
                job.error = str(exc)
                job.status = "error"

        threading.Thread(target=_batch_worker, daemon=True).start()
        return {"job_id": job_id, "status": job.status}

    @app.post("/api/books/{session_id}/syllabus/from-url")
    def load_syllabus_from_url(session_id: str, payload: UrlSyllabusRequest) -> dict:
        session = _get_session(session_id)
        url = payload.url.strip()
        if not url:
            raise HTTPException(status_code=400, detail="Please enter a link to a syllabus file.")
        try:
            canonical_url, _, _ = normalize_remote_url(url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        ai_cfg = AiSyllabusConfig(
            mode=payload.ai_mode,
            provider=payload.ai_provider,
            api_key=payload.ai_api_key,
            model=payload.ai_model,
            base_url=payload.ai_base_url,
        )
        job_id = uuid.uuid4().hex[:10]
        job = SyllabusJob(
            job_id=job_id,
            stage="downloading_syllabus",
            message="Downloading syllabus from link...",
        )
        with sessions_lock:
            session.jobs[job_id] = job

        def _worker() -> None:
            try:
                with sessions_lock:
                    cached = get_cached_remote_file(canonical_url, storage_root=storage_root)
                if cached is not None:
                    filename, raw_bytes, _ = cached
                    job.stage = "reading_syllabus"
                    job.message = f"Using saved {filename}..."
                else:
                    def _on_dl_prog(done: int, total: int | None) -> None:
                        job.current = done
                        job.total = total or 0
                        job.message = format_transfer_progress(done, total)

                    remote = download_remote_file(
                        url, expected="syllabus", max_bytes=50 * 1024 * 1024, progress=_on_dl_prog
                    )
                    with sessions_lock:
                        save_cached_remote_file(
                            canonical_url,
                            remote.filename,
                            remote.content,
                            remote.content_type,
                            storage_root=storage_root,
                        )
                    filename, raw_bytes = remote.filename, remote.content
                    job.stage = "reading_syllabus"
                    job.message = f"Reading {filename}..."
                _ingest_syllabus_and_locate(
                    session, job, filename, raw_bytes, payload.action, ai_cfg
                )
            except Exception as exc:
                job.error = str(exc)
                job.status = "error"

        threading.Thread(target=_worker, daemon=True).start()
        return {"job_id": job_id, "status": job.status}

    @app.post("/api/books/{session_id}/syllabus/text")
    def submit_text_syllabus(session_id: str, payload: TextSyllabusRequest) -> dict:
        session = _get_session(session_id)
        if not payload.text.strip():
            raise HTTPException(status_code=400, detail="Please enter at least one syllabus rule.")

        ai_cfg = AiSyllabusConfig(
            mode=payload.ai_mode,
            provider=payload.ai_provider,
            api_key=payload.ai_api_key,
            model=payload.ai_model,
            base_url=payload.ai_base_url,
        )
        if ai_cfg.mode == "ai":
            job_id = uuid.uuid4().hex[:10]
            job = SyllabusJob(
                job_id=job_id,
                stage="reading_syllabus",
                message="Reading syllabus text with Free AI Reader...",
            )
            with sessions_lock:
                session.jobs[job_id] = job

            def _ai_text_worker() -> None:
                try:
                    new_rules, warnings, fmt = parse_syllabus_with_ai(
                        filename="syllabus.txt",
                        raw_text=payload.text,
                        default_action=payload.action,
                        start_num=session.next_rule_num,
                        config=ai_cfg,
                    )
                    job.detected_format = fmt
                    _run_locating_pipeline(session, job, new_rules, warnings)
                except Exception as exc:
                    job.error = str(exc)
                    job.status = "error"

            threading.Thread(target=_ai_text_worker, daemon=True).start()
            return {"job_id": job_id, "status": job.status}

        new_rules, warnings = parse_text_rules(
            payload.text,
            total_pages=session.info.page_count,
            default_action=payload.action,
            start_num=session.next_rule_num,
        )
        if payload.action == "include":
            warnings.append(
                "Include-only mode active: matched topics will be highlighted in green. "
                "Unmatched pages will NOT be crossed out automatically."
            )

        job_id = uuid.uuid4().hex[:10]
        job = SyllabusJob(
            job_id=job_id,
            detected_format="text",
            stage="locating" if _needs_book_locating(new_rules) else "done",
            message="Matching rules to textbook...",
        )
        with sessions_lock:
            session.jobs[job_id] = job

        if not _needs_book_locating(new_rules):
            _run_locating_pipeline(session, job, new_rules, warnings)
            state = _session_summary_payload(session)
            state["job_id"] = job_id
            state["status"] = "done"
            state["job"] = asdict(job)
            return state

        def _worker() -> None:
            try:
                _run_locating_pipeline(session, job, new_rules, warnings)
            except Exception as exc:
                job.error = str(exc)
                job.status = "error"

        threading.Thread(target=_worker, daemon=True).start()
        return {"job_id": job_id, "status": job.status}

    @app.get("/api/books/{session_id}/jobs/{job_id}")
    def get_syllabus_job_status(session_id: str, job_id: str) -> dict:
        session = _get_session(session_id)
        job = session.jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Syllabus job not found.")

        resp = asdict(job)
        if job.status == "done":
            resp.update(_session_summary_payload(session))
        return resp

    # --- Verification Report (JSON + HTML) ---

    @app.get("/api/books/{session_id}/report")
    def get_report(
        session_id: str,
        format: Literal["json", "html"] = Query(default="json"),
    ) -> Response:
        session = _get_session(session_id)
        report = build_report(
            book_filename=session.book.original_filename,
            page_count=session.info.page_count,
            rules=list(session.rules),
            warnings=list(session.warnings),
        )
        if format == "html":
            stem = Path(session.book.original_filename).stem
            return HTMLResponse(
                content=render_report_html(report),
                headers={"Content-Disposition": f'attachment; filename="{stem}_report.html"'},
            )
        return JSONResponse(content=report)

    # --- Export marked PDF (annotation layer or flattened) ---

    @app.post("/api/books/{session_id}/export")
    def start_export(session_id: str, payload: ExportRequest) -> dict:
        session = _get_session(session_id)
        if not session.rules:
            raise HTTPException(
                status_code=400,
                detail="Add at least one rule before exporting.",
            )

        eligible = [
            r
            for r in session.rules
            if (payload.include_needs_review or r.confidence == "confirmed")
            and (r.matched_pages or r.matched_regions)
        ]
        if not eligible:
            raise HTTPException(
                status_code=400,
                detail=(
                    "No confirmed located marks to export. Approve 'Needs Review' rules "
                    "or check 'Also include Needs Review marks' first."
                ),
            )

        export_id = uuid.uuid4().hex[:10]
        output_path = build_export_path(session.book, flattened=payload.flatten)
        job = ExportJob(
            export_id=export_id,
            flattened=payload.flatten,
            include_needs_review=payload.include_needs_review,
            total_pages=session.info.page_count,
        )
        rules_snapshot = list(session.rules)

        with sessions_lock:
            session.exports[export_id] = job

        def _worker() -> None:
            try:
                def _on_progress(done: int, total: int) -> None:
                    job.current_page = done
                    job.total_pages = total

                result = export_marked_pdf(
                    original_path=session.book.original_path,
                    output_path=output_path,
                    rules=rules_snapshot,
                    flatten=payload.flatten,
                    include_needs_review=payload.include_needs_review,
                    progress_callback=_on_progress,
                )
                job.result = result
                # Verify the original file hash is still 100% intact.
                job.original_verified = (
                    file_sha256(session.book.original_path) == session.book.sha256
                )
                job.status = "done"
            except Exception as exc:
                job.error = str(exc)
                job.status = "error"

        thread = threading.Thread(target=_worker, daemon=True)
        thread.start()

        return {"export_id": export_id, "status": job.status}

    @app.get("/api/books/{session_id}/exports/{export_id}/status")
    def get_export_status(session_id: str, export_id: str) -> dict:
        session = _get_session(session_id)
        job = session.exports.get(export_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Export job not found.")

        response: dict = {
            "export_id": job.export_id,
            "status": job.status,
            "flattened": job.flattened,
            "include_needs_review": job.include_needs_review,
            "current_page": job.current_page,
            "total_pages": job.total_pages,
            "error": job.error,
        }
        if job.status == "done" and job.result is not None:
            response.update(
                {
                    "download_url": f"/api/books/{session_id}/exports/{export_id}/download",
                    "original_download_url": f"/api/books/{session_id}/original",
                    "report_download_url": f"/api/books/{session_id}/report?format=html",
                    "output_filename": job.result.output_path.name,
                    "marked_pages": job.result.marked_pages,
                    "marked_pages_summary": format_page_list(job.result.marked_pages),
                    "total_marks": len(job.result.mark_records),
                    "mark_records": [asdict(m) for m in job.result.mark_records],
                    "original_verified": job.original_verified,
                }
            )
        return response

    @app.get("/api/books/{session_id}/exports/{export_id}/download")
    def download_export(session_id: str, export_id: str) -> FileResponse:
        session = _get_session(session_id)
        job = session.exports.get(export_id)
        if job is None or job.status != "done" or job.result is None:
            raise HTTPException(status_code=404, detail="Marked PDF is not ready yet.")

        stem = Path(session.book.original_filename).stem
        suffix = "marked_flattened" if job.flattened else "marked"
        friendly_name = f"{stem}_{suffix}.pdf"

        return FileResponse(
            path=job.result.output_path,
            media_type="application/pdf",
            filename=friendly_name,
        )

    return app


app = create_app()
