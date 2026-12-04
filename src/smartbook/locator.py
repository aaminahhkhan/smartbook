"""Locate syllabus rules inside a scanned book, using OCR text + coordinates.

Steps:
 1. build_index(): from OCR lines of every book page, learn
      - printed page number -> PDF page offset
      - section headings ("14.3 Optical Fibre") and where each one ends
      - exercise structure (groups A-E and question numbers like 15.3)
 2. locate_rules(): for each Rule, find pages + regions in the book, and decide
    confidence ("confirmed" only when the book agrees with the syllabus wording,
    otherwise "needs_review" with a plain-language note).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from .models import Region, Rule
from .ocr import OcrLine

HEADING_RE = re.compile(r"^\s*(\d{1,2})\.(\d{1,2})\s*[:.\-]?\s*([A-Za-z].{2,80})$")
QNUM_RE = re.compile(r"^\s*(\d{1,2})\.(\d{1,2})\s*$")
EXERCISE_RE = re.compile(r"^\s*exercise\s*$", re.I)
GROUP_RE = re.compile(r"^\s*([A-F])\s*[.)]\s*(.{4,80})$")
MCQ_OPTION_RE = re.compile(r"^\s*(?:\([a-dA-D]\)|[a-dA-D]\s*[.)])")
EXAMPLE_SOL_STOP_RE = re.compile(
    r"^\s*(?:solution|sol\.|answer|ans\.|given\s*(?:that|data)?|proof|to\s+find|formula|calculation)\b[:.\s]?",
    re.I,
)
BOTTOM_PAGENUM_RE = re.compile(r"^\d{1,3}$")

TOP, BOTTOM = 0.06, 0.90  # usable page area (skips running header & bottom page number)
LEFT, RIGHT = 0.05, 0.95

Pos = tuple[int, float]  # (pdf page, y)


def is_exercise_title(text: str) -> bool:
    """'EXERCISE' heading, tolerating OCR errors and the book's own typos ('EXCERISE')."""
    t = re.sub(r"[^A-Za-z]", "", text).upper()
    return 6 <= len(t) <= 10 and fuzz.ratio(t, "EXERCISE") >= 75


def group_key(label: str) -> str | None:
    """Map a syllabus label (MCQs, CRQs, ...) to a canonical exercise group name."""
    t = label.lower()
    if "mcq" in t or "multiple" in t or "choice" in t:
        return "multiple choice"
    if "short" in t:
        return "short answer"
    if "crq" in t or "constructed" in t:
        return "constructed response"
    if "comprehensive" in t or "extensive" in t or "long" in t:
        return "comprehensive"
    if "numerical" in t or "problem" in t:
        return "numerical"
    return None


@dataclass
class Heading:
    page: int
    y0: float
    y1: float
    chapter: int
    sec: int
    title: str

    @property
    def no(self) -> str:
        return f"{self.chapter}.{self.sec}"

    @property
    def pos(self) -> Pos:
        return (self.page, self.y0)


@dataclass
class ExerciseItem:
    page: int
    y0: float
    y1: float
    kind: str  # "group" | "q"
    group: str  # canonical group key
    qno: str = ""


@dataclass
class BookIndex:
    n_pages: int
    pages: dict[int, list[OcrLine]]
    offset: int | None = None  # pdf_page = printed_page + offset
    offset_confidence: float = 0.0
    headings: list[Heading] = field(default_factory=list)
    exercise_start: dict[int, Pos] = field(default_factory=dict)
    exercise_items: dict[int, list[ExerciseItem]] = field(default_factory=dict)
    exercise_end: dict[int, Pos] = field(default_factory=dict)
    chapters: list[int] = field(default_factory=list)
    bottom_pagenum_y: dict[int, float] = field(default_factory=dict)

    # ---- helpers -------------------------------------------------------
    def to_pdf(self, printed: int) -> int | None:
        return None if self.offset is None else printed + self.offset

    def heading(self, no: str) -> Heading | None:
        return next((h for h in self.headings if h.no == no), None)

    def chapter_first_heading(self, chapter: int) -> Heading | None:
        return next((h for h in self.headings if h.chapter == chapter), None)

    def boundary_after(self, h: Heading) -> Pos:
        """Where the section starting at `h` ends: next heading or the chapter's exercise."""
        later = [x.pos for x in self.headings if x.pos > h.pos]
        end = min(later) if later else (self.n_pages, BOTTOM)
        ex = self.exercise_start.get(h.chapter)
        if ex is not None and ex > h.pos and ex < end:
            end = ex
        return end

    def page_bottom_limit(self, page: int) -> float:
        """Return safe bottom y1 above any centered footer page number."""
        y_pnum = self.bottom_pagenum_y.get(page)
        if y_pnum is not None:
            return min(BOTTOM, max(TOP + 0.05, y_pnum - 0.01))
        return BOTTOM


# --------------------------------------------------------------------------
# Index building
# --------------------------------------------------------------------------
def _detect_offset_and_footers(
    pages: dict[int, list[OcrLine]],
) -> tuple[int | None, float, dict[int, float]]:
    """Find printed-page-number vs PDF-page offset and footer y-positions."""
    diffs: list[int] = []
    footer_y: dict[int, float] = {}
    for pg, lines in pages.items():
        cands = [
            ln for ln in lines
            if ln.y0 > 0.84 and 0.38 < ln.xc < 0.62 and BOTTOM_PAGENUM_RE.fullmatch(ln.text.strip())
        ]
        if cands:
            best = max(cands, key=lambda ln: ln.y0)
            diffs.append(pg - int(best.text.strip()))
            footer_y[pg] = best.y0
    if not diffs:
        return None, 0.0, footer_y
    off, count = Counter(diffs).most_common(1)[0]
    return off, count / len(diffs), footer_y


def _pick_headings(pages: dict[int, list[OcrLine]]) -> list[Heading]:
    cands: dict[tuple[int, int], list[Heading]] = {}
    for pg, lines in pages.items():
        for ln in lines:
            m = HEADING_RE.match(ln.text)
            if not m or ln.x0 > 0.3 or not (0.03 < ln.y0 < 0.96):
                continue
            title = m.group(3).strip()
            if "?" in title or "(a)" in title or len(title.split()) > 9 or not title[0].isupper():
                continue
            ch, sec = int(m.group(1)), int(m.group(2))
            if sec == 0:
                continue
            cands.setdefault((ch, sec), []).append(Heading(pg, ln.y0, ln.y1, ch, sec, title))
    chosen: list[Heading] = []
    prev = 0
    for key in sorted(cands):
        options = sorted(cands[key], key=lambda h: (h.page, h.y0))
        pick = next((h for h in options if h.page >= prev), None)
        if pick:
            chosen.append(pick)
            prev = pick.page
    chosen.sort(key=lambda h: h.pos)
    return chosen


def _extent_end(
    pages: dict[int, list[OcrLine]],
    start: Pos,
    y1: float,
    stop: Pos,
    idx: BookIndex | None = None,
) -> dict[int, float]:
    """Follow contiguous text lines below `start` (stopping at a gap or at `stop`).

    Returns {page: last y reached on that page}, so a question that runs onto the
    next page is still covered, but blank space after it is not.
    """
    page, _ = start
    y_end = y1
    reach: dict[int, float] = {page: y1}
    seen_start = False
    max_page = max(pages) if pages else page
    while True:
        bottom_cap = idx.page_bottom_limit(page) if idx is not None else 0.93
        lines = sorted((ln for ln in pages.get(page, []) if ln.y0 <= bottom_cap), key=lambda ln: ln.y0)
        for ln in lines:
            pos = (page, ln.y0)
            if page == start[0] and not seen_start:
                if ln.y0 <= start[1] + 0.001:
                    continue
                seen_start = True
            if page == stop[0] and (ln.y0 >= stop[1] - 0.004 or ln.y1 > stop[1] + 0.003):
                return reach
            if pos >= stop:
                return reach
            if ln.y0 - y_end > 0.05:
                return reach
            y_end = max(y_end, ln.y1)
            reach[page] = y_end
        # reached the bottom of this page: continue only if text touches the bottom
        if y_end > 0.84 and page < max_page and (page + 1, 0.0) < stop:
            page += 1
            y_end = 0.0
            seen_start = True
            next_cap = idx.page_bottom_limit(page) if idx is not None else 0.93
            first = sorted((ln for ln in pages.get(page, []) if ln.y0 <= next_cap), key=lambda ln: ln.y0)
            if not first or first[0].y0 > 0.2:
                return reach
        else:
            return reach


def build_index(pages: dict[int, list[OcrLine]]) -> BookIndex:
    """Analyse OCR'd book pages: page offset, headings, exercises."""
    idx = BookIndex(n_pages=max(pages) if pages else 0, pages=pages)
    idx.offset, idx.offset_confidence, idx.bottom_pagenum_y = _detect_offset_and_footers(pages)
    idx.headings = _pick_headings(pages)
    idx.chapters = sorted({h.chapter for h in idx.headings})

    # "EXERCISE" titles -> chapter (the chapter whose last heading precedes them)
    ex_positions: list[Pos] = []
    for pg, lines in pages.items():
        for ln in lines:
            if 0.25 < ln.xc < 0.75 and is_exercise_title(ln.text):
                ex_positions.append((pg, ln.y0))
    ex_positions.sort()
    for pos in ex_positions:
        prior = [h for h in idx.headings if h.pos < pos]
        if not prior:
            continue
        ch = prior[-1].chapter
        idx.exercise_start.setdefault(ch, pos)

    # Exercise items per chapter
    for ch, start in idx.exercise_start.items():
        nxt = next((h.pos for h in idx.headings if h.chapter > ch), (idx.n_pages, 1.0))
        items: list[ExerciseItem] = []
        cur_group = ""
        for pg in range(start[0], nxt[0] + 1):
            pg_cap = idx.page_bottom_limit(pg)
            for ln in sorted(pages.get(pg, []), key=lambda l: l.y0):
                pos = (pg, ln.y0)
                if pos <= start or pos >= nxt or ln.y0 > pg_cap:
                    continue
                mg = GROUP_RE.match(ln.text)
                if mg and ln.x0 < 0.3:
                    key = group_key(mg.group(2))
                    if key:
                        cur_group = key
                        items.append(ExerciseItem(pg, ln.y0, ln.y1, "group", key))
                        continue
                mq = QNUM_RE.match(ln.text)
                if mq and ln.x0 < 0.25 and int(mq.group(1)) == ch:
                    items.append(ExerciseItem(pg, ln.y0, ln.y1, "q", cur_group, f"{mq.group(1)}.{mq.group(2)}"))
        items.sort(key=lambda it: (it.page, it.y0))
        idx.exercise_items[ch] = items
        idx.exercise_end[ch] = nxt
    return idx


# --------------------------------------------------------------------------
# Region helpers
# --------------------------------------------------------------------------
def _group_visual_rows(lines: list[OcrLine], y_tol: float = 0.009) -> list[list[OcrLine]]:
    """Cluster OCR lines sharing roughly the same horizontal baseline."""
    rows: list[list[OcrLine]] = []
    for ln in sorted(lines, key=lambda item: (item.y0, item.x0)):
        if rows:
            row_yc = sum(x.yc for x in rows[-1]) / len(rows[-1])
            if abs(ln.yc - row_yc) <= y_tol:
                rows[-1].append(ln)
                continue
        rows.append([ln])
    return rows


def _rows_to_regions(
    rows: list[list[OcrLine]],
    pg: int,
    pg_bottom: float,
    label: str,
    max_y1: float | None = None,
) -> list[Region]:
    """Convert visual OCR rows into tight per-row Region horizontal bands."""
    regs: list[Region] = []
    for row in rows:
        rx0 = max(LEFT, min(ln.x0 for ln in row) - 0.006)
        rx1 = min(RIGHT, max(ln.x1 for ln in row) + 0.006)
        ry0 = max(TOP, min(ln.y0 for ln in row))
        ry1 = min(pg_bottom, max(ln.y1 for ln in row))
        if max_y1 is not None:
            ry1 = min(ry1, max_y1)
        if rx1 - rx0 < 0.08:
            rx1 = min(RIGHT, rx0 + 0.08)
        if ry1 - ry0 < 0.008:
            ry1 = min(pg_bottom, ry0 + 0.010)
        if ry1 > ry0:
            regs.append(Region(page=pg, x0=rx0, y0=ry0, x1=rx1, y1=ry1, label=label))
    return regs


def _above_body_lines(idx: BookIndex | None, page: int, end_y: float) -> list[OcrLine]:
    """Return real body OCR lines strictly above `end_y` on `page` (skipping top margin headers)."""
    if idx is None:
        return []
    return [
        ln
        for ln in idx.pages.get(page, [])
        if ln.y0 >= 0.10 and ln.yc <= end_y - 0.006 and ln.y1 <= end_y + 0.003
    ]


def regions_between(
    start: Pos,
    end: Pos,
    pad: float = 0.01,
    label: str = "",
    idx: BookIndex | None = None,
) -> list[Region]:
    """Page regions covering everything from `start` down to `end` (partial first/last page)."""
    regs: list[Region] = []
    # Trim the final page only when there is genuinely no body text above `end[1]`.
    if end[0] > start[0] and end[1] < 0.22:
        above = _above_body_lines(idx, end[0], end[1])
        if (idx is None and end[1] < 0.2) or (idx is not None and not above):
            prev_pg = end[0] - 1
            prev_bot = idx.page_bottom_limit(prev_pg) if idx is not None else BOTTOM
            end = (prev_pg, prev_bot + 0.005)
    for pg in range(start[0], end[0] + 1):
        pg_bottom = idx.page_bottom_limit(pg) if idx is not None else BOTTOM
        above_on_end = _above_body_lines(idx, pg, end[1]) if (pg == end[0] and end[0] > start[0]) else []
        if pg == start[0]:
            y0 = max(TOP, start[1] - pad)
        elif pg == end[0] and end[1] < 0.28 and above_on_end:
            y0 = max(TOP, min(ln.y0 for ln in above_on_end) - 0.005)
        else:
            y0 = TOP
        y1 = min(pg_bottom, max(TOP, end[1] - 0.005)) if pg == end[0] else pg_bottom
        min_h = 0.014 if above_on_end else 0.03
        if y1 - y0 < min_h:
            continue
        regs.append(Region(page=pg, x0=LEFT, y0=y0, x1=RIGHT, y1=y1, label=label))
    return regs


def _page_set(regs: list[Region]) -> list[int]:
    return sorted({r.page for r in regs})


def _find_line(
    idx: BookIndex,
    pdf_pages: list[int],
    pattern: re.Pattern | None = None,
    text: str = "",
    min_score: float = 82,
) -> tuple[Pos, float, float] | None:
    """Best matching line (pos, y1, score) on given pages, by regex or fuzzy text."""
    best: tuple[Pos, float, float] | None = None
    for pg in pdf_pages:
        pg_cap = idx.page_bottom_limit(pg)
        for ln in idx.pages.get(pg, []):
            if ln.y0 > pg_cap or ln.x0 > 0.6:
                continue
            if pattern is not None:
                score = 100.0 if pattern.search(ln.text) else 0.0
            else:
                score = fuzz.partial_ratio(text.lower(), ln.text.lower()) if len(ln.text) >= 4 else 0.0
                # Prefer lines of similar length (avoids matching a long paragraph).
                if len(ln.text) > len(text) * 2.2 + 8:
                    score *= 0.6
            if score >= min_score and (best is None or score > best[2]):
                best = ((pg, ln.y0), ln.y1, score)
    return best


# --------------------------------------------------------------------------
# Locating rules
# --------------------------------------------------------------------------
def locate_rules(rules: list[Rule], idx: BookIndex) -> list[str]:
    """Fill matched pages/regions + confidence for each rule. Returns book-level warnings."""
    warnings: list[str] = []
    if idx.offset is None:
        warnings.append("Printed page numbers could not be read from the book, so syllabus page numbers could not be checked.")
    elif idx.offset_confidence < 0.8:
        warnings.append(f"Printed page numbers are inconsistent in this book ({idx.offset_confidence:.0%} agree); page checks are less reliable.")

    for rule in rules:
        scope = rule.scope
        if scope == "chapter" and not rule.matched_pages and rule.extra.get("chapter"):
            _locate_chapter(rule, idx)
        elif scope == "exercise" and not rule.matched_pages and rule.extra.get("chapter"):
            _locate_exercise(rule, idx)
        elif scope == "question" and rule.extra.get("question_no"):
            _locate_question(rule, idx)
        elif scope == "page_range" and not rule.matched_pages and rule.extra.get("printed_pages"):
            _locate_printed_page_range(rule, idx)

    # Pass 1: locate examples and pre-scan unnumbered topic starts so preceding sections stop cleanly before them.
    sibling_starts: list[Pos] = []
    topic_rules = [
        r
        for r in rules
        if r.scope in ("topic", "subtopic")
        and (r.extra.get("kind") or r.extra.get("section_no") or r.extra.get("title"))
    ]
    for rule in topic_rules:
        if rule.extra.get("kind") == "example":
            ex_pos = _locate_example(rule, idx)
            if ex_pos is not None:
                sibling_starts.append(ex_pos)
        elif not rule.extra.get("section_no"):
            pre_pos = _pre_scan_topic_start(rule, idx)
            if pre_pos is not None:
                sibling_starts.append(pre_pos)

    # Pass 2: locate regular topics clamped against both indexed headings and separately listed sibling items.
    for rule in topic_rules:
        if rule.extra.get("kind") != "example":
            _locate_topic(rule, idx, sibling_starts=sibling_starts)

    mentioned_chapters = sorted({int(r.extra["chapter"]) for r in rules if r.extra.get("chapter")})
    present = set(idx.chapters)
    absent = [c for c in mentioned_chapters if c not in present]
    if absent:
        book_chs = ", ".join(map(str, idx.chapters)) if idx.chapters else "none detected"
        warnings.append(
            "The syllabus mentions chapter(s) "
            + ", ".join(map(str, absent))
            + f", but the book only has chapters [{book_chs}]. Make sure the book and syllabus match (same class, subject, and edition)."
        )
    return warnings


def _mark_unlocated(rule: Rule, why: str) -> None:
    rule.confidence = "needs_review"
    rule.matched_pages = []
    rule.matched_regions = []
    rule.note = why


def _find_chapter_start_page(ch: int, idx: BookIndex) -> tuple[int, bool]:
    """Find the chapter cover page (prefer 'CHAPTER N' cover within 3 pages before first heading)."""
    first_h = idx.chapter_first_heading(ch)
    if first_h is None:
        # Fallback: scan all pages for a cover header matching CHAPTER + number
        for pg in range(1, idx.n_pages + 1):
            top_texts = [ln.text.strip() for ln in idx.pages.get(pg, []) if ln.y0 < 0.4]
            joined = " ".join(top_texts)
            if re.search(rf"\bchapter\b.*\b{ch}\b|\b{ch}\b.*\bchapter\b", joined, re.I):
                return pg, False
        return 0, False

    cover_page = first_h.page
    for pg in range(max(1, first_h.page - 3), first_h.page + 1):
        top_texts = [ln.text.strip() for ln in idx.pages.get(pg, []) if ln.y0 < 0.35]
        joined = " ".join(top_texts)
        if re.search(rf"\bchapter\b.*\b{ch}\b|\b{ch}\b.*\bchapter\b", joined, re.I):
            cover_page = pg
            break
    return cover_page, True


def _locate_chapter(rule: Rule, idx: BookIndex) -> None:
    ch = int(rule.extra["chapter"])
    start_page, found_heading = _find_chapter_start_page(ch, idx)
    if start_page == 0:
        _mark_unlocated(rule, f"Chapter {ch} was not found in this book.")
        return

    next_chs = [c for c in idx.chapters if c > ch]
    next_bound_found = False
    if next_chs:
        next_start, _ = _find_chapter_start_page(next_chs[0], idx)
        if next_start > start_page:
            end_page = next_start - 1
            next_bound_found = True
        else:
            ex_end = idx.exercise_end.get(ch)
            end_page = ex_end[0] - 1 if ex_end and ex_end[0] > start_page else idx.n_pages
    else:
        end_page = idx.n_pages
        next_bound_found = True

    end_page = max(start_page, min(idx.n_pages, end_page))
    rule.matched_pages = list(range(start_page, end_page + 1))
    rule.matched_regions = []
    if found_heading and next_bound_found:
        rule.confidence = "confirmed"
        rule.note = f"Chapter {ch} spans book pages {start_page}-{end_page}."
    else:
        rule.confidence = "needs_review"
        rule.note = f"Chapter {ch} estimated on book pages {start_page}-{end_page}; please verify start/end."


def _locate_exercise(rule: Rule, idx: BookIndex) -> None:
    ch = int(rule.extra["chapter"])
    if ch not in idx.exercise_start:
        _mark_unlocated(rule, f"Exercise for Chapter {ch} was not found in the book.")
        return
    start = idx.exercise_start[ch]
    end = idx.exercise_end.get(ch, (idx.n_pages, BOTTOM))
    regs = regions_between(start, end, label=rule.target, idx=idx)
    if not regs:
        _mark_unlocated(rule, f"Exercise area for Chapter {ch} could not be measured.")
        return
    rule.matched_regions = regs
    rule.matched_pages = _page_set(regs)
    rule.confidence = "confirmed"
    rule.note = f"Found Chapter {ch} Exercise on book pages {', '.join(map(str, rule.matched_pages))}."


def _locate_printed_page_range(rule: Rule, idx: BookIndex) -> None:
    printed = [int(p) for p in rule.extra.get("printed_pages", []) if int(p) >= 1]
    if not printed:
        _mark_unlocated(rule, "No valid page numbers found in rule.")
        return
    if idx.offset is not None and idx.offset_confidence >= 0.8:
        mapped = [idx.to_pdf(p) for p in printed]
        valid = sorted({p for p in mapped if p is not None and 1 <= p <= idx.n_pages})
        if not valid:
            _mark_unlocated(rule, f"Printed pages {printed[0]}-{printed[-1]} are out of bounds for this book.")
            return
        rule.matched_pages = valid
        rule.confidence = "confirmed"
        rule.note = (
            f"Printed pages {printed[0]}-{printed[-1]} mapped to book pages "
            f"{valid[0]}-{valid[-1]} (offset {idx.offset:+d})."
        )
    else:
        valid = sorted({p for p in printed if 1 <= p <= idx.n_pages})
        if not valid:
            _mark_unlocated(rule, f"Pages {printed[0]}-{printed[-1]} are out of bounds (book has {idx.n_pages} pages).")
            return
        rule.matched_pages = valid
        rule.confidence = "needs_review"
        rule.note = (
            "Printed page numbers could not be auto-detected; mapped 1:1 to PDF pages "
            f"{valid[0]}-{valid[-1]} — please verify."
        )


def _topic_search_pages(ex: dict, idx: BookIndex, pdf_pages: list[int]) -> list[int]:
    """Candidate PDF pages to search for an example or unnumbered topic."""
    search = sorted(
        {p + d for p in pdf_pages for d in (0, -1, 1) if 1 <= p + d <= idx.n_pages},
        key=lambda p: (p not in pdf_pages, p),
    )
    if search or not ex.get("chapter"):
        return search
    ch = int(ex["chapter"])
    first_h = idx.chapter_first_heading(ch)
    if first_h:
        ex_pos = idx.exercise_start.get(ch)
        end_pg = ex_pos[0] if ex_pos else idx.n_pages
        return list(range(first_h.page, end_pg + 1))
    return []


def _match_heading_by_title(ex: dict, title: str, idx: BookIndex) -> tuple[Heading, float, float] | None:
    """Fuzzy-match an unnumbered typed topic title against indexed numbered headings."""
    ch_filter = ex.get("chapter")
    clean_title = re.sub(r"[^a-z ]", "", title.lower()).strip()
    if not clean_title:
        return None
    candidates = [h for h in idx.headings if (ch_filter is None or h.chapter == ch_filter)]
    scored = [
        (fuzz.token_set_ratio(clean_title, re.sub(r"[^a-z ]", "", h.title.lower())), h)
        for h in candidates
    ]
    scored.sort(key=lambda pair: pair[0], reverse=True)
    if scored and scored[0][0] >= 80:
        best_score, best_h = scored[0]
        second_score = scored[1][0] if len(scored) > 1 else 0.0
        return best_h, best_score, second_score
    return None


def _pre_scan_topic_start(rule: Rule, idx: BookIndex) -> Pos | None:
    """Find the start position of an unnumbered topic without mutating `rule`."""
    ex = rule.extra
    title = ex.get("title", "")
    if not title or ex.get("kind", "section") != "section" or ex.get("section_no"):
        return None
    h_match = _match_heading_by_title(ex, title, idx)
    if h_match is not None:
        return h_match[0].pos
    printed = list(ex.get("printed_pages", []))
    pdf_pages = [p for p in (idx.to_pdf(x) for x in printed) if p and 1 <= p <= idx.n_pages]
    ch_pages = _topic_search_pages(ex, idx, pdf_pages)
    found = _find_line(idx, ch_pages or list(idx.pages), text=title, min_score=85)
    return found[0] if found else None


def _find_example_anchor(
    sec_no: str,
    title: str,
    ch_pages: list[int],
    pdf_pages: list[int],
    idx: BookIndex,
) -> tuple[Pos, float, int]:
    """Locate an Example/Activity/Experiment anchor line, returning `(pos, y1, anchor_count)`."""
    if not sec_no:
        if not title:
            return (0, 0.0), 0.0, 0
        found = _find_line(idx, ch_pages or list(idx.pages), text=title, min_score=85)
        return (found[0], found[1], 1) if found else ((0, 0.0), 0.0, 0)

    sec_pat = re.escape(sec_no).replace(r"\.", r"[.,]")
    anchor_re = re.compile(rf"^\s*(?:example|activity|experiment)\s*[:.\-]?\s*{sec_pat}(?!\d)", re.I)
    inline_re = re.compile(rf"\b(?:example|activity|experiment)\s*[:.\-]?\s*{sec_pat}(?!\d)", re.I)

    def _collect(pages_list: list[int], pat: re.Pattern) -> list[tuple[Pos, float]]:
        hits: list[tuple[Pos, float]] = []
        for pg in pages_list:
            pg_cap = idx.page_bottom_limit(pg)
            for ln in idx.pages.get(pg, []):
                if ln.y0 <= pg_cap and ln.x0 <= 0.6 and pat.search(ln.text):
                    hits.append(((pg, ln.y0), ln.y1))
        hits.sort(key=lambda item: (item[0][0] not in pdf_pages, item[0][0], item[0][1]))
        return hits

    all_pages = sorted(idx.pages)
    all_anchors = _collect(all_pages, anchor_re)
    anchor_count = len(all_anchors)
    hits = _collect(ch_pages, anchor_re) if ch_pages else []
    if not hits:
        hits = all_anchors
    if not hits and ch_pages:
        hits = _collect(ch_pages, inline_re)
    if not hits:
        hits = _collect(all_pages, inline_re)
    if not hits:
        return (0, 0.0), 0.0, 0
    return hits[0][0], hits[0][1], anchor_count or len(hits)


def _locate_example(rule: Rule, idx: BookIndex) -> Pos | None:
    """Cut only the statement lines of an Example/Activity/Experiment before `Solution:`."""
    ex = rule.extra
    printed = list(ex.get("printed_pages", []))
    pdf_pages = [p for p in (idx.to_pdf(x) for x in printed) if p and 1 <= p <= idx.n_pages]
    sec_no = str(ex.get("section_no", "")).strip()
    title = str(ex.get("title", "")).strip()
    ch_pages = _topic_search_pages(ex, idx, pdf_pages)

    start, ex_y1, match_count = _find_example_anchor(sec_no, title, ch_pages, pdf_pages, idx)
    if start[0] == 0:
        _mark_unlocated(rule, f"Could not find '{title or sec_no}' in the book.")
        return None

    ex_pg, ex_y0 = start
    pg_bottom = idx.page_bottom_limit(ex_pg)
    later_bounds = [h.pos for h in idx.headings if h.pos[0] > ex_pg or (h.pos[0] == ex_pg and h.pos[1] > ex_y0 + 0.008)]
    later_bounds += [p for p in idx.exercise_start.values() if p[0] > ex_pg or (p[0] == ex_pg and p[1] > ex_y0 + 0.008)]
    stop_pos = min(later_bounds) if later_bounds else (ex_pg, pg_bottom)

    cand_lines = [
        ln
        for ln in idx.pages.get(ex_pg, [])
        if ex_y0 - 0.006 <= ln.y0 <= pg_bottom and ln.x1 > ln.x0
    ]
    rows = _group_visual_rows(cand_lines)
    if not rows:
        _mark_unlocated(rule, f"Could not measure statement lines for '{title or sec_no}'.")
        return None

    ex_yc = 0.5 * (ex_y0 + ex_y1)
    anchor_idx = min(
        range(len(rows)),
        key=lambda i: abs((sum(ln.yc for ln in rows[i]) / len(rows[i])) - ex_yc),
    )
    kept_rows: list[list[OcrLine]] = [rows[anchor_idx]]
    for row in rows[anchor_idx + 1 : anchor_idx + 4]:
        row_y0 = min(ln.y0 for ln in row)
        row_y1 = max(ln.y1 for ln in row)
        prev_y1 = max(ln.y1 for ln in kept_rows[-1])
        if stop_pos[0] == ex_pg and (row_y0 >= stop_pos[1] - 0.004 or row_y1 > stop_pos[1] + 0.003):
            break
        if row_y0 - prev_y1 > 0.028:
            break
        row_text = " ".join(ln.text.strip() for ln in sorted(row, key=lambda ln: ln.x0)).strip()
        if EXAMPLE_SOL_STOP_RE.match(row_text):
            break
        if re.match(r"^\s*(?:example|activity|experiment)\s*[:.\-]?\s*\d", row_text, re.I):
            break
        kept_rows.append(row)

    max_y1 = (stop_pos[1] - 0.002) if stop_pos[0] == ex_pg else None
    regs = _rows_to_regions(kept_rows, ex_pg, pg_bottom, rule.target, max_y1=max_y1)
    if not regs:
        _mark_unlocated(rule, f"The area for '{title or sec_no}' was empty.")
        return None

    rule.matched_regions = regs
    rule.matched_pages = _page_set(regs)
    book_printed = (ex_pg - idx.offset) if idx.offset is not None else None
    if printed:
        if book_printed is not None and book_printed in printed and idx.offset_confidence >= 0.8:
            rule.confidence = "confirmed"
            rule.note = f"Found on book page {ex_pg} (printed page {book_printed}); cut statement line(s)."
        else:
            rule.confidence = "needs_review"
            if book_printed is not None and book_printed not in printed:
                rule.note = (
                    f"Syllabus says pages {', '.join(map(str, printed))} "
                    f"but '{title or sec_no}' was found on printed page {book_printed}."
                )
            else:
                rule.note = f"Found '{title or sec_no}' on book page {ex_pg}; please verify printed page."
    else:
        if sec_no and match_count == 1:
            rule.confidence = "confirmed"
            rule.note = f"Found unique '{title or sec_no}' on book page {ex_pg}; cut statement line(s)."
        else:
            rule.confidence = "needs_review"
            rule.note = f"Found '{title or sec_no}' on book page {ex_pg}; please verify."
    return (ex_pg, min(ex_y0, regs[0].y0))


def _locate_topic(rule: Rule, idx: BookIndex, sibling_starts: list[Pos] | None = None) -> None:
    ex = rule.extra
    if ex.get("kind") == "example":
        _locate_example(rule, idx)
        return
    printed = list(ex.get("printed_pages", []))
    pdf_pages = [p for p in (idx.to_pdf(x) for x in printed) if p and 1 <= p <= idx.n_pages]
    sec_no = ex.get("section_no", "")
    title = ex.get("title", "")
    kind = ex.get("kind", "section")
    notes: list[str] = []
    start: Pos | None = None
    end: Pos | None = None
    heading_matched = False

    if kind == "section" and sec_no:
        h = idx.heading(sec_no)
        if h:
            start = h.pos
            end = idx.boundary_after(h)
            heading_matched = True
            if title:
                sim = fuzz.token_set_ratio(
                    re.sub(r"[^a-z ]", "", title.lower()),
                    re.sub(r"[^a-z ]", "", h.title.lower()),
                )
                if sim < 60:
                    notes.append(f"Book heading '{h.no} {h.title}' differs from syllabus title '{title}'.")
        else:
            notes.append(f"Heading {sec_no} was not found in the book by OCR.")

    # Unnumbered topic without section_no (e.g. typed "Exclude Evaporation") -> match headings first
    if start is None and not sec_no and title and kind == "section":
        h_match = _match_heading_by_title(ex, title, idx)
        if h_match is not None:
            best_h, best_score, second_score = h_match
            start = best_h.pos
            end = idx.boundary_after(best_h)
            heading_matched = True
            if best_score < 88 or (best_score - second_score < 10 and second_score >= 80):
                notes.append(
                    f"Matched heading '{best_h.no} {best_h.title}' ({best_score:.0f}% match); please verify."
                )

    if start is None:
        ch_pages = _topic_search_pages(ex, idx, pdf_pages)
        found = _find_line(idx, ch_pages or list(idx.pages), text=title, min_score=85) if title else None
        if found:
            start, _y1, match_score = found
            limit: Pos = (max(pdf_pages), idx.page_bottom_limit(max(pdf_pages))) if pdf_pages else (
                start[0],
                idx.page_bottom_limit(start[0]),
            )
            later = [h.pos for h in idx.headings if h.pos > start] + [
                p for p in idx.exercise_start.values() if p > start
            ]
            end = min([limit] + later) if later else limit
            if end <= start:
                end = (start[0], idx.page_bottom_limit(start[0]))
            if pdf_pages and start[0] == pdf_pages[0] and match_score >= 88:
                heading_matched = True
            else:
                notes.append(
                    f"Start of '{title}' found by text search (page {start[0]}); its end is estimated from surrounding headings."
                )
        else:
            _mark_unlocated(rule, notes[0] if notes else f"Could not find '{title}' in the book.")
            if notes[1:]:
                rule.note += " " + " ".join(notes[1:])
            return

    if sibling_starts and end is not None:
        sib_after = [
            p
            for p in sibling_starts
            if p < end and (p[0] > start[0] or (p[0] == start[0] and p[1] > start[1] + 0.005))
        ]
        if sib_after:
            end = min(sib_after)

    regs = regions_between(start, end, label=rule.target, idx=idx)
    if not regs:
        _mark_unlocated(rule, "The matched area was empty.")
        return
    rule.matched_regions = regs
    rule.matched_pages = _page_set(regs)

    # Compare the book's pages with the syllabus's printed pages (if printed pages were supplied).
    book_printed = sorted(p - idx.offset for p in rule.matched_pages) if idx.offset is not None else []
    if printed:
        agrees = (
            idx.offset is not None
            and book_printed == sorted(printed)
            and idx.offset_confidence >= 0.8
        )
        if agrees and heading_matched and not notes:
            rule.confidence = "confirmed"
            rule.note = (
                f"Found at book pages {', '.join(map(str, rule.matched_pages))}; "
                f"matches syllabus pages {', '.join(map(str, printed))}."
            )
        else:
            rule.confidence = "needs_review"
            if book_printed and book_printed != sorted(printed):
                notes.append(
                    f"Syllabus says pages {', '.join(map(str, printed))} "
                    f"but the book section covers printed pages {', '.join(map(str, book_printed))}."
                )
            rule.note = " ".join(notes) or "Please check this area."
    else:
        # Typed rules often omit printed page numbers; confirm if heading matched cleanly.
        if heading_matched and not notes:
            rule.confidence = "confirmed"
            rule.note = f"Found heading at book pages {', '.join(map(str, rule.matched_pages))}."
        else:
            rule.confidence = "needs_review"
            rule.note = " ".join(notes) or "Please check this area."


def _compute_item_tops(idx: BookIndex, items: list[ExerciseItem]) -> dict[int, tuple[float, float]]:
    """Map each question item index -> `(top_y0, first_line_y1)` without stealing previous items' lines."""
    tops: dict[int, tuple[float, float]] = {}
    claimed_lines: set[tuple[int, float, float, str]] = set()
    for i, it in enumerate(items):
        if it.kind != "q":
            continue
        slack_above = 0.003 if it.group == "multiple choice" else 0.012
        min_y = it.y0 - slack_above
        max_y = it.y0 + 0.005
        cands = sorted(
            (
                ln
                for ln in idx.pages.get(it.page, [])
                if ln.x0 > 0.18
                and min_y <= ln.y0 <= max_y
                and ln.y1 <= it.y1 + 0.006
                and not MCQ_OPTION_RE.match(ln.text)
                and (it.page, round(ln.x0, 4), round(ln.y0, 4), ln.text) not in claimed_lines
            ),
            key=lambda ln: ln.y0,
        )
        if cands:
            first_ln = cands[0]
            q_top = min(it.y0, first_ln.y0)
            q_y1 = max(it.y1, first_ln.y1)
            for ln in cands:
                if abs(ln.yc - first_ln.yc) <= 0.006:
                    claimed_lines.add((it.page, round(ln.x0, 4), round(ln.y0, 4), ln.text))
        else:
            q_top, q_y1 = it.y0, it.y1
        tops[i] = (q_top, q_y1)
    return tops


def _locate_question(rule: Rule, idx: BookIndex) -> None:
    ex = rule.extra
    ch = int(ex.get("chapter", 0))
    qno = str(ex.get("question_no", "")).strip()
    gkey = group_key(ex.get("label", ""))
    items = idx.exercise_items.get(ch)
    if not items:
        _mark_unlocated(rule, f"The exercise of chapter {ch} was not found in the book.")
        return

    candidate_qnos = [qno]
    if "." not in qno and ch:
        candidate_qnos.append(f"{ch}.{qno}")

    matches = [
        (i, it)
        for i, it in enumerate(items)
        if it.kind == "q" and it.qno in candidate_qnos and (gkey is None or it.group == gkey)
    ]
    if not matches:
        _mark_unlocated(rule, f"Question {qno} ({ex.get('label', '')}) was not found in the chapter {ch} exercise.")
        return

    tops = _compute_item_tops(idx, items)
    regs: list[Region] = []
    for i, it in matches:
        q_top, q_start_y1 = tops[i]
        if i + 1 < len(items):
            nxt_item = items[i + 1]
            nxt_y = tops[i + 1][0] if (i + 1) in tops else nxt_item.y0
            nxt_pos: Pos = (nxt_item.page, nxt_y)
        else:
            nxt_pos = idx.exercise_end[ch]

        if nxt_pos[0] == it.page and nxt_pos[1] > q_top + 0.012:
            q_start_y1 = min(q_start_y1, nxt_pos[1] - 0.002)

        reach = _extent_end(idx.pages, (it.page, q_top), q_start_y1, nxt_pos, idx=idx)
        for pg in sorted(reach):
            pg_bottom = idx.page_bottom_limit(pg)
            span_y0 = max(TOP, q_top - 0.002) if pg == it.page else TOP
            span_y1 = min(pg_bottom, reach[pg] + 0.002)
            if nxt_pos[0] == pg:
                span_y1 = min(span_y1, nxt_pos[1] - 0.002)

            span_lines = sorted(
                (
                    ln
                    for ln in idx.pages.get(pg, [])
                    if span_y0 <= ln.yc <= span_y1 and ln.x1 > ln.x0
                ),
                key=lambda ln: (ln.y0, ln.x0),
            )
            rows = _group_visual_rows(span_lines)

            has_option_after_first = any(
                any(ln.x0 > 0.18 and MCQ_OPTION_RE.match(ln.text) for ln in row)
                for row in rows[1:]
            )
            kept_rows: list[list[OcrLine]] = []
            if it.group == "multiple choice" or has_option_after_first:
                for idx_r, row in enumerate(rows):
                    if idx_r > 0 and any(ln.x0 > 0.18 and MCQ_OPTION_RE.match(ln.text) for ln in row):
                        break
                    kept_rows.append(row)
            else:
                kept_rows = rows

            if kept_rows:
                max_y1 = (nxt_pos[1] - 0.001) if nxt_pos[0] == pg else None
                regs.extend(_rows_to_regions(kept_rows, pg, pg_bottom, rule.target, max_y1=max_y1))
            elif span_y1 - span_y0 > 0.012:
                regs.append(Region(page=pg, x0=0.13, y0=span_y0, x1=0.88, y1=span_y1, label=rule.target))
    if not regs:
        _mark_unlocated(rule, "The question area could not be measured.")
        return
    rule.matched_regions = regs
    rule.matched_pages = _page_set(regs)

    partial = ex.get("partial_note", "")
    if len(matches) > 1:
        rule.confidence = "needs_review"
        rule.note = f"Question {qno} matched {len(matches)} places; check them."
    elif partial:
        rule.confidence = "needs_review"
        rule.note = f"Syllabus note: '{partial}'. Only part of this question may be excluded, so check it."
    else:
        rule.confidence = "confirmed"
        rule.note = f"Found {ex.get('label', '')} {qno} on book page {rule.matched_pages[0]}."
