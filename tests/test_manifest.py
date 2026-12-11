"""Construction inputs schema and set-attribute merge."""

from jsonschema import Draft202012Validator

from vera_ingest import get_ingest_pipeline
from vera_ingest_plansheet import describe_pipeline, ensure_registered
from vera_ingest_plansheet.attributes import (
    merge_set_attributes,
    resolve_document_attributes,
    sheet_values_by_page,
    stamp_levels,
)
from vera_ingest_plansheet.layout_vlm import layout_prompt
from vera_ingest_plansheet.manifest import (
    SCHEMA_DIALECT,
    construction_manifest,
    metadata_map_document,
    runtime_manifest,
)
from vera_ingest_plansheet.options import PlansheetOptions


def _defaults(schema: dict) -> dict:
    settings = {
        name: prop["default"]
        for name, prop in schema["$defs"]["settings"]["properties"].items()
    }
    document = schema["$defs"]["extract"]["properties"]["document"]["default"]
    return {
        "settings": settings,
        "extract": {"document": document},
    }


def test_construction_inputs_are_json_schema():
    schema = construction_manifest()
    Draft202012Validator.check_schema(schema)
    assert schema["$schema"] == SCHEMA_DIALECT
    assert schema["title"] == "Plansheet inputs"
    Draft202012Validator(schema).validate(_defaults(schema))

    settings = schema["$defs"]["settings"]["properties"]
    assert settings["vlm_backend"]["enum"] == ["openai_compatible", "ollama"]
    assert settings["vlm_model"]["type"] == "string"
    assert settings["vlm_base_url"]["type"] == "string"
    assert settings["tile_px"]["type"] == "integer"
    assert {"layout_dpi", "crop_dpi", "ocr_dpi"} <= set(settings)
    assert settings["cache"]["type"] == "boolean"

    field_card = schema["$defs"]["fieldCard"]
    assert field_card["type"] == "object"
    assert field_card["properties"]["kind"]["enum"] == ["string", "number", "enum"]
    assert field_card["properties"]["hint"]["title"] == "What to look for"
    assert field_card["properties"]["embed"]["type"] == "boolean"
    assert field_card["properties"]["scope"]["enum"] == ["document", "sheet", "region"]
    document = schema["$defs"]["extract"]["properties"]["document"]
    assert document["properties"]["fields"]["items"] == {"$ref": "#/$defs/fieldCard"}
    assert schema["$defs"]["sheetEntry"]["properties"]["regions"]["items"] == {"$ref": "#/$defs/regionCard"}
    assert document["default"]["sheets"][0]["regions"]


def test_settings_defaults_match_the_reader():
    schema = construction_manifest()
    options = PlansheetOptions.from_mapping({})
    settings = schema["$defs"]["settings"]["properties"]
    assert settings["vlm_backend"]["default"] == options.vlm_backend
    assert settings["vlm_model"]["default"] == options.vlm_model
    assert settings["vlm_fallback_model"]["default"] == options.vlm_fallback_model
    assert settings["vlm_base_url"]["default"] == options.vlm_base_url
    assert settings["tile_px"]["default"] == options.tile_px
    assert settings["layout_dpi"]["default"] == options.layout_dpi
    assert settings["crop_dpi"]["default"] == options.crop_dpi
    assert settings["ocr_dpi"]["default"] == options.ocr_dpi
    assert settings["cache"]["default"] == options.cache


def test_descriptor_advertises_the_inputs_schema():
    descriptor = describe_pipeline()
    assert descriptor.capabilities.extraction_supported is True
    assert descriptor.extraction_templates[0].id == "construction"
    assert descriptor.extraction_templates[0].manifest == construction_manifest()
    ensure_registered()
    pipeline = get_ingest_pipeline("plansheet")
    assert callable(getattr(pipeline, "preview_extraction", None))


def test_construction_manifest_keeps_current_fields_out_of_the_embedding():
    schema = construction_manifest()
    document = schema["$defs"]["extract"]["properties"]["document"]["default"]
    titles = {item["title"]: item for item in document["fields"]}
    titles.update({item["title"]: item for item in document["sheets"][0]["fields"]})
    assert titles["Sheet number"]["name"] == "cd_sheet_number"
    assert titles["Scale"]["name"] == "scale"
    assert titles["Title"]["name"] == "cd_sheet_title"
    manifest = runtime_manifest(schema)
    names = {item["name"] for item in manifest["attributes"]}
    assert {"cd_project_number", "cd_phase", "cd_detail_type", "cd_feature_type", "scale"} <= names
    assert {"project_type", "city", "lot_acres", "building_sqft"} <= names
    assert all(item["embed"] is False for item in manifest["attributes"])
    region_names = {item["name"] for item in manifest["regions"]}
    assert {"table", "schedule", "detail", "profile"} <= region_names


def test_cover_sheet_outranks_a_later_inferred_value():
    manifest = runtime_manifest()
    pages = [
        {
            "page_number": 4,
            "sheet_type": "details",
            "pdf_text": "Peachtree City",
            "attributes": [{"name": "city", "value": "Other Town", "quote": "Peachtree City"}],
        },
        {
            "page_number": 1,
            "sheet_type": "cover",
            "pdf_text": "",
            "attributes": [{"name": "city", "value": "Peachtree City", "quote": ""}],
        },
    ]
    merged = merge_set_attributes(manifest, pages)
    assert merged["values"]["city"] == "Peachtree City"
    assert merged["provenance"]["city"]["basis"] == "inferred"


def test_acreage_drops_units():
    manifest = runtime_manifest()
    merged = merge_set_attributes(
        manifest,
        [
            {
                "page_number": 1,
                "sheet_type": "cover",
                "pdf_text": "TOTAL AREA 2.45 ACRES",
                "attributes": [
                    {"name": "lot_acres", "value": "2.45 acres", "quote": "2.45 ACRES"}
                ],
            }
        ],
    )
    assert merged["values"]["lot_acres"] == 2.45
    assert merged["provenance"]["lot_acres"]["basis"] == "observed"


def test_sheet_values_stay_on_their_page_and_document_values_cover_the_set():
    manifest = runtime_manifest()
    pages = [
        {
            "page_number": 1,
            "sheet_type": "cover",
            "pdf_text": "Peachtree City",
            "attributes": [
                {"name": "city", "value": "Peachtree City", "quote": "Peachtree City"},
                {"name": "scale", "value": "1\"=20'", "quote": ""},
            ],
        },
        {
            "page_number": 2,
            "sheet_type": "details",
            "pdf_text": "",
            "attributes": [
                {"name": "cd_sheet_number", "value": "C-501", "quote": ""},
                {"name": "cd_detail_type", "value": "flume", "quote": ""},
            ],
        },
    ]
    resolved = resolve_document_attributes(manifest, pages)
    document = resolved["values"]
    sheets = sheet_values_by_page(manifest, pages)
    assert document["city"] == "Peachtree City"
    assert "scale" not in document
    assert "cd_detail_type" not in document
    assert resolved["discrepancies"] == []
    first = stamp_levels(document, sheets[1])
    second = stamp_levels(document, sheets[2])
    assert first["document"]["city"] == "Peachtree City"
    assert first["sheet"]["scale"] == "1\"=20'"
    assert "scale" not in second.get("sheet", {})
    assert second["sheet"]["cd_sheet_number"] == "C-501"
    assert second["document"]["city"] == "Peachtree City"


def test_matching_document_values_produce_no_note():
    manifest = runtime_manifest()
    pages = [
        {
            "page_number": 1,
            "sheet_type": "cover",
            "pdf_text": "Peachtree City",
            "attributes": [{"name": "city", "value": "Peachtree City", "quote": "Peachtree City"}],
        },
        {
            "page_number": 2,
            "sheet_type": "details",
            "pdf_text": "Peachtree City 2.45 acres",
            "attributes": [
                {"name": "city", "value": "Peachtree City", "quote": "Peachtree City"},
                {"name": "lot_acres", "value": "2.45 acres", "quote": "2.45 acres"},
            ],
        },
        {
            "page_number": 3,
            "sheet_type": "grading",
            "pdf_text": "2.45 ACRES",
            "attributes": [{"name": "lot_acres", "value": "2.45", "quote": "2.45 ACRES"}],
        },
    ]
    resolved = resolve_document_attributes(manifest, pages)
    assert resolved["values"]["city"] == "Peachtree City"
    assert resolved["values"]["lot_acres"] == 2.45
    assert resolved["discrepancies"] == []


def test_document_value_found_on_a_later_page_is_used_without_a_note():
    manifest = runtime_manifest()
    resolved = resolve_document_attributes(
        manifest,
        [
            {"page_number": 1, "sheet_type": "cover", "pdf_text": "", "attributes": []},
            {
                "page_number": 2,
                "sheet_type": "details",
                "pdf_text": "Atlanta",
                "attributes": [{"name": "city", "value": "Atlanta", "quote": "Atlanta"}],
            },
        ],
    )
    assert resolved["values"]["city"] == "Atlanta"
    assert resolved["discrepancies"] == []


def test_conflicting_document_values_are_resolved_and_logged():
    manifest = runtime_manifest()
    resolved = resolve_document_attributes(
        manifest,
        [
            {
                "page_number": 4,
                "sheet_type": "details",
                "pdf_text": "Atlanta",
                "attributes": [{"name": "city", "value": "Atlanta", "quote": "Atlanta"}],
            },
            {
                "page_number": 1,
                "sheet_type": "cover",
                "pdf_text": "",
                "attributes": [{"name": "city", "value": "Peachtree City", "quote": ""}],
            },
        ],
    )
    assert resolved["values"]["city"] == "Peachtree City"
    assert resolved["provenance"]["city"]["page_number"] == 1
    assert len(resolved["discrepancies"]) == 1
    note = resolved["discrepancies"][0]
    assert note["field"] == "city"
    assert note["chosen"] == "Peachtree City"
    assert note["chosen_page"] == 1
    assert note["readings"] == [
        {
            "page_number": 4,
            "value": "Atlanta",
            "sheet_type": "details",
            "basis": "observed",
        },
        {
            "page_number": 1,
            "value": "Peachtree City",
            "sheet_type": "cover",
            "basis": "inferred",
        },
    ]
    assert "city" in note["note"]
    assert "Atlanta" in note["note"]
    assert "Peachtree City" in note["note"]
    assert "page 4" in note["note"]
    assert "page 1" in note["note"]

    quoted = resolve_document_attributes(
        manifest,
        [
            {
                "page_number": 2,
                "sheet_type": "grading",
                "pdf_text": "",
                "attributes": [{"name": "city", "value": "Savannah", "quote": ""}],
            },
            {
                "page_number": 6,
                "sheet_type": "drainage",
                "pdf_text": "Atlanta",
                "attributes": [{"name": "city", "value": "Atlanta", "quote": "Atlanta"}],
            },
        ],
    )
    assert quoted["values"]["city"] == "Atlanta"
    assert quoted["provenance"]["city"]["basis"] == "observed"
    assert quoted["discrepancies"][0]["chosen_page"] == 6

    earliest = resolve_document_attributes(
        manifest,
        [
            {
                "page_number": 6,
                "sheet_type": "details",
                "pdf_text": "",
                "attributes": [{"name": "city", "value": "Savannah", "quote": ""}],
            },
            {
                "page_number": 2,
                "sheet_type": "grading",
                "pdf_text": "",
                "attributes": [{"name": "city", "value": "Atlanta", "quote": ""}],
            },
        ],
    )
    assert earliest["values"]["city"] == "Atlanta"
    assert earliest["discrepancies"][0]["chosen_page"] == 2


def test_layout_prompt_tags_each_field_with_its_level():
    prompt = layout_prompt(runtime_manifest())
    assert "- project_type (document, enum one of residential, commercial, industrial, institutional, other):" in prompt
    assert "- city (document, string):" in prompt
    assert "- cd_sheet_number (sheet, string):" in prompt
    assert "- scale (sheet, string):" in prompt
    assert "- cd_detail_type (region, enum one of " in prompt
    assert "- cd_feature_type (region, enum one of " in prompt
    assert "cd_project_number" not in prompt
    assert "cd_phase" not in prompt
    assert "A document value must be identical on every page of the set." in prompt
    assert "A sheet value is for this page only." in prompt
    assert "Do not put region fields in this attributes array." in prompt
    assert "Put them on that drawing region." in prompt


def test_metadata_map_document_uses_field_cards():
    cards = metadata_map_document(runtime_manifest())
    city = next(item for item in cards["fields"] if item["name"] == "city")
    assert city["kind"] == "string"
    assert city["scope"] == "document"
    assert "hint" in city
    assert city["embed"] is False
