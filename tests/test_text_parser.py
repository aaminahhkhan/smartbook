"""Unit tests for typed and pasted syllabus rule parsing."""

from smartbook.text_parser import parse_text_rules


def test_parse_common_exclude_and_include_lines():
    text = """
    # Comment line should be ignored
    Exclude Chapter 3
    Pages 45 to 60 not included
    Exclude Exercise 4.2 Q1 to Q5, 7
    Exclude 10.2 Specific heat capacity (pages 7-9)
    MCQs: 10.3, 10.4, 10.5
    Short answer questions: 11.1, 11.6
    CRQs: 12.1-12.3
    Include 10.1 Thermal Expansion
    Exclude Example 14.3
    Exclude Total internal reflection
    Exclude Exercise 15
    """
    rules, warnings = parse_text_rules(text, total_pages=200)
    assert warnings == []

    # Chapter 3
    r_ch = next(r for r in rules if r.scope == "chapter")
    assert r_ch.action == "exclude"
    assert r_ch.extra["chapter"] == 3
    assert r_ch.chapter_banner is True

    # Page range 45-60
    r_pg = next(r for r in rules if r.scope == "page_range")
    assert r_pg.matched_pages == list(range(45, 61))
    assert r_pg.confidence == "confirmed"

    # Exercise 4.2 Q1 to Q5, 7 -> 6 questions
    ex42_qs = [r for r in rules if r.extra.get("label") == "Exercise 4.2"]
    assert [r.extra["question_no"] for r in ex42_qs] == ["1", "2", "3", "4", "5", "7"]
    assert all(r.extra["chapter"] == 4 for r in ex42_qs)

    # Numbered topic 10.2 with printed page hint
    r_102 = next(r for r in rules if r.extra.get("section_no") == "10.2")
    assert r_102.scope == "topic"
    assert r_102.extra["title"] == "Specific heat capacity"
    assert r_102.extra["printed_pages"] == [7, 8, 9]

    # MCQs 10.3, 10.4, 10.5
    mcqs = [r for r in rules if r.extra.get("label") == "MCQs"]
    assert [r.extra["question_no"] for r in mcqs] == ["10.3", "10.4", "10.5"]

    # CRQs range 12.1-12.3
    crqs = [r for r in rules if r.extra.get("label") == "CRQs"]
    assert [r.extra["question_no"] for r in crqs] == ["12.1", "12.2", "12.3"]

    # Include line uses green highlight style
    r_inc = next(r for r in rules if r.action == "include")
    assert r_inc.extra["section_no"] == "10.1"
    assert r_inc.mark_style == "highlight"

    # Example 14.3
    r_ex = next(r for r in rules if r.scope == "subtopic")
    assert r_ex.extra["kind"] == "example"
    assert r_ex.extra["section_no"] == "14.3"

    # Unnumbered topic inherits chapter context (last chapter before it was 14)
    r_tir = next(r for r in rules if r.target == "Total internal reflection")
    assert r_tir.scope == "topic"
    assert r_tir.extra["chapter"] == 14

    # Whole exercise 15
    r_ex15 = next(r for r in rules if r.scope == "exercise")
    assert r_ex15.extra["chapter"] == 15


def test_parse_warns_on_out_of_bounds_and_ambiguous_lines():
    text = """
    Exclude pages 10-500
    MCQs: 1, 2
    ???
    """
    rules, warnings = parse_text_rules(text, total_pages=50)
    assert len(rules) == 0
    assert len(warnings) == 3


def test_context_chapter_carries_into_bare_questions():
    text = """
    Chapter 11
    MCQs: 1, 2
    Short answer: 3-4
    """
    rules, warnings = parse_text_rules(text)
    assert warnings == []
    q_rules = [r for r in rules if r.scope == "question"]
    assert [(r.extra["chapter"], r.extra["question_no"]) for r in q_rules] == [
        (11, "11.1"),
        (11, "11.2"),
        (11, "11.3"),
        (11, "11.4"),
    ]
