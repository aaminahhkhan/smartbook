"""Offline unit tests for optional 100% FREE AI syllabus reader (Gemini & Ollama)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from smartbook.ai_syllabus import AiSyllabusConfig, parse_syllabus_with_ai
from smartbook.ocr import OcrLine
from smartbook.syllabus_ingest import ingest_syllabus_file


def test_parse_syllabus_with_gemini_mock_transport():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["key"] = request.headers.get("x-goog-api-key")
        body = json.loads(request.content.decode("utf-8"))
        captured["parts_count"] = len(body["contents"][0]["parts"])
        payload = {
            "detected_action": "exclude",
            "items": [
                {
                    "scope": "topic",
                    "chapter": 1,
                    "section_no": "1.3.3",
                    "title": "Properties of Complex Conjugate",
                    "printed_pages": [11, 12, 13],
                },
                {
                    "scope": "exercise",
                    "chapter": 5,
                    "exercise_no": "5.5",
                    "label": "Exercise 5.5",
                    "printed_pages": [108, 109],
                },
                {
                    "scope": "question",
                    "chapter": 3,
                    "exercise_no": "review 3",
                    "label": "Review Exercise 3",
                    "question_nos": ["3", "6 to 8"],
                    "printed_pages": [80],
                },
            ],
        }
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(payload)}]}}
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cfg = AiSyllabusConfig(mode="ai", provider="gemini", api_key="secret-free-key")
    rules, warnings, fmt = parse_syllabus_with_ai(
        filename="custom_board.txt",
        raw_text="Skip Unit 1.3.3 pages 11-13, full Exercise 5.5, Review 3 Q3, 6-8.",
        default_action="exclude",
        start_num=1,
        config=cfg,
        client=client,
    )

    assert fmt == "ai_gemini"
    assert warnings == []
    assert captured["key"] == "secret-free-key"
    assert "gemini-2.5-flash:generateContent" in captured["url"]
    assert len(rules) == 6
    assert rules[0].extra["section_no"] == "1.3.3"
    assert rules[1].scope == "exercise" and rules[1].extra["exercise_no"] == "5.5"
    assert [r.extra["question_no"] for r in rules[2:]] == ["3", "6", "7", "8"]
    # Verify secret key is never leaked into rule text
    assert all("secret-free-key" not in r.source_text for r in rules)


def test_parse_syllabus_with_gemini_error_messages_never_leak_key():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "API key not valid"}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cfg = AiSyllabusConfig(mode="ai", provider="gemini", api_key="bad-key-12345")
    with pytest.raises(ValueError, match="Invalid Google Gemini API key") as exc_info:
        parse_syllabus_with_ai(
            filename="syl.txt",
            raw_text="Exclude Chapter 2",
            config=cfg,
            client=client,
        )
    assert "bad-key-12345" not in str(exc_info.value)


def test_parse_syllabus_with_ollama_mock_and_include_mode():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        req_json = json.loads(request.content.decode("utf-8"))
        assert req_json["model"] == "qwen2.5:7b"
        assert req_json["format"] == "json"
        ai_out = {
            "detected_action": "include",
            "items": [
                {"scope": "chapter", "chapter": 4, "title": "Chapter 4", "printed_pages": []},
                {"scope": "page_range", "chapter": 2, "title": "Pages 25-28", "printed_pages": [25, 26, 27, 28]},
            ],
        }
        return httpx.Response(
            200,
            json={"message": {"role": "assistant", "content": json.dumps(ai_out)}},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cfg = AiSyllabusConfig(mode="ai", provider="ollama", model="qwen2.5:7b")
    rules, warnings, fmt = parse_syllabus_with_ai(
        filename="syllabus.txt",
        raw_text="Only Chapter 4 and pages 25 to 28 are included.",
        default_action="include",
        config=cfg,
        client=client,
    )
    assert fmt == "ai_ollama"
    assert warnings == []
    assert len(rules) == 2
    assert all(r.action == "include" and r.mark_style == "highlight" for r in rules)


def test_ingest_auto_mode_prefers_free_offline_table_and_falls_back_to_ai(tmp_path: Path, monkeypatch):
    # Fake image OCR returning unstructured prose (no 2-col or 5-col table headers)
    monkeypatch.setattr(
        "smartbook.syllabus_ingest.ocr_image_bytes",
        lambda _bytes: [OcrLine("Students will only skip unit 3 exercise 3.2 Q4", 0.1, 0.2, 0.8, 0.24, 0.99)],
    )
    called = {"ai": 0}

    def fake_ai(**kwargs):
        called["ai"] += 1
        assert kwargs["config"].api_key == "k-free"
        from smartbook.models import Rule

        return [Rule(id="R-001", scope="question", target="Exercise 3.2 Q.4", extra={"chapter": 3, "exercise_no": "3.2", "question_no": "4"})], [], "ai_gemini"

    monkeypatch.setattr("smartbook.syllabus_ingest.parse_syllabus_with_ai", fake_ai)
    rules, _warns, fmt = ingest_syllabus_file(
        "messy_syllabus.png",
        b"fake-image-bytes",
        storage_root=tmp_path,
        ai_config=AiSyllabusConfig(mode="auto", provider="gemini", api_key="k-free"),
    )
    assert called["ai"] == 1
    assert fmt == "ai_gemini"
    assert rules[0].extra["exercise_no"] == "3.2"

    # Now if offline 2-col table IS present, AI must NOT be called even if a key is provided!
    monkeypatch.setattr(
        "smartbook.syllabus_ingest.ocr_image_bytes",
        lambda _bytes: [
            OcrLine("Name of the Unit", 0.13, 0.15, 0.28, 0.17, 0.99),
            OcrLine("Excluded Content", 0.38, 0.15, 0.70, 0.17, 0.99),
            OcrLine("Exercise # 2.5 (Complete); Page # 41.", 0.32, 0.25, 0.70, 0.27, 0.99),
        ],
    )
    rules2, _w2, fmt2 = ingest_syllabus_file(
        "structured_table.png",
        b"fake-image-bytes",
        storage_root=tmp_path,
        ai_config=AiSyllabusConfig(mode="auto", provider="gemini", api_key="k-free"),
    )
    assert called["ai"] == 1  # unchanged — AI skipped!
    assert fmt2 == "smart_syllabus_table"
    assert rules2[0].scope == "exercise" and rules2[0].extra["exercise_no"] == "2.5"
