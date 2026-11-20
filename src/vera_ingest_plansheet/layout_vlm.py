"""Layout prompt and mapping of model boxes onto the page."""

from __future__ import annotations

from .schema import LAYOUT_PROMPT_VERSION, validate_layout
from .text_fill import norm_bbox_to_page
from .vocab import DETAIL_TYPES, DRAWING_REGION_TYPES, FEATURE_TYPES, REGION_TYPES

__all__ = ["LAYOUT_PROMPT_VERSION", "layout_prompt", "regions_from_sheet"]


def layout_prompt() -> str:
    kinds = ", ".join(REGION_TYPES)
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
Do not transcribe notes, schedules, or legends. Only locate those regions.
Return JSON only."""


def regions_from_sheet(payload: dict, page_rect: tuple[float, float, float, float]) -> dict:
    """Validate the sheet response and convert boxes to page points."""
    layout = validate_layout(payload)
    mapped = []
    for region in layout["regions"]:
        mapped.append({**region, "bbox": norm_bbox_to_page(region["bbox"], page_rect)})
    return {**layout, "regions": mapped}
