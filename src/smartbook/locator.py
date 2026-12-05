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

HEADING_RE = re.compile(r"^\s*(\d{1,2})\.(\d{1,2}(?:\.\d{1,2})?)\s*[:.\-]?\s*([A-Za-z].{2,95})$")
HEADING_NUM_RE = re.compile(r"^\s*(\d{1,2})\.(\d{1,2}(?:\.\d{1,2})?)\s*$")
QNUM_RE = re.compile(r"^\s*(\d{1,2})\.(\d{1,2})\s*$")
MATH_QNUM_RE = re.compile(r"^\s*(\d{1,2})\.(?:\s|$)")
ROMAN_SUBPART_RE = re.compile(r"^\s*\(\s*([ivxl]{1,5})\s*\)", re.I)
NAMED_EX_RE = re.compile(r"^\s*ex[a-z]{4,7}\s*#?\s*(\d{1,2}\.\d{1,2})\s*$", re.I)
REVIEW_EX_RE = re.compile(r"^\s*review\s*ex[a-z]{4,7}\s*#?\s*(\d{1,2})\s*$", re.I)
BARE_REVIEW_EX_RE = re.compile(r"^\s*review\s*ex[a-z]{4,7}\s*$", re.I)
UNIT_BANNER_RE = re.compile(r"^\s*unit\s+(\d{1,2})\b", re.I)
BACK_MATTER_RE = re.compile(r"^\s*(?:answers|glossary|symbols)\s*$", re.I)
EXERCISE_RE = re.compile(r"^\s*exercise\s*$", re.I)
GROUP_RE = re.compile(r"^\s*([A-F])\s*[.)]\s*(.{4,80})$")
MCQ_OPTION_RE = re.compile(r"^\s*(?:\([a-dA-D]\)|[a-dA-D]\s*[.)])")
EXAMPLE_SOL_STOP_RE = re.compile(
    r"^\s*(?:solution|sol\.|answer|ans\.|given\s*(?:that|data)?|proof|to\s+find|formula|calculation)\b[:.\s]?",
    re.I,
)
BOTTOM_PAGENUM_RE = re.compile(r"^\d{1,3}$")
TOP_PAGENUM_RE = re.compile(r"^\(?(\d{1,3})\)?$")

TOP, BOTTOM = 0.06, 0.90  # usable page area (skips running header & bottom page number)
LEFT, RIGHT = 0.05, 0.95

Pos = tuple[int, float]  # (pdf page, y)


def _heading_key(no: str) -> tuple[int, ...]:
    return tuple(int(p) for p in no.split("."))


def _normalize_roman(tok: str) -> str:
    """Normalize common OCR slip ('l' -> 'i') inside lowercase Roman numerals."""
    t = tok.strip().lower().replace("l", "i")
    return t if re.fullmatch(r"[ivx]{1,5}", t) else ""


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
    sec: int | str
    title: str

    @property
    def no(self) -> str:
        s = str(self.sec)
        return s if "." in s else f"{self.chapter}.{s}"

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
    named_exercises: dict[str, tuple[Pos, Pos]] = field(default_factory=dict)
    named_exercise_items: dict[str, list[ExerciseItem]] = field(default_factory=dict)
    chapters: list[int] = field(default_factory=list)
    bottom_pagenum_y: dict[int, float] = field(default_factory=dict)
    top_header_y: dict[int, float] = field(default_factory=dict)
    body_start_page: int = 1
    front_matter_pages: set[int] = field(default_factory=set)
    unit_boundaries: list[tuple[int, Pos]] = field(default_factory=list)

    # ---- helpers -------------------------------------------------------
    def to_pdf(self, printed: int) -> int | None:
        return None if self.offset is None else printed + self.offset

    def is_front_matter(self, page: int) -> bool:
        return page < self.body_start_page or page in self.front_matter_pages

    def page_top_limit(self, page: int) -> float:
        """Return safe top y0 below any top printed page number / running header."""
        y_hdr = self.top_header_y.get(page)
        if y_hdr is not None:
            return max(TOP, min(0.20, y_hdr + 0.008))
        return TOP

    def heading(self, no: str) -> Heading | None:
        clean = re.sub(r"\s*\([^)]*\)", "", no).strip()
        return next((h for h in self.headings if h.no == clean), None)

    def chapter_first_heading(self, chapter: int) -> Heading | None:
        return next((h for h in self.headings if h.chapter == chapter), None)

    def boundary_after(self, h: Heading) -> Pos:
        """Where the section starting at `h` ends: next sibling/later heading or exercise."""
        h_parts = _heading_key(h.no)
        prefix = f"{h.no}."
        later = [
            x.pos
            for x in self.headings
            if x.pos > h.pos and (len(h_parts) >= 3 or not x.no.startswith(prefix))
        ]
        end = min(later) if later else (self.n_pages, BOTTOM)
        ex = self.exercise_start.get(h.chapter)
        if ex is not None and ex > h.pos and ex < end:
            end = ex
        for ex_start, _ex_end in self.named_exercises.values():
            if ex_start > h.pos and ex_start < end:
                end = ex_start
        for u_ch, upos in self.unit_boundaries:
            if (u_ch == 0 or u_ch > h.chapter) and upos > h.pos:
                if upos < end:
                    end = upos
                break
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
) -> tuple[int | None, float, dict[int, float], dict[int, float]]:
    """Find printed-page-number vs PDF-page offset checking both bottom and top center."""
    bot_diffs: list[int] = []
    footer_y: dict[int, float] = {}
    top_diffs: list[int] = []
    header_y: dict[int, float] = {}

    for pg, lines in pages.items():
        bot_cands = [
            ln for ln in lines
            if ln.y0 > 0.84 and 0.38 < ln.xc < 0.62 and BOTTOM_PAGENUM_RE.fullmatch(ln.text.strip())
        ]
        if bot_cands:
            best = max(bot_cands, key=lambda ln: ln.y0)
            bot_diffs.append(pg - int(best.text.strip()))
            footer_y[pg] = best.y0

        top_cands = [
            ln for ln in lines
            if 0.04 < ln.y0 < 0.16 and 0.38 < ln.xc < 0.62 and TOP_PAGENUM_RE.fullmatch(ln.text.strip())
        ]
        if top_cands:
            best_t = min(top_cands, key=lambda ln: ln.y0)
            m_t = TOP_PAGENUM_RE.fullmatch(best_t.text.strip())
            if m_t:
                pnum = int(m_t.group(1))
                if pnum >= 1:
                    top_diffs.append(pg - pnum)
                    band_bot = max(
                        (ln.y1 for ln in lines if ln.y0 < 0.16 and abs(ln.yc - best_t.yc) <= 0.020),
                        default=best_t.y1,
                    )
                    header_y[pg] = band_bot

    def _summarize(diffs: list[int]) -> tuple[int | None, int, float]:
        if not diffs:
            return None, 0, 0.0
        off, cnt = Counter(diffs).most_common(1)[0]
        return off, cnt, cnt / len(diffs)

    bot_off, bot_cnt, bot_conf = _summarize(bot_diffs)
    top_off, top_cnt, top_conf = _summarize(top_diffs)

    if top_cnt > bot_cnt or (top_cnt == bot_cnt and top_conf > bot_conf):
        # Top running headers on pages where OCR missed the top number still start above y=0.14
        if header_y:
            median_hdr = sorted(header_y.values())[len(header_y) // 2]
            for pg, lines in pages.items():
                if pg not in header_y and any(
                    ln.y0 < 0.135 and UNIT_BANNER_RE.match(ln.text.strip()) for ln in lines
                ):
                    header_y[pg] = median_hdr
        return top_off, top_conf, {}, header_y

    return bot_off, bot_conf, footer_y, {}


def _detect_front_matter(
    pages: dict[int, list[OcrLine]],
    n_pages: int,
    offset: int | None,
    offset_conf: float,
) -> tuple[int, set[int]]:
    """Identify cover / copyright / Table-of-Contents pages that must never be marked."""
    body_start = 1
    front_pages: set[int] = set()

    if offset is not None and offset >= 1 and offset_conf >= 0.7:
        body_start = min(n_pages + 1, offset + 1)

    for pg in range(1, min(10, n_pages) + 1):
        lines = pages.get(pg, [])
        if not lines:
            continue
        top_text = " ".join(ln.text.strip() for ln in lines if ln.y0 < 0.35).lower()
        has_toc = "table of contents" in top_text
        if not has_toc and "contents" in top_text:
            unit_hits = sum(
                1 for ln in lines if re.search(r"\b(?:unit|chapter)\b|\bauthors?\b|\bpage\s*no\b", ln.text, re.I)
            )
            has_toc = unit_hits >= 2
        if has_toc:
            front_pages.add(pg)
            # Mark preceding cover/copyright pages as front matter if they lack section headings
            for prev_pg in range(1, pg):
                prev_has_sec = any(HEADING_RE.match(ln.text) for ln in pages.get(prev_pg, []))
                if not prev_has_sec:
                    front_pages.add(prev_pg)
            if pg + 1 > body_start and not any(HEADING_RE.match(ln.text) for ln in pages.get(pg, [])):
                body_start = max(body_start, pg + 1)

    # Also mark standalone cover page 1 (when offset >= 1 and no section headings on page 1)
    if body_start >= 2 and 1 not in front_pages:
        p1_lines = pages.get(1, [])
        p1_has_sec = any(HEADING_RE.match(ln.text) for ln in p1_lines)
        p1_has_chapter = any(re.search(r"\bchapter\s+\d+|\bunit\s+\d+\b", ln.text, re.I) for ln in p1_lines)
        if not p1_has_sec and not p1_has_chapter:
            front_pages.add(1)

    return body_start, front_pages


def _clean_row_heading_title(row: list[OcrLine]) -> str:
    """Join title fragments of a split visual row while ignoring far-right diagram labels."""
    parts: list[str] = [row[1].text.strip()]
    prev_x1 = row[1].x1
    for ln in row[2:]:
        t = ln.text.strip()
        if not t:
            continue
        if len(t) <= 3 and ln.x0 - prev_x1 > 0.10:
            continue
        parts.append(t)
        prev_x1 = ln.x1
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


def _pick_headings(
    pages: dict[int, list[OcrLine]],
    skip_pages: set[int] | None = None,
    top_header_y: dict[int, float] | None = None,
    bottom_pagenum_y: dict[int, float] | None = None,
) -> list[Heading]:
    cands: dict[tuple[int, ...], list[Heading]] = {}
    skip = skip_pages or set()
    for pg, lines in pages.items():
        if pg in skip:
            continue
        top_lim = (top_header_y[pg] + 0.005) if (top_header_y and pg in top_header_y) else 0.03
        bot_lim = (bottom_pagenum_y[pg] - 0.005) if (bottom_pagenum_y and pg in bottom_pagenum_y) else 0.96
        body_lines = [ln for ln in lines if top_lim < ln.y0 < bot_lim]
        for row in _group_visual_rows(body_lines, y_tol=0.011):
            row.sort(key=lambda ln: ln.x0)
            first = row[0]
            if first.x0 > 0.30:
                continue
            m = HEADING_RE.match(first.text)
            if m:
                ch = int(m.group(1))
                sec_str = m.group(2)
                title = m.group(3).strip()
                hy0, hy1 = first.y0, first.y1
            else:
                mn = HEADING_NUM_RE.match(first.text)
                if not mn or first.x0 > 0.25 or len(row) < 2:
                    continue
                if row[1].x0 < first.x1 - 0.01 or row[1].x0 > 0.40:
                    continue
                ch = int(mn.group(1))
                sec_str = mn.group(2)
                title = _clean_row_heading_title(row)
                hy0 = min(ln.y0 for ln in row)
                hy1 = max(ln.y1 for ln in row)
            if ch == 0 or ch > 35:
                continue
            parts = _heading_key(f"{ch}.{sec_str}")
            if parts[1] == 0:
                continue
            if not title or "?" in title or "(a)" in title or len(title.split()) > 13 or not title[0].isupper():
                continue
            sec_val: int | str = parts[1] if len(parts) == 2 else f"{ch}.{sec_str}"
            cands.setdefault(parts, []).append(Heading(pg, hy0, hy1, ch, sec_val, title))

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


UNIT_COVER_WORD_RE = re.compile(r"^\s*(?:unit|chapter)\s*$", re.I)
UNIT_OR_CHAPTER_NUM_RE = re.compile(r"^\s*(?:unit|chapter)\s+(\d{1,2})\s*$", re.I)
SLO_BANNER_RE = re.compile(
    r"students['’]?\s+learning\s+outcomes|after\s+completing\s+this\s+(?:unit|chapter)",
    re.I,
)


def _find_unit_boundaries(
    pages: dict[int, list[OcrLine]],
    skip_pages: set[int],
    n_pages: int,
    top_header_y: dict[int, float] | None = None,
) -> list[tuple[int, Pos]]:
    """Locate '(unit_no, pos)' for Unit/Chapter cover headings and back-matter start.

    `unit_no == 0` marks a generic Unit/Chapter cover whose number dropped out of OCR
    (e.g. a circular badge graphic) or an SLO opener without a numbered heading above it.
    """
    bounds: list[tuple[int, Pos]] = []
    for pg in range(1, n_pages + 1):
        if pg in skip_pages:
            continue
        lines = pages.get(pg, [])
        if not lines:
            continue
        hdr_floor = max(
            0.135,
            (top_header_y[pg] + 0.006) if (top_header_y and pg in top_header_y) else 0.135,
        )
        matched = False
        for row in _group_visual_rows(
            [ln for ln in lines if hdr_floor <= ln.y0 <= 0.35],
            y_tol=0.012,
        ):
            row.sort(key=lambda ln: ln.x0)
            tokens = [ln for ln in row if ln.x0 < 0.65]
            if not tokens:
                continue
            txt = re.sub(r"\s+", " ", " ".join(ln.text.strip() for ln in tokens)).strip()
            row_y0 = min(ln.y0 for ln in row)
            mu = UNIT_OR_CHAPTER_NUM_RE.match(txt)
            if mu:
                bounds.append((int(mu.group(1)), (pg, row_y0)))
                matched = True
                break
            if BACK_MATTER_RE.match(txt):
                bounds.append((999, (pg, row_y0)))
                matched = True
                break
            if UNIT_COVER_WORD_RE.match(txt):
                row_ids = {id(ln) for ln in row}
                has_earlier_body = any(
                    hdr_floor <= ln.y0 < row_y0 - 0.005 and id(ln) not in row_ids
                    for ln in lines
                )
                if not has_earlier_body:
                    bounds.append((0, (pg, row_y0)))
                    matched = True
                    break
        if matched:
            continue

        # Fallback: Students' Learning Outcomes opener without a detected UNIT/CHAPTER header
        slo_lines = [
            ln for ln in lines
            if hdr_floor <= ln.y0 <= 0.42 and SLO_BANNER_RE.search(ln.text)
        ]
        if not slo_lines:
            continue
        slo_y0 = min(ln.y0 for ln in slo_lines)
        above_lines = [ln for ln in lines if hdr_floor <= ln.y0 < slo_y0 - 0.002]
        has_heading_or_ex_above = any(
            HEADING_RE.match(ln.text)
            or HEADING_NUM_RE.match(ln.text)
            or NAMED_EX_RE.match(ln.text.strip())
            or REVIEW_EX_RE.match(ln.text.strip())
            or BARE_REVIEW_EX_RE.match(ln.text.strip())
            or EXERCISE_RE.match(ln.text.strip())
            or is_exercise_title(ln.text)
            for ln in above_lines
        )
        if not has_heading_or_ex_above:
            first_y0 = min(
                (ln.y0 for ln in lines if ln.y0 >= hdr_floor),
                default=slo_y0,
            )
            bounds.append((0, (pg, first_y0)))
    return sorted(bounds, key=lambda x: x[1])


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
        top_cap = idx.page_top_limit(page) if idx is not None else TOP
        bottom_cap = idx.page_bottom_limit(page) if idx is not None else 0.93
        lines = sorted(
            (ln for ln in pages.get(page, []) if top_cap - 0.004 <= ln.y0 <= bottom_cap),
            key=lambda ln: ln.y0,
        )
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
            next_top = idx.page_top_limit(page) if idx is not None else TOP
            next_cap = idx.page_bottom_limit(page) if idx is not None else 0.93
            first = sorted(
                (ln for ln in pages.get(page, []) if next_top - 0.004 <= ln.y0 <= next_cap),
                key=lambda ln: ln.y0,
            )
            if not first or first[0].y0 > 0.25:
                return reach
        else:
            return reach


def _index_named_exercises(idx: BookIndex) -> None:
    """Detect numbered Math exercises ('EXERCISE 1.3', 'REVIEW EXERCISE 1') & their items."""
    unit_bounds = idx.unit_boundaries or _find_unit_boundaries(
        idx.pages, idx.front_matter_pages, idx.n_pages, top_header_y=idx.top_header_y
    )
    back_matter_pos: Pos = next(
        (upos for u_ch, upos in unit_bounds if u_ch >= 900),
        (idx.n_pages + 1, 0.0),
    )

    raw_starts: list[tuple[str, int, Pos]] = []
    seen_keys: set[str] = set()
    bare_candidates: list[tuple[str, Pos]] = []  # ("exercise" | "review", pos)
    for pg in range(1, idx.n_pages + 1):
        if idx.is_front_matter(pg) or pg >= back_matter_pos[0]:
            continue
        pg_top = idx.page_top_limit(pg) - 0.004
        pg_bot = idx.page_bottom_limit(pg)
        lines = [ln for ln in idx.pages.get(pg, []) if pg_top <= ln.y0 <= pg_bot]
        for row in _group_visual_rows(lines, y_tol=0.012):
            row.sort(key=lambda ln: ln.x0)
            banner_tokens = [ln for ln in row if 0.25 <= ln.x0 and ln.x1 <= 0.68]
            if not banner_tokens:
                continue
            txt = re.sub(r"\s+", " ", " ".join(ln.text.strip() for ln in banner_tokens)).strip()
            pos = (pg, min(ln.y0 for ln in banner_tokens))
            m_ex = NAMED_EX_RE.match(txt)
            if m_ex:
                key = m_ex.group(1)
                if key not in seen_keys:
                    seen_keys.add(key)
                    ch = int(key.split(".")[0])
                    raw_starts.append((key, ch, pos))
                continue
            m_rev = REVIEW_EX_RE.match(txt)
            if m_rev:
                ch = int(m_rev.group(1))
                key = f"review {ch}"
                if key not in seen_keys:
                    seen_keys.add(key)
                    raw_starts.append((key, ch, pos))
                continue
            if BARE_REVIEW_EX_RE.match(txt):
                bare_candidates.append(("review", pos))
            elif EXERCISE_RE.match(txt) or is_exercise_title(txt):
                bare_candidates.append(("exercise", pos))

    if not raw_starts:
        return

    raw_starts.sort(key=lambda item: item[2])
    # Infer missing white-on-red numbers on bare EXERCISE / REVIEWEXERCISE banners in numbered books
    if bare_candidates:
        unit_covers = [(u_ch, upos) for u_ch, upos in unit_bounds if 0 < u_ch < 900]
        for bkind, bpos in bare_candidates:
            prior_h = [h for h in idx.headings if h.pos < bpos]
            prior_u = [(u_ch, upos) for u_ch, upos in unit_covers if upos < bpos]
            prior_named = [item for item in raw_starts if item[2] < bpos]
            cand_ch = 0
            if prior_named:
                cand_ch = prior_named[-1][1]
            if prior_h and (not prior_named or prior_h[-1].pos > prior_named[-1][2]):
                cand_ch = prior_h[-1].chapter
            if prior_u and prior_u[-1][1] > (prior_h[-1].pos if prior_h else (0, 0.0)):
                cand_ch = prior_u[-1][0]
            if cand_ch <= 0:
                continue
            if bkind == "review":
                key = f"review {cand_ch}"
                if key not in seen_keys:
                    seen_keys.add(key)
                    raw_starts.append((key, cand_ch, bpos))
            else:
                same_ch_nums = [
                    int(k.split(".")[1])
                    for k, c, p in raw_starts
                    if c == cand_ch and "." in k and p < bpos
                ]
                next_sub = (max(same_ch_nums) + 1) if same_ch_nums else 1
                key = f"{cand_ch}.{next_sub}"
                if key not in seen_keys:
                    seen_keys.add(key)
                    raw_starts.append((key, cand_ch, bpos))

    raw_starts.sort(key=lambda item: item[2])
    heading_positions = [h.pos for h in idx.headings]

    for i, (ex_key, ch, start_pos) in enumerate(raw_starts):
        cands: list[Pos] = []
        if i + 1 < len(raw_starts):
            cands.append(raw_starts[i + 1][2])
        for hp in heading_positions:
            if hp > start_pos:
                cands.append(hp)
                break
        for u_ch, upos in unit_bounds:
            if (u_ch == 0 or u_ch > ch) and upos > start_pos:
                cands.append(upos)
                break
        end_pos: Pos = min(cands) if cands else (idx.n_pages, BOTTOM)
        idx.named_exercises[ex_key] = (start_pos, end_pos)

        items: list[ExerciseItem] = []
        last_q = 0
        seen_q: set[int] = set()
        for pg in range(start_pos[0], end_pos[0] + 1):
            pg_top = idx.page_top_limit(pg) - 0.004
            pg_bot = idx.page_bottom_limit(pg)
            for ln in sorted(idx.pages.get(pg, []), key=lambda x: x.y0):
                pos = (pg, ln.y0)
                if pos <= start_pos or pos >= end_pos:
                    continue
                if ln.y0 < pg_top or ln.y0 > pg_bot or ln.x0 > 0.21:
                    continue
                mq = MATH_QNUM_RE.match(ln.text)
                if not mq:
                    continue
                qnum = int(mq.group(1))
                if not (1 <= qnum <= 40) or qnum in seen_q or qnum < last_q:
                    continue
                # Reject equations/fractions like "2x + 3" or "3.5"
                if re.match(r"^\s*\d{1,2}\.\d", ln.text):
                    continue
                seen_q.add(qnum)
                last_q = qnum
                items.append(ExerciseItem(pg, ln.y0, ln.y1, "q", "math", str(qnum)))
        items.sort(key=lambda it: (it.page, it.y0))
        idx.named_exercise_items[ex_key] = items


def build_index(pages: dict[int, list[OcrLine]]) -> BookIndex:
    """Analyse OCR'd book pages: page offset, front matter, headings, exercises."""
    n_pages = max(pages) if pages else 0
    idx = BookIndex(n_pages=n_pages, pages=pages)
    (
        idx.offset,
        idx.offset_confidence,
        idx.bottom_pagenum_y,
        idx.top_header_y,
    ) = _detect_offset_and_footers(pages)
    idx.body_start_page, idx.front_matter_pages = _detect_front_matter(
        pages, n_pages, idx.offset, idx.offset_confidence
    )
    skip_pages = idx.front_matter_pages | set(range(1, idx.body_start_page))
    idx.headings = _pick_headings(
        pages,
        skip_pages=skip_pages,
        top_header_y=idx.top_header_y,
        bottom_pagenum_y=idx.bottom_pagenum_y,
    )
    idx.unit_boundaries = _find_unit_boundaries(
        pages, skip_pages, n_pages, top_header_y=idx.top_header_y
    )

    # Numbered Math exercises ('EXERCISE 1.3', 'REVIEW EXERCISE 1')
    _index_named_exercises(idx)

    # Bare "EXERCISE" titles -> Physics/Science chapter (last preceding heading's chapter)
    ex_positions: list[Pos] = []
    for pg, lines in pages.items():
        if idx.is_front_matter(pg):
            continue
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

    # Exercise items per chapter (Physics-style dotted Qs)
    for ch, start in idx.exercise_start.items():
        nxt_bounds = [h.pos for h in idx.headings if h.chapter > ch] + [
            upos
            for u_ch, upos in idx.unit_boundaries
            if (u_ch == 0 or u_ch > ch) and upos > start
        ]
        nxt = min(nxt_bounds) if nxt_bounds else (idx.n_pages, 1.0)
        items: list[ExerciseItem] = []
        cur_group = ""
        for pg in range(start[0], nxt[0] + 1):
            pg_top = idx.page_top_limit(pg) - 0.004
            pg_cap = idx.page_bottom_limit(pg)
            for ln in sorted(pages.get(pg, []), key=lambda l: l.y0):
                pos = (pg, ln.y0)
                if pos <= start or pos >= nxt or ln.y0 < pg_top or ln.y0 > pg_cap:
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

    ch_set = {h.chapter for h in idx.headings}
    for ex_key in idx.named_exercises:
        m_ch = re.search(r"(\d{1,2})", ex_key)
        if m_ch:
            ch_set.add(int(m_ch.group(1)))
    idx.chapters = sorted(ch_set)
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
    top_floor = max(0.10, idx.page_top_limit(page) - 0.004)
    return [
        ln
        for ln in idx.pages.get(page, [])
        if ln.y0 >= top_floor and ln.yc <= end_y - 0.006 and ln.y1 <= end_y + 0.003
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
    if end[0] > start[0] and end[1] < 0.24:
        above = _above_body_lines(idx, end[0], end[1])
        if (idx is None and end[1] < 0.2) or (idx is not None and not above):
            prev_pg = end[0] - 1
            prev_bot = idx.page_bottom_limit(prev_pg) if idx is not None else BOTTOM
            end = (prev_pg, prev_bot + 0.005)
    for pg in range(start[0], end[0] + 1):
        pg_top = idx.page_top_limit(pg) if idx is not None else TOP
        pg_bottom = idx.page_bottom_limit(pg) if idx is not None else BOTTOM
        above_on_end = _above_body_lines(idx, pg, end[1]) if (pg == end[0] and end[0] > start[0]) else []
        if pg == start[0]:
            y0 = max(pg_top, start[1] - pad)
        elif pg == end[0] and end[1] < 0.28 and above_on_end:
            y0 = max(pg_top, min(ln.y0 for ln in above_on_end) - 0.005)
        else:
            y0 = pg_top
        y1 = min(pg_bottom, max(pg_top, end[1] - 0.005)) if pg == end[0] else pg_bottom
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
    max_x0: float = 0.6,
) -> tuple[Pos, float, float, float] | None:
    """Best matching line `(pos, y1, score, x0)` on given non-front-matter pages."""
    best: tuple[Pos, float, float, float] | None = None
    for pg in pdf_pages:
        if idx.is_front_matter(pg):
            continue
        pg_top = idx.page_top_limit(pg) - 0.004
        pg_cap = idx.page_bottom_limit(pg)
        for ln in idx.pages.get(pg, []):
            if ln.y0 < pg_top or ln.y0 > pg_cap or ln.x0 > max_x0:
                continue
            if pattern is not None:
                score = 100.0 if pattern.search(ln.text) else 0.0
            else:
                score = fuzz.partial_ratio(text.lower(), ln.text.lower()) if len(ln.text) >= 4 else 0.0
                # Prefer lines of similar length (avoids matching a long paragraph OR a 1-word label like 'Solution').
                if len(ln.text) > len(text) * 2.2 + 8:
                    score *= 0.6
                elif len(text) >= 12 and len(ln.text) < len(text) * 0.45:
                    score *= (len(ln.text) / len(text))
            if score >= min_score and (best is None or score > best[2]):
                best = ((pg, ln.y0), ln.y1, score, ln.x0)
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
        elif scope == "exercise" and not rule.matched_pages and (
            rule.extra.get("exercise_no") or rule.extra.get("chapter")
        ):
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
        elif rule.extra.get("kind") != "challenge" and not rule.extra.get("section_no"):
            pre_pos = _pre_scan_topic_start(rule, idx)
            if pre_pos is not None:
                sibling_starts.append(pre_pos)

    # Pass 2: locate regular topics and challenges clamped against headings and sibling items.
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
    """Find the chapter cover page (prefer 'CHAPTER N' or 'UNIT N' cover before first heading)."""
    first_h = idx.chapter_first_heading(ch)
    if first_h is None:
        for pg in range(1, idx.n_pages + 1):
            if idx.is_front_matter(pg):
                continue
            top_texts = [ln.text.strip() for ln in idx.pages.get(pg, []) if ln.y0 < 0.4]
            joined = " ".join(top_texts)
            if re.search(rf"\b(?:chapter|unit)\b.*\b{ch}\b|\b{ch}\b.*\b(?:chapter|unit)\b", joined, re.I):
                return pg, False
        return 0, False

    cover_page = first_h.page
    for pg in range(max(1, first_h.page - 3), first_h.page + 1):
        if pg in idx.front_matter_pages:
            continue
        top_texts = [ln.text.strip() for ln in idx.pages.get(pg, []) if 0.13 < ln.y0 < 0.35 or (not idx.top_header_y and ln.y0 < 0.35)]
        joined = " ".join(top_texts)
        if re.search(rf"\b(?:chapter|unit)\b.*\b{ch}\b|\b{ch}\b.*\b(?:chapter|unit)\b", joined, re.I):
            cover_page = pg
            break
        if any(
            upos[0] == pg
            and (
                u_ch == ch
                or (u_ch == 0 and not any(h.page == pg and h.chapter < ch for h in idx.headings))
            )
            for u_ch, upos in idx.unit_boundaries
        ):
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
    ex_no = str(rule.extra.get("exercise_no", "")).strip().lower()
    if ex_no:
        bounds = idx.named_exercises.get(ex_no)
        if bounds is None:
            _mark_unlocated(rule, f"{rule.target or f'Exercise {ex_no}'} was not found in the book.")
            return
        start, end = bounds
        regs = regions_between(start, end, label=rule.target, idx=idx)
        if not regs:
            _mark_unlocated(rule, f"Area for {rule.target or f'Exercise {ex_no}'} could not be measured.")
            return
        rule.matched_regions = regs
        rule.matched_pages = _page_set(regs)
        printed = list(rule.extra.get("printed_pages", []))
        book_printed = sorted(p - idx.offset for p in rule.matched_pages) if idx.offset is not None else []
        if printed and idx.offset is not None and idx.offset_confidence >= 0.8:
            if book_printed == sorted(printed) or (set(printed) <= set(book_printed) and len(book_printed) - len(printed) <= 1):
                rule.confidence = "confirmed"
                rule.note = f"Found {rule.target} on book pages {', '.join(map(str, rule.matched_pages))} (matches printed {', '.join(map(str, printed))})."
            else:
                rule.confidence = "needs_review"
                rule.note = (
                    f"Syllabus says pages {', '.join(map(str, printed))} "
                    f"but exercise spans printed pages {', '.join(map(str, book_printed))}."
                )
        else:
            rule.confidence = "confirmed"
            rule.note = f"Found {rule.target} on book pages {', '.join(map(str, rule.matched_pages))}."
        return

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
        valid = sorted({p for p in mapped if p is not None and not idx.is_front_matter(p) and 1 <= p <= idx.n_pages})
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
        valid = sorted({p for p in printed if not idx.is_front_matter(p) and 1 <= p <= idx.n_pages})
        if not valid:
            _mark_unlocated(rule, f"Pages {printed[0]}-{printed[-1]} are out of bounds (book has {idx.n_pages} pages).")
            return
        rule.matched_pages = valid
        rule.confidence = "needs_review"
        rule.note = (
            "Printed page numbers could not be auto-detected; mapped 1:1 to PDF pages "
            f"{valid[0]}-{valid[-1]} — please verify."
        )


def _body_pages(idx: BookIndex) -> list[int]:
    return [pg for pg in sorted(idx.pages) if not idx.is_front_matter(pg)]


def _topic_search_pages(ex: dict, idx: BookIndex, pdf_pages: list[int]) -> list[int]:
    """Candidate non-front-matter PDF pages to search for an example or unnumbered topic."""
    search = sorted(
        {
            p + d
            for p in pdf_pages
            for d in (0, -1, 1)
            if 1 <= p + d <= idx.n_pages and not idx.is_front_matter(p + d)
        },
        key=lambda p: (p not in pdf_pages, p),
    )
    if search or not ex.get("chapter"):
        return search
    ch = int(ex["chapter"])
    first_h = idx.chapter_first_heading(ch)
    if first_h:
        ex_pos = idx.exercise_start.get(ch)
        end_pg = ex_pos[0] if ex_pos else idx.n_pages
        return [p for p in range(first_h.page, end_pg + 1) if not idx.is_front_matter(p)]
    start_pg, _ = _find_chapter_start_page(ch, idx)
    if start_pg > 0:
        nxt_chs = [c for c in idx.chapters if c > ch]
        end_pg = idx.n_pages
        if nxt_chs:
            nxt_pg, _ = _find_chapter_start_page(nxt_chs[0], idx)
            if nxt_pg > start_pg:
                end_pg = nxt_pg - 1
        return [p for p in range(start_pg, end_pg + 1) if not idx.is_front_matter(p)]
    return []


def _match_heading_by_title(
    ex: dict,
    title: str,
    idx: BookIndex,
    pdf_pages: list[int] | None = None,
) -> tuple[Heading, float, float] | None:
    """Fuzzy-match an unnumbered typed topic title against indexed numbered headings."""
    ch_filter = ex.get("chapter")
    clean_title = re.sub(r"[^a-z ]", "", title.lower()).strip()
    if not clean_title:
        return None
    candidates = [h for h in idx.headings if (ch_filter is None or h.chapter == ch_filter)]
    if pdf_pages:
        near = {p + d for p in pdf_pages for d in (-1, 0, 1)}
        candidates = [h for h in candidates if h.page in near]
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
    printed = list(ex.get("printed_pages", []))
    pdf_pages = [p for p in (idx.to_pdf(x) for x in printed) if p and not idx.is_front_matter(p) and 1 <= p <= idx.n_pages]
    h_match = _match_heading_by_title(ex, title, idx, pdf_pages=pdf_pages or None)
    if h_match is not None:
        return h_match[0].pos
    ch_pages = _topic_search_pages(ex, idx, pdf_pages)
    found = _find_line(idx, ch_pages or _body_pages(idx), text=title, min_score=85)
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
        found = _find_line(idx, ch_pages or _body_pages(idx), text=title, min_score=85)
        return (found[0], found[1], 1) if found else ((0, 0.0), 0.0, 0)

    sec_pat = re.escape(sec_no).replace(r"\.", r"[.,]")
    anchor_re = re.compile(rf"^\s*(?:example|activity|experiment)\s*[:.\-]?\s*{sec_pat}(?!\d)", re.I)
    inline_re = re.compile(rf"\b(?:example|activity|experiment)\s*[:.\-]?\s*{sec_pat}(?!\d)", re.I)

    def _collect(pages_list: list[int], pat: re.Pattern) -> list[tuple[Pos, float]]:
        hits: list[tuple[Pos, float]] = []
        for pg in pages_list:
            if idx.is_front_matter(pg):
                continue
            pg_top = idx.page_top_limit(pg) - 0.004
            pg_cap = idx.page_bottom_limit(pg)
            for ln in idx.pages.get(pg, []):
                if pg_top <= ln.y0 <= pg_cap and ln.x0 <= 0.6 and pat.search(ln.text):
                    hits.append(((pg, ln.y0), ln.y1))
        hits.sort(key=lambda item: (item[0][0] not in pdf_pages, item[0][0], item[0][1]))
        return hits

    all_pages = _body_pages(idx)
    all_anchors = _collect(all_pages, anchor_re)
    anchor_count = len(all_anchors)
    hits = _collect(ch_pages, anchor_re) if ch_pages else []
    if not hits and ch_pages:
        hits = _collect(ch_pages, inline_re)

    # Maths OCR often drops white-on-red Example digits inside pills (e.g. 'Example' instead of 'Example 12')
    if not hits and sec_no.isdigit() and pdf_pages:
        bare_re = re.compile(r"^\s*example\s*$", re.I)
        bare_hits = _collect(pdf_pages, bare_re)
        if len(bare_hits) == 1:
            return bare_hits[0][0], bare_hits[0][1], 1
        if bare_hits:
            n_val = int(sec_no)
            next_hits = _collect(pdf_pages, re.compile(rf"^\s*example\s*{n_val + 1}(?!\d)", re.I))
            prev_hits = _collect(pdf_pages, re.compile(rf"^\s*example\s*{n_val - 1}(?!\d)", re.I)) if n_val > 1 else []
            if next_hits:
                above = [h for h in bare_hits if h[0] < next_hits[0][0]]
                if above:
                    return above[-1][0], above[-1][1], 1
            if prev_hits:
                below = [h for h in bare_hits if h[0] > prev_hits[0][0]]
                if below:
                    return below[0][0], below[0][1], 1
            return bare_hits[0][0], bare_hits[0][1], len(bare_hits)

    # Only fall back to other chapters when sec_no is chapter-qualified (e.g. '14.3'), never for single digits
    if not hits and not sec_no.isdigit():
        hits = all_anchors or _collect(all_pages, inline_re)

    if not hits:
        return (0, 0.0), 0.0, 0
    return hits[0][0], hits[0][1], anchor_count or len(hits)


def _locate_example(rule: Rule, idx: BookIndex) -> Pos | None:
    """Cut only the statement lines of an Example/Activity/Experiment before `Solution:`."""
    ex = rule.extra
    printed = list(ex.get("printed_pages", []))
    pdf_pages = [p for p in (idx.to_pdf(x) for x in printed) if p and not idx.is_front_matter(p) and 1 <= p <= idx.n_pages]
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
    later_bounds += [s for s, _e in idx.named_exercises.values() if s[0] > ex_pg or (s[0] == ex_pg and s[1] > ex_y0 + 0.008)]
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


def _locate_challenge(rule: Rule, idx: BookIndex, pdf_pages: list[int]) -> None:
    """Locate a 'Challenge!' sidebar or callout block without crossing out sibling columns."""
    ex = rule.extra
    ch_pages = _topic_search_pages(ex, idx, pdf_pages)
    found = _find_line(
        idx,
        ch_pages or _body_pages(idx),
        pattern=re.compile(r"^\s*challenge\b", re.I),
        max_x0=0.85,
    )
    if not found:
        _mark_unlocated(rule, f"Could not find '{rule.target or 'Challenge'}' in the book.")
        return
    pos, y1, _score, x0 = found
    pg, y0 = pos
    pg_bottom = idx.page_bottom_limit(pg)
    min_x_col = (x0 - 0.06) if x0 >= 0.40 else 0.05
    col_lines = sorted(
        (
            ln
            for ln in idx.pages.get(pg, [])
            if y0 - 0.004 <= ln.y0 <= pg_bottom and ln.x0 >= min_x_col
        ),
        key=lambda ln: ln.y0,
    )
    box_lines: list[OcrLine] = []
    last_y1 = y1
    for ln in col_lines:
        if box_lines and ln.y0 - last_y1 > 0.032:
            break
        box_lines.append(ln)
        last_y1 = max(last_y1, ln.y1)
    if not box_lines:
        _mark_unlocated(rule, "Challenge box bounds could not be measured.")
        return
    reg = Region(
        page=pg,
        x0=max(LEFT, min(ln.x0 for ln in box_lines) - 0.01),
        y0=max(idx.page_top_limit(pg), min(ln.y0 for ln in box_lines) - 0.005),
        x1=min(RIGHT, max(ln.x1 for ln in box_lines) + 0.01),
        y1=min(pg_bottom, max(ln.y1 for ln in box_lines) + 0.005),
        label=rule.target,
    )
    rule.matched_regions = [reg]
    rule.matched_pages = [pg]
    book_printed = (pg - idx.offset) if idx.offset is not None else None
    printed = list(ex.get("printed_pages", []))
    if printed and book_printed is not None and book_printed in printed and idx.offset_confidence >= 0.8:
        rule.confidence = "confirmed"
        rule.note = f"Found Challenge box on book page {pg} (printed page {book_printed})."
    elif not printed:
        rule.confidence = "confirmed"
        rule.note = f"Found Challenge box on book page {pg}."
    else:
        rule.confidence = "needs_review"
        rule.note = f"Found Challenge box on book page {pg}; please verify printed page."


def _locate_topic(rule: Rule, idx: BookIndex, sibling_starts: list[Pos] | None = None) -> None:
    ex = rule.extra
    kind = ex.get("kind", "section")
    if kind == "example":
        _locate_example(rule, idx)
        return
    printed = list(ex.get("printed_pages", []))
    pdf_pages = [p for p in (idx.to_pdf(x) for x in printed) if p and not idx.is_front_matter(p) and 1 <= p <= idx.n_pages]
    if kind == "challenge":
        _locate_challenge(rule, idx, pdf_pages)
        return

    sec_no = str(ex.get("section_no", "")).strip()
    sec_end = str(ex.get("section_end", "")).strip()
    title = str(ex.get("title", "")).strip()
    notes: list[str] = []
    start: Pos | None = None
    end: Pos | None = None
    heading_matched = False

    if kind == "section" and sec_no and sec_end:
        h_s = idx.heading(sec_no)
        h_e = idx.heading(sec_end)
        if h_s and h_e and h_e.pos >= h_s.pos:
            start = h_s.pos
            end = idx.boundary_after(h_e)
            heading_matched = True

    if start is None and kind == "section" and sec_no:
        h = idx.heading(sec_no)
        if h:
            # If the syllabus excludes a sub-part (e.g. 2.1.1(d) or 5.3 Type (ii)) starting on a later page,
            # try anchoring on that sub-heading on pdf_pages[0] instead of crossing out earlier parts!
            used_sub = False
            if pdf_pages and h.page < pdf_pages[0] and title:
                sub_phrase = re.split(r"[,;—]", title)[0].strip()
                sub_hit = _find_line(idx, [pdf_pages[0]], text=sub_phrase, min_score=80, max_x0=0.45)
                if sub_hit:
                    start = sub_hit[0]
                    limit: Pos = (max(pdf_pages), idx.page_bottom_limit(max(pdf_pages)))
                    h_bound = idx.boundary_after(h)
                    end = min(h_bound, limit) if h_bound > start else limit
                    heading_matched = True
                    used_sub = True
            if not used_sub:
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

    # Unnumbered topic without section_no (e.g. typed "Exclude Evaporation") -> match headings first
    if start is None and not sec_no and title and kind == "section":
        h_match = _match_heading_by_title(ex, title, idx, pdf_pages=pdf_pages or None)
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
        strict_hit = _find_line(idx, pdf_pages, text=title, min_score=84) if (pdf_pages and title) else None
        if not strict_hit and ex.get("included_examples") and pdf_pages:
            ex_first = str(ex["included_examples"][0])
            pos_ex, y1_ex, _cnt = _find_example_anchor(ex_first, "", pdf_pages, pdf_pages, idx)
            if pos_ex[0] != 0:
                strict_hit = (pos_ex, y1_ex, 92.0, 0.16)
        ch_pages = _topic_search_pages(ex, idx, pdf_pages)
        found = strict_hit or (_find_line(idx, ch_pages or _body_pages(idx), text=title, min_score=84) if title else None)
        if not found and ex.get("included_examples") and ch_pages:
            ex_first = str(ex["included_examples"][0])
            pos_ex, y1_ex, _cnt = _find_example_anchor(ex_first, "", ch_pages, pdf_pages, idx)
            if pos_ex[0] != 0:
                found = (pos_ex, y1_ex, 92.0, 0.16)
        if found:
            start, _y1, match_score, _x0 = found
            limit = (max(pdf_pages), idx.page_bottom_limit(max(pdf_pages))) if pdf_pages else (
                start[0],
                idx.page_bottom_limit(start[0]),
            )
            later = (
                [h.pos for h in idx.headings if h.pos > start]
                + [p for p in idx.exercise_start.values() if p > start]
                + [s for s, _e in idx.named_exercises.values() if s > start]
                + [upos for _u, upos in idx.unit_boundaries if upos > start]
            )
            end = min([limit] + later) if later else limit
            if end <= start:
                end = (start[0], idx.page_bottom_limit(start[0]))
            if pdf_pages and start[0] == pdf_pages[0] and match_score >= 85:
                heading_matched = True
            else:
                notes.append(
                    f"Start of '{title}' found by text search (page {start[0]}); its end is estimated from surrounding headings."
                )
        else:
            if sec_no:
                notes.insert(0, f"Heading {sec_no} was not found in the book by OCR.")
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

    # Cap overly long topic estimates cleanly using printed_pages when OCR headings are sparse
    if printed and end is not None and idx.offset is not None and idx.offset_confidence >= 0.8 and pdf_pages:
        max_allowed_pg = min(idx.n_pages, max(pdf_pages))
        if end[0] > max_allowed_pg + 1 and start[0] <= max_allowed_pg:
            end = (max_allowed_pg, idx.page_bottom_limit(max_allowed_pg))

    regs = regions_between(start, end, label=rule.target, idx=idx)
    if not regs:
        _mark_unlocated(rule, "The matched area was empty.")
        return
    rule.matched_regions = regs
    rule.matched_pages = _page_set(regs)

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
        slack_above = 0.003 if it.group in ("multiple choice", "math") else 0.012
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


def _slice_roman_subparts(
    idx: BookIndex,
    start_pos: Pos,
    nxt_pos: Pos,
    wanted_subparts: list[str],
    label: str,
) -> tuple[list[Region], list[str]]:
    """Locate Roman sub-parts `(i)`, `(ii)` inside a Math question (vertical list OR multi-column grid)."""
    want_set = {_normalize_roman(s) for s in wanted_subparts if _normalize_roman(s)}
    tags: list[tuple[int, OcrLine, str]] = []
    all_lines_by_pg: dict[int, list[OcrLine]] = {}

    for pg in range(start_pos[0], nxt_pos[0] + 1):
        if idx.is_front_matter(pg):
            continue
        pg_top = idx.page_top_limit(pg) - 0.004
        pg_bot = idx.page_bottom_limit(pg)
        span_y0 = max(pg_top, start_pos[1] - 0.004) if pg == start_pos[0] else pg_top
        span_y1 = min(pg_bot, nxt_pos[1] - 0.004) if pg == nxt_pos[0] else pg_bot
        if span_y1 <= span_y0:
            continue
        pg_lines = [
            ln for ln in idx.pages.get(pg, [])
            if span_y0 <= ln.yc <= span_y1 and ln.x1 > ln.x0
        ]
        all_lines_by_pg[pg] = pg_lines
        for ln in pg_lines:
            if ln.x0 < 0.14:
                continue
            m = ROMAN_SUBPART_RE.match(ln.text)
            if m:
                rom = _normalize_roman(m.group(1))
                if rom:
                    tags.append((pg, ln, rom))

    if not tags:
        return [], sorted(want_set)

    multi_col = sum(1 for _pg, ln, _rom in tags if ln.x0 >= 0.36) >= 2
    regs: list[Region] = []
    matched_roms: set[str] = set()

    if not multi_col:
        # Vertical Roman sub-parts (e.g. Review Exercise MCQs Q # 1 (vii, viii))
        tags.sort(key=lambda t: (t[0], t[1].y0))
        for idx_t, (pg, ln, rom) in enumerate(tags):
            if rom not in want_set:
                continue
            matched_roms.add(rom)
            pg_bot = idx.page_bottom_limit(pg)
            end_y = pg_bot
            if idx_t + 1 < len(tags) and tags[idx_t + 1][0] == pg:
                end_y = min(end_y, tags[idx_t + 1][1].y0 - 0.003)
            elif nxt_pos[0] == pg:
                end_y = min(end_y, nxt_pos[1] - 0.003)
            sub_lines = [l for l in all_lines_by_pg.get(pg, []) if ln.y0 - 0.005 <= l.yc <= end_y]
            rows = _group_visual_rows(sub_lines)
            is_mcq = any(MCQ_OPTION_RE.match(l.text) for row in rows[1:] for l in row if l.x0 > 0.18)
            kept: list[list[OcrLine]] = []
            for r_i, row in enumerate(rows):
                if is_mcq and r_i > 0 and any(MCQ_OPTION_RE.match(l.text) for l in row if l.x0 > 0.18):
                    break
                kept.append(row)
            if kept:
                regs.extend(_rows_to_regions(kept, pg, pg_bot, label, max_y1=end_y))
    else:
        # Multi-column grid of sub-parts (e.g. Exercise 5.4 Q # 1 (iv to xii))
        for pg in sorted(all_lines_by_pg):
            pg_tags = sorted((t for t in tags if t[0] == pg), key=lambda t: (t[1].y0, t[1].x0))
            if not pg_tags:
                continue
            pg_bot = idx.page_bottom_limit(pg)
            pg_top = idx.page_top_limit(pg)
            tag_rows: list[list[tuple[OcrLine, str]]] = []
            for _p, ln, rom in pg_tags:
                if tag_rows:
                    avg_yc = sum(item[0].yc for item in tag_rows[-1]) / len(tag_rows[-1])
                    if abs(ln.yc - avg_yc) <= 0.022:
                        tag_rows[-1].append((ln, rom))
                        continue
                tag_rows.append([(ln, rom)])

            for r_idx, t_row in enumerate(tag_rows):
                t_row.sort(key=lambda item: item[0].x0)
                band_y0 = max(pg_top, min(item[0].y0 for item in t_row) - 0.012)
                if r_idx + 1 < len(tag_rows):
                    next_y0 = min(item[0].y0 for item in tag_rows[r_idx + 1])
                    band_y1 = min(pg_bot, next_y0 - 0.006)
                elif nxt_pos[0] == pg:
                    band_y1 = min(pg_bot, nxt_pos[1] - 0.005)
                else:
                    band_y1 = pg_bot
                if band_y1 <= band_y0:
                    continue

                for c_idx, (ln, rom) in enumerate(t_row):
                    if rom not in want_set:
                        continue
                    matched_roms.add(rom)
                    col_x0 = max(LEFT, ln.x0 - 0.008)
                    col_x1 = (
                        t_row[c_idx + 1][0].x0 - 0.012
                        if c_idx + 1 < len(t_row)
                        else min(RIGHT, 0.85)
                    )
                    cell_lines = [
                        l for l in all_lines_by_pg[pg]
                        if band_y0 <= l.yc <= band_y1 and l.x0 >= col_x0 - 0.005 and l.x0 < col_x1
                    ]
                    if cell_lines:
                        cy0 = max(pg_top, min(l.y0 for l in cell_lines) - 0.003)
                        cy1 = min(band_y1, max(l.y1 for l in cell_lines) + 0.003)
                        cx1 = min(RIGHT, max(l.x1 for l in cell_lines) + 0.008)
                    else:
                        cy0, cy1, cx1 = max(pg_top, ln.y0), min(band_y1, ln.y1 + 0.01), max(col_x0 + 0.12, ln.x1 + 0.08)
                    if cy1 - cy0 >= 0.008 and cx1 - col_x0 >= 0.03:
                        regs.append(Region(page=pg, x0=col_x0, y0=cy0, x1=cx1, y1=cy1, label=label))

    missing = [s for s in wanted_subparts if _normalize_roman(s) not in matched_roms]
    return regs, missing


def _locate_named_exercise_question(rule: Rule, idx: BookIndex) -> None:
    ex = rule.extra
    ex_no = str(ex.get("exercise_no", "")).strip().lower()
    qno = str(ex.get("question_no", "")).strip()
    subparts = [str(s) for s in ex.get("subparts", []) if str(s).strip()]

    bounds = idx.named_exercises.get(ex_no)
    items = idx.named_exercise_items.get(ex_no)
    if bounds is None or not items:
        _mark_unlocated(rule, f"{ex.get('label', f'Exercise {ex_no}')} was not found in the book.")
        return

    matches = [(i, it) for i, it in enumerate(items) if it.kind == "q" and it.qno == qno]
    if not matches:
        _mark_unlocated(rule, f"Question {qno} was not found in {ex.get('label', f'Exercise {ex_no}')}.")
        return

    i, it = matches[0]
    ex_end = bounds[1]
    tops = _compute_item_tops(idx, items)
    q_top = tops[i][0]
    start_pos: Pos = (it.page, q_top)
    if i + 1 < len(items):
        nxt_item = items[i + 1]
        nxt_y = tops[i + 1][0] if (i + 1) in tops else nxt_item.y0
        nxt_pos: Pos = (nxt_item.page, nxt_y)
    else:
        nxt_pos = ex_end

    regs: list[Region] = []
    missing_subs: list[str] = []
    if subparts:
        regs, missing_subs = _slice_roman_subparts(idx, start_pos, nxt_pos, subparts, rule.target)

    if not regs:
        # Whole question (or subpart fallback if individual Roman tags failed OCR)
        unit_cover_pages = {
            upos[0] for _u, upos in idx.unit_boundaries if upos[1] < 0.28
        }
        is_last_item = (i + 1 == len(items))
        printed_set = {int(p) for p in ex.get("printed_pages", [])}
        for pg in range(start_pos[0], nxt_pos[0] + 1):
            if idx.is_front_matter(pg):
                continue
            if pg > start_pos[0]:
                if pg in unit_cover_pages:
                    break
                if (
                    pg == nxt_pos[0]
                    and nxt_pos[1] < 0.24
                    and not _above_body_lines(idx, pg, nxt_pos[1])
                ):
                    break
            pg_top = idx.page_top_limit(pg)
            pg_bot = idx.page_bottom_limit(pg)
            y0 = max(pg_top, start_pos[1] - 0.003) if pg == start_pos[0] else pg_top
            y1 = min(pg_bot, nxt_pos[1] - 0.004) if pg == nxt_pos[0] else pg_bot
            span_lines = [
                ln for ln in idx.pages.get(pg, [])
                if y0 <= ln.yc <= y1 and ln.x1 > ln.x0
            ]
            if not span_lines:
                continue
            min_x = max(LEFT, min(ln.x0 for ln in span_lines) - 0.006)
            max_x = min(RIGHT, max(ln.x1 for ln in span_lines) + 0.006)
            act_y0 = max(pg_top, min(ln.y0 for ln in span_lines) - 0.003)
            act_y1 = min(pg_bot, max(ln.y1 for ln in span_lines) + 0.003)
            if act_y1 - act_y0 >= 0.045:
                if rule.action == "exclude" and not subparts:
                    rule.mark_style = "box_cross"
                regs.append(Region(page=pg, x0=min_x, y0=act_y0, x1=max_x, y1=act_y1, label=rule.target))
            else:
                rows = _group_visual_rows(span_lines)
                regs.extend(_rows_to_regions(rows, pg, pg_bot, rule.target, max_y1=act_y1))
            if pg < nxt_pos[0] and is_last_item:
                reaches_bottom = act_y1 >= pg_bot - 0.08
                next_in_syllabus = (
                    idx.offset is not None and (pg + 1 - idx.offset) in printed_set
                )
                if not reaches_bottom and not next_in_syllabus:
                    break
        if subparts:
            missing_subs = list(subparts)

    if not regs:
        _mark_unlocated(rule, "The question area could not be measured.")
        return

    rule.matched_regions = regs
    rule.matched_pages = _page_set(regs)
    printed = list(ex.get("printed_pages", []))
    book_printed = sorted(p - idx.offset for p in rule.matched_pages) if idx.offset is not None else []
    if subparts and missing_subs:
        rule.confidence = "needs_review"
        rule.note = (
            f"Marked Q.{qno} on book page(s) {', '.join(map(str, rule.matched_pages))}; "
            f"could not cleanly isolate sub-part(s) ({', '.join(missing_subs)}) — please check."
        )
    elif printed and idx.offset is not None and idx.offset_confidence >= 0.8 and not (set(book_printed) & set(printed)):
        rule.confidence = "needs_review"
        rule.note = (
            f"Syllabus says pages {', '.join(map(str, printed))} "
            f"but Q.{qno} was found on printed page(s) {', '.join(map(str, book_printed))}."
        )
    else:
        rule.confidence = "confirmed"
        rule.note = f"Found {ex.get('label', f'Exercise {ex_no}')} Q.{qno} on book page(s) {', '.join(map(str, rule.matched_pages))}."


def _locate_question(rule: Rule, idx: BookIndex) -> None:
    ex = rule.extra
    if ex.get("exercise_no"):
        _locate_named_exercise_question(rule, idx)
        return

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
            pg_top = idx.page_top_limit(pg)
            pg_bottom = idx.page_bottom_limit(pg)
            span_y0 = max(pg_top, q_top - 0.002) if pg == it.page else pg_top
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
