"""Sheet numbers from the cover index and the bottom-right corner."""

from __future__ import annotations

import re
from collections.abc import Sequence

from .extract import TextSpan

# Bottom-right band of the page, where a sheet id is printed in the title block.
# Coordinates are fractions of the page, origin top-left.
_CORNER = 0.85
_SHEET_TOKEN = re.compile(r"[A-Z]{1,3}[-.]?\d{1,3}(?:\.\d+)?")

# A page of ordinary references is not a cover index.
_INDEX_MIN = 4


def sheet_token(text: str) -> str:
    """Return ``text`` when it is a sheet id such as ``C701`` or ``L2.2``."""
    cleaned = text.strip().strip(".,;:()[]{}").upper()
    match = _SHEET_TOKEN.fullmatch(cleaned)
    return match.group(0) if match else ""


def _canon(token: str) -> str:
    return token.upper().replace("-", "")


def _hits(spans: Sequence[TextSpan], width: float, height: float) -> list[tuple[str, float, float]]:
    if width <= 0 or height <= 0:
        return []
    found: list[tuple[str, float, float]] = []
    for span in spans:
        token = sheet_token(span.text)
        if not token:
            continue
        cx = (span.bbox[0] + span.bbox[2]) / 2
        cy = (span.bbox[1] + span.bbox[3]) / 2
        if cx < 0 or cy < 0 or cx > width or cy > height:
            continue
        found.append((token, cx / width, cy / height))
    return found


def _ids_in_reading_order(spans: Sequence[TextSpan], width: float, height: float) -> list[str]:
    ordered = sorted(spans, key=lambda span: (round(span.bbox[1], 1), span.bbox[0]))
    ids: list[str] = []
    seen: set[str] = set()
    for span in ordered:
        token = sheet_token(span.text)
        if not token:
            continue
        cx = (span.bbox[0] + span.bbox[2]) / 2
        cy = (span.bbox[1] + span.bbox[3]) / 2
        if cx < 0 or cy < 0 or cx > width or cy > height:
            continue
        key = _canon(token)
        if key in seen:
            continue
        seen.add(key)
        ids.append(token)
    return ids


def _in_band(nx: float, ny: float) -> bool:
    return nx >= _CORNER and ny >= _CORNER


def _corner_ids(pages: Sequence[tuple[Sequence[TextSpan], float, float]]) -> set[str]:
    found: set[str] = set()
    for spans, width, height in pages:
        for token, nx, ny in _hits(spans, width, height):
            if _in_band(nx, ny):
                found.add(_canon(token))
    return found


def cover_index(pages: Sequence[tuple[Sequence[TextSpan], float, float]]) -> list[str]:
    """Sheet ids from the page that lists the most of them, in reading order.

    A cover or sheet index holds the set. A drawing that mentions one or two
    other sheets does not. Fewer than four ids means there is no usable index.
    Tokens that never sit in a title-block corner, such as a project number on
    the cover, are left out of the list.
    """
    best: list[str] = []
    for spans, width, height in pages:
        ids = _ids_in_reading_order(spans, width, height)
        if len(ids) > len(best):
            best = ids
    if len(best) < _INDEX_MIN:
        return []
    corners = _corner_ids(pages)
    listed = [token for token in best if _canon(token) in corners]
    if len(listed) >= _INDEX_MIN:
        return listed
    return best


def _closer(hit: tuple[str, float, float]) -> float:
    return (1.0 - hit[1]) ** 2 + (1.0 - hit[2]) ** 2


def sheet_number_for_page(
    spans: Sequence[TextSpan],
    width: float,
    height: float,
    index: Sequence[str],
    page_number: int,
    page_count: int,
    *,
    title_block_text: str = "",
    hinted: str = "",
) -> str:
    """Sheet id printed in the bottom-right corner.

    With a cover index, use the closest corner id that is on the index. When the
    corner has exactly one id and it was left off the index, use that id. Without
    an index, use the corner id closest to the corner. An empty corner has no
    sheet number. Title-block text elsewhere on the page, and the model's hint,
    are not the sheet id.
    """
    del page_number, page_count, title_block_text, hinted
    hits = _hits(spans, width, height)
    band = [hit for hit in hits if _in_band(hit[1], hit[2])]
    if not band:
        return ""
    index_set = {_canon(item) for item in index}
    if index_set:
        allowed = [hit for hit in band if _canon(hit[0]) in index_set]
        if allowed:
            return min(allowed, key=_closer)[0]
        if len({hit[0] for hit in band}) == 1:
            return band[0][0]
        return ""
    return min(band, key=_closer)[0]
