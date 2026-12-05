"""Parse a Punjab Smart-Syllabus style table (from OCR lines) into Rules.

Table columns: Chapter No | Chapter Name | Topics | Page No. | Exercise.
Input is OCR lines (text + position), so the same code works for a scanned
photo, an image, or a scanned PDF. Column positions are learned from the
table header row, so small layout differences between pages are fine.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .models import Rule
from .ocr import OcrLine

SECTION_START = re.compile(r"^\s*(\d{1,2}\.\d{1,2})\s*[:.\-]?\s*(.*)$")
EXAMPLE_START = re.compile(r"^\s*(Example|Activity|Experiment)\s*[:.\-]?\s*(\d{1,2}\.\d{1,2})\s*[:.\-]?\s*(.*)$", re.I)
BULLET_START = re.compile(r"^\s*[•·●▪◦\*]\s*(.*)$")
QNUM = re.compile(r"\d{1,2}\.\d{1,2}")
LABEL_LIST = re.compile(
    r"([A-Za-z][A-Za-z\.\- ]*?)\s*:\s*((?:\d{1,2}\.\d{1,2}[\s,;&]*(?:and\s+)?)+)", re.I
)
GROUP_HEAD = re.compile(r"([A-Za-z][A-Za-z\.\- ]*?)\s*:\s*(?=\d)")


PAGE_PATTERN = re.compile(r"^[\d\s,;\-–—]+$")
NON_TABLE_MARKERS = (
    "pairing scheme",
    "model paper",
    "list of excluded practicals",
    "subjective type",
    "objective type",
    "instructions for preparation",
    "annual examination",
)

_ROMAN_SEQ = [
    "i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x",
    "xi", "xii", "xiii", "xiv", "xv", "xvi", "xvii", "xviii", "xix", "xx",
]
_ROMAN_INDEX = {r: idx for idx, r in enumerate(_ROMAN_SEQ)}

TRAILING_PAGES_RE = re.compile(
    r"[;.,:\-–—]?\s*pages?\s*#?\s*(\d[\d\s,&\-–—to]*)\.?$",
    re.I,
)
PAGE_END_CHECK_RE = re.compile(r"pages?\s*#?\s*\d[\d\s,&\-–—to]*\d\.?$", re.I)
PAGE_CONT_LINE_RE = re.compile(r"^(?:to\s*\d|#?\s*\d{1,3}\.?$|\d{1,3}\s*to\b|[\d\s,&]+to\b)", re.I)
TWO_COL_ITEM_START_RE = re.compile(
    r"^\s*(?:\d{1,2}\.\d{1,2}|(?:review\s+)?exercise\s*#?|examples?\s*#?\s*\d|challenge\b)",
    re.I,
)
EX_CLAUSE_RE = re.compile(r"Q\s*#?\s*(.+?)(?=(?:,\s*|\s+and\s+)Q\s*#?|$)", re.I)


@dataclass
class TableColumns:
    """Column boundaries (normalized x) learned from the header row."""

    # Left-edge boundaries of: chapter name, topics, page numbers, exercise.
    edges: tuple[float, float, float, float]

    def column_of(self, line: OcrLine) -> str:
        x = line.x0
        text = line.text.strip()
        if x < self.edges[0]:
            return "chapter_no" if text.isdigit() and x < self.edges[0] - 0.02 else "chapter_name"
        if x < self.edges[1]:
            return "chapter_name"
        if x < self.edges[2]:
            return "topics"
        # Page-number column vs exercise column: page numbers are only digits/commas/dashes,
        # so anything else (letters, decimals like 11.4) is exercise text. This keeps the
        # split correct even when the scan is slightly skewed.
        if x < self.edges[3] and PAGE_PATTERN.match(text):
            return "pages"
        return "exercise"


@dataclass
class SyllabusEntry:
    chapter: int
    section_no: str
    title: str
    kind: str  # section | example | challenge
    printed_pages: list[int]
    page_text: str
    page: int  # syllabus image page it came from
    section_end: str = ""
    included_examples: list[str] = field(default_factory=list)


@dataclass
class ExerciseEntry:
    chapter: int
    label: str
    numbers: list[str]
    page: int
    notes: dict[str, str] = field(default_factory=dict)  # e.g. {"11.1": "Radiation is excluded"}


@dataclass
class MathExerciseRule:
    chapter: int
    exercise_no: str  # e.g. "1.3", "5.5", "review 1", "review 5"
    label: str        # e.g. "Exercise 1.3", "Review Exercise 5"
    scope: str        # "exercise" | "question"
    question_no: str = ""
    subparts: list[str] = field(default_factory=list)
    printed_pages: list[int] = field(default_factory=list)
    page_text: str = ""
    page: int = 1


@dataclass
class ParsedSyllabus:
    entries: list[SyllabusEntry] = field(default_factory=list)
    exercises: list[ExerciseEntry] = field(default_factory=list)
    math_exercises: list[MathExerciseRule] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    detected_action: str | None = None  # "exclude" / "include" if the document says so
    detected_chapters: list[int] = field(default_factory=list)


def expand_roman_list(text: str) -> list[str]:
    """Expand 'ii, iii & v' or 'iv to xii' into ordered Roman numeral tokens."""
    cleaned = text.replace("&", ",").replace("–", "-").replace("—", "-")
    out: list[str] = []
    for part in re.split(r"[,;]|\band\b", cleaned, flags=re.I):
        part = part.strip().lower()
        if not part:
            continue
        m = re.fullmatch(r"([ivx]{1,5})\s*(?:to|-)\s*([ivx]{1,5})", part)
        if m and m.group(1) in _ROMAN_INDEX and m.group(2) in _ROMAN_INDEX:
            i0, i1 = _ROMAN_INDEX[m.group(1)], _ROMAN_INDEX[m.group(2)]
            if i0 <= i1:
                out.extend(_ROMAN_SEQ[i0 : i1 + 1])
                continue
        if part in _ROMAN_INDEX:
            out.append(part)
    return list(dict.fromkeys(out))


def expand_int_list(text: str) -> list[str]:
    """Expand '2, 3 & 4' or '3 to 9' into ordered string integers."""
    cleaned = text.replace("&", ",").replace("–", "-").replace("—", "-")
    cleaned = re.sub(r"(\d)\s*to\s*(\d)", r"\1-\2", cleaned, flags=re.I)
    out: list[str] = []
    for part in re.split(r"[,;]|\band\b|\s+(?=\d)", cleaned, flags=re.I):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d{1,3})\s*-\s*(\d{1,3})", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a <= b and b - a < 60:
                out.extend(str(k) for k in range(a, b + 1))
                continue
        if re.fullmatch(r"\d{1,3}", part):
            out.append(part)
    return list(dict.fromkeys(out))


def parse_page_numbers(text: str) -> list[int]:
    """'73,74' -> [73, 74]; '117-119' / '11 to 13' -> [117, 118, 119]; '99 101' -> [99, 101]."""
    cleaned = text.replace("–", "-").replace("—", "-").replace("O", "0").replace("&", ",")
    cleaned = re.sub(r"(\d)\s*to\s*(\d)", r"\1-\2", cleaned, flags=re.I)
    cleaned = re.sub(r"\s*-\s*", "-", cleaned)  # "25 - 28" -> "25-28"
    pages: list[int] = []
    for part in re.split(r"[,;]|\s+(?=\d)", cleaned):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d{1,3})\s*-\s*(\d{1,3})", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a <= b and b - a < 60:
                pages.extend(range(a, b + 1))
            continue
        if re.fullmatch(r"\d{1,3}", part):
            pages.append(int(part))
    return sorted(set(pages))


def _find_columns(lines: list[OcrLine]) -> TableColumns | None:
    """Learn column edges from the header row (needs 'Topics', 'Page', 'Exercise')."""
    heads: dict[str, OcrLine] = {}
    for ln in lines:
        t = ln.text.strip().lower()
        if ln.y0 > 0.3:
            continue
        if t.startswith("chapter name"):
            heads["name"] = ln
        elif t == "chapter" or t.startswith("chapter no"):
            heads["no"] = ln
        elif t.startswith("topic"):
            heads["topics"] = ln
        elif t.startswith("page"):
            heads["pages"] = ln
        elif t.startswith("exercise"):
            heads["exercise"] = ln
    if not all(k in heads for k in ("name", "topics", "pages", "exercise")):
        return None
    xs = [heads[k].xc for k in ("name", "topics", "pages", "exercise")]
    no_x = heads["no"].xc if "no" in heads else xs[0] - 0.12
    e_name = heads["name"].x0 - 0.02
    e_topics = heads["name"].x1 + 0.01
    e_pages = heads["pages"].x0 - 0.04
    e_exercise = heads["pages"].x1 + 0.02
    return TableColumns(edges=(max(e_name, no_x), e_topics, e_pages, e_exercise))


def _find_two_col_header(lines: list[OcrLine]) -> tuple[float, float] | None:
    """Detect 2-column Unit/Content table header, returning `(split_x, header_y1)`."""
    left_hdr: OcrLine | None = None
    right_hdr: OcrLine | None = None
    for ln in lines:
        if ln.y0 > 0.32:
            continue
        t = ln.text.strip().lower()
        if ln.x0 < 0.30 and (
            "name of the unit" in t
            or "unit name" in t
            or t in {"unit", "chapter", "chapter name"}
        ):
            left_hdr = ln
        elif ln.x0 >= 0.28 and (
            "excluded content" in t
            or "included content" in t
            or "deleted content" in t
            or "content & questions" in t
            or "topics" in t
        ):
            right_hdr = ln
    if left_hdr is None or right_hdr is None:
        return None
    split_x = max(0.26, min(0.34, max(left_hdr.x1 + 0.01, right_hdr.x0 - 0.08)))
    header_y1 = max(left_hdr.y1, right_hdr.y1)
    return split_x, header_y1


def _strip_inline_examples(text: str) -> tuple[str, list[str]]:
    """Separate trailing 'Example(s) ...' clause from topic title cleanly."""
    m = re.search(r"[,;.—\-]\s*examples?\s*#?\s*([\d\s,&to\-]+)$", text, re.I)
    if m:
        ex_nums = expand_int_list(m.group(1))
        return text[: m.start()].strip(" ,;.—-"), ex_nums
    return text.strip(" ,;.—-"), []


def _parse_two_col_entry(
    body: str,
    printed_pages: list[int],
    page_text: str,
    fallback_chapter: int,
    page_no: int,
    result: ParsedSyllabus,
) -> int:
    """Parse one right-column entry from a 2-column PECTAA syllabus table."""
    clean_body = re.sub(r"\s+", " ", body).strip(" ;.,:")
    if not clean_body:
        return fallback_chapter

    # Pattern 1 & 2: Exercise # X.Y or Review Exercise # X
    m_ex_hdr = re.match(
        r"^(?:(review)\s+)?exercise\s*#?\s*(\d{1,2}(?:\.\d{1,2})?)\s*[:\-]?\s*(.*)$",
        clean_body,
        re.I,
    )
    if m_ex_hdr:
        is_rev = bool(m_ex_hdr.group(1))
        raw_num = m_ex_hdr.group(2)
        tail = m_ex_hdr.group(3).strip()
        ch = int(raw_num.split(".")[0])
        ex_key = f"review {ch}" if is_rev else raw_num
        label = f"Review Exercise {ch}" if is_rev else f"Exercise {raw_num}"

        if re.fullmatch(r"\(?\s*complete\s*\)?", tail, re.I) or not tail:
            result.math_exercises.append(
                MathExerciseRule(
                    chapter=ch,
                    exercise_no=ex_key,
                    label=label,
                    scope="exercise",
                    printed_pages=printed_pages,
                    page_text=page_text,
                    page=page_no,
                )
            )
            return ch

        clauses = EX_CLAUSE_RE.findall(tail)
        parsed_any_q = False
        for clause in clauses:
            clause = clause.strip(" ,;")
            if not clause:
                continue
            m_sub = re.search(r"\(([^)]*)\)\s*$", clause)
            subparts: list[str] = []
            q_head = clause
            if m_sub:
                paren_txt = m_sub.group(1).strip()
                q_head = clause[: m_sub.start()].strip(" ,;")
                if not re.fullmatch(r"complete", paren_txt, re.I):
                    subparts = expand_roman_list(paren_txt)
            q_nums = expand_int_list(q_head)
            for idx_q, q in enumerate(q_nums):
                parsed_any_q = True
                subs = subparts if (subparts and idx_q == len(q_nums) - 1) else []
                result.math_exercises.append(
                    MathExerciseRule(
                        chapter=ch,
                        exercise_no=ex_key,
                        label=label,
                        scope="question",
                        question_no=q,
                        subparts=subs,
                        printed_pages=printed_pages,
                        page_text=page_text,
                        page=page_no,
                    )
                )
        if parsed_any_q:
            return ch

    # Pattern 3: Standalone Examples (# 12 & 13, # 2 & 3)
    m_exs = re.match(r"^examples?\s*#?\s*([\d\s,&\-–—to]+)$", clean_body, re.I)
    if m_exs:
        ex_nums = expand_int_list(m_exs.group(1))
        for en in ex_nums:
            result.entries.append(
                SyllabusEntry(
                    chapter=fallback_chapter,
                    section_no=en,
                    title=f"Example {en}",
                    kind="example",
                    printed_pages=printed_pages,
                    page_text=page_text,
                    page=page_no,
                )
            )
        return fallback_chapter

    # Pattern 4: Challenge box
    if re.match(r"^challenge\b", clean_body, re.I):
        result.entries.append(
            SyllabusEntry(
                chapter=fallback_chapter,
                section_no="",
                title=clean_body,
                kind="challenge",
                printed_pages=printed_pages,
                page_text=page_text,
                page=page_no,
            )
        )
        return fallback_chapter

    # Pattern 5a: Explicit section range ("8.1.6 to 8.1.9 Theorems...")
    m_rng = re.match(
        r"^(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)\s+to\s+(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)\s*(.*)$",
        clean_body,
        re.I,
    )
    if m_rng:
        s_start, s_end = m_rng.group(1), m_rng.group(2)
        ch = int(s_start.split(".")[0])
        title, inc_ex = _strip_inline_examples(m_rng.group(3))
        result.entries.append(
            SyllabusEntry(
                chapter=ch,
                section_no=s_start,
                section_end=s_end,
                title=title or f"{s_start} to {s_end}",
                kind="section",
                printed_pages=printed_pages,
                page_text=page_text,
                page=page_no,
                included_examples=inc_ex,
            )
        )
        return ch

    # Pattern 5b: Dual-section range ("3.4.2 Associative Law ... and 3.4.3 Distributive Laws ...")
    m_dual = re.match(
        r"^(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)\s+(.+?)\s+and\s+(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)\s+(.+)$",
        clean_body,
        re.I,
    )
    if m_dual:
        s_start, s_end = m_dual.group(1), m_dual.group(3)
        ch = int(s_start.split(".")[0])
        title, inc_ex = _strip_inline_examples(m_dual.group(2))
        result.entries.append(
            SyllabusEntry(
                chapter=ch,
                section_no=s_start,
                section_end=s_end,
                title=title,
                kind="section",
                printed_pages=printed_pages,
                page_text=page_text,
                page=page_no,
                included_examples=inc_ex,
            )
        )
        return ch

    # Pattern 6: Numbered topic ("1.3.3 ...", "2.1.1 (d) ...", "12.3Multiplication...")
    m_sec = re.match(
        r"^(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)\s*(\([a-zivx]+\))?\s*[:.\-]?\s*(.*)$",
        clean_body,
        re.I,
    )
    if m_sec:
        sec_base = m_sec.group(1)
        sub_tag = m_sec.group(2) or ""
        sec_no = f"{sec_base} {sub_tag}".strip()
        ch = int(sec_base.split(".")[0])
        title, inc_ex = _strip_inline_examples(m_sec.group(3))
        result.entries.append(
            SyllabusEntry(
                chapter=ch,
                section_no=sec_no,
                title=title,
                kind="section",
                printed_pages=printed_pages,
                page_text=page_text,
                page=page_no,
                included_examples=inc_ex,
            )
        )
        return ch

    # Pattern 7: Unnumbered topic ("Variance and Standard Deviation for Grouped Data, Example 11")
    title, inc_ex = _strip_inline_examples(clean_body)
    result.entries.append(
        SyllabusEntry(
            chapter=fallback_chapter,
            section_no="",
            title=title or clean_body,
            kind="section",
            printed_pages=printed_pages,
            page_text=page_text,
            page=page_no,
            included_examples=inc_ex,
        )
    )
    return fallback_chapter


def _parse_two_col_pages(pages: list[list[OcrLine]]) -> ParsedSyllabus:
    """Parse PECTAA 2-column ('Name of the Unit' | 'Excluded Content...') syllabus tables."""
    result = ParsedSyllabus()
    split_x: float | None = None
    in_non_table = False
    last_chapter = 1

    for page_no, lines in enumerate(pages, start=1):
        text_all = " ".join(ln.text for ln in lines).lower()
        if result.detected_action is None:
            if "exclu" in text_all or "deleted" in text_all or "omitted" in text_all:
                result.detected_action = "exclude"

        hdr = _find_two_col_header(lines)
        if hdr is not None:
            split_x, header_y1 = hdr
            in_non_table = False
        else:
            if any(marker in text_all for marker in NON_TABLE_MARKERS):
                split_x = None
                in_non_table = True
                continue
            if split_x is None or in_non_table:
                continue
            header_y1 = 0.08

        left_col = [
            ln for ln in lines
            if ln.x0 < split_x and ln.y0 > header_y1 + 0.002 and ln.y0 < 0.94 and "camscanner" not in ln.text.lower()
        ]
        right_col = sorted(
            (
                ln for ln in lines
                if ln.x0 >= split_x
                and ln.y0 > header_y1 + 0.002
                and ln.y0 < 0.94
                and "camscanner" not in ln.text.lower()
                and not (ln.y0 > 0.92 and ln.text.strip().lower() in {"s", "ss"})
            ),
            key=lambda ln: (ln.y0, ln.x0),
        )
        unit_marks = [
            (ln.yc, int(ln.text.strip()))
            for ln in left_col
            if ln.text.strip().isdigit() and 1 <= int(ln.text.strip()) <= 30
        ]

        # Group wrapped right-column lines into complete syllabus entries
        raw_groups: list[tuple[float, list[str]]] = []
        for ln in right_col:
            t = ln.text.strip()
            if not t:
                continue
            if not raw_groups:
                raw_groups.append((ln.yc, [t]))
                continue
            prev_full = " ".join(raw_groups[-1][1])
            ends_with_pages = bool(PAGE_END_CHECK_RE.search(prev_full))
            is_cont_line = bool(PAGE_CONT_LINE_RE.match(t))
            starts_new_item = bool(TWO_COL_ITEM_START_RE.match(t))
            if (ends_with_pages and not is_cont_line) or (starts_new_item and ends_with_pages):
                raw_groups.append((ln.yc, [t]))
            else:
                raw_groups[-1][1].append(t)

        for entry_y, parts in raw_groups:
            full_entry = re.sub(r"\s+", " ", " ".join(parts)).strip()
            m_pg = TRAILING_PAGES_RE.search(full_entry)
            if m_pg:
                raw_pg_txt = m_pg.group(1).strip()
                printed_pages = parse_page_numbers(raw_pg_txt)
                body = full_entry[: m_pg.start()].strip()
            else:
                raw_pg_txt = ""
                printed_pages = []
                body = full_entry

            if unit_marks:
                nearest_unit = min(unit_marks, key=lambda pair: abs(pair[0] - entry_y))[1]
            else:
                nearest_unit = last_chapter

            last_chapter = _parse_two_col_entry(
                body=body,
                printed_pages=printed_pages,
                page_text=raw_pg_txt,
                fallback_chapter=nearest_unit,
                page_no=page_no,
                result=result,
            )

    result.detected_chapters = sorted(
        {e.chapter for e in result.entries}
        | {x.chapter for x in result.exercises}
        | {mx.chapter for mx in result.math_exercises}
    )
    if not result.entries and not result.math_exercises:
        result.warnings.append("No syllabus rows were recognised. Is this a Smart Syllabus table?")
    return result


def parse_syllabus_pages(pages: list[list[OcrLine]]) -> ParsedSyllabus:
    """Turn OCR'd syllabus table pages into structured entries (5-col Science OR 2-col Maths)."""
    has_five_col = any(_find_columns(lines) is not None for lines in pages)
    if not has_five_col and any(_find_two_col_header(lines) is not None for lines in pages):
        return _parse_two_col_pages(pages)

    result = ParsedSyllabus()
    cols: TableColumns | None = None
    in_non_table = False
    last_chapter = 0

    for page_no, lines in enumerate(pages, start=1):
        text_all = " ".join(ln.text for ln in lines).lower()
        if result.detected_action is None:
            if "exclu" in text_all or "deleted" in text_all or "omitted" in text_all:
                result.detected_action = "exclude"

        found = _find_columns(lines)
        if found:
            cols = found
            in_non_table = False
        else:
            if any(marker in text_all for marker in NON_TABLE_MARKERS):
                cols = None
                in_non_table = True
                continue
            if cols is None:
                if in_non_table:
                    continue
                result.warnings.append(
                    f"Syllabus page {page_no}: no table header found, so it was skipped."
                )
                continue
            has_table_content = any(
                SECTION_START.match(ln.text)
                or EXAMPLE_START.match(ln.text)
                or LABEL_LIST.search(ln.text)
                for ln in lines
            )
            if not has_table_content:
                continue

        body = [ln for ln in lines if not _is_header_or_noise(ln)]
        by_col: dict[str, list[OcrLine]] = {c: [] for c in ("chapter_no", "chapter_name", "topics", "pages", "exercise")}
        for ln in body:
            by_col[cols.column_of(ln)].append(ln)
        for v in by_col.values():
            v.sort(key=lambda ln: ln.y0)

        # --- Topics: a new entry starts at "NN.N: title", "Example NN.N" or a bullet ---
        ch_marks = [
            (ln.yc, int(ln.text.strip()))
            for ln in by_col["chapter_no"]
            if ln.text.strip().isdigit()
        ]
        starts: list[dict] = []
        for ln in by_col["topics"]:
            m_ex = EXAMPLE_START.match(ln.text)
            m_sec = SECTION_START.match(ln.text)
            m_bul = BULLET_START.match(ln.text)
            if m_ex:
                starts.append(dict(no=m_ex.group(2), title=f"{m_ex.group(1).title()} {m_ex.group(2)} {m_ex.group(3)}".strip(), kind="example", y=ln.yc))
            elif m_sec:
                starts.append(dict(no=m_sec.group(1), title=m_sec.group(2).strip(), kind="section", y=ln.yc))
            elif m_bul:
                starts.append(dict(no="", title=m_bul.group(1).strip(), kind="section", y=ln.yc))
            elif starts:
                starts[-1]["title"] = (starts[-1]["title"] + " " + ln.text.strip()).strip()

        # --- Page numbers: attach each to the topic start closest in height ---
        page_text: dict[int, list[str]] = {i: [] for i in range(len(starts))}
        for ln in by_col["pages"]:
            if not starts:
                break
            i = min(range(len(starts)), key=lambda k: abs(starts[k]["y"] - ln.yc))
            page_text[i].append(ln.text)

        for i, s in enumerate(starts):
            raw = " ".join(page_text[i])
            nums = parse_page_numbers(raw)
            if s["no"]:
                chapter = int(s["no"].split(".")[0])
            else:
                above = [c for y, c in ch_marks if y <= s["y"] + 0.01]
                chapter = above[-1] if above else last_chapter
            last_chapter = chapter
            label_no = s["no"] or f"Ch.{chapter}"
            if not nums:
                result.warnings.append(
                    f"Topic {label_no} ({s['title']}): page numbers unreadable ('{raw}')."
                )
            result.entries.append(
                SyllabusEntry(
                    chapter=chapter,
                    section_no=s["no"],
                    title=re.sub(r"\s+", " ", s["title"]).strip(" :.-"),
                    kind=s["kind"],
                    printed_pages=nums,
                    page_text=raw,
                    page=page_no,
                )
            )

        # --- Exercise column: "Label: 15.1, 15.2" groups (may wrap lines) ---
        ex_text = " ".join(ln.text for ln in by_col["exercise"])
        ex_text = re.sub(r"(\d)\s*,\s*(\d)", r"\1, \2", ex_text)
        heads = [
            m
            for m in GROUP_HEAD.finditer(ex_text)
            if ex_text[: m.start()].count("(") == ex_text[: m.start()].count(")")
        ]
        for i, m in enumerate(heads):
            label = re.sub(r"\s+", " ", m.group(1)).strip(" .-")
            body_end = heads[i + 1].start() if i + 1 < len(heads) else len(ex_text)
            body_slice = ex_text[m.end() : body_end]
            group_notes = {
                nm.group(1): nm.group(2).strip()
                for nm in re.finditer(r"(\d{1,2}\.\d{1,2})\s*\(([^)]*)\)", body_slice)
            }
            clean_slice = re.sub(r"\(([^)]*)\)", "", body_slice)
            nums = list(dict.fromkeys(QNUM.findall(clean_slice)))
            for chapter in sorted({int(n.split(".")[0]) for n in nums}):
                chapter_nums = [n for n in nums if int(n.split(".")[0]) == chapter]
                result.exercises.append(
                    ExerciseEntry(
                        chapter=chapter,
                        label=label,
                        numbers=chapter_nums,
                        page=page_no,
                        notes={n: group_notes[n] for n in chapter_nums if n in group_notes},
                    )
                )

    result.detected_chapters = sorted({e.chapter for e in result.entries} | {x.chapter for x in result.exercises})
    if not result.entries and not result.exercises:
        result.warnings.append("No syllabus rows were recognised. Is this a Smart Syllabus table?")
    return result


def _is_header_or_noise(ln: OcrLine) -> bool:
    t = ln.text.strip().lower()
    return t in {"chapter", "no.", "chapter name", "topics", "page no.", "exercise"} or "camscanner" in t


def syllabus_to_rules(parsed: ParsedSyllabus, action: str = "exclude", start_num: int = 1) -> list[Rule]:
    """Convert parsed table rows into the common Rule list (not yet located in the book)."""
    rules: list[Rule] = []
    n = start_num

    def rid() -> str:
        nonlocal n
        r = f"R-{n:03d}"
        n += 1
        return r

    for e in parsed.entries:
        pages_txt = e.page_text or "?"
        is_small = e.kind == "example"
        rules.append(
            Rule(
                id=rid(),
                action=action,  # type: ignore[arg-type]
                scope="subtopic" if e.kind in ("example", "challenge") else "topic",
                target=f"{e.section_no} {e.title}".strip(),
                source_text=f"Syllabus: {e.section_no}: {e.title} (page {pages_txt})".strip(),
                confidence="needs_review",
                mark_style=(
                    "highlight"
                    if action == "include"
                    else ("strike" if is_small else "box_cross")
                ),
                extra={
                    "chapter": e.chapter,
                    "section_no": e.section_no,
                    "section_end": e.section_end,
                    "title": e.title,
                    "kind": e.kind,
                    "printed_pages": e.printed_pages,
                    "included_examples": list(e.included_examples),
                },
            )
        )

    for x in parsed.exercises:
        for q in x.numbers:
            rules.append(
                Rule(
                    id=rid(),
                    action=action,  # type: ignore[arg-type]
                    scope="question",
                    target=f"{x.label} {q}",
                    source_text=f"Syllabus: Exercise - {x.label}: {q}",
                    confidence="needs_review",
                    mark_style="highlight" if action == "include" else "strike",
                    note=(f"Syllabus note: {x.notes[q]}. Only part of this question may be excluded - check it." if q in x.notes else ""),
                    extra={"chapter": x.chapter, "label": x.label, "question_no": q, "partial_note": x.notes.get(q, "")},
                )
            )

    for mx in parsed.math_exercises:
        if mx.scope == "exercise":
            rules.append(
                Rule(
                    id=rid(),
                    action=action,  # type: ignore[arg-type]
                    scope="exercise",
                    target=f"{mx.label} (Complete)",
                    source_text=f"Syllabus: {mx.label} Complete (page {mx.page_text or '?'})",
                    confidence="needs_review",
                    mark_style="highlight" if action == "include" else "box_cross",
                    extra={
                        "chapter": mx.chapter,
                        "exercise_no": mx.exercise_no,
                        "label": mx.label,
                        "printed_pages": mx.printed_pages,
                    },
                )
            )
        else:
            sub_str = f" ({', '.join(mx.subparts)})" if mx.subparts else ""
            rules.append(
                Rule(
                    id=rid(),
                    action=action,  # type: ignore[arg-type]
                    scope="question",
                    target=f"{mx.label}: Q.{mx.question_no}{sub_str}",
                    source_text=f"Syllabus: {mx.label}: Q#{mx.question_no}{sub_str} (page {mx.page_text or '?'})",
                    confidence="needs_review",
                    mark_style="highlight" if action == "include" else "strike",
                    extra={
                        "chapter": mx.chapter,
                        "exercise_no": mx.exercise_no,
                        "label": mx.label,
                        "question_no": mx.question_no,
                        "subparts": list(mx.subparts),
                        "printed_pages": mx.printed_pages,
                    },
                )
            )
    return rules
