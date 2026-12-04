"""OCR for scanned pages using RapidOCR (free, pip-only, runs locally).

Every OCR result keeps the text AND its position (normalized 0..1 coordinates,
top-left origin) so later steps can locate headings, exercises and questions.
Results are cached on disk per page so a book is only OCR'd once.
"""

from __future__ import annotations

import io
import json
import logging
import re
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import pymupdf
from PIL import Image, ImageOps

from .storage import DEFAULT_STORAGE_ROOT, file_sha256

logging.getLogger("RapidOCR").setLevel(logging.WARNING)

_engine = None
_engine_lock = threading.Lock()


@dataclass
class OcrLine:
    """One recognized text line with a normalized bounding box."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    conf: float = 1.0

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2


def _get_engine():
    """Create the OCR engine once (model load is slow)."""
    global _engine
    with _engine_lock:
        if _engine is None:
            from rapidocr import RapidOCR

            _engine = RapidOCR()
        return _engine


def ocr_image(img: np.ndarray) -> list[OcrLine]:
    """Run OCR on an RGB numpy image and return lines in reading order (top to bottom)."""
    h, w = img.shape[:2]
    engine = _get_engine()
    with _engine_lock:
        result = engine(img)
    if result is None or result.txts is None:
        return []
    lines: list[OcrLine] = []
    scores = result.scores if result.scores is not None else [1.0] * len(result.txts)
    for box, text, score in zip(result.boxes, result.txts, scores):
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        text = str(text).strip()
        if not text:
            continue
        lines.append(
            OcrLine(
                text=text,
                x0=float(min(xs) / w),
                y0=float(min(ys) / h),
                x1=float(max(xs) / w),
                y1=float(max(ys) / h),
                conf=float(score),
            )
        )
    lines.sort(key=lambda ln: (round(ln.y0, 3), ln.x0))
    return lines


def render_page_array(doc: pymupdf.Document, page_index: int, dpi: int = 130) -> np.ndarray:
    """Render one PDF page to an RGB array (one page at a time keeps memory small)."""
    pix = doc[page_index].get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3).copy()


def cache_dir_for(pdf_path: Path, storage_root: Path = DEFAULT_STORAGE_ROOT) -> Path:
    """Folder holding cached OCR JSON for this exact PDF (keyed by content hash)."""
    digest = file_sha256(pdf_path)[:16]
    d = storage_root / "ocr_cache" / digest
    d.mkdir(parents=True, exist_ok=True)
    return d


def ocr_pdf_page(
    pdf_path: Path,
    page_number: int,
    dpi: int = 130,
    cache_dir: Path | None = None,
    doc: pymupdf.Document | None = None,
) -> list[OcrLine]:
    """OCR one 1-based page of a PDF, using the disk cache when available."""
    cache_file = cache_dir / f"p{page_number}_{dpi}.json" if cache_dir else None
    if cache_file is not None and cache_file.exists():
        return [OcrLine(**d) for d in json.loads(cache_file.read_text(encoding="utf-8"))]

    owns_doc = doc is None
    if owns_doc:
        doc = pymupdf.open(pdf_path)
    try:
        lines = ocr_image(render_page_array(doc, page_number - 1, dpi))
    finally:
        if owns_doc:
            doc.close()

    if cache_file is not None:
        cache_file.write_text(
            json.dumps([asdict(ln) for ln in lines], ensure_ascii=False), encoding="utf-8"
        )
    return lines


def ocr_image_bytes(raw_bytes: bytes) -> list[OcrLine]:
    """Run OCR on raw image bytes (PNG, JPG, WEBP, etc.), honouring EXIF rotation."""
    with Image.open(io.BytesIO(raw_bytes)) as img:
        rgb = ImageOps.exif_transpose(img).convert("RGB")
        arr = np.array(rgb)
    return ocr_image(arr)


def _extract_digital_lines(page: pymupdf.Page) -> list[OcrLine]:
    """Extract normalized text lines from a PDF page that already has a text layer."""
    rect = page.rect
    pw = rect.width or 1.0
    ph = rect.height or 1.0
    info = page.get_text("dict")
    lines: list[OcrLine] = []
    for block in info.get("blocks", []):
        if block.get("type") != 0:
            continue
        for ln in block.get("lines", []):
            text = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
            if not text or text.lower() == "camscanner":
                continue
            bx0, by0, bx1, by1 = ln.get("bbox", (0.0, 0.0, 0.0, 0.0))
            lines.append(
                OcrLine(
                    text=text,
                    x0=max(0.0, min(1.0, float((bx0 - rect.x0) / pw))),
                    y0=max(0.0, min(1.0, float((by0 - rect.y0) / ph))),
                    x1=max(0.0, min(1.0, float((bx1 - rect.x0) / pw))),
                    y1=max(0.0, min(1.0, float((by1 - rect.y0) / ph))),
                    conf=1.0,
                )
            )
    lines.sort(key=lambda ln: (round(ln.y0, 3), ln.x0))
    return lines


def extract_pdf_lines(
    pdf_path: Path,
    pages: list[int] | None = None,
    dpi: int = 200,
    storage_root: Path = DEFAULT_STORAGE_ROOT,
    progress: Callable[[int, int], None] | None = None,
) -> dict[int, list[OcrLine]]:
    """Extract lines from a PDF page by page: native text when present, else OCR."""
    cache_dir = cache_dir_for(pdf_path, storage_root)
    out: dict[int, list[OcrLine]] = {}
    with pymupdf.open(pdf_path) as doc:
        targets = pages or list(range(1, len(doc) + 1))
        for i, p in enumerate(targets, start=1):
            page = doc[p - 1]
            raw_text = page.get_text("text") or ""
            cleaned = re.sub(r"camscanner", "", raw_text, flags=re.I).strip()
            if len(cleaned) >= 40:
                out[p] = _extract_digital_lines(page)
            else:
                out[p] = ocr_pdf_page(pdf_path, p, dpi, cache_dir, doc)
            if progress:
                progress(i, len(targets))
    return out


def ocr_pdf(
    pdf_path: Path,
    pages: list[int] | None = None,
    dpi: int = 130,
    storage_root: Path = DEFAULT_STORAGE_ROOT,
    progress: Callable[[int, int], None] | None = None,
) -> dict[int, list[OcrLine]]:
    """OCR many pages (default: all) page by page; returns {page_number: lines}."""
    cache_dir = cache_dir_for(pdf_path, storage_root)
    out: dict[int, list[OcrLine]] = {}
    with pymupdf.open(pdf_path) as doc:
        targets = pages or list(range(1, len(doc) + 1))
        for i, p in enumerate(targets, start=1):
            out[p] = ocr_pdf_page(pdf_path, p, dpi, cache_dir, doc)
            if progress:
                progress(i, len(targets))
    return out
