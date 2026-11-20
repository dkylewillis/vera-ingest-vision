"""Assign PDF text to layout boxes and snap boxes toward real title words."""

from __future__ import annotations

import re

from .extract import TextSpan

_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9./-]*")


def _center(bbox: tuple[float, float, float, float]) -> tuple[float, float]:
    return (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2


def spans_in_bbox(
    spans: list[TextSpan],
    bbox: tuple[float, float, float, float],
) -> list[TextSpan]:
    """Spans whose center falls inside ``bbox``, reading order top-to-bottom."""
    chosen = [span for span in spans if _inside(_center(span.bbox), bbox)]
    chosen.sort(key=lambda span: (round(span.bbox[1], 1), span.bbox[0]))
    return chosen


def _inside(point: tuple[float, float], bbox: tuple[float, float, float, float]) -> bool:
    return bbox[0] <= point[0] <= bbox[2] and bbox[1] <= point[1] <= bbox[3]


def join_spans(spans: list[TextSpan]) -> str:
    """Join spans into lines when their baselines are close."""
    if not spans:
        return ""
    lines: list[list[str]] = [[spans[0].text]]
    baseline = spans[0].bbox[1]
    for span in spans[1:]:
        if abs(span.bbox[1] - baseline) <= 4:
            lines[-1].append(span.text)
        else:
            lines.append([span.text])
            baseline = span.bbox[1]
    return "\n".join(" ".join(words) for words in lines)


def tokens(text: str) -> list[str]:
    return [match.group(0).lower() for match in _TOKEN.finditer(text or "")]


def text_is_scrambled(text: str) -> bool:
    """True when extracted drawing text is mostly fragments, as on a scanned sheet.

    Real titles such as ``CONCRETE FLUME`` are left alone. A scan layer such as
    ``(a) 8 N LL) a KE ow`` is mostly one- and two-letter tokens.
    """
    alpha = [token for token in tokens(text) if any(character.isalpha() for character in token)]
    if len(alpha) < 4:
        return False
    short = sum(1 for token in alpha if len(token) <= 2)
    return short / len(alpha) >= 0.45


def title_in_text(title: str, text: str) -> bool:
    """True when the distinctive words of ``title`` appear in ``text``."""
    wanted = [token for token in tokens(title) if len(token) > 1]
    if not wanted:
        return True
    haystack = set(tokens(text))
    return all(token in haystack for token in wanted)


def snap_bbox(
    bbox: tuple[float, float, float, float],
    spans: list[TextSpan],
    title: str,
    *,
    page_rect: tuple[float, float, float, float],
    margin: float = 72.0,
) -> tuple[float, float, float, float]:
    """Grow a box so nearby PDF words that match ``title`` are included."""
    wanted = {token for token in tokens(title) if len(token) > 1}
    if not wanted:
        return _clamp(bbox, page_rect)
    search = (
        bbox[0] - margin,
        bbox[1] - margin,
        bbox[2] + margin,
        bbox[3] + margin,
    )
    hits = [
        span.bbox
        for span in spans
        if _inside(_center(span.bbox), search) and tokens(span.text) and set(tokens(span.text)) & wanted
    ]
    if not hits:
        return _clamp(bbox, page_rect)
    grown = (
        min([bbox[0], *(item[0] for item in hits)]),
        min([bbox[1], *(item[1] for item in hits)]),
        max([bbox[2], *(item[2] for item in hits)]),
        max([bbox[3], *(item[3] for item in hits)]),
    )
    return _clamp(grown, page_rect)


def norm_bbox_to_page(
    bbox: tuple[float, float, float, float],
    clip: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    """Map a 0–1000 box inside a tile clip into page points."""
    x0, y0, x1, y1 = bbox
    left, top, right, bottom = clip
    width = right - left
    height = bottom - top

    def scale(value: float, origin: float, size: float) -> float:
        return origin + max(0.0, min(1000.0, value)) / 1000.0 * size

    return (
        scale(x0, left, width),
        scale(y0, top, height),
        scale(x1, left, width),
        scale(y1, top, height),
    )


def _clamp(
    bbox: tuple[float, float, float, float],
    page_rect: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    """Keep a box inside the page rectangle, which may not start at the origin."""
    left, top, right, bottom = page_rect
    x0, y0, x1, y1 = bbox
    x0 = min(max(x0, left), right)
    y0 = min(max(y0, top), bottom)
    x1 = min(max(x1, left), right)
    y1 = min(max(y1, top), bottom)
    if x1 <= x0:
        x1 = min(right, x0 + 1)
    if y1 <= y0:
        y1 = min(bottom, y0 + 1)
    return x0, y0, x1, y1
