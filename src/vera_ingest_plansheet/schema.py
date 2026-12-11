"""Validate VLM JSON for the layout and describe tasks."""

from __future__ import annotations

from typing import Any

from .vocab import DETAIL_TYPES, FEATURE_TYPES, REGION_TYPES, SHEET_TYPES, coerce_enum

LAYOUT_PROMPT_VERSION = "layout.v3"
DESCRIBE_PROMPT_VERSION = "describe.v3"


class SchemaError(ValueError):
    """The model returned JSON that does not match the task schema."""


def _bbox(value: Any) -> tuple[float, float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise SchemaError("bbox must be four numbers")
    try:
        coords = tuple(float(item) for item in value)
    except (TypeError, ValueError) as exc:
        raise SchemaError("bbox values must be numbers") from exc
    x0, y0, x1, y1 = coords
    if x1 <= x0 or y1 <= y0:
        raise SchemaError("bbox must have positive width and height")
    return x0, y0, x1, y1


def validate_layout(
    payload: Any,
    *,
    region_names: tuple[str, ...] | None = None,
    attribute_defs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return a normalized layout object or raise :class:`SchemaError`."""
    if not isinstance(payload, dict):
        raise SchemaError("layout response must be an object")
    allowed_regions = region_names or REGION_TYPES
    raw_regions = payload.get("regions")
    if not isinstance(raw_regions, list) or not raw_regions:
        raise SchemaError("layout response needs a non-empty regions array")
    regions: list[dict[str, Any]] = []
    for raw in raw_regions:
        if not isinstance(raw, dict):
            raise SchemaError("each region must be an object")
        region_type, label = coerce_enum(str(raw.get("region_type") or ""), allowed_regions)
        if region_type == "other" and not label:
            label = str(raw.get("label") or "").strip()
        detail_type, detail_label = _optional_enum(raw, "detail_type", DETAIL_TYPES)
        feature_type, feature_label = _optional_enum(raw, "feature_type", FEATURE_TYPES)
        regions.append(
            {
                "region_type": region_type,
                "label": label or str(raw.get("label") or "").strip(),
                "title": str(raw.get("title") or "").strip(),
                "detail_number": str(raw.get("detail_number") or "").strip(),
                "bbox": _bbox(raw.get("bbox")),
                "description": str(raw.get("description") or "").strip(),
                "detail_type": detail_type,
                "detail_type_label": detail_label,
                "feature_type": feature_type,
                "feature_type_label": feature_label,
            }
        )
    sheet_type, sheet_type_label = coerce_enum(str(payload.get("sheet_type") or ""), SHEET_TYPES)
    return {
        "regions": regions,
        "attributes": _layout_attributes(payload, attribute_defs or []),
        "sheet_number": str(payload.get("sheet_number") or "").strip(),
        "sheet_title": str(payload.get("sheet_title") or "").strip(),
        "sheet_type": sheet_type,
        "sheet_type_label": sheet_type_label,
    }


def _layout_attributes(payload: dict[str, Any], definitions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    raw = payload.get("attributes") or []
    if not isinstance(raw, list):
        raise SchemaError("attributes must be an array")
    known = {str(item.get("name")): item for item in definitions}
    kept: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if name not in known:
            continue
        kept.append(
            {
                "name": name,
                "value": item.get("value"),
                "quote": str(item.get("quote") or "").strip(),
            }
        )
    return kept


def _optional_enum(raw: dict[str, Any], name: str, allowed: tuple[str, ...]) -> tuple[str, str]:
    """Coerce a type the model sent. An omitted type stays empty, not ``other``."""
    text = str(raw.get(name) or "").strip()
    extra = str(raw.get(f"{name}_label") or "").strip()
    if not text:
        return "", extra
    value, label = coerce_enum(text, allowed)
    return value, label or extra


def _folded(payload: dict[str, Any]) -> dict[str, Any]:
    """Lower-case keys, and lift one nested object models sometimes wrap around the fields."""
    folded: dict[str, Any] = {}
    for key, value in payload.items():
        folded[str(key).strip().lower()] = value
    for name in ("result", "data", "output", "response"):
        nested = folded.get(name)
        if not isinstance(nested, dict):
            continue
        for key, value in nested.items():
            folded.setdefault(str(key).strip().lower(), value)
    return folded


def _text_value(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        parts = [str(item).strip() for item in value if str(item).strip()]
        return " ".join(parts)
    return ""


def _field(payload: dict[str, Any], *names: str) -> str:
    for name in names:
        text = _text_value(payload.get(name))
        if text:
            return text
    return ""


def validate_describe(payload: Any) -> dict[str, str]:
    """Return normalized description fields or raise :class:`SchemaError`."""
    if not isinstance(payload, dict):
        raise SchemaError("describe response must be an object")
    payload = _folded(payload)
    detail_type, detail_label = coerce_enum(str(payload.get("detail_type") or ""), DETAIL_TYPES)
    feature_type, feature_label = coerce_enum(str(payload.get("feature_type") or ""), FEATURE_TYPES)
    description = _field(payload, "description", "caption", "summary", "desc", "text")
    purpose = _field(payload, "purpose")
    if not description:
        description = purpose
    if not description:
        label = detail_label or ("" if detail_type == "other" else detail_type.replace("_", " "))
        material = _field(payload, "material")
        description = " ".join(part for part in (label, material) if part).strip()
    if not description:
        raise SchemaError("describe response needs a description")
    return {
        "description": description,
        "detail_type": detail_type,
        "detail_type_label": detail_label or _field(payload, "detail_type_label"),
        "feature_type": feature_type,
        "feature_type_label": feature_label or _field(payload, "feature_type_label"),
        "material": _field(payload, "material"),
        "structure_type": _field(payload, "structure_type"),
        "pipe_size": _field(payload, "pipe_size"),
        "purpose": purpose,
        "evidence_quote": _field(payload, "evidence_quote"),
        "printed_title": _field(payload, "printed_title", "title"),
    }
