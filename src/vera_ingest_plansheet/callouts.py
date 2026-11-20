"""Callout edges parsed from PDF text, not from the vision model."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .extract import TextSpan
from .text_fill import join_spans, spans_in_bbox

_SHEET = r"[A-Z]{1,3}[-.]?\d{1,3}(?:\.\d+)?"
_PATTERNS = (
    re.compile(rf"SEE\s+(?:DETAIL|DET\.?)\s*(\d+)\s*/\s*({_SHEET})", re.IGNORECASE),
    re.compile(rf"(?:DETAIL|DET\.?)\s+(\d+)\s+(?:SHEET|SH\.?)\s*({_SHEET})", re.IGNORECASE),
    re.compile(rf"\b(\d+)\s*/\s*({_SHEET})\b"),
)


@dataclass(frozen=True)
class Callout:
    page_number: int
    bbox: tuple[float, float, float, float]
    text: str
    detail_number: str
    sheet_number: str


def _window_text(spans: list[TextSpan], start: int, count: int = 8) -> tuple[str, tuple[float, float, float, float]]:
    window = spans[start : start + count]
    text = join_spans(window)
    boxes = [span.bbox for span in window]
    bbox = (
        min(item[0] for item in boxes),
        min(item[1] for item in boxes),
        max(item[2] for item in boxes),
        max(item[3] for item in boxes),
    )
    return text, bbox


def find_callouts(page_number: int, spans: list[TextSpan]) -> list[Callout]:
    """Find detail references such as ``SEE DET 3/C-501`` in reading order."""
    if not spans:
        return []
    ordered = sorted(spans, key=lambda span: (round(span.bbox[1], 1), span.bbox[0]))
    found: list[Callout] = []
    seen: set[tuple[str, str, int]] = set()
    for index in range(len(ordered)):
        text, bbox = _window_text(ordered, index)
        for pattern in _PATTERNS:
            match = pattern.search(text)
            if match is None:
                continue
            detail_number, sheet_number = match.group(1), match.group(2).upper()
            key = (detail_number, sheet_number, round(bbox[1]))
            if key in seen:
                continue
            seen.add(key)
            found.append(
                Callout(
                    page_number=page_number,
                    bbox=bbox,
                    text=match.group(0),
                    detail_number=detail_number,
                    sheet_number=sheet_number,
                )
            )
            break
    return found


def page_text(spans: list[TextSpan]) -> str:
    return join_spans(sorted(spans, key=lambda span: (round(span.bbox[1], 1), span.bbox[0])))


def text_inside(spans: list[TextSpan], bbox: tuple[float, float, float, float]) -> str:
    return join_spans(spans_in_bbox(spans, bbox))
