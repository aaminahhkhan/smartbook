"""Utilities for parsing and validating 1-based page selections."""

from __future__ import annotations

import re


def parse_page_selection(spec: str, total_pages: int) -> list[int]:
    """Parse a user page specification into a sorted list of unique 1-based pages.

    Accepted examples:
      - "5"
      - "10-20"
      - "10 to 20"
      - "2, 5, 10-12, 15"

    Raises ValueError on empty input, malformed tokens, reversed ranges, or
    page numbers outside [1, total_pages].
    """
    if total_pages < 1:
        raise ValueError("PDF must have at least 1 page.")

    cleaned = spec.strip()
    if not cleaned:
        raise ValueError("Please enter at least one page number or range.")

    # Normalize common range words/dashes (e.g. "10 to 20", en-dash, em-dash).
    normalized = re.sub(r"\bto\b", "-", cleaned, flags=re.IGNORECASE)
    normalized = normalized.replace("–", "-").replace("—", "-")

    pages: set[int] = set()
    tokens = [tok.strip() for tok in re.split(r"[,;\n]+", normalized) if tok.strip()]
    if not tokens:
        raise ValueError("Please enter at least one page number or range.")

    for token in tokens:
        if "-" in token:
            parts = [p.strip() for p in token.split("-")]
            if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
                raise ValueError(f"Invalid page range: '{token}'. Use format like 10-20.")
            start, end = int(parts[0]), int(parts[1])
            if start > end:
                raise ValueError(
                    f"Start page ({start}) cannot be greater than end page ({end})."
                )
            if start < 1 or end > total_pages:
                raise ValueError(
                    f"Range {start}-{end} is out of bounds (book has {total_pages} pages)."
                )
            pages.update(range(start, end + 1))
        else:
            if not token.isdigit():
                raise ValueError(f"Invalid page number: '{token}'.")
            page_num = int(token)
            if page_num < 1 or page_num > total_pages:
                raise ValueError(
                    f"Page {page_num} is out of bounds (book has {total_pages} pages)."
                )
            pages.add(page_num)

    return sorted(pages)


def format_page_list(pages: list[int]) -> str:
    """Compact a sorted list of page numbers into readable ranges (e.g. '1-3, 5, 10-20')."""
    if not pages:
        return "None"

    sorted_pages = sorted(set(pages))
    ranges: list[str] = []
    start = prev = sorted_pages[0]

    for p in sorted_pages[1:]:
        if p == prev + 1:
            prev = p
        else:
            ranges.append(f"{start}" if start == prev else f"{start}-{prev}")
            start = prev = p

    ranges.append(f"{start}" if start == prev else f"{start}-{prev}")
    return ", ".join(ranges)
