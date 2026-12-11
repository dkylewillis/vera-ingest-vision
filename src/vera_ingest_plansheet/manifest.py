"""Plansheet inputs, as one JSON Schema document.

Plugin inputs are declared with JSON Schema, under the name ``inputs``.
That document covers reader settings (model, backend, URL, image size, DPI)
and the extract list (fields and regions). A field card is a nested object:
name, kind, what to look for, and the search-text checkbox. The schema is the
source of truth. A UI builder such as React JSON Schema Form renders it.
``construction_manifest()`` is the construction template. It is not applied
unless a caller passes it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from vera_ingest.extraction import validate_extraction_manifest

from .vocab import DETAIL_TYPES, DRAWING_REGION_TYPES, FEATURE_TYPES, REGION_TYPES, SHEET_TYPES

SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"
INPUTS_SCHEMA_ID = "vera://plansheet/inputs/construction"

_REGION_HINTS = {
    "title_block": "Title block with the sheet id and title.",
    "sheet_index": "Sheet index listing the set.",
    "general_notes": "General notes for the set.",
    "legend": "Legend of symbols on the sheet.",
    "schedule": "Schedule of items such as pipes or fixtures.",
    "table": "Table of site data or quantities.",
    "detail": "Construction detail drawing.",
    "plan_view": "Plan view of the site.",
    "profile": "Profile along an alignment.",
    "section": "Section through the work.",
    "cross_section": "Cross section of a road or channel.",
    "key_map": "Key map locating this sheet.",
    "revision_block": "Revision history block.",
    "stamp": "Professional stamp or seal.",
    "other": "Other region on the sheet.",
}

CONSTRUCTION_ID = "construction"
CONSTRUCTION_VERSION = 1
_PATH_FIELDS = frozenset({"cd_project_number", "cd_phase"})


def _field(
    name: str,
    kind: str,
    scope: str,
    hint: str,
    *,
    title: str = "",
    values: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    card: dict[str, Any] = {
        "name": name,
        "kind": kind,
        "scope": scope,
        "embed": False,
        "hint": hint,
    }
    if title:
        card["title"] = title
    if values:
        card["values"] = list(values)
    return card


def _document_fields() -> list[dict[str, Any]]:
    """Set-wide fields. Convert copies each value onto every chunk in the set."""
    return [
        _field(
            "cd_project_number",
            "string",
            "document",
            "Project number from the file path, such as 1093.1301.",
            title="Project number",
        ),
        _field(
            "cd_phase",
            "enum",
            "document",
            "Issue phase named in the file or folder path.",
            title="Phase",
            values=["asbuilt", "conformed", "permit", "bid", "ifc"],
        ),
        _field(
            "project_type",
            "enum",
            "document",
            "Development type stated on the cover sheet or site data table.",
            title="Project type",
            values=["residential", "commercial", "industrial", "institutional", "other"],
        ),
        _field(
            "city",
            "string",
            "document",
            "City of the site, such as Peachtree City, from the cover or title sheet.",
            title="City",
        ),
        _field(
            "lot_acres",
            "number",
            "document",
            "Total site acreage from the site data table, as a number of acres.",
            title="Lot acres",
        ),
        _field(
            "building_sqft",
            "number",
            "document",
            "Building floor area in square feet from the site data or cover sheet.",
            title="Building area",
        ),
    ]


def _sheet_fields() -> list[dict[str, Any]]:
    """Fields that belong on one sheet, plus region fields that stay on one region."""
    return [
        _field(
            "cd_sheet_number",
            "string",
            "sheet",
            "Sheet id printed in the title block.",
            title="Sheet number",
        ),
        _field(
            "scale",
            "string",
            "sheet",
            "Drawing scale printed on the sheet.",
            title="Scale",
        ),
        _field(
            "cd_sheet_title",
            "string",
            "sheet",
            "Sheet title printed in the title block.",
            title="Title",
        ),
        _field(
            "cd_sheet_type",
            "enum",
            "sheet",
            "Kind of sheet, such as details, grading, or drainage.",
            title="Sheet type",
            values=SHEET_TYPES,
        ),
        _field(
            "cd_detail_type",
            "enum",
            "region",
            "Controlled type of a detail, matched from its printed title.",
            title="Detail type",
            values=DETAIL_TYPES,
        ),
        _field(
            "cd_feature_type",
            "enum",
            "region",
            "Site feature drawn on a plan view.",
            title="Feature type",
            values=FEATURE_TYPES,
        ),
    ]


def _construction_document() -> dict[str, Any]:
    return {
        "fields": _document_fields(),
        "sheets": [
            {
                "name": "sheet",
                "title": "Sheet",
                "fields": _sheet_fields(),
                "regions": _construction_regions(),
            }
        ],
    }


def _construction_regions() -> list[dict[str, Any]]:
    return [
        {
            "name": name,
            "hint": _REGION_HINTS.get(name, name.replace("_", " ")),
            "crop": name in DRAWING_REGION_TYPES,
        }
        for name in REGION_TYPES
    ]


def _field_card_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "title": "Field",
        "additionalProperties": False,
        "properties": {
            "name": {"type": "string", "title": "Name"},
            "title": {"type": "string", "title": "Label"},
            "kind": {
                "type": "string",
                "title": "Kind",
                "enum": ["string", "number", "enum"],
            },
            "hint": {"type": "string", "title": "What to look for"},
            "embed": {
                "type": "boolean",
                "title": "Include the value in search text",
                "default": False,
            },
            "scope": {
                "type": "string",
                "title": "Level",
                "description": (
                    "Document copies the value onto every chunk in the set. "
                    "Sheet copies it onto chunks from that sheet. "
                    "Region keeps it on the one region that produced it."
                ),
                "enum": ["document", "sheet", "region"],
                "default": "document",
            },
            "values": {
                "type": "array",
                "title": "Choices",
                "items": {"type": "string"},
            },
        },
        "required": ["name", "kind", "hint", "embed", "scope"],
    }


def _sheet_entry_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "title": "Sheet",
        "description": "Fields and regions recorded from one sheet.",
        "additionalProperties": False,
        "properties": {
            "name": {"type": "string", "title": "Name", "default": "sheet"},
            "title": {"type": "string", "title": "Label"},
            "fields": {
                "type": "array",
                "title": "Fields",
                "items": {"$ref": "#/$defs/fieldCard"},
            },
            "regions": {
                "type": "array",
                "title": "Regions",
                "items": {"$ref": "#/$defs/regionCard"},
            },
        },
        "required": ["name", "fields", "regions"],
    }


def _region_card_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "title": "Region",
        "additionalProperties": False,
        "properties": {
            "name": {"type": "string", "title": "Name"},
            "hint": {"type": "string", "title": "What it is"},
            "crop": {"type": "boolean", "title": "Keep an image of this region"},
        },
        "required": ["name", "hint", "crop"],
    }


def _settings_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "title": "Settings",
        "description": "How the reader runs. These are not extracted from the sheet.",
        "additionalProperties": False,
        "properties": {
            "vlm_backend": {
                "type": "string",
                "title": "Vision backend",
                "enum": ["openai_compatible", "ollama"],
                "default": "openai_compatible",
            },
            "vlm_model": {
                "type": "string",
                "title": "Default vision model",
                "default": "google/gemini-3-flash-preview",
            },
            "vlm_fallback_model": {
                "type": "string",
                "title": "Backup vision model",
                "default": "qwen/qwen2.5-vl-72b-instruct",
            },
            "vlm_base_url": {
                "type": "string",
                "title": "Vision base URL",
                "default": "https://openrouter.ai/api/v1",
            },
            "tile_px": {
                "type": "integer",
                "title": "Sheet image size",
                "minimum": 512,
                "maximum": 4096,
                "default": 2048,
            },
            "layout_dpi": {
                "type": "integer",
                "title": "Layout render DPI",
                "minimum": 36,
                "maximum": 150,
                "default": 72,
            },
            "crop_dpi": {
                "type": "integer",
                "title": "Detail crop DPI",
                "minimum": 72,
                "maximum": 300,
                "default": 150,
            },
            "ocr_dpi": {
                "type": "integer",
                "title": "Drawn-text OCR DPI",
                "minimum": 72,
                "maximum": 400,
                "default": 200,
            },
            "cache": {
                "type": "boolean",
                "title": "Cache vision responses",
                "default": True,
            },
        },
        "required": [
            "vlm_backend",
            "vlm_model",
            "vlm_base_url",
            "tile_px",
            "layout_dpi",
            "crop_dpi",
            "ocr_dpi",
        ],
    }


def construction_manifest() -> dict[str, Any]:
    """Return the construction inputs as a JSON Schema document.

    The returned object is the form. ``runtime_manifest`` projects its default
    extract list into the attribute map the converter still stamps on an archive.
    """
    return {
        "$schema": SCHEMA_DIALECT,
        "$id": INPUTS_SCHEMA_ID,
        "title": "Plansheet inputs",
        "description": (
            "Settings choose how the reader runs. Extract nests set-wide fields "
            "under Document and each sheet's fields and regions under that document."
        ),
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "settings": {"$ref": "#/$defs/settings"},
            "extract": {"$ref": "#/$defs/extract"},
        },
        "required": ["settings", "extract"],
        "$defs": {
            "settings": _settings_schema(),
            "fieldCard": _field_card_schema(),
            "regionCard": _region_card_schema(),
            "sheetEntry": _sheet_entry_schema(),
            "extract": {
                "type": "object",
                "title": "Extract",
                "description": "Document holds set-wide fields. Each sheet under it holds that sheet's fields and regions.",
                "additionalProperties": False,
                "properties": {
                    "document": {
                        "type": "object",
                        "title": "Document",
                        "description": "Set-wide fields, and the sheets that belong to this set.",
                        "additionalProperties": False,
                        "default": _construction_document(),
                        "properties": {
                            "fields": {
                                "type": "array",
                                "title": "Fields",
                                "items": {"$ref": "#/$defs/fieldCard"},
                            },
                            "sheets": {
                                "type": "array",
                                "title": "Sheets",
                                "items": {"$ref": "#/$defs/sheetEntry"},
                            },
                        },
                        "required": ["fields", "sheets"],
                    },
                },
                "required": ["document"],
            },
        },
    }


def inputs_schema() -> dict[str, Any]:
    """The construction inputs schema. Same document as ``construction_manifest``."""
    return construction_manifest()


def load_inputs(document: Any) -> Any:
    """Return a dict when ``document`` is JSON text or a path to a JSON file."""
    if not isinstance(document, str):
        return document
    text = document.strip()
    if text.startswith("{"):
        return json.loads(text)
    path = Path(text)
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return document


def is_inputs_schema(document: dict[str, Any] | None) -> bool:
    """True when ``document`` is this plugin's JSON Schema inputs document."""
    return isinstance(document, dict) and document.get("$schema") == SCHEMA_DIALECT and "$defs" in document


def is_inputs_instance(document: dict[str, Any] | None) -> bool:
    """True when ``document`` is a filled inputs form: settings plus extract."""
    return (
        isinstance(document, dict)
        and isinstance(document.get("settings"), dict)
        and isinstance(document.get("extract"), dict)
    )


def _field_level(field: dict[str, Any]) -> str:
    """Document, sheet, or region. Older manifests used ``set`` or ``parent`` for document."""
    raw = str(field.get("level") or field.get("scope") or "document").strip().lower()
    if raw in {"set", "parent"}:
        return "document"
    if raw in {"document", "sheet", "region"}:
        return raw
    return "document"


def _walk_document(node: Any) -> tuple[list[Any], list[Any]]:
    """Collect field cards and region cards from a document object."""
    if not isinstance(node, dict):
        return [], []
    fields = [item for item in node.get("fields") or [] if isinstance(item, dict)]
    regions: list[Any] = []
    for sheet in node.get("sheets") or []:
        if not isinstance(sheet, dict):
            continue
        fields.extend(item for item in sheet.get("fields") or [] if isinstance(item, dict))
        regions.extend(item for item in sheet.get("regions") or [] if isinstance(item, dict))
    return fields, regions


def _extract_lists(document: dict[str, Any]) -> tuple[list[Any], list[Any]] | None:
    if is_inputs_schema(document):
        extract = document["$defs"]["extract"]["properties"]
        node = extract.get("document")
        if not isinstance(node, dict):
            node = extract.get("parent")
        if isinstance(node, dict) and isinstance(node.get("default"), dict):
            return _walk_document(node["default"])
        return list(extract.get("fields", {}).get("default") or []), list(
            extract.get("regions", {}).get("default") or []
        )
    if is_inputs_instance(document):
        extract = document["extract"]
        node = extract.get("document")
        if not isinstance(node, dict):
            node = extract.get("parent")
        if isinstance(node, dict):
            return _walk_document(node)
        return list(extract.get("fields") or []), list(extract.get("regions") or [])
    return None


def runtime_manifest(schema: dict[str, Any] | None = None) -> dict[str, Any]:
    """Project an inputs schema or a filled inputs form into converter metadata."""
    document = construction_manifest() if schema is None else schema
    lists = _extract_lists(document)
    if lists is None:
        raise ValueError("plansheet inputs need a JSON Schema or a settings and extract form")
    fields, region_cards = lists
    attributes = []
    for field in fields:
        if not isinstance(field, dict) or not field.get("name"):
            continue
        item: dict[str, Any] = {
            "name": field["name"],
            "type": field.get("kind") or field.get("type") or "string",
            "scope": _field_level(field),
            "embed": bool(field.get("embed", False)),
            "hint": field.get("hint") or "",
        }
        if field.get("values"):
            item["values"] = list(field["values"])
        attributes.append(item)
    regions = [
        {"name": region["name"], "hint": region.get("hint") or "", "crop": bool(region.get("crop", False))}
        for region in region_cards
        if isinstance(region, dict) and region.get("name")
    ]
    return validate_extraction_manifest(
        {
            "id": CONSTRUCTION_ID,
            "version": CONSTRUCTION_VERSION,
            "attributes": attributes,
            "regions": regions,
        }
    ).as_dict()


def metadata_map_document(manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    """Field cards this plugin emits onto each archive at ingest time."""
    from vera_ingest.extraction import field_cards_document

    if manifest is None or is_inputs_schema(manifest) or is_inputs_instance(manifest):
        data = runtime_manifest(manifest)
    else:
        data = manifest
    return field_cards_document(data)


def vision_attributes(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Set-scoped attributes the vision model should read. Path fields stay path-derived."""
    data = runtime_manifest(manifest) if is_inputs_schema(manifest) or is_inputs_instance(manifest) else manifest
    return [
        item
        for item in data.get("attributes") or []
        if item.get("scope") in {"set", "parent", "document", "sheet"} and item.get("name") not in _PATH_FIELDS
    ]
