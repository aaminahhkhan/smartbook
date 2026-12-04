"""Typed and pasted rule parser for SmartBook v2 (Phase 2+).

Converts student/teacher free-text lines such as:
  - "Exclude Chapter 3"
  - "Exclude Exercise 4.2 Q1 to Q5, 7"
  - "Pages 45 to 60 not included"
  - "10.2 Specific heat capacity (pages 7-9)"
  - "MCQs: 10.3, 10.4, 10.5"
  - "Include 10.1 Thermal Expansion"
into the shared `Rule` model so the locator and marker treat them identically
to manual or uploaded-syllabus rules.
"""

from __future__ import annotations

import re

from .locator import group_key
from .models import MarkStyle, Rule, RuleAction
from .page_parser import format_page_list, parse_page_selection
from .syllabus_parser import LABEL_LIST, QNUM, parse_page_numbers

_LEADING_BULLET_RE = re.compile(r"^\s*(?:[•·●▪◦\*\+]|-|(?:\d+[.)](?=\s+[A-Za-z])))\s*")
_PAGE_HINT_RE = re.compile(
    r"\(\s*(?:pages?|pp?\.?)\s*[:\-]?\s*([\d\s,;\-–—to]+)\s*\)\s*$", re.I
)
_ACTION_PREFIX_RE = re.compile(
    r"^(?:please\s+)?(?P<verb>exclude|excluded|skip|delete|deleted|omit|omitted|remove|removed|not\s+included|include|included|keep)\s*[:\-]?\s*",
    re.I,
)
_ACTION_SUFFIX_RE = re.compile(
    r"[\s,;:\-]+(?:\(?\s*(?P<verb>not\s+included|excluded|exclude|omitted|omit|deleted|delete|included|include)\s*\)?)\s*\.?$",
    re.I,
)
_PAGE_LINE_RE = re.compile(
    r"^(?:pages?|pp?\.?)\s*[:\-]?\s*(?P<spec>[\d\s,;\-–—to]+)$", re.I
)
_CHAPTER_LINE_RE = re.compile(
    r"^(?:chapter|chap\.?|ch\.?|unit)\s*[:\-]?\s*(\d{1,2})(?:\s*[:.\-]\s*(.*))?$", re.I
)
_WHOLE_EXERCISE_RE = re.compile(
    r"^(?:(?:chapter|ch\.?|unit)\s*(\d{1,2})\s+)?(?:exercise|ex\.?)(?:\s+(?:of\s+)?(?:chapter|ch\.?|unit)?\s*(\d{1,2}(?:\.\d{1,2})?))?\s*$",
    re.I,
)
_EX_QUESTIONS_RE = re.compile(
    r"^(?:(?:chapter|ch\.?|unit)\s*(\d{1,2})\s+)?(?:exercise|ex\.?)\s*(\d{1,2}(?:\.\d{1,2})?)?\s*[,:\-]?\s*(?:q(?:uestion)?s?\.?\s*[:\-]?\s*)(.+)$",
    re.I,
)
_BARE_QUESTIONS_RE = re.compile(
    r"^(?:q(?:uestion)?s?\.?\s*[:\-]?\s*)(\d[\d\s,;\-–—toQq.]*)$", re.I
)
_EXAMPLE_LINE_RE = re.compile(
    r"^(Example|Activity|Experiment)\s*[:.\-]?\s*(\d{1,2}\.\d{1,2})\s*[:.\-]?\s*(.*)$", re.I
)
_TOPIC_NUM_RE = re.compile(
    r"^(?:topic\s+|section\s+)?(\d{1,2}\.\d{1,2})\s*[:.\-]?\s*(.*)$", re.I
)
_CHAPTER_CONTEXT_RE = re.compile(r"\b(?:chapter|chap\.?|ch\.?|unit)\s*[:\-]?\s*(\d{1,2})\b", re.I)

_EXCLUDE_VERBS = {
    "exclude",
    "excluded",
    "skip",
    "delete",
    "deleted",
    "omit",
    "omitted",
    "remove",
    "removed",
    "not included",
}
_INCLUDE_VERBS = {"include", "included", "keep"}


def _detect_and_strip_action(line: str, default_action: RuleAction) -> tuple[RuleAction, str]:
    """Detect an explicit include/exclude verb at start/end and strip it."""
    text = line.strip()
    action: RuleAction = default_action

    # Check suffix first ("Pages 45 to 60 not included", "Chapter 3 excluded")
    m_suf = _ACTION_SUFFIX_RE.search(text)
    if m_suf:
        verb = re.sub(r"\s+", " ", m_suf.group("verb").lower()).strip()
        if verb in _EXCLUDE_VERBS:
            action = "exclude"
        elif verb in _INCLUDE_VERBS:
            action = "include"
        text = text[: m_suf.start()].strip()

    # Check prefix ("Exclude Chapter 3", "Include 10.1 Thermal Expansion")
    m_pre = _ACTION_PREFIX_RE.match(text)
    if m_pre:
        verb = re.sub(r"\s+", " ", m_pre.group("verb").lower()).strip()
        if verb in _EXCLUDE_VERBS:
            action = "exclude"
        elif verb in _INCLUDE_VERBS:
            action = "include"
        text = text[m_pre.end() :].strip()

    # Handle phrasing like "Pages 45 to 60 are not included"
    text = re.sub(r"\s+(?:are|is)\s*$", "", text, flags=re.I).strip()
    return action, text


def _expand_question_tokens(spec: str) -> list[str]:
    """Expand 'Q1 to Q5, 7' or '10.1-10.3, 10.5' into a list of question strings."""
    cleaned = spec.replace("–", "-").replace("—", "-")
    cleaned = re.sub(r"\bQ(?:uestion)?s?\.?\s*", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\band\b", ",", cleaned, flags=re.I)
    cleaned = re.sub(r"\bto\b", "-", cleaned, flags=re.I)

    out: list[str] = []
    for tok in re.split(r"[,;]+", cleaned):
        tok = tok.strip()
        if not tok:
            continue
        # Decimal range like "10.1 - 10.4"
        m_dec = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\s*-\s*(\d{1,2})\.(\d{1,2})", tok)
        if m_dec and m_dec.group(1) == m_dec.group(3):
            ch = m_dec.group(1)
            a, b = int(m_dec.group(2)), int(m_dec.group(4))
            if a <= b and b - a <= 50:
                out.extend(f"{ch}.{q}" for q in range(a, b + 1))
                continue
        # Integer range like "1 - 5"
        m_int = re.fullmatch(r"(\d{1,2})\s*-\s*(\d{1,2})", tok)
        if m_int:
            a, b = int(m_int.group(1)), int(m_int.group(2))
            if a <= b and b - a <= 50:
                out.extend(str(q) for q in range(a, b + 1))
                continue
        if re.fullmatch(r"\d{1,2}(?:\.\d{1,2})?", tok):
            out.append(tok)
    return list(dict.fromkeys(out))


def _style_for(action: RuleAction, default_exclude_style: MarkStyle) -> MarkStyle:
    return "highlight" if action == "include" else default_exclude_style


def parse_text_rules(
    text: str,
    total_pages: int | None = None,
    default_action: RuleAction = "exclude",
    start_num: int = 1,
) -> tuple[list[Rule], list[str]]:
    """Parse typed or pasted rule lines into `(rules, warnings)`."""
    rules: list[Rule] = []
    warnings: list[str] = []
    current_chapter: int | None = None
    n = start_num

    def next_id() -> str:
        nonlocal n
        rid = f"R-{n:03d}"
        n += 1
        return rid

    for line_no, raw in enumerate(text.splitlines(), start=1):
        raw_line = raw.strip()
        if not raw_line or raw_line.startswith("#") or raw_line.startswith("//"):
            continue

        stripped = _LEADING_BULLET_RE.sub("", raw_line).strip()
        action, body = _detect_and_strip_action(stripped, default_action)
        if not body:
            warnings.append(f"Line {line_no} ('{raw_line}'): no target found after action word.")
            continue

        # Extract optional trailing "(pages 7-9)" hint.
        printed_pages: list[int] = []
        m_hint = _PAGE_HINT_RE.search(body)
        if m_hint:
            hint_spec = re.sub(r"\bto\b", "-", m_hint.group(1), flags=re.I)
            printed_pages = parse_page_numbers(hint_spec)
            body = body[: m_hint.start()].strip()

        # Update chapter context if explicitly mentioned on this line.
        m_ch_ctx = _CHAPTER_CONTEXT_RE.search(body)
        if m_ch_ctx:
            current_chapter = int(m_ch_ctx.group(1))

        # 1. Explicit page ranges ("Pages 45 to 60 not included", "Exclude pages 10-20")
        m_pg = _PAGE_LINE_RE.match(body)
        if m_pg:
            spec = m_pg.group("spec").strip()
            try:
                if total_pages is not None:
                    pages = parse_page_selection(spec, total_pages)
                else:
                    norm = re.sub(r"\bto\b", "-", spec, flags=re.I)
                    pages = parse_page_numbers(norm)
                    if not pages:
                        raise ValueError(f"Could not read page numbers in '{spec}'.")
                summary = format_page_list(pages)
                rules.append(
                    Rule(
                        id=next_id(),
                        action=action,
                        scope="page_range",
                        target=f"Pages {summary}",
                        source_text=raw_line,
                        matched_pages=pages,
                        confidence="confirmed",
                        mark_style=_style_for(action, "cross"),
                        note=f"Marked pages {summary}.",
                    )
                )
            except ValueError as exc:
                warnings.append(f"Line {line_no} ('{raw_line}'): {exc}")
            continue

        # 2. Smart-syllabus style labeled exercise lists ("MCQs: 10.3, 10.4", "CRQs: 12.1-12.3")
        m_lbl_bare = re.match(
            r"^(MCQs?|Short\s+answer(?:\s+questions?)?|CRQs?|Comprehensive(?:\s+Questions?)?|Numerical(?:\s+Problems?)?)\s*[:\-]\s*(.+)$",
            body,
            re.I,
        )
        if m_lbl_bare:
            label = m_lbl_bare.group(1).strip()
            qnums = _expand_question_tokens(m_lbl_bare.group(2))
            if not qnums:
                warnings.append(f"Line {line_no} ('{raw_line}'): could not parse question numbers.")
                continue
            for qno in qnums:
                ch = int(qno.split(".")[0]) if "." in qno else current_chapter
                if ch is None:
                    warnings.append(
                        f"Line {line_no} ('{raw_line}'): please specify a chapter number (e.g. 'Chapter 10 {label}: {qno}')."
                    )
                    break
                current_chapter = ch
                full_q = qno if "." in qno else f"{ch}.{qno}"
                rules.append(
                    Rule(
                        id=next_id(),
                        action=action,
                        scope="question",
                        target=f"{label} {full_q}",
                        source_text=raw_line,
                        confidence="needs_review",
                        mark_style=_style_for(action, "strike"),
                        extra={"chapter": ch, "label": label, "question_no": full_q},
                    )
                )
            continue

        label_matches = list(LABEL_LIST.finditer(body))
        if label_matches:
            added_any = False
            for lm in label_matches:
                label = re.sub(r"\s+", " ", lm.group(1)).strip(" .-")
                if group_key(label) is None and not re.search(r"question|q\b|ex", label, re.I):
                    continue
                qnums = list(dict.fromkeys(QNUM.findall(lm.group(2))))
                for qno in qnums:
                    ch = int(qno.split(".")[0])
                    current_chapter = ch
                    rules.append(
                        Rule(
                            id=next_id(),
                            action=action,
                            scope="question",
                            target=f"{label} {qno}",
                            source_text=raw_line,
                            confidence="needs_review",
                            mark_style=_style_for(action, "strike"),
                            extra={"chapter": ch, "label": label, "question_no": qno},
                        )
                    )
                    added_any = True
            if added_any:
                continue

        # 3. Exercise + questions ("Exclude Exercise 4.2 Q1 to Q5, 7" or "Exercise 10 Q1-3")
        m_exq = _EX_QUESTIONS_RE.match(body)
        if m_exq:
            ch_str = m_exq.group(1) or m_exq.group(2)
            ex_tag = m_exq.group(2) or ch_str or ""
            ch = int(ch_str.split(".")[0]) if ch_str else current_chapter
            qnums = _expand_question_tokens(m_exq.group(3))
            if ch is None or not qnums:
                warnings.append(f"Line {line_no} ('{raw_line}'): specify chapter/exercise and question numbers.")
                continue
            current_chapter = ch
            lbl = f"Exercise {ex_tag}".strip()
            for qno in qnums:
                rules.append(
                    Rule(
                        id=next_id(),
                        action=action,
                        scope="question",
                        target=f"{lbl} Q{qno}" if "." not in qno else f"{lbl} {qno}",
                        source_text=raw_line,
                        confidence="needs_review",
                        mark_style=_style_for(action, "strike"),
                        extra={"chapter": ch, "label": lbl, "question_no": qno},
                    )
                )
            continue

        # Bare "Q1 to Q5" inheriting current_chapter
        m_bq = _BARE_QUESTIONS_RE.match(body)
        if m_bq:
            qnums = _expand_question_tokens(m_bq.group(1))
            if not qnums:
                warnings.append(f"Line {line_no} ('{raw_line}'): could not read question numbers.")
                continue
            for qno in qnums:
                ch = int(qno.split(".")[0]) if "." in qno else current_chapter
                if ch is None:
                    warnings.append(
                        f"Line {line_no} ('{raw_line}'): please mention which chapter these questions belong to."
                    )
                    break
                rules.append(
                    Rule(
                        id=next_id(),
                        action=action,
                        scope="question",
                        target=f"Exercise Q{qno}" if "." not in qno else f"Question {qno}",
                        source_text=raw_line,
                        confidence="needs_review",
                        mark_style=_style_for(action, "strike"),
                        extra={"chapter": ch, "label": "Exercise", "question_no": qno},
                    )
                )
            continue

        # 4. Whole exercise ("Exclude Exercise 10", "Exclude Chapter 10 Exercise")
        m_wex = _WHOLE_EXERCISE_RE.match(body)
        if m_wex:
            ex_ref = m_wex.group(1) or m_wex.group(2)
            ch = int(ex_ref.split(".")[0]) if ex_ref else current_chapter
            if ch is None:
                warnings.append(f"Line {line_no} ('{raw_line}'): please specify which chapter's exercise to mark.")
                continue
            current_chapter = ch
            rules.append(
                Rule(
                    id=next_id(),
                    action=action,
                    scope="exercise",
                    target=f"Chapter {ch} Exercise",
                    source_text=raw_line,
                    confidence="needs_review",
                    mark_style=_style_for(action, "box_cross"),
                    extra={"chapter": ch, "label": body},
                )
            )
            continue

        # 5. Examples / Activities / Experiments ("Exclude Example 14.3")
        m_ex = _EXAMPLE_LINE_RE.match(body)
        if m_ex:
            kind_word = m_ex.group(1).title()
            sec_no = m_ex.group(2)
            rest = m_ex.group(3).strip(" :.-")
            ch = int(sec_no.split(".")[0])
            current_chapter = ch
            title = f"{kind_word} {sec_no}" + (f": {rest}" if rest else "")
            rules.append(
                Rule(
                    id=next_id(),
                    action=action,
                    scope="subtopic",
                    target=title,
                    source_text=raw_line,
                    confidence="needs_review",
                    mark_style=_style_for(action, "strike"),
                    extra={
                        "chapter": ch,
                        "section_no": sec_no,
                        "title": title,
                        "kind": "example",
                        "printed_pages": printed_pages,
                    },
                )
            )
            continue

        # 6. Whole chapter ("Exclude Chapter 3", "Chapter 11: Transfer of Energy")
        m_ch = _CHAPTER_LINE_RE.match(body)
        if m_ch:
            ch = int(m_ch.group(1))
            ch_title = (m_ch.group(2) or "").strip()
            current_chapter = ch
            target = f"Chapter {ch}: {ch_title}" if ch_title else f"Chapter {ch}"
            rules.append(
                Rule(
                    id=next_id(),
                    action=action,
                    scope="chapter",
                    target=target,
                    source_text=raw_line,
                    confidence="needs_review",
                    mark_style=_style_for(action, "cross"),
                    chapter_banner=(action == "exclude"),
                    extra={"chapter": ch, "title": ch_title},
                )
            )
            continue

        # 7. Numbered topic ("Exclude 10.2 Specific heat capacity")
        m_top = _TOPIC_NUM_RE.match(body)
        if m_top:
            sec_no = m_top.group(1)
            title = m_top.group(2).strip(" :.-")
            ch = int(sec_no.split(".")[0])
            current_chapter = ch
            rules.append(
                Rule(
                    id=next_id(),
                    action=action,
                    scope="topic",
                    target=f"{sec_no} {title}".strip(),
                    source_text=raw_line,
                    confidence="needs_review",
                    mark_style=_style_for(action, "box_cross"),
                    extra={
                        "chapter": ch,
                        "section_no": sec_no,
                        "title": title,
                        "kind": "section",
                        "printed_pages": printed_pages,
                    },
                )
            )
            continue

        # 8. Unnumbered topic / heading text ("Exclude Total internal reflection")
        alpha_count = sum(1 for c in body if c.isalpha())
        if alpha_count >= 3:
            rules.append(
                Rule(
                    id=next_id(),
                    action=action,
                    scope="topic",
                    target=body,
                    source_text=raw_line,
                    confidence="needs_review",
                    mark_style=_style_for(action, "box_cross"),
                    extra={
                        "chapter": current_chapter,
                        "section_no": "",
                        "title": body,
                        "kind": "section",
                        "printed_pages": printed_pages,
                    },
                )
            )
        else:
            warnings.append(f"Line {line_no} ('{raw_line}'): could not understand this rule.")

    return rules, warnings
