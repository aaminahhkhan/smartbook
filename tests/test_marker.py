"""Tests for PyMuPDF scanning/marking/flattening engine on image-based PDFs."""

from pathlib import Path

import pymupdf
import pytest

from smartbook.marker import (
    export_marked_pdf,
    get_pdf_info,
    render_page_preview_png,
)
from smartbook.models import Region, Rule
from smartbook.sample_pdf import create_sample_scanned_pdf
from smartbook.storage import file_sha256


@pytest.fixture()
def scanned_pdf(tmp_path: Path) -> Path:
    """Create a 25-page image-only (scanned) textbook PDF including a rotated page."""
    pdf_path = tmp_path / "scanned_book.pdf"
    return create_sample_scanned_pdf(pdf_path, num_pages=25, include_rotated_page=True)


def test_sample_pdf_is_truly_image_based(scanned_pdf: Path):
    info = get_pdf_info(scanned_pdf)
    assert info.page_count == 25
    assert info.has_text_layer is False


def test_mark_pages_10_to_20_preserves_original_and_structure(scanned_pdf: Path, tmp_path: Path):
    """Phase 1 core acceptance test: mark pages 10-20 as annotations on a separate copy."""
    original_hash_before = file_sha256(scanned_pdf)
    output_pdf = tmp_path / "scanned_book_marked.pdf"

    rule = Rule(
        id="R-001",
        action="exclude",
        scope="page_range",
        target="Pages 10-20",
        source_text="Manual: Exclude Pages 10-20",
        matched_pages=list(range(10, 21)),
        mark_style="cross",
        opacity=0.35,
        thickness=2.5,
    )

    progress_updates: list[tuple[int, int]] = []
    result = export_marked_pdf(
        original_path=scanned_pdf,
        output_path=output_pdf,
        rules=[rule],
        flatten=False,
        progress_callback=lambda done, total: progress_updates.append((done, total)),
    )

    # 1. Original file is untouched.
    assert file_sha256(scanned_pdf) == original_hash_before
    assert output_pdf.exists()
    assert result.total_pages == 25
    assert result.marked_pages == list(range(10, 21))
    assert len(result.mark_records) == 11
    assert progress_updates[-1] == (25, 25)

    # 2. Marked PDF preserves page count, page sizes, rotations, and embedded images.
    with pymupdf.open(scanned_pdf) as orig_doc, pymupdf.open(output_pdf) as marked_doc:
        assert len(marked_doc) == len(orig_doc) == 25
        for idx in range(25):
            orig_page = orig_doc[idx]
            marked_page = marked_doc[idx]
            assert marked_page.rect == orig_page.rect
            assert marked_page.rotation == orig_page.rotation
            assert len(marked_page.get_images()) == len(orig_page.get_images()) == 1

            annots = list(marked_page.annots() or [])
            page_num = idx + 1
            if 10 <= page_num <= 20:
                assert len(annots) == 1
                assert annots[0].type[1] == "Ink"
                assert "R-001" in annots[0].info.get("subject", "")
                assert "R-001" in annots[0].info.get("content", "")
            else:
                assert len(annots) == 0


def test_all_styles_chapter_banner_region_and_rotated_page(scanned_pdf: Path, tmp_path: Path):
    """Verify box, highlight, chapter banner + first-page box, partial region, and rotated page."""
    output_pdf = tmp_path / "all_styles_marked.pdf"

    rules = [
        # Whole chapter with banner on every page + box on first page (pages 10-12)
        Rule(
            id="R-001",
            scope="chapter",
            target="Chapter 2: Kinematics",
            source_text="Exclude Chapter 2",
            matched_pages=[10, 11, 12],
            chapter_banner=True,
        ),
        # Box on rotated page 3 (90 degrees)
        Rule(
            id="R-002",
            scope="page_range",
            target="Page 3 (rotated)",
            matched_pages=[3],
            mark_style="box",
        ),
        # Highlight on page 5
        Rule(
            id="R-003",
            scope="page_range",
            target="Page 5",
            matched_pages=[5],
            mark_style="highlight",
        ),
        # Partial-page region on page 7
        Rule(
            id="R-004",
            scope="region",
            target="Exercise 7.1 Q4",
            matched_pages=[7],
            matched_regions=[Region(page=7, x0=0.1, y0=0.65, x1=0.9, y1=0.88)],
            mark_style="box",
        ),
    ]

    result = export_marked_pdf(scanned_pdf, output_pdf, rules, flatten=False)
    assert result.marked_pages == [3, 5, 7, 10, 11, 12]

    with pymupdf.open(output_pdf) as doc:
        # Page 10 (chapter first page): FreeText banner + Square first-page box
        p10_types = {a.type[1] for a in (doc[9].annots() or [])}
        assert p10_types == {"FreeText", "Square"}

        # Page 11 (chapter interior page): FreeText banner only
        p11_types = [a.type[1] for a in (doc[10].annots() or [])]
        assert p11_types == ["FreeText"]

        # Page 3 (rotated 90°): Square annotation inside visible page bounds
        p3 = doc[2]
        p3_annots = list(p3.annots() or [])
        assert len(p3_annots) == 1
        assert p3_annots[0].type[1] == "Square"
        assert p3.rotation == 90

        # Page 5: Highlight annotation
        p5 = doc[4]
        p5_annots = list(p5.annots() or [])
        assert len(p5_annots) == 1
        assert p5_annots[0].type[1] == "Highlight"

        # Page 7: Partial region box strictly smaller than full page
        p7 = doc[6]
        p7_annots = list(p7.annots() or [])
        assert len(p7_annots) == 1
        assert p7_annots[0].rect.height < p7.rect.height * 0.4


def test_flattened_export_bakes_marks_and_removes_annotations(scanned_pdf: Path, tmp_path: Path):
    """Flattened copy should have 0 editable annotations yet visible baked marks."""
    output_pdf = tmp_path / "flattened.pdf"
    rule = Rule(id="R-001", matched_pages=[2], mark_style="cross", opacity=0.6, thickness=4.0)

    result = export_marked_pdf(scanned_pdf, output_pdf, [rule], flatten=True)
    assert result.flattened is True

    with pymupdf.open(scanned_pdf) as orig_doc, pymupdf.open(output_pdf) as flat_doc:
        assert list(flat_doc[1].annots() or []) == []
        orig_png = orig_doc[1].get_pixmap(dpi=72).tobytes("png")
        flat_png = flat_doc[1].get_pixmap(dpi=72).tobytes("png")
        assert orig_png != flat_png


def test_refuses_to_overwrite_original_pdf(scanned_pdf: Path):
    rule = Rule(id="R-001", matched_pages=[1], mark_style="cross")
    with pytest.raises(ValueError, match="separate"):
        export_marked_pdf(scanned_pdf, scanned_pdf, [rule])


def test_preview_renderer_applies_marks_without_modifying_original(scanned_pdf: Path):
    before_hash = file_sha256(scanned_pdf)
    clean_png = render_page_preview_png(scanned_pdf, page_number=4, rules=[], zoom=1.0)
    rule = Rule(id="R-001", matched_pages=[4], mark_style="cross", opacity=0.5)
    marked_png = render_page_preview_png(scanned_pdf, page_number=4, rules=[rule], zoom=1.0)

    assert clean_png.startswith(b"\x89PNG")
    assert marked_png.startswith(b"\x89PNG")
    assert clean_png != marked_png
    assert file_sha256(scanned_pdf) == before_hash


def test_strike_mark_creates_line_annotations_and_flattens(scanned_pdf: Path, tmp_path: Path):
    """Verify light horizontal straight-line cut ('strike'): Line for 1-row, Ink horizontal strokes for tall blocks."""
    output_pdf = tmp_path / "strike_marked.pdf"
    flat_pdf = tmp_path / "strike_flat.pdf"

    rules = [
        # 1-line height (~16 pt on A4 842pt) -> single light horizontal Line
        Rule(
            id="R-001",
            scope="question",
            target="Short Q10.4",
            matched_pages=[2],
            matched_regions=[Region(page=2, x0=0.14, y0=0.59, x1=0.80, y1=0.609)],
            mark_style="strike",
        ),
        # Multi-line height (~75 pt on A4 842pt) -> Ink annotation with >=2 parallel horizontal strokes
        Rule(
            id="R-002",
            scope="question",
            target="MCQ 10.3",
            matched_pages=[3],
            matched_regions=[Region(page=3, x0=0.14, y0=0.33, x1=0.78, y1=0.42)],
            mark_style="strike",
        ),
    ]

    res = export_marked_pdf(scanned_pdf, output_pdf, rules, flatten=False)
    assert res.marked_pages == [2, 3]

    with pymupdf.open(output_pdf) as doc:
        p2 = doc[1]
        p2_annots = list(p2.annots() or [])
        assert len(p2_annots) == 1
        assert p2_annots[0].type[1] == "Line"
        assert p2_annots[0].opacity <= 0.50
        (x0, y0), (x1, y1) = p2_annots[0].vertices
        assert abs(y0 - y1) < 1.0  # horizontal single-line cut

        p3 = doc[2]
        p3_annots = list(p3.annots() or [])
        assert len(p3_annots) == 1
        assert p3_annots[0].type[1] == "Ink"
        strokes = p3_annots[0].vertices
        assert len(strokes) >= 2
        assert all(abs(st[0][1] - st[-1][1]) < 1.0 for st in strokes)

    export_marked_pdf(scanned_pdf, flat_pdf, rules, flatten=True)
    with pymupdf.open(scanned_pdf) as orig_doc, pymupdf.open(flat_pdf) as fdoc:
        assert list(fdoc[1].annots() or []) == []
        assert orig_doc[1].get_pixmap(dpi=72).tobytes("png") != fdoc[1].get_pixmap(dpi=72).tobytes("png")


def test_box_cross_creates_square_and_ink_annotations(scanned_pdf: Path, tmp_path: Path):
    """Verify 'box_cross' draws both a Square border and a light diagonal Ink cross."""
    output_pdf = tmp_path / "box_cross.pdf"
    rule = Rule(
        id="R-001",
        scope="topic",
        target="10.6 Superconductivity",
        matched_pages=[4],
        matched_regions=[Region(page=4, x0=0.05, y0=0.10, x1=0.95, y1=0.88)],
        mark_style="box_cross",
        opacity=0.6,
    )
    res = export_marked_pdf(scanned_pdf, output_pdf, [rule], flatten=False)
    assert res.marked_pages == [4]

    with pymupdf.open(output_pdf) as doc:
        p4 = doc[3]
        annots = list(p4.annots() or [])
        assert len(annots) == 2
        types = {a.type[1] for a in annots}
        assert types == {"Square", "Ink"}
        ink = next(a for a in annots if a.type[1] == "Ink")
        assert ink.opacity <= 0.36
