"""Unified syllabus ingestion from PDF, image, text, or JSON files."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Callable

from .models import Rule, RuleAction
from .ocr import OcrLine, extract_pdf_lines, ocr_image_bytes
from .storage import DEFAULT_STORAGE_ROOT
from .syllabus_parser import parse_syllabus_pages, syllabus_to_rules
from .text_parser import parse_text_rules

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
TEXT_EXTENSIONS = {".txt", ".md", ".csv"}


def _lines_to_text(pages_lines: list[list[OcrLine]]) -> str:
    """Join OCR lines in top-to-bottom reading order across pages."""
    chunks: list[str] = []
    for lines in pages_lines:
        sorted_lines = sorted(lines, key=lambda ln: (round(ln.y0, 2), ln.x0))
        for ln in sorted_lines:
            t = ln.text.strip()
            if t and "camscanner" not in t.lower():
                chunks.append(t)
    return "\n".join(chunks)


def _apply_include_safety(rules: list[Rule], default_action: RuleAction, warnings: list[str]) -> None:
    """Enforce Section 6: green highlight for include rules + safety warning."""
    if default_action != "include":
        return
    for r in rules:
        if r.action == "include":
            r.mark_style = "highlight"
    warnings.append(
        "Include-only mode active: matched topics will be highlighted in green. "
        "Unmatched pages will NOT be crossed out automatically."
    )


def ingest_syllabus_file(
    filename: str,
    raw_bytes: bytes,
    storage_root: Path = DEFAULT_STORAGE_ROOT,
    default_action: RuleAction = "exclude",
    start_num: int = 1,
    total_book_pages: int | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> tuple[list[Rule], list[str], str]:
    """Read an uploaded syllabus file in any supported format into `(rules, warnings, detected_format)`."""
    if not raw_bytes:
        raise ValueError("Uploaded syllabus file is empty.")

    ext = Path(filename).suffix.lower()

    # 1. JSON rule list
    if ext == ".json":
        try:
            payload = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"Invalid JSON file: {exc}") from exc
        raw_rules = payload.get("rules", payload) if isinstance(payload, dict) else payload
        if not isinstance(raw_rules, list):
            raise ValueError("JSON must be a list of rules or an object with a 'rules' array.")
        rules = [Rule.from_dict(item) for item in raw_rules]
        return rules, [], "json"

    # 2. Plain text / markdown list
    if ext in TEXT_EXTENSIONS:
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            text = raw_bytes.decode("latin-1", errors="replace")
        rules, warnings = parse_text_rules(
            text, total_pages=total_book_pages, default_action=default_action, start_num=start_num
        )
        _apply_include_safety(rules, default_action, warnings)
        return rules, warnings, "text"

    # 3. Image (photo / screenshot / scan)
    if ext in IMAGE_EXTENSIONS:
        lines = ocr_image_bytes(raw_bytes)
        if progress:
            progress(1, 1)
        if not lines:
            return [], ["No readable text was found in the uploaded syllabus image."], "ocr_text"

        parsed = parse_syllabus_pages([lines])
        if parsed.entries or parsed.exercises:
            action: RuleAction = parsed.detected_action or default_action  # type: ignore[assignment]
            if default_action == "include":
                action = "include"
            rules = syllabus_to_rules(parsed, action=action, start_num=start_num)
            warnings = list(parsed.warnings)
            _apply_include_safety(rules, action, warnings)
            return rules, warnings, "smart_syllabus_table"

        text = _lines_to_text([lines])
        rules, warnings = parse_text_rules(
            text, total_pages=total_book_pages, default_action=default_action, start_num=start_num
        )
        _apply_include_safety(rules, default_action, warnings)
        return rules, warnings, "ocr_text"

    # 4. PDF (Smart Syllabus table scan or general digital/scanned syllabus PDF)
    if ext == ".pdf":
        tmp_dir = storage_root / "_syllabus_tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp_pdf = tmp_dir / f"{uuid.uuid4().hex[:10]}.pdf"
        tmp_pdf.write_bytes(raw_bytes)
        try:
            pages_dict = extract_pdf_lines(
                tmp_pdf, dpi=200, storage_root=storage_root, progress=progress
            )
        finally:
            tmp_pdf.unlink(missing_ok=True)

        ordered_pages = [pages_dict[p] for p in sorted(pages_dict)]
        parsed = parse_syllabus_pages(ordered_pages)
        if parsed.entries or parsed.exercises:
            action = parsed.detected_action or default_action  # type: ignore[assignment]
            if default_action == "include":
                action = "include"
            rules = syllabus_to_rules(parsed, action=action, start_num=start_num)
            warnings = list(parsed.warnings)
            _apply_include_safety(rules, action, warnings)
            return rules, warnings, "smart_syllabus_table"

        text = _lines_to_text(ordered_pages)
        rules, warnings = parse_text_rules(
            text, total_pages=total_book_pages, default_action=default_action, start_num=start_num
        )
        _apply_include_safety(rules, default_action, warnings)
        return rules, warnings, "pdf_text"

    raise ValueError(
        f"Unsupported syllabus file type '{ext}'. Upload a PDF, image (PNG/JPG/WEBP), TXT, or JSON file."
    )
