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


def test_two_col_maths_syllabus_parser_and_pairing_scheme_cutoff():
    page1 = [
        _ln("Smart Syllabus / ALP Mathematics Grade-10", 0.25, 0.07, 0.85),
        _ln("Name of the Unit", 0.13, 0.15, 0.28),
        _ln("Excluded Content & Questions of Mathematics-10", 0.38, 0.15, 0.80),
        _ln("1", 0.19, 0.24, 0.21),
        _ln("Complex Numbers", 0.16, 0.26, 0.25),
        _ln("1.3.3 Properties of Complex Conjugate,", 0.32, 0.18, 0.88),
        _ln("Examples 11 to 14; Pages # 11 to 13.", 0.32, 0.20, 0.61),
        _ln("Exercise # 1.3: Q # 2, 3 & 4; Page # 16.", 0.32, 0.25, 0.63),
        _ln("3", 0.19, 0.50, 0.21),
        _ln("3.4.2 Associative Law and 3.4.3", 0.32, 0.45, 0.88),
        _ln("Distributive Laws; Pages # 62 to 64.", 0.32, 0.47, 0.60),
        _ln("Challenge ((AB)-1 = B-1A-1); Page # 67.", 0.32, 0.52, 0.63),
        _ln("8.1.6 to 8.1.9 Theorems on Arcs;", 0.32, 0.58, 0.88),
        _ln("Pages # 151 to 152.", 0.32, 0.60, 0.55),
        _ln("Exercise # 5.5 (Complete); Pages # 108 to 109.", 0.32, 0.66, 0.72),
        _ln("Review Exercise # 5: Q # 1 (vii, viii), Q # 4 (iii to v); Page", 0.32, 0.72, 0.89),
        _ln("#110.", 0.32, 0.74, 0.38),
    ]
    pairing = [
        _ln("Instructions for Preparation of Exam Paper", 0.20, 0.08, 0.80),
        _ln("Q-1: 15 MCQs from textbook", 0.20, 0.22, 0.70),
    ]
    parsed = parse_syllabus_pages([page1, pairing])
    assert parsed.warnings == []
    rules = syllabus_to_rules(parsed, action="exclude")
    targets = [r.target for r in rules]

    assert any("1.3.3" in t for t in targets)
    assert any("3.4.2" in t and r.extra.get("section_end") == "3.4.3" for r, t in zip(rules, targets))
    assert any("8.1.6" in t and r.extra.get("section_end") == "8.1.9" for r, t in zip(rules, targets))
    assert any(r.extra.get("kind") == "challenge" for r in rules)
    assert any(r.scope == "exercise" and r.extra.get("exercise_no") == "5.5" for r in rules)

    ex_qs = [r for r in rules if r.extra.get("exercise_no") == "1.3"]
    assert [r.extra["question_no"] for r in ex_qs] == ["2", "3", "4"]

    rev_q4 = next(r for r in rules if r.extra.get("exercise_no") == "review 5" and r.extra.get("question_no") == "4")
    assert rev_q4.extra["subparts"] == ["iii", "iv", "v"]
    assert not any("MCQs from textbook" in r.source_text for r in rules)


def test_top_pagenum_front_matter_guard_and_maths_locator():
    # Cover (P1), TOC (P2), Body starts P3 with printed page 1 -> offset = +2
    pages: dict[int, list[OcrLine]] = {
        1: [
            _ln("MATHEMATICS", 0.25, 0.24, 0.75),
            _ln("10", 0.38, 0.33, 0.65),
            _ln("PECTAA", 0.45, 0.78, 0.56),
        ],
        2: [
            _ln("Table of Contents", 0.42, 0.21, 0.60),
            _ln("1", 0.18, 0.26, 0.20),
            _ln("Complex Numbers", 0.26, 0.26, 0.45),
            _ln("1", 0.79, 0.26, 0.80),
            _ln("Authors: Dr. Ali", 0.16, 0.63, 0.43),
        ],
        3: [
            _ln("1", 0.48, 0.11, 0.52, 0.13),  # top-centered printed page 1
            _ln("UNIT 1 Complex Numbers", 0.62, 0.11, 0.84, 0.13),
            _ln("1.3.3", 0.17, 0.24, 0.22, 0.27),
            _ln("Properties of Complex Conjugate", 0.25, 0.24, 0.65, 0.27),
            _ln("Conjugate body proof.", 0.16, 0.30, 0.55, 0.32),
            _ln("Challenge!", 0.57, 0.40, 0.67, 0.42),
            _ln("Show (AB)-1 = B-1A-1", 0.57, 0.43, 0.82, 0.45),
        ],
        4: [
            _ln("2", 0.48, 0.11, 0.52, 0.13),
            _ln("UNIT 1 Complex Numbers", 0.18, 0.11, 0.40, 0.13),
            _ln("EXERCISE", 0.39, 0.20, 0.53, 0.22),
            _ln("1.3", 0.56, 0.20, 0.61, 0.22),
            _ln("1.", 0.16, 0.25, 0.18, 0.27),
            _ln("Keep first question.", 0.22, 0.25, 0.50, 0.27),
            _ln("2.", 0.16, 0.32, 0.18, 0.34),
            _ln("Verify properties.", 0.22, 0.32, 0.50, 0.34),
            _ln("(i) first", 0.22, 0.36, 0.32, 0.38),
            _ln("(ii) second", 0.50, 0.36, 0.62, 0.38),
            _ln("REVIEWEXERCISE", 0.33, 0.50, 0.59, 0.52),
            _ln("1", 0.63, 0.50, 0.65, 0.52),
            _ln("1.", 0.16, 0.55, 0.18, 0.57),
            _ln("(i) Keep MCQ", 0.20, 0.58, 0.40, 0.60),
            _ln("(ii) Excluded MCQ", 0.20, 0.63, 0.45, 0.65),
        ],
        5: [
            _ln("3", 0.48, 0.11, 0.52, 0.13),
            _ln("ANSWERS", 0.40, 0.16, 0.58, 0.19),
            _ln("EXERCISE 1.3", 0.42, 0.22, 0.55, 0.24),
            _ln("1. ans", 0.16, 0.26, 0.30, 0.28),
        ],
    }

    idx = build_index(pages)
    assert idx.offset == 2
    assert idx.body_start_page == 3
    assert 1 in idx.front_matter_pages and 2 in idx.front_matter_pages
    assert idx.heading("1.3.3") is not None
    assert "1.3" in idx.named_exercises and idx.named_exercises["1.3"][0][0] == 4
    assert "review 1" in idx.named_exercises

    rules = [
        Rule(
            id="R-1",
            scope="topic",
            target="Authors",  # Appears on P2 TOC only -> MUST NOT mark P2!
            extra={"title": "Authors", "kind": "section"},
        ),
        Rule(
            id="R-2",
            scope="topic",
            target="1.3.3 Properties of Complex Conjugate",
            extra={"chapter": 1, "section_no": "1.3.3", "title": "Properties of Complex Conjugate", "kind": "section", "printed_pages": [1]},
        ),
        Rule(
            id="R-3",
            scope="subtopic",
            target="Challenge ((AB)-1)",
            extra={"chapter": 1, "title": "Challenge", "kind": "challenge", "printed_pages": [1]},
        ),
        Rule(
            id="R-4",
            scope="question",
            target="Exercise 1.3: Q.2",
            extra={"chapter": 1, "exercise_no": "1.3", "label": "Exercise 1.3", "question_no": "2", "printed_pages": [2]},
        ),
        Rule(
            id="R-5",
            scope="question",
            target="Review Exercise 1: Q.1 (ii)",
            extra={"chapter": 1, "exercise_no": "review 1", "label": "Review Exercise 1", "question_no": "1", "subparts": ["ii"], "printed_pages": [2]},
        ),
    ]

    locate_rules(rules, idx)
    # P1/P2 front matter never matched
    assert rules[0].matched_pages == []
    assert all(1 not in r.matched_pages and 2 not in r.matched_pages for r in rules)

    # Split 3-level heading confirmed on P3 below top header
    assert rules[1].confidence == "confirmed"
    assert rules[1].matched_pages == [3]
    assert all(reg.y0 >= 0.135 for reg in rules[1].matched_regions)

    # Challenge stays strictly in right column (x0 > 0.5)
    assert rules[2].confidence == "confirmed"
    assert rules[2].matched_regions[0].x0 > 0.50

    # Exercise 1.3 Q.2 does NOT point to Answers page 5!
    assert rules[3].confidence == "confirmed"
    assert rules[3].matched_pages == [4]

    # Review Exercise 1 Q.1(ii) isolates only (ii) on P4
    assert rules[4].confidence == "confirmed"
    assert rules[4].matched_pages == [4]
    assert all(reg.y0 > 0.61 for reg in rules[4].matched_regions)


def test_strip_non_table_pages_protects_fallback_from_model_paper():
    from smartbook.syllabus_ingest import _lines_to_text

    pages = [
        [_ln("PECTAA", 0.2, 0.1), _ln("Pages 10 to 12 not included", 0.2, 0.3)],
        [_ln("Model Paper Mathematics", 0.3, 0.1), _ln("1x15=15 MCQs", 0.2, 0.3)],
        [_ln("(i) Random MCQ", 0.2, 0.4)],
    ]
    txt = _lines_to_text(pages)
    assert "Pages 10 to 12 not included" in txt
    assert "Model Paper" not in txt
    assert "Random MCQ" not in txt


def test_ingest_syllabus_images_multi_page_table_and_cutoff(tmp_path: Path, monkeypatch):
    from smartbook.syllabus_ingest import ingest_syllabus_images

    page_map = {
        b"img1": [
            _ln("Name of the Unit", 0.13, 0.15, 0.28),
            _ln("Excluded Content", 0.38, 0.15, 0.70),
            _ln("1", 0.19, 0.24, 0.21),
            _ln("1.3.3 Properties of Complex Conjugate; Pages # 11 to 13.", 0.32, 0.22, 0.85),
        ],
        b"img2": [
            _ln("2", 0.19, 0.20, 0.21),
            _ln("Exercise # 2.5 (Complete); Page # 41.", 0.32, 0.20, 0.70),
        ],
        b"img3": [
            _ln("Model Paper Mathematics Grade-10", 0.25, 0.10, 0.75),
            _ln("Q-1: 15 MCQs from entire textbook", 0.20, 0.25, 0.70),
        ],
    }
    monkeypatch.setattr("smartbook.syllabus_ingest.ocr_image_bytes", lambda raw: page_map[raw])
    prog_events: list[tuple[int, int]] = []
    rules, warnings, fmt = ingest_syllabus_images(
        images=[("page1.png", b"img1"), ("page2.png", b"img2"), ("page3.png", b"img3")],
        storage_root=tmp_path,
        progress=lambda d, t: prog_events.append((d, t)),
    )
    assert fmt == "smart_syllabus_table"
    assert warnings == []
    assert prog_events == [(1, 3), (2, 3), (3, 3)]
    assert len(rules) == 2
    assert rules[0].extra["section_no"] == "1.3.3"
    assert rules[1].scope == "exercise" and rules[1].extra["exercise_no"] == "2.5"


def test_find_unit_boundaries_handles_missing_badge_digits_and_slo_headers():
    from smartbook.locator import _find_unit_boundaries

    pages = {
        1: [_ln("Cover", 0.35, 0.20, 0.65)],
        # Running header only (must be ignored)
        2: [
            _ln("UNIT 7", 0.18, 0.115, 0.30, 0.130),
            _ln("124", 0.48, 0.115, 0.52, 0.130),
            _ln("Some exercise line", 0.20, 0.25, 0.55),
        ],
        # Standard UNIT 1 badge
        3: [
            _ln("UNIT", 0.20, 0.155, 0.28, 0.178),
            _ln("1", 0.29, 0.155, 0.31, 0.178),
            _ln("Complex Numbers", 0.26, 0.208, 0.65, 0.240),
        ],
        # Circular badge dropped the digit ('7' missing), leaving bare UNIT + SLO
        4: [
            _ln("UNIT", 0.20, 0.154, 0.28, 0.178),
            _ln("Trigonometry", 0.27, 0.198, 0.68, 0.245),
            _ln("Students' Learning Outcomes", 0.20, 0.277, 0.60, 0.295),
        ],
        # SLO opener without UNIT banner at all
        5: [
            _ln("Quadratic Equations", 0.25, 0.194, 0.70, 0.230),
            _ln("Students' Learning Outcomes", 0.20, 0.293, 0.60, 0.312),
        ],
        # CHAPTER 5 cover
        6: [
            _ln("CHAPTER 5", 0.20, 0.155, 0.40, 0.180),
            _ln("Introduction", 0.20, 0.28, 0.45, 0.30),
        ],
        # Normal body page containing bare word "UNIT" mid-page after body lines (must NOT trigger)
        7: [
            _ln("7.2 Trigonometric Identities", 0.15, 0.155, 0.55, 0.175),
            _ln("UNIT", 0.20, 0.28, 0.28, 0.30),
        ],
        8: [_ln("Answers", 0.35, 0.148, 0.55, 0.175)],
    }

    bounds = _find_unit_boundaries(
        pages,
        skip_pages={1},
        n_pages=8,
        top_header_y={2: 0.115},
    )
    assert bounds == [
        (1, (3, 0.155)),
        (0, (4, 0.154)),
        (0, (5, 0.194)),
        (5, (6, 0.155)),
        (999, (8, 0.148)),
    ]


def test_review_exercise_last_question_does_not_spill_onto_unit_cover():
    # Simulated Maths pages with top centered page numbers (offset = +2: printed p -> pdf p+2)
    pages = {
        1: [_ln("MATHEMATICS 10", 0.25, 0.20, 0.70)],
        2: [_ln("Table of Contents", 0.35, 0.20, 0.65), _ln("Unit 6", 0.20, 0.40, 0.35)],
        # pdf p3..4 -> printed 1..2 (Unit 6 Review Exercise starts on p3 and Q.10 ends on p4@0.80)
        3: [
            _ln("1", 0.48, 0.114, 0.52, 0.128),
            _ln("6.1 Vectors", 0.16, 0.16, 0.45, 0.18),
            _ln("REVIEW EXERCISE 6", 0.30, 0.38, 0.65, 0.41),
            _ln("1. Tick the correct option.", 0.14, 0.45, 0.60, 0.47),
        ],
        4: [
            _ln("2", 0.48, 0.114, 0.52, 0.128),
            _ln("UNIT 6", 0.179, 0.115, 0.28, 0.128),
            _ln("9. Find the magnitude of vector v.", 0.14, 0.16, 0.65, 0.19),
            _ln("10. Prove vector identity using parallelogram law.", 0.14, 0.55, 0.84, 0.58),
            _ln("Hence proved that a + b = b + a.", 0.18, 0.78, 0.78, 0.80),
        ],
        # pdf p5 -> printed 3: Unit 7 cover where badge digit '7' dropped from OCR
        5: [
            _ln("3", 0.48, 0.114, 0.52, 0.128),
            _ln("UNIT", 0.20, 0.154, 0.28, 0.178),
            _ln("Trigonometry", 0.27, 0.198, 0.68, 0.245),
            _ln("Students' Learning Outcomes", 0.20, 0.277, 0.60, 0.295),
            _ln("7.1 Trigonometric Ratios or Functions", 0.16, 0.744, 0.70, 0.768),
            _ln("Consider an angle theta.", 0.16, 0.80, 0.65, 0.82),
        ],
        # pdf p6..7 -> printed 4..5: genuine 2-page last question in Exercise 7.3
        6: [
            _ln("4", 0.48, 0.114, 0.52, 0.128),
            _ln("EXERCISE 7.3", 0.30, 0.16, 0.60, 0.19),
            _ln("1. Solve triangle ABC.", 0.14, 0.25, 0.60, 0.28),
            _ln("2. Find the area and angles of the triangle:", 0.14, 0.68, 0.82, 0.71),
            _ln("Continued calculation down to bottom of page.", 0.18, 0.84, 0.82, 0.87),
        ],
        7: [
            _ln("5", 0.48, 0.114, 0.52, 0.128),
            _ln("final part of question 2 at top.", 0.18, 0.145, 0.68, 0.165),
            _ln("7.4 Bearings", 0.16, 0.26, 0.50, 0.28),
        ],
    }

    idx = build_index(pages)
    assert idx.offset == 2
    assert (0, (5, 0.154)) in idx.unit_boundaries

    r_rev6 = Rule(
        id="R-REV6-Q10",
        scope="question",
        target="Review Exercise 6: Q.10",
        extra={
            "chapter": 6,
            "exercise_no": "review 6",
            "label": "Review Exercise 6",
            "question_no": "10",
            "printed_pages": [2],
        },
    )
    r_ex73 = Rule(
        id="R-EX73-Q2",
        scope="question",
        target="Exercise 7.3: Q.2",
        extra={
            "chapter": 7,
            "exercise_no": "7.3",
            "label": "Exercise 7.3",
            "question_no": "2",
            "printed_pages": [4, 5],
        },
    )
    locate_rules([r_rev6, r_ex73], idx)

    assert r_rev6.confidence == "confirmed"
    assert r_rev6.matched_pages == [4]  # NEVER spills onto Unit 7 cover p5!
    assert all(reg.page == 4 for reg in r_rev6.matched_regions)

    assert r_ex73.confidence == "confirmed"
    assert r_ex73.matched_pages == [6, 7]  # Genuine 2-page question preserved!
