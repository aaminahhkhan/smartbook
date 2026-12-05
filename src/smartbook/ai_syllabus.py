"""Optional 100% FREE AI syllabus reader (Google Gemini Free Tier or local Ollama).

Converts arbitrary or unstructured school/board syllabus documents (PDFs,
photos, screenshots, or plain text) into SmartBook `Rule` objects that are
then deterministically located in the local textbook PDF.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from typing import Literal
from urllib.parse import urlparse

import httpx
import pymupdf

from .models import Rule, RuleAction
from .ocr import OcrLine
from .syllabus_parser import (
    NON_TABLE_MARKERS,
    expand_int_list,
    expand_roman_list,
    parse_page_numbers,
)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_OLLAMA_MODEL = "qwen2.5:7b"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"

SYLLABUS_SYSTEM_PROMPT = """You extract excluded or included textbook syllabus rules from school syllabus documents (any board, subject, or layout).
Return ONLY valid JSON with this exact structure:
{
  "detected_action": "exclude" | "include",
  "items": [
    {
      "scope": "chapter" | "topic" | "example" | "challenge" | "exercise" | "question" | "page_range",
      "chapter": <int or null>,
      "section_no": "<string like '1.3.3' or '14.2' or ''>",
      "section_end": "<string like '8.1.9' if range or ''>",
      "exercise_no": "<string like '1.3', '5.5', 'review 1' for named exercises, else ''>",
      "label": "<string like 'MCQs', 'Short answer questions', 'Exercise 1.3', 'Review Exercise 5'>",
      "question_nos": ["<question number strings like '2', '10.1'>"],
      "subparts": ["<roman or letter subparts like 'iv', 'v'>"],
      "title": "<short clean topic/example title without page numbers>",
      "printed_pages": [<ints of textbook printed pages>],
      "note": "<optional partial exclusion note, e.g. 'Radiation is excluded'>"
    }
  ]
}
Rules:
- IGNORE exam pairing schemes, mark distributions, and model papers.
- Keep topics, standalone examples, challenges, complete exercises (scope='exercise'), specific exercise questions (scope='question'), and page ranges accurate.
- For question ranges like 'Q # 3 to 9' or Roman ranges like '(iv to vii)', include all items or comma/to string.
- Never invent chapters or page numbers not stated in the syllabus."""


@dataclass
class AiSyllabusConfig:
    """Configuration for optional free AI syllabus extraction."""

    mode: Literal["auto", "ai", "offline"] = "auto"
    provider: Literal["gemini", "ollama"] = "gemini"
    api_key: str = ""
    model: str = ""
    base_url: str = DEFAULT_OLLAMA_URL

    def effective_api_key(self) -> str:
        return self.api_key.strip() or os.getenv("GEMINI_API_KEY", "").strip()

    def effective_model(self) -> str:
        m = self.model.strip()
        if m:
            return m
        return DEFAULT_GEMINI_MODEL if self.provider == "gemini" else DEFAULT_OLLAMA_MODEL

    def validated_base_url(self) -> str:
        url = (self.base_url or DEFAULT_OLLAMA_URL).strip().rstrip("/")
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Ollama URL must start with http:// or https://.")
        return url

    def is_configured(self) -> bool:
        if self.mode == "offline":
            return False
        if self.provider == "gemini":
            return bool(self.effective_api_key())
        return self.mode == "ai"


def strip_non_table_pages(pages_lines: list[list[OcrLine]]) -> list[list[OcrLine]]:
    """Drop trailing Pairing Scheme / Model Paper / Practicals pages from OCR pages."""
    kept: list[list[OcrLine]] = []
    for lines in pages_lines:
        text_all = " ".join(ln.text for ln in lines).lower()
        if kept and any(marker in text_all for marker in NON_TABLE_MARKERS):
            break
        kept.append(lines)
    return kept or pages_lines


def _clean_json_text(raw: str) -> dict:
    txt = raw.strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.I | re.S).strip()
    try:
        data = json.loads(txt)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", txt, re.S)
        if not m:
            raise ValueError("AI reader returned non-JSON output.")
        data = json.loads(m.group(0))
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ValueError("AI reader JSON must be an object containing an 'items' list.")
    return data


def _coerce_pages(raw_pages: object) -> list[int]:
    if isinstance(raw_pages, list):
        out: list[int] = []
        for item in raw_pages:
            if isinstance(item, int) and item >= 1:
                out.append(item)
            elif isinstance(item, str):
                out.extend(parse_page_numbers(item))
        return sorted(set(out))
    if isinstance(raw_pages, str):
        return parse_page_numbers(raw_pages)
    if isinstance(raw_pages, int) and raw_pages >= 1:
        return [raw_pages]
    return []


def _coerce_questions(raw_qs: object) -> list[str]:
    if isinstance(raw_qs, list):
        out: list[str] = []
        for q in raw_qs:
            s = str(q).strip()
            if not s:
                continue
            if re.fullmatch(r"\d{1,2}\.\d{1,2}", s):
                out.append(s)
            elif re.search(r"\bto\b|-|,|&", s, re.I):
                out.extend(expand_int_list(s))
            else:
                out.append(s)
        return list(dict.fromkeys(out))
    if isinstance(raw_qs, str) and raw_qs.strip():
        return _coerce_questions([raw_qs])
    return []


def _coerce_subparts(raw_subs: object) -> list[str]:
    if isinstance(raw_subs, list):
        txt = ", ".join(str(x).strip() for x in raw_subs if str(x).strip())
        return expand_roman_list(txt) if txt else []
    if isinstance(raw_subs, str) and raw_subs.strip():
        return expand_roman_list(raw_subs)
    return []


def ai_items_to_rules(
    payload: dict,
    default_action: RuleAction = "exclude",
    start_num: int = 1,
) -> tuple[list[Rule], list[str]]:
    """Convert validated AI extraction JSON into SmartBook `Rule` objects."""
    detected = str(payload.get("detected_action", "")).lower().strip()
    action: RuleAction = default_action
    if default_action != "include" and detected in {"exclude", "include"}:
        action = detected  # type: ignore[assignment]

    rules: list[Rule] = []
    warnings: list[str] = []
    n = start_num

    def rid() -> str:
        nonlocal n
        r = f"R-{n:03d}"
        n += 1
        return r

    for item in payload.get("items", []):
        if not isinstance(item, dict):
            continue
        raw_scope = str(item.get("scope", "topic")).lower().strip()
        chapter_val = item.get("chapter")
        chapter = int(chapter_val) if isinstance(chapter_val, int) and chapter_val > 0 else None
        sec_no = str(item.get("section_no", "") or "").strip()
        sec_end = str(item.get("section_end", "") or "").strip()
        ex_no = str(item.get("exercise_no", "") or "").strip().lower()
        label = str(item.get("label", "") or "").strip()
        title = str(item.get("title", "") or "").strip()
        note = str(item.get("note", "") or "").strip()
        printed_pages = _coerce_pages(item.get("printed_pages"))
        q_nos = _coerce_questions(item.get("question_nos"))
        subparts = _coerce_subparts(item.get("subparts"))

        if chapter is None:
            for probe in (sec_no, ex_no):
                m_ch = re.search(r"(\d{1,2})", probe)
                if m_ch:
                    chapter = int(m_ch.group(1))
                    break

        if raw_scope == "chapter" and chapter:
            rules.append(
                Rule(
                    id=rid(),
                    action=action,
                    scope="chapter",
                    target=title or f"Chapter {chapter}",
                    source_text=f"AI Syllabus: Chapter {chapter}",
                    confidence="needs_review",
                    mark_style="highlight" if action == "include" else "cross",
                    chapter_banner=(action == "exclude"),
                    extra={"chapter": chapter, "printed_pages": printed_pages},
                )
            )
            continue

        if raw_scope == "exercise":
            rules.append(
                Rule(
                    id=rid(),
                    action=action,
                    scope="exercise",
                    target=label or title or (f"Exercise {ex_no}" if ex_no else f"Chapter {chapter or '?'} Exercise"),
                    source_text=f"AI Syllabus: {label or title or ex_no}",
                    confidence="needs_review",
                    mark_style="highlight" if action == "include" else "box_cross",
                    extra={
                        "chapter": chapter,
                        "exercise_no": ex_no,
                        "label": label or title,
                        "printed_pages": printed_pages,
                    },
                )
            )
            continue

        if raw_scope == "question" or q_nos:
            if not q_nos and title:
                q_nos = _coerce_questions(title)
            for idx_q, q in enumerate(q_nos):
                q_subs = subparts if (subparts and idx_q == len(q_nos) - 1) else []
                sub_str = f" ({', '.join(q_subs)})" if q_subs else ""
                q_ch = chapter
                if q_ch is None and "." in q:
                    q_ch = int(q.split(".")[0])
                rules.append(
                    Rule(
                        id=rid(),
                        action=action,
                        scope="question",
                        target=f"{label or ex_no or 'Question'} {q}{sub_str}".strip(),
                        source_text=f"AI Syllabus: {label or ex_no} Q.{q}{sub_str}".strip(),
                        confidence="needs_review",
                        mark_style="highlight" if action == "include" else "strike",
                        note=(f"Syllabus note: {note}. Check this question." if note else ""),
                        extra={
                            "chapter": q_ch,
                            "exercise_no": ex_no,
                            "label": label or (f"Exercise {ex_no}" if ex_no else ""),
                            "question_no": q,
                            "subparts": list(q_subs),
                            "printed_pages": printed_pages,
                            "partial_note": note,
                        },
                    )
                )
            continue

        if raw_scope == "page_range" and printed_pages:
            rules.append(
                Rule(
                    id=rid(),
                    action=action,
                    scope="page_range",
                    target=title or f"Printed pages {printed_pages[0]}-{printed_pages[-1]}",
                    source_text=f"AI Syllabus: Pages {', '.join(map(str, printed_pages))}",
                    confidence="needs_review",
                    mark_style="highlight" if action == "include" else "cross",
                    extra={"chapter": chapter, "printed_pages": printed_pages},
                )
            )
            continue

        kind = "example" if raw_scope == "example" else ("challenge" if raw_scope == "challenge" else "section")
        is_small = kind == "example"
        rules.append(
            Rule(
                id=rid(),
                action=action,
                scope="subtopic" if kind in ("example", "challenge") else "topic",
                target=f"{sec_no} {title}".strip() or "Syllabus topic",
                source_text=f"AI Syllabus: {sec_no} {title}".strip(),
                confidence="needs_review",
                mark_style=(
                    "highlight"
                    if action == "include"
                    else ("strike" if is_small else "box_cross")
                ),
                extra={
                    "chapter": chapter,
                    "section_no": sec_no,
                    "section_end": sec_end,
                    "title": title,
                    "kind": kind,
                    "printed_pages": printed_pages,
                },
            )
        )

    if not rules:
        warnings.append("Free AI Reader could not find any excluded/included syllabus items in this file.")
    return rules, warnings


def _render_pdf_images_b64(raw_bytes: bytes, max_pages: int) -> list[tuple[str, str]]:
    images: list[tuple[str, str]] = []
    with pymupdf.open(stream=raw_bytes, filetype="pdf") as doc:
        for i in range(min(len(doc), max_pages)):
            pix = doc[i].get_pixmap(dpi=140)
            jpg = pix.tobytes("jpeg", jpg_quality=80)
            images.append(("image/jpeg", base64.b64encode(jpg).decode("ascii")))
    return images


def _format_ocr_text(pages_lines: list[list[OcrLine]]) -> str:
    blocks: list[str] = []
    for idx, lines in enumerate(pages_lines[:6], start=1):
        ordered = sorted(lines, key=lambda ln: (round(ln.y0, 2), ln.x0))
        body = "\n".join(ln.text.strip() for ln in ordered if ln.text.strip())
        if body:
            blocks.append(f"--- Syllabus Page {idx} ---\n{body}")
    return "\n\n".join(blocks)


def _call_gemini(
    *,
    prompt_text: str,
    images: list[tuple[str, str]],
    config: AiSyllabusConfig,
    client: httpx.Client | None,
) -> dict:
    key = config.effective_api_key()
    if not key:
        raise ValueError(
            "No Google Gemini API key configured. Paste a free key from aistudio.google.com/apikey in Options."
        )
    model = config.effective_model()
    parts: list[dict] = [{"text": SYLLABUS_SYSTEM_PROMPT + "\n\n" + prompt_text}]
    for mime, b64 in images:
        parts.append({"inlineData": {"mimeType": mime, "data": b64}})

    url = f"{GEMINI_API_BASE}/{model}:generateContent"
    body = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.0,
        },
    }
    headers = {"x-goog-api-key": key, "Content-Type": "application/json"}

    owns = client is None
    http = client or httpx.Client(timeout=60.0)
    try:
        resp = http.post(url, headers=headers, json=body)
        if resp.status_code in (401, 403):
            raise ValueError("Invalid Google Gemini API key. Check your free key in Options.")
        if resp.status_code == 429:
            raise ValueError("Gemini free-tier rate limit reached. Wait a moment and try again.")
        resp.raise_for_status()
        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            raise ValueError("Gemini returned no candidates for this syllabus.")
        raw_text = "".join(
            p.get("text", "") for p in candidates[0].get("content", {}).get("parts", [])
        )
        return _clean_json_text(raw_text)
    except httpx.HTTPError as exc:
        raise ValueError(f"Could not reach Gemini API: {exc.__class__.__name__}") from exc
    finally:
        if owns:
            http.close()


def _call_ollama(
    *,
    prompt_text: str,
    images: list[tuple[str, str]],
    config: AiSyllabusConfig,
    client: httpx.Client | None,
) -> dict:
    base_url = config.validated_base_url()
    model = config.effective_model()
    msg: dict = {
        "role": "user",
        "content": SYLLABUS_SYSTEM_PROMPT + "\n\n" + prompt_text,
    }
    if images and ("vl" in model.lower() or "llava" in model.lower() or "vision" in model.lower()):
        msg["images"] = [b64 for _mime, b64 in images]

    body = {"model": model, "stream": False, "format": "json", "messages": [msg]}
    owns = client is None
    http = client or httpx.Client(timeout=90.0)
    try:
        resp = http.post(f"{base_url}/api/chat", json=body)
        if resp.status_code == 404:
            raise ValueError(f"Ollama model '{model}' was not found. Pull it with: ollama pull {model}")
        resp.raise_for_status()
        data = resp.json()
        raw_text = (data.get("message") or {}).get("content", "")
        return _clean_json_text(raw_text)
    except httpx.ConnectError as exc:
        raise ValueError(f"Could not connect to local Ollama at {base_url}. Start Ollama first.") from exc
    except httpx.HTTPError as exc:
        raise ValueError(f"Ollama request failed: {exc.__class__.__name__}") from exc
    finally:
        if owns:
            http.close()


def _encode_image_bytes(filename: str, raw_bytes: bytes) -> tuple[str, str]:
    ext = Path(filename).suffix.lower()
    if ext == ".png" or raw_bytes.startswith(b"\x89PNG"):
        return "image/png", base64.b64encode(raw_bytes).decode("ascii")
    if ext == ".webp" or (raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP"):
        return "image/webp", base64.b64encode(raw_bytes).decode("ascii")
    if ext in {".jpg", ".jpeg"} or raw_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", base64.b64encode(raw_bytes).decode("ascii")
    with pymupdf.open(stream=raw_bytes, filetype=ext.lstrip(".") or "png") as doc:
        pix = doc[0].get_pixmap(dpi=150)
        return "image/jpeg", base64.b64encode(pix.tobytes("jpeg", jpg_quality=85)).decode("ascii")


def parse_syllabus_with_ai(
    *,
    filename: str,
    raw_bytes: bytes = b"",
    extra_images: list[tuple[str, bytes]] | None = None,
    pages_lines: list[list[OcrLine]] | None = None,
    raw_text: str = "",
    default_action: RuleAction = "exclude",
    start_num: int = 1,
    config: AiSyllabusConfig | None = None,
    client: httpx.Client | None = None,
) -> tuple[list[Rule], list[str], str]:
    """Extract SmartBook Rules from any syllabus format via free Gemini or local Ollama."""
    cfg = config or AiSyllabusConfig(mode="ai")
    cleaned_pages = strip_non_table_pages(pages_lines or [])
    ocr_text = raw_text.strip() or _format_ocr_text(cleaned_pages)

    ext = Path(filename).suffix.lower()
    images: list[tuple[str, str]] = []
    if extra_images:
        limit = min(8, len(cleaned_pages) if cleaned_pages else len(extra_images))
        images = [_encode_image_bytes(fname, img_bytes) for fname, img_bytes in extra_images[:limit]]
    elif ext == ".pdf" and raw_bytes:
        images = _render_pdf_images_b64(raw_bytes, max_pages=min(5, len(cleaned_pages) or 5))
    elif ext in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"} and raw_bytes:
        images = [_encode_image_bytes(filename, raw_bytes)]

    prompt_text = f"Default syllabus mode if unclear: {default_action}.\n"
    if ocr_text:
        prompt_text += f"Extracted text from syllabus ({filename}):\n{ocr_text}"
    else:
        prompt_text += f"Read the attached syllabus file ({filename}) and extract all rules."

    if cfg.provider == "ollama":
        parsed_json = _call_ollama(prompt_text=prompt_text, images=images, config=cfg, client=client)
        fmt = "ai_ollama"
    else:
        parsed_json = _call_gemini(prompt_text=prompt_text, images=images, config=cfg, client=client)
        fmt = "ai_gemini"

    rules, warnings = ai_items_to_rules(parsed_json, default_action=default_action, start_num=start_num)
    return rules, warnings, fmt
