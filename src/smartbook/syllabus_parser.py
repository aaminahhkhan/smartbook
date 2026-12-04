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
)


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
    kind: str  # section | example
    printed_pages: list[int]
    page_text: str
    page: int  # syllabus image page it came from


@dataclass
class ExerciseEntry:
    chapter: int
    label: str
    numbers: list[str]
    page: int
    notes: dict[str, str] = field(default_factory=dict)  # e.g. {"11.1": "Radiation is excluded"}

@dataclass
class ParsedSyllabus:
    entries: list[SyllabusEntry] = field(default_factory=list)
    exercises: list[ExerciseEntry] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    detected_action: str | None = None  # "exclude" / "include" if the document says so
    detected_chapters: list[int] = field(default_factory=list)


def parse_page_numbers(text: str) -> list[int]:
    """'73,74' -> [73, 74]; '117-119' -> [117, 118, 119]; '99 101' -> [99, 101]."""
    cleaned = text.replace("–", "-").replace("—", "-").replace("O", "0")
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
    # Left-edge boundaries between columns (header text is centred, so we use the
    # header edges and the gaps between them).
    e_name = heads["name"].x0 - 0.02
    e_topics = heads["name"].x1 + 0.01
    e_pages = heads["pages"].x0 - 0.04
    e_exercise = heads["pages"].x1 + 0.02
    return TableColumns(edges=(max(e_name, no_x), e_topics, e_pages, e_exercise))


def parse_syllabus_pages(pages: list[list[OcrLine]]) -> ParsedSyllabus:
    """Turn OCR'd syllabus table pages into structured entries."""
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
                # Un-numbered topic (bullet). Its chapter comes from the chapter-number column.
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
            # Scope notes like "11.1 (Radiation is excluded)" strictly to this exercise group.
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
        rules.append(
            Rule(
                id=rid(),
                action=action,  # type: ignore[arg-type]
                scope="subtopic" if e.kind == "example" else "topic",
                target=f"{e.section_no} {e.title}".strip(),
                source_text=f"Syllabus: {e.section_no}: {e.title} (page {pages_txt})",
                confidence="needs_review",
                mark_style=(
                    "highlight"
                    if action == "include"
                    else ("strike" if e.kind == "example" else "box_cross")
                ),
                extra={
                    "chapter": e.chapter,
                    "section_no": e.section_no,
                    "title": e.title,
                    "kind": e.kind,
                    "printed_pages": e.printed_pages,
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
    return rules
