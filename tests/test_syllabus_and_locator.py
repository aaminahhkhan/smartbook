"""Unit tests for Smart Syllabus table parsing, book locating, and safe export filtering."""

from pathlib import Path

import pymupdf

from smartbook.locator import build_index, locate_rules
from smartbook.marker import export_marked_pdf
from smartbook.models import Rule
from smartbook.ocr import OcrLine
from smartbook.sample_pdf import create_sample_scanned_pdf
from smartbook.syllabus_parser import parse_syllabus_pages, syllabus_to_rules


def _ln(text: str, x0: float, y0: float, x1: float | None = None, y1: float | None = None) -> OcrLine:
    return OcrLine(
        text=text,
        x0=x0,
        y0=y0,
        x1=x1 if x1 is not None else min(0.95, x0 + 0.15),
        y1=y1 if y1 is not None else y0 + 0.02,
    )


def test_syllabus_parser_handles_table_bullets_notes_and_skips_pairing_scheme():
    table_page = [
        _ln("Chapter", 0.06, 0.17, 0.14),
        _ln("No.", 0.08, 0.19, 0.12),
        _ln("Chapter Name", 0.15, 0.17, 0.29),
        _ln("Topics", 0.38, 0.17, 0.45),
        _ln("Page No.", 0.51, 0.17, 0.60),
        _ln("Exercise", 0.71, 0.17, 0.80),
        _ln("11", 0.09, 0.25, 0.12),
        _ln("Thermal Energy", 0.15, 0.25, 0.28),
        _ln("11.3: Heat transfer", 0.32, 0.25, 0.48),
        _ln("through radiation", 0.32, 0.27, 0.48),
        _ln("25 - 28", 0.52, 0.25, 0.59),
        _ln("MCQs: 11.4, 11.5", 0.61, 0.25, 0.84),
        _ln("Short answer questions: 11.1", 0.61, 0.28, 0.88),
        _ln("(Radiation is excluded), 11.6", 0.61, 0.30, 0.90),
        _ln("• Total internal reflection", 0.32, 0.38, 0.48),
        _ln("69-70", 0.52, 0.38, 0.59),
    ]
    pairing_page = [
        _ln("Pairing Scheme", 0.35, 0.10, 0.65),
        _ln("Q.1: 12 MCQs from textbook", 0.15, 0.30, 0.80),
    ]
    model_paper_continuation = [
        _ln("(vi) What happens when two charges attract?", 0.15, 0.25, 0.80),
    ]

    parsed = parse_syllabus_pages([table_page, pairing_page, model_paper_continuation])
    assert parsed.warnings == []
    assert len(parsed.entries) == 2
    assert parsed.entries[0].section_no == "11.3"
    assert parsed.entries[0].printed_pages == [25, 26, 27, 28]
    assert parsed.entries[1].title == "Total internal reflection"
    assert parsed.entries[1].printed_pages == [69, 70]

    rules = syllabus_to_rules(parsed)
    sa_11_1 = next(r for r in rules if r.extra.get("question_no") == "11.1")
    assert "Radiation is excluded" in sa_11_1.note


def test_locator_index_and_mismatch_warnings():
    # Build a synthetic 12-page book with offset = +2 (printed p.1 -> PDF p.3)
    pages: dict[int, list[OcrLine]] = {
        1: [_ln("Cover Page", 0.3, 0.4)],
        2: [_ln("CHAPTER 10", 0.2, 0.2), _ln("THERMAL PHYSICS", 0.3, 0.3)],
        3: [_ln("10.1 Thermal Expansion", 0.15, 0.20), _ln("1", 0.49, 0.88, 0.51, 0.90)],
        4: [_ln("10.2 Specific Heat Capacity", 0.15, 0.30), _ln("Text body...", 0.15, 0.35), _ln("2", 0.49, 0.88, 0.51, 0.90)],
        5: [_ln("More 10.2 text", 0.15, 0.20), _ln("10.3 Change in State", 0.15, 0.55), _ln("3", 0.49, 0.88, 0.51, 0.90)],
        6: [
            _ln("EXCERISE", 0.44, 0.15, 0.56, 0.18),  # deliberate typo tolerance check
            _ln("A. Multiple Choice Questions", 0.15, 0.20),
            _ln("10.1", 0.15, 0.24, 0.19, 0.26),
            _ln("Question 10.1 text", 0.21, 0.24),
            _ln("10.2", 0.15, 0.33, 0.19, 0.35),
            _ln("Question 10.2 text", 0.21, 0.33),
            _ln("4", 0.49, 0.88, 0.51, 0.90),
        ],
    }
    idx = build_index(pages)
    assert idx.offset == 2
    assert idx.offset_confidence == 1.0
    assert idx.chapters == [10]
    assert 10 in idx.exercise_start

    rules = [
        # Topic matching printed pages [2, 3] -> PDF [4, 5]
        Rule(
            id="R-001",
            scope="topic",
            target="10.2 Specific Heat Capacity",
            extra={"chapter": 10, "section_no": "10.2", "title": "Specific Heat Capacity", "kind": "section", "printed_pages": [2, 3]},
        ),
        # Question 10.2 in MCQs
        Rule(
            id="R-002",
            scope="question",
            target="MCQs 10.2",
            mark_style="cross",
            extra={"chapter": 10, "label": "MCQs", "question_no": "10.2"},
        ),
        # Whole chapter 10
        Rule(
            id="R-003",
            scope="chapter",
            target="Chapter 10",
            extra={"chapter": 10},
        ),
        # Non-existent chapter 20 -> triggers mismatch warning
        Rule(
            id="R-004",
            scope="topic",
            target="20.1 Atomic structure",
            extra={"chapter": 20, "section_no": "20.1", "title": "Atomic structure", "kind": "section", "printed_pages": [168]},
        ),
    ]

    warnings = locate_rules(rules, idx)
    assert any("chapter(s) 20" in w.lower() for w in warnings)

    assert rules[0].confidence == "confirmed"
    assert rules[0].matched_pages == [4, 5]
    # Ensure bottom footer page number (y=0.88) is not covered
    assert all(r.y1 < 0.88 for r in rules[0].matched_regions)

    assert rules[1].confidence == "confirmed"
    assert rules[1].matched_pages == [6]

    assert rules[2].confidence == "confirmed"
    assert rules[2].matched_pages == [2, 3, 4, 5, 6]

    assert rules[3].confidence == "needs_review"
    assert rules[3].matched_pages == []


def test_export_excludes_needs_review_by_default(tmp_path: Path):
    pdf = create_sample_scanned_pdf(tmp_path / "sample.pdf", num_pages=6)
    confirmed_rule = Rule(id="R-001", matched_pages=[2], confidence="confirmed", mark_style="cross")
    review_rule = Rule(id="R-002", matched_pages=[4], confidence="needs_review", mark_style="box")

    out_safe = tmp_path / "safe.pdf"
    res_safe = export_marked_pdf(pdf, out_safe, [confirmed_rule, review_rule], include_needs_review=False)
    assert res_safe.marked_pages == [2]

    out_all = tmp_path / "all.pdf"
    res_all = export_marked_pdf(pdf, out_all, [confirmed_rule, review_rule], include_needs_review=True)
    assert res_all.marked_pages == [2, 4]

    with pymupdf.open(out_safe) as d_safe, pymupdf.open(out_all) as d_all:
        assert len(list(d_safe[3].annots() or [])) == 0
        assert len(list(d_all[3].annots() or [])) == 1


def test_mcq_question_cuts_only_statement_lines_and_skips_options():
    pages: dict[int, list[OcrLine]] = {
        1: [_ln("10.1 Thermal Expansion", 0.15, 0.20)],
        2: [
            _ln("EXERCISE", 0.44, 0.15, 0.56, 0.18),
            _ln("A. Multiple Choice Questions", 0.15, 0.20, 0.45, 0.22),
            _ln("10.4", 0.15, 0.30, 0.19, 0.318),
            _ln("Which property determines how much heat a solid can absorb", 0.21, 0.30, 0.82, 0.318),
            _ln("before its temperature changes significantly?", 0.21, 0.322, 0.65, 0.340),
            _ln("(a) Density   (b) Specific heat capacity", 0.21, 0.346, 0.62, 0.364),
            _ln("(c) Colour    (d) Hardness", 0.21, 0.368, 0.55, 0.386),
        ],
    }
    idx = build_index(pages)
    rule = Rule(
        id="R-001",
        scope="question",
        target="MCQs 10.4",
        mark_style="strike",
        extra={"chapter": 10, "label": "MCQs", "question_no": "10.4"},
    )
    locate_rules([rule], idx)
    assert rule.confidence == "confirmed"
    assert len(rule.matched_regions) == 2
    assert all(r.y1 < 0.345 for r in rule.matched_regions)


def test_exercise_notes_stay_scoped_to_their_group_and_examples_use_strike():
    from smartbook.ocr import OcrLine
    from smartbook.syllabus_parser import parse_syllabus_pages, syllabus_to_rules

    header = [
        OcrLine("Chapter", 0.05, 0.06, 0.12, 0.09, 0.99),
        OcrLine("Chapter Name", 0.16, 0.06, 0.30, 0.09, 0.99),
        OcrLine("Topics", 0.38, 0.06, 0.46, 0.09, 0.99),
        OcrLine("Page No.", 0.65, 0.06, 0.72, 0.09, 0.99),
        OcrLine("Exercise", 0.78, 0.06, 0.88, 0.09, 0.99),
    ]
    row = [
        OcrLine("11", 0.06, 0.16, 0.09, 0.19, 0.99),
        OcrLine("Heat", 0.16, 0.16, 0.25, 0.19, 0.99),
        OcrLine("Example 11.2: Cooling", 0.36, 0.16, 0.60, 0.19, 0.99),
        OcrLine("27", 0.66, 0.16, 0.70, 0.19, 0.99),
        OcrLine("Short answer questions: 11.1 (Radiation is excluded), 11.6", 0.76, 0.16, 0.98, 0.19, 0.99),
        OcrLine("CRQs: 11.1, 11.2", 0.76, 0.21, 0.94, 0.24, 0.99),
    ]
    parsed = parse_syllabus_pages([header + row])
    rules = syllabus_to_rules(parsed, action="exclude")

    ex_rule = next(r for r in rules if r.extra.get("kind") == "example")
    assert ex_rule.mark_style == "strike"

    sa_11_1 = next(
        r for r in rules if r.extra.get("question_no") == "11.1" and "short" in r.extra.get("label", "").lower()
    )
    crq_11_1 = next(
        r for r in rules if r.extra.get("question_no") == "11.1" and "crq" in r.extra.get("label", "").lower()
    )
    assert sa_11_1.extra.get("partial_note") == "Radiation is excluded"
    assert not crq_11_1.extra.get("partial_note")


def test_example_statement_cuts_above_solution_and_stops_preceding_topic():
    from smartbook.locator import build_index, locate_rules
    from smartbook.models import Rule
    from smartbook.ocr import OcrLine

    pages = {
        1: [
            OcrLine("13.4 Reflection of Sound", 0.08, 0.20, 0.55, 0.23, 0.99),
            OcrLine("Sound bounces off hard surfaces.", 0.08, 0.26, 0.80, 0.29, 0.99),
            OcrLine("10", 0.48, 0.94, 0.52, 0.96, 0.99),
        ],
        2: [
            OcrLine("Example 13.2: Flash of lightning is seen 2 s before", 0.12, 0.15, 0.85, 0.17, 0.99),
            OcrLine("thunder. Find the distance to the cloud.", 0.12, 0.18, 0.72, 0.20, 0.99),
            OcrLine("Solution:", 0.12, 0.21, 0.25, 0.23, 0.99),
            OcrLine("S = v * t = 664 m", 0.12, 0.24, 0.45, 0.26, 0.99),
            OcrLine("13.5 Refraction of Sound", 0.08, 0.35, 0.55, 0.38, 0.99),
            OcrLine("11", 0.48, 0.94, 0.52, 0.96, 0.99),
        ],
    }
    idx = build_index(pages)  # offset = -9 (pdf 1 -> printed 10, pdf 2 -> printed 11)
    topic_rule = Rule(
        id="R-1",
        action="exclude",
        scope="topic",
        target="13.4 Reflection of Sound",
        mark_style="box_cross",
        extra={"chapter": 13, "section_no": "13.4", "title": "Reflection of Sound", "kind": "section", "printed_pages": [10]},
    )
    example_rule = Rule(
        id="R-2",
        action="exclude",
        scope="subtopic",
        target="13.2 Example 13.2",
        mark_style="strike",
        extra={"chapter": 13, "section_no": "13.2", "title": "Example 13.2", "kind": "example", "printed_pages": [11]},
    )
    locate_rules([topic_rule, example_rule], idx)

    # Preceding topic 13.4 stops before Example 13.2 on page 2 (nothing above y=0.15 -> trimmed to page 1).
    assert topic_rule.confidence == "confirmed"
    assert topic_rule.matched_pages == [1]

    # Example 13.2 cuts ONLY the 2 statement lines on page 2 (stopping cleanly before "Solution:").
    assert example_rule.confidence == "confirmed"
    assert example_rule.matched_pages == [2]
    assert len(example_rule.matched_regions) == 2
    assert all(r.y1 < 0.21 for r in example_rule.matched_regions)


def test_regions_between_keeps_top_of_page_lines_when_body_text_exists():
    from smartbook.locator import build_index, regions_between
    from smartbook.ocr import OcrLine

    pages = {
        1: [
            OcrLine("17.5 Use of Magnetic Effects", 0.08, 0.30, 0.60, 0.33, 0.99),
            OcrLine("First page body line.", 0.08, 0.50, 0.60, 0.53, 0.99),
        ],
        2: [
            OcrLine("Final orphan line above 17.6.", 0.08, 0.16, 0.70, 0.18, 0.99),
            OcrLine("17.6 Earth's Magnetic Field", 0.08, 0.20, 0.60, 0.23, 0.99),
        ],
    }
    idx = build_index(pages)
    regs = regions_between((1, 0.30), (2, 0.20), label="17.5", idx=idx)
    assert [r.page for r in regs] == [1, 2]
    assert 0.15 <= regs[1].y0 <= 0.16
    assert regs[1].y1 <= 0.20
