"""Layout prompt and mapping of model boxes onto the page."""

from __future__ import annotations

from .schema import LAYOUT_PROMPT_VERSION, validate_layout
from .text_fill import norm_bbox_to_page
from .vocab import DETAIL_TYPES, DRAWING_REGION_TYPES, FEATURE_TYPES

__all__ = ["LAYOUT_PROMPT_VERSION", "layout_prompt", "regions_from_sheet"]


def _prompt_level(scope: object) -> str:
    """Level tag the model sees. Older manifests used set or parent for document."""
    raw = str(scope or "").strip().lower()
    if raw in {"set", "parent", "document"}:
        return "document"
    if raw in {"sheet", "region"}:
        return raw
    return ""


def _prompt_attributes(manifest: dict) -> list[dict]:
    """Document, sheet, and region fields, minus path-derived names."""
    from .manifest import _PATH_FIELDS, is_inputs_instance, is_inputs_schema, runtime_manifest

    data = runtime_manifest(manifest) if is_inputs_schema(manifest) or is_inputs_instance(manifest) else manifest
    listed = []
    for item in data.get("attributes") or []:
        name = item.get("name")
        if not name or name in _PATH_FIELDS:
            continue
        level = _prompt_level(item.get("scope"))
        if not level:
            continue
        listed.append({**item, "scope": level})
    return listed


def _attribute_line(item: dict) -> str:
    kind = item.get("type")
    extra = ""
    if kind == "enum":
        extra = " one of " + ", ".join(str(value) for value in item.get("values") or [])
    return f"- {item['name']} ({item['scope']}, {kind}{extra}): {item.get('hint')}"


def layout_prompt(manifest: dict | None = None) -> str:
    if not manifest:
        raise ValueError("plansheet needs an extraction manifest")
    data = manifest
    kinds = ", ".join(str(item.get("name")) for item in data.get("regions") or [])
    attributes = "\n".join(_attribute_line(item) for item in _prompt_attributes(data)) or "(none)"
    drawings = ", ".join(
        kind for kind in ("detail", "plan_view", "profile", "section", "cross_section")
        if kind in DRAWING_REGION_TYPES
    )
    detail_types = ", ".join(DETAIL_TYPES)
    feature_types = ", ".join(FEATURE_TYPES)
    return f"""You are reading one construction plan sheet.
Return a JSON object with:
- sheet_number: the sheet id printed in the bottom-right corner, such as C-501, or ""
- sheet_title: sheet title, or ""
- sheet_type: one of cover, index, general_notes, site_layout, grading, drainage, utility, details, other
- regions: array of objects with region_type, label, title, detail_number, bbox

region_type must be one of: {kinds}.
bbox is [x0, y0, x1, y1] in a 0-1000 grid covering THIS image, origin top-left.
Include the title block, notes, schedules, legend, and every detail, plan, profile, or section you can see.
detail_number is the bubble number for a detail (for example "4"), else "".
title is the printed title of that region, else "".
For region_type {drawings}, also include:
- description: one or two sentences about what the drawing shows
- detail_type: one of {detail_types}. Match the printed title. Use other when none fit.
- detail_type_label: free label when detail_type is other, else ""
- feature_type: one of {feature_types}
- feature_type_label: free label when feature_type is other, else ""
detail_type and feature_type are region-level fields. Put them on that drawing region. Do not put them in the attributes array.
Do not transcribe notes, schedules, or legends. Only locate those regions.
Also return attributes: an array of objects with name, value, and quote for the document and sheet fields below. Each line is name (level, type): hint.
A document value must be identical on every page of the set. Read it when this sheet shows it.
A sheet value is for this page only.
A region field, such as detail type and feature type, belongs on the individual drawing region. Do not put region fields in this attributes array.
Use "" when this sheet does not show a document or sheet field. quote is a short span copied from the sheet.
{attributes}
Return JSON only."""


def regions_from_sheet(
    payload: dict,
    page_rect: tuple[float, float, float, float],
    manifest: dict | None = None,
) -> dict:
    """Validate the sheet response and convert boxes to page points."""
    names = None
    definitions = None
    if manifest is not None:
        names = tuple(str(item.get("name")) for item in manifest.get("regions") or [])
        definitions = [
            item
            for item in manifest.get("attributes") or []
            if item.get("scope") in {"set", "parent", "document", "sheet"}
        ]
    layout = validate_layout(payload, region_names=names, attribute_defs=definitions)
    mapped = []
    for region in layout["regions"]:
        mapped.append({**region, "bbox": norm_bbox_to_page(region["bbox"], page_rect)})
    return {**layout, "regions": mapped}
