"""Core data models for SmartBook v2.

Every input method (manual form in Phase 1, typed rules in Phase 2, OCR and
syllabus parsers in later phases) produces the same internal `Rule` structure.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

RuleAction = Literal["exclude", "include"]
RuleScope = Literal[
    "chapter",
    "topic",
    "subtopic",
    "exercise",
    "question",
    "page_range",
    "region",
]
RuleConfidence = Literal["confirmed", "needs_review"]
MarkStyle = Literal["cross", "box", "box_cross", "highlight", "strike"]


@dataclass
class Region:
    """A normalized rectangle on a 1-based page.

    Coordinates are fractions of the visible page width and height in [0.0, 1.0],
    where (0, 0) is top-left and (1, 1) is bottom-right.
    """

    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    label: str = ""

    def __post_init__(self) -> None:
        if self.page < 1:
            raise ValueError(f"Page number must be >= 1, got {self.page}")
        # Ensure coordinates are ordered and clamped to [0, 1].
        left, right = sorted((max(0.0, min(1.0, self.x0)), max(0.0, min(1.0, self.x1))))
        top, bottom = sorted((max(0.0, min(1.0, self.y0)), max(0.0, min(1.0, self.y1))))
        if right <= left or bottom <= top:
            raise ValueError("Region must have non-zero width and height.")
        self.x0, self.y0, self.x1, self.y1 = left, top, right, bottom


@dataclass
class Rule:
    """A single syllabus marking rule."""

    id: str
    action: RuleAction = "exclude"
    scope: RuleScope = "page_range"
    target: str = ""
    source_text: str = ""
    matched_pages: list[int] = field(default_factory=list)
    matched_regions: list[Region] = field(default_factory=list)
    confidence: RuleConfidence = "confirmed"
    mark_style: MarkStyle = "cross"
    # Whole-chapter option: draw a top "EXCLUDED" banner on every page (in addition
    # to a box on the chapter's first page) instead of a diagonal cross.
    chapter_banner: bool = False
    # Visual tuning so marks stay clear without obscuring underlying diagrams.
    opacity: float = 0.35
    thickness: float = 2.5
    # Parser/locator details (chapter, printed pages, question number, ...).
    extra: dict[str, Any] = field(default_factory=dict)
    # Plain-language explanation shown to the student (why needs_review, where it was found).
    note: str = ""

    def __post_init__(self) -> None:
        # Keep page list sorted, unique, and valid (1-based).
        self.matched_pages = sorted({int(p) for p in self.matched_pages if int(p) >= 1})
        self.opacity = max(0.08, min(0.95, float(self.opacity)))
        self.thickness = max(0.5, min(12.0, float(self.thickness)))

    def to_dict(self) -> dict[str, Any]:
        """Serialize rule to a plain dictionary (ready for JSON export)."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Rule":
        """Deserialize rule from a dictionary."""
        regions = [
            r if isinstance(r, Region) else Region(**r)
            for r in data.get("matched_regions", [])
        ]
        return cls(
            id=str(data["id"]),
            action=data.get("action", "exclude"),
            scope=data.get("scope", "page_range"),
            target=str(data.get("target", "")),
            source_text=str(data.get("source_text", "")),
            matched_pages=list(data.get("matched_pages", [])),
            matched_regions=regions,
            confidence=data.get("confidence", "confirmed"),
            mark_style=data.get("mark_style", "cross"),
            chapter_banner=bool(data.get("chapter_banner", False)),
            opacity=float(data.get("opacity", 0.35)),
            thickness=float(data.get("thickness", 2.5)),
            extra=dict(data.get("extra", {})),
            note=str(data.get("note", "")),
        )


@dataclass
class MarkRecord:
    """Audit log entry linking a single drawn PDF mark back to its rule."""

    rule_id: str
    rule_target: str
    page: int
    mark_kind: str
    rect_points: tuple[float, float, float, float]
    source_text: str
