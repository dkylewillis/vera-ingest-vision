"""Run one sheet through the vision layout call without writing an archive."""

from __future__ import annotations

from typing import Any

from vera_ingest.extraction import embedding_preview, validate_extraction_manifest

from .manifest import is_inputs_instance, is_inputs_schema, load_inputs, runtime_manifest
from .options import PlansheetOptions
from .pipeline import _cache, _layout_page, _open_pdf
from .vlm import VlmClient, require_credential


def preview_page(
    pdf_path: str,
    *,
    page_number: int = 1,
    manifest: dict[str, Any] | None = None,
    pipeline_options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return boxes, attribute values, and the embedding text for one page."""
    options = dict(pipeline_options or {})
    options.pop("extraction_manifest", None)
    config = PlansheetOptions.from_mapping(options)
    require_credential(config)
    if manifest is None:
        raise ValueError("plansheet needs an extraction manifest")
    manifest = load_inputs(manifest)
    if is_inputs_schema(manifest) or is_inputs_instance(manifest):
        manifest = runtime_manifest(manifest)
    parsed = validate_extraction_manifest(manifest, require_regions=True)
    document = _open_pdf(pdf_path)
    try:
        if page_number < 1 or page_number > document.page_count:
            raise ValueError(f"Page {page_number} is outside this PDF")
        page = document[page_number - 1]
        if page.rotation:
            page.remove_rotation()
        client = VlmClient(config)
        regions, hint, attributes = _layout_page(
            client,
            _cache(config),
            config,
            "",
            page_number,
            page,
            parsed.as_dict(),
            parsed.content_hash(),
        )
    finally:
        document.close()
    data = parsed.as_dict()
    page_record = {
        "page_number": page_number,
        "sheet_type": hint.get("sheet_type") or "",
        "pdf_text": "",
        "attributes": attributes,
    }
    from .attributes import merge_set_attributes

    merged = merge_set_attributes(data, [page_record])
    structure = embedding_preview(parsed, merged["values"])
    return {
        "ok": True,
        "page_number": page_number,
        "sheet": hint,
        "regions": [
            {
                "region_type": item.get("region_type"),
                "title": item.get("title") or "",
                "bbox": list(item.get("bbox") or []),
                "description": item.get("description") or "",
            }
            for item in regions
        ],
        "values": merged["values"],
        "provenance": merged["provenance"],
        "embedding": structure,
    }
