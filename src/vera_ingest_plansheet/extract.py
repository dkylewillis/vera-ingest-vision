"""Page text spans and a single sheet render."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .options import PlansheetOptions


@dataclass(frozen=True)
class TextSpan:
    """One word or OCR span in page points, origin top-left."""

    text: str
    bbox: tuple[float, float, float, float]


@dataclass(frozen=True)
class SheetTile:
    """A rendered clip of the page and the page-point rectangle it covers."""

    png: bytes
    clip: tuple[float, float, float, float]


def _spans_from_words(words: list[Any]) -> list[TextSpan]:
    spans: list[TextSpan] = []
    for word in words:
        if len(word) < 5:
            continue
        text = str(word[4]).strip()
        if not text:
            continue
        spans.append(
            TextSpan(
                text,
                (float(word[0]), float(word[1]), float(word[2]), float(word[3])),
            )
        )
    return spans


def _spans_from_ocr_dict(layout: dict[str, Any]) -> list[TextSpan]:
    spans: list[TextSpan] = []
    for block in layout.get("blocks") or []:
        if not isinstance(block, dict) or block.get("type") not in (0, None):
            continue
        for line in block.get("lines") or []:
            if not isinstance(line, dict):
                continue
            for span in line.get("spans") or []:
                if not isinstance(span, dict):
                    continue
                text = str(span.get("text") or "").strip()
                bbox = span.get("bbox")
                if not text or not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
                    continue
                spans.append(
                    TextSpan(
                        text,
                        (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])),
                    )
                )
    return spans


def _center_inside(span: TextSpan, box: tuple[float, float, float, float]) -> bool:
    cx = (span.bbox[0] + span.bbox[2]) / 2
    cy = (span.bbox[1] + span.bbox[3]) / 2
    return box[0] <= cx <= box[2] and box[1] <= cy <= box[3]


def _merge_ocr(native: list[TextSpan], ocr: list[TextSpan]) -> list[TextSpan]:
    """Keep vector words and add OCR spans that do not sit on top of them."""
    merged = list(native)
    for span in ocr:
        if any(_center_inside(span, existing.bbox) for existing in native):
            continue
        merged.append(span)
    return merged


def extract_spans(page: Any, config: PlansheetOptions) -> list[TextSpan]:
    """Vector words, plus Tesseract spans when the sheet has almost no text."""
    spans = _spans_from_words(page.get_text("words") or [])
    alnum = sum(sum(character.isalnum() for character in span.text) for span in spans)
    area = max(float(page.rect.width) * float(page.rect.height), 1.0)
    if alnum >= 40 and alnum / area > 0.001:
        return spans
    try:
        from vera_ingest_pymupdf.parser import _ocr_page_content
    except ImportError:
        return spans
    try:
        _text, layout = _ocr_page_content(
            page,
            language="eng",
            dpi=config.ocr_dpi,
            allow_download=False,
        )
    except Exception:
        return spans
    if not isinstance(layout, dict):
        return spans
    return _merge_ocr(spans, _spans_from_ocr_dict(layout))


def render_sheet(page: Any, config: PlansheetOptions) -> SheetTile | None:
    """Render the whole sheet once. Scale down when the long side exceeds ``tile_px``."""
    zoom = config.layout_dpi / 72.0
    full = page.rect
    longest = max(float(full.width), float(full.height)) * zoom
    if config.tile_px > 0 and longest > config.tile_px:
        zoom *= config.tile_px / longest
    try:
        import fitz
    except ImportError as exc:
        raise RuntimeError("PyMuPDF is required to render plan sheets.") from exc
    pixmap = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    png = _png_bytes(pixmap)
    if png is None:
        return None
    return SheetTile(
        png,
        (float(full.x0), float(full.y0), float(full.x1), float(full.y1)),
    )


def render_crop(page: Any, bbox: tuple[float, float, float, float], dpi: int) -> bytes | None:
    """PNG of one region in page points, or None when the box misses the page.

    MuPDF raises ``code=4: Invalid bandwriter header dimensions/setup`` when a
    pixmap has no width or height. A box outside the page rectangle produces that.
    """
    bounds = page.rect
    clip = bounds.__class__(*bbox) & bounds
    if clip.is_empty or clip.width < 0.5 or clip.height < 0.5:
        return None
    pixmap = page.get_pixmap(clip=clip, dpi=dpi, alpha=False)
    return _png_bytes(pixmap)


def _png_bytes(pixmap: Any) -> bytes | None:
    if pixmap.width < 1 or pixmap.height < 1:
        return None
    return pixmap.tobytes("png")
