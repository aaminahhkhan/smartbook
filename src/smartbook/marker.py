"""PDF rendering, annotation marking, and flattening engine powered by PyMuPDF.

Design guarantees:
- Never modifies the original PDF file.
- Processes pages on demand (preview) and page by page (export) so 300+ page
  scanned textbooks stay responsive with low memory usage.
- Preserves original page size, orientation, page order, page labels, images,
  and diagrams.
- Draws real PDF annotations by default (editable/removable in PDF viewers),
  with optional flattening via `doc.bake(annots=True)`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import pymupdf

from .models import MarkRecord, Region, Rule

# Distinct, readable RGB colors in [0, 1] for PDF annotations.
EXCLUDE_COLOR = (0.85, 0.12, 0.12)
EXCLUDE_FILL = (0.95, 0.25, 0.25)
INCLUDE_COLOR = (0.12, 0.62, 0.25)
INCLUDE_FILL = (0.20, 0.78, 0.35)
REVIEW_COLOR = (0.88, 0.48, 0.05)
REVIEW_FILL = (0.98, 0.72, 0.20)


@dataclass(frozen=True)
class PdfInfo:
    """Lightweight metadata about a PDF without rendering its pages."""

    page_count: int
    title: str
    first_page_width: float
    first_page_height: float
    has_text_layer: bool


@dataclass
class ExportResult:
    """Summary returned after writing a marked PDF copy."""

    output_path: Path
    total_pages: int
    marked_pages: list[int]
    mark_records: list[MarkRecord] = field(default_factory=list)
    flattened: bool = False


def get_pdf_info(pdf_path: Path) -> PdfInfo:
    """Read lightweight metadata from a PDF file."""
    with pymupdf.open(pdf_path) as doc:
        if doc.is_encrypted:
            raise ValueError("Encrypted/password-protected PDFs are not supported yet.")
        page_count = len(doc)
        if page_count < 1:
            raise ValueError("PDF contains zero pages.")

        first_page = doc[0]
        rect = first_page.rect
        # Sample up to 3 pages to see if the PDF looks image-based (scanned).
        sample_indices = sorted({0, page_count // 2, page_count - 1})
        has_text = any(bool(doc[i].get_text("text").strip()) for i in sample_indices)
        meta_title = (doc.metadata or {}).get("title") or ""

        return PdfInfo(
            page_count=page_count,
            title=meta_title.strip(),
            first_page_width=round(rect.width, 1),
            first_page_height=round(rect.height, 1),
            has_text_layer=has_text,
        )


def _rule_colors(rule: Rule) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Return (stroke_color, fill_color) reflecting confidence and action."""
    if rule.confidence == "needs_review":
        return REVIEW_COLOR, REVIEW_FILL
    if rule.action == "include":
        return INCLUDE_COLOR, INCLUDE_FILL
    return EXCLUDE_COLOR, EXCLUDE_FILL


def _region_to_pdf_rect(page_rect: pymupdf.Rect, region: Region) -> pymupdf.Rect:
    """Convert a normalized [0, 1] Region to PDF coordinates on the visible page."""
    return pymupdf.Rect(
        page_rect.x0 + region.x0 * page_rect.width,
        page_rect.y0 + region.y0 * page_rect.height,
        page_rect.x0 + region.x1 * page_rect.width,
        page_rect.y0 + region.y1 * page_rect.height,
    )


def _full_page_inset_rect(page_rect: pymupdf.Rect, inset_ratio: float = 0.04) -> pymupdf.Rect:
    """Return an inset rectangle inside the page so marks avoid clipping edges."""
    dx = page_rect.width * inset_ratio
    dy = page_rect.height * inset_ratio
    return pymupdf.Rect(
        page_rect.x0 + dx,
        page_rect.y0 + dy,
        page_rect.x1 - dx,
        page_rect.y1 - dy,
    )


def _attach_rule_metadata(annot: pymupdf.Annot, rule: Rule, mark_kind: str) -> None:
    """Store which rule caused this annotation inside standard PDF metadata."""
    target_desc = rule.target or rule.scope
    conf_label = "NEEDS_REVIEW" if rule.confidence == "needs_review" else "CONFIRMED"
    source_desc = f" | Source: {rule.source_text}" if rule.source_text else ""
    annot.set_info(
        title="SmartBook",
        subject=f"Rule {rule.id} ({rule.action}, {conf_label})",
        content=f"[{rule.id}] [{conf_label}] {rule.action.upper()} {target_desc} ({mark_kind}){source_desc}",
    )


def _add_cross_annot(page: pymupdf.Page, rect: pymupdf.Rect, rule: Rule) -> pymupdf.Annot:
    """Draw a diagonal X mark as a single movable/removable Ink annotation."""
    stroke_color, _ = _rule_colors(rule)
    strokes = [
        [(rect.x0, rect.y0), (rect.x1, rect.y1)],
        [(rect.x1, rect.y0), (rect.x0, rect.y1)],
    ]
    annot = page.add_ink_annot(strokes)
    annot.set_colors(stroke=stroke_color)
    annot.set_border(width=rule.thickness)
    annot.set_opacity(rule.opacity)
    _attach_rule_metadata(annot, rule, "cross")
    annot.update()
    return annot


def _add_box_annot(
    page: pymupdf.Page,
    rect: pymupdf.Rect,
    rule: Rule,
    mark_kind: str = "box",
    subtle_fill: bool = False,
) -> pymupdf.Annot:
    """Draw a rectangle annotation around excluded/included content."""
    stroke_color, fill_color = _rule_colors(rule)
    annot = page.add_rect_annot(rect)
    if subtle_fill:
        annot.set_colors(stroke=stroke_color, fill=fill_color)
        annot.set_opacity(min(rule.opacity, 0.28))
    else:
        annot.set_colors(stroke=stroke_color)
        annot.set_opacity(max(rule.opacity, 0.45))
    annot.set_border(width=rule.thickness)
    _attach_rule_metadata(annot, rule, mark_kind)
    annot.update()
    return annot


def _add_highlight_annot(page: pymupdf.Page, rect: pymupdf.Rect, rule: Rule) -> pymupdf.Annot:
    """Draw a translucent highlight annotation that keeps scanned text/diagrams legible."""
    _, fill_color = _rule_colors(rule)
    # Highlight annotations work on scanned image pages using QuadPoints + Multiply blend.
    annot = page.add_highlight_annot(rect)
    annot.set_colors(stroke=fill_color)
    # Clamp highlight opacity slightly lower so black ink underneath stays crisp.
    annot.set_opacity(min(rule.opacity, 0.45))
    _attach_rule_metadata(annot, rule, "highlight")
    annot.update()
    return annot


def _add_strike_annot(page: pymupdf.Page, rect: pymupdf.Rect, rule: Rule) -> pymupdf.Annot:
    """Draw light straight horizontal red line cut(s) across the target area."""
    stroke_color, _ = _rule_colors(rule)
    line_opacity = max(0.25, min(rule.opacity + 0.10, 0.85))
    line_width = max(1.4, min(rule.thickness, 2.2))

    if rect.height <= 28.0:
        yc = (rect.y0 + rect.y1) / 2.0
        annot = page.add_line_annot((rect.x0, yc), (rect.x1, yc))
    else:
        count = max(2, round(rect.height / 16.0))
        step = rect.height / count
        strokes = [
            [(rect.x0, rect.y0 + (i + 0.5) * step), (rect.x1, rect.y0 + (i + 0.5) * step)]
            for i in range(count)
        ]
        annot = page.add_ink_annot(strokes)

    annot.set_colors(stroke=stroke_color)
    annot.set_border(width=line_width)
    annot.set_opacity(line_opacity)
    _attach_rule_metadata(annot, rule, "strike")
    annot.update()
    return annot


def _add_chapter_banner_annot(page: pymupdf.Page, rule: Rule) -> tuple[pymupdf.Annot, pymupdf.Rect]:
    """Draw a top 'EXCLUDED' banner annotation for whole-chapter exclusions."""
    stroke_color, _ = _rule_colors(rule)
    pr = page.rect
    margin_x = pr.width * 0.04
    margin_top = 6.0
    banner_height = 24.0
    banner_rect = pymupdf.Rect(
        pr.x0 + margin_x,
        pr.y0 + margin_top,
        pr.x1 - margin_x,
        pr.y0 + margin_top + banner_height,
    )

    label_prefix = "EXCLUDED" if rule.action == "exclude" else "INCLUDED"
    if rule.confidence == "needs_review":
        label_prefix = f"REVIEW {label_prefix}"
    # Keep ASCII punctuation so standard PDF Helvetica-Bold renders cleanly everywhere.
    banner_text = f"{label_prefix} - {rule.target}" if rule.target else label_prefix
    banner_opacity = max(0.65, min(0.95, rule.opacity + 0.45))

    annot = page.add_freetext_annot(
        banner_rect,
        banner_text,
        fontsize=12,
        fontname="hebo",
        text_color=(1.0, 1.0, 1.0),
        fill_color=stroke_color,
        opacity=banner_opacity,
        align=pymupdf.TEXT_ALIGN_CENTER,
    )
    # Note: FreeText annotations render their `/Contents` field visually, so store
    # rule attribution in `title` and `subject` without replacing `content`.
    conf_label = "NEEDS_REVIEW" if rule.confidence == "needs_review" else "CONFIRMED"
    annot.set_info(
        title="SmartBook",
        subject=f"Rule {rule.id} ({rule.action}, {conf_label}) | {rule.source_text}".strip(" |"),
    )
    annot.update()
    return annot, banner_rect


def _draw_mark_for_rect(
    page: pymupdf.Page,
    rect: pymupdf.Rect,
    rule: Rule,
    page_number: int,
) -> MarkRecord:
    """Draw the configured mark style on `rect` and return its MarkRecord."""
    if rule.mark_style == "cross":
        _add_cross_annot(page, rect, rule)
        kind = "cross"
    elif rule.mark_style == "box":
        _add_box_annot(page, rect, rule, mark_kind="box", subtle_fill=False)
        kind = "box"
    elif rule.mark_style == "box_cross":
        _add_box_annot(page, rect, rule, mark_kind="box_cross", subtle_fill=False)
        stroke_color, _ = _rule_colors(rule)
        strokes = [
            [(rect.x0, rect.y0), (rect.x1, rect.y1)],
            [(rect.x1, rect.y0), (rect.x0, rect.y1)],
        ]
        cross_annot = page.add_ink_annot(strokes)
        cross_annot.set_colors(stroke=stroke_color)
        cross_annot.set_border(width=rule.thickness)
        cross_annot.set_opacity(min(rule.opacity, 0.35))
        _attach_rule_metadata(cross_annot, rule, "box_cross")
        cross_annot.update()
        kind = "box_cross"
    elif rule.mark_style == "highlight":
        _add_highlight_annot(page, rect, rule)
        kind = "highlight"
    elif rule.mark_style == "strike":
        _add_strike_annot(page, rect, rule)
        kind = "strike"
    else:
        raise ValueError(f"Unsupported mark_style: {rule.mark_style}")

    return MarkRecord(
        rule_id=rule.id,
        rule_target=rule.target,
        page=page_number,
        mark_kind=kind,
        rect_points=(round(rect.x0, 1), round(rect.y0, 1), round(rect.x1, 1), round(rect.y1, 1)),
        source_text=rule.source_text,
    )


def apply_rules_to_page(
    page: pymupdf.Page,
    page_number: int,
    rules: list[Rule],
) -> list[MarkRecord]:
    """Apply all matching rules to a single 1-based page as real PDF annotations."""
    records: list[MarkRecord] = []
    page_rect = page.rect

    for rule in rules:
        # 1. If the rule defines explicit sub-page regions on this page, mark only those.
        page_regions = [reg for reg in rule.matched_regions if reg.page == page_number]
        if page_regions:
            for region in page_regions:
                rect = _region_to_pdf_rect(page_rect, region)
                records.append(_draw_mark_for_rect(page, rect, rule, page_number))
            continue

        # 2. Otherwise check if this whole page is listed in matched_pages.
        if page_number not in rule.matched_pages:
            continue

        inset_rect = _full_page_inset_rect(page_rect)

        if rule.scope == "chapter":
            is_first_chapter_page = page_number == min(rule.matched_pages)

            if rule.chapter_banner:
                _, banner_rect = _add_chapter_banner_annot(page, rule)
                records.append(
                    MarkRecord(
                        rule_id=rule.id,
                        rule_target=rule.target,
                        page=page_number,
                        mark_kind="banner",
                        rect_points=(
                            round(banner_rect.x0, 1),
                            round(banner_rect.y0, 1),
                            round(banner_rect.x1, 1),
                            round(banner_rect.y1, 1),
                        ),
                        source_text=rule.source_text,
                    )
                )
            else:
                records.append(_draw_mark_for_rect(page, inset_rect, rule, page_number))

            # Section 5: add a box on the chapter's first page (avoid duplicate if already boxed).
            if is_first_chapter_page and (rule.chapter_banner or rule.mark_style != "box"):
                _add_box_annot(
                    page,
                    inset_rect,
                    rule,
                    mark_kind="chapter_first_page_box",
                    subtle_fill=False,
                )
                records.append(
                    MarkRecord(
                        rule_id=rule.id,
                        rule_target=rule.target,
                        page=page_number,
                        mark_kind="chapter_first_page_box",
                        rect_points=(
                            round(inset_rect.x0, 1),
                            round(inset_rect.y0, 1),
                            round(inset_rect.x1, 1),
                            round(inset_rect.y1, 1),
                        ),
                        source_text=rule.source_text,
                    )
                )
        else:
            records.append(_draw_mark_for_rect(page, inset_rect, rule, page_number))

    return records


def render_page_preview_png(
    pdf_path: Path,
    page_number: int,
    rules: list[Rule],
    zoom: float = 1.4,
) -> bytes:
    """Render a single 1-based page with live rule annotations to PNG bytes.

    Copies only the single requested page into a tiny temporary in-memory PDF,
    applies annotations there, and renders it — keeping memory tiny even on
    300+ page scanned textbooks and leaving the original PDF untouched.
    """
    zoom = max(0.4, min(3.0, float(zoom)))
    with pymupdf.open(pdf_path) as src_doc:
        if page_number < 1 or page_number > len(src_doc):
            raise ValueError(
                f"Page {page_number} out of range (1..{len(src_doc)})."
            )
        page_index = page_number - 1

        # Extract just this one page into memory so we never mutate the source doc.
        with pymupdf.open() as preview_doc:
            preview_doc.insert_pdf(src_doc, from_page=page_index, to_page=page_index)
            preview_page = preview_doc[0]
            if rules:
                apply_rules_to_page(preview_page, page_number, rules)
            pix = preview_page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), annots=True)
            return pix.tobytes("png")


def export_marked_pdf(
    original_path: Path,
    output_path: Path,
    rules: list[Rule],
    flatten: bool = False,
    include_needs_review: bool = False,
    progress_callback: Callable[[int, int], None] | None = None,
) -> ExportResult:
    """Create a brand-new marked copy of `original_path` at `output_path`.

    Args:
        original_path: Path to the untouched source PDF.
        output_path: Destination path for the new marked PDF (must differ from original).
        rules: Rules to apply as PDF annotations.
        flatten: If True, bake annotations permanently into page content.
        include_needs_review: If False (safe default), only export `confirmed` rules.
        progress_callback: Optional callback `(current_page, total_pages)` for UI progress.
    """
    if original_path.resolve() == output_path.resolve():
        raise ValueError("Output path must be separate from the original PDF path.")

    output_path.parent.mkdir(parents=True, exist_ok=True)

    active_rules = (
        list(rules)
        if include_needs_review
        else [r for r in rules if r.confidence == "confirmed"]
    )

    # Pre-index which rules affect each page so untouched pages are skipped cheaply.
    rules_by_page: dict[int, list[Rule]] = {}
    for rule in active_rules:
        target_pages = set(rule.matched_pages)
        target_pages.update(reg.page for reg in rule.matched_regions)
        for p in target_pages:
            rules_by_page.setdefault(p, []).append(rule)

    all_records: list[MarkRecord] = []
    marked_pages: list[int] = []

    with pymupdf.open(original_path) as doc:
        total_pages = len(doc)
        for idx in range(total_pages):
            page_number = idx + 1
            page_rules = rules_by_page.get(page_number)
            if page_rules:
                page = doc[idx]
                page_records = apply_rules_to_page(page, page_number, page_rules)
                if page_records:
                    all_records.extend(page_records)
                    marked_pages.append(page_number)

            if progress_callback is not None:
                progress_callback(page_number, total_pages)

        if flatten:
            # Bake annotations into the page stream so they become locked graphics.
            doc.bake(annots=True)

        doc.save(str(output_path), garbage=3, deflate=True)

    return ExportResult(
        output_path=output_path,
        total_pages=total_pages,
        marked_pages=marked_pages,
        mark_records=all_records,
        flattened=flatten,
    )
