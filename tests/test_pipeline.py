"""Convert one synthetic sheet with a fake vision model."""

from __future__ import annotations

import json

import fitz
import pytest

from vera_ingest_plansheet import ensure_registered
from vera_ingest_plansheet.describe_vlm import describe_prompt
from vera_ingest_plansheet.manifest import construction_manifest
from vera_ingest_plansheet.options import PlansheetOptions
from vera_ingest_plansheet.pipeline import RegionRecord, _record_label, plansheet_pipeline
from vera_ingest_plansheet.schema import validate_describe, validate_layout
from vera_ingest_plansheet.vlm import VlmClient, VlmError, require_credential
from vera_ingest_plansheet.vocab import detail_type_from_title

from vera_doc import VeraDocument
from vera_ingest import convert, reset_ingest_pipeline_registry
from vera_ingest.convert import read_ingest_warnings
from vera_ingest.extraction import ExtractionManifestError
from vera_ingest.types import IngestRequest

_PIPELINE = {"cache": False, "extraction_manifest": construction_manifest()}


def test_plansheet_does_not_invent_a_field_list():
    with pytest.raises(ExtractionManifestError, match="no built-in"):
        plansheet_pipeline("missing.pdf", IngestRequest())


def _sheet(path) -> None:
    document = fitz.open()
    page = document.new_page(width=1000, height=800)
    page.insert_text((80, 140), "4 CONCRETE FLUME")
    page.insert_text((80, 180), "4 INCH CONCRETE")
    page.insert_text((200, 500), "SEE DET 4/C-501")
    page.insert_text((920, 770), "C-501")
    page.insert_text((720, 730), "DETAILS")
    document.save(path)
    document.close()


def _fake_complete(self, images, prompt, *, validate):
    del self, images
    if "cropped" in prompt:
        return validate(
            {
                "description": "Concrete flume carrying runoff.",
                "detail_type": "flume",
                "feature_type": "other",
                "material": "concrete",
                "purpose": "Carries parking-lot runoff.",
                "evidence_quote": "CONCRETE FLUME",
            }
        )
    return validate(
        {
            "sheet_number": "C-501",
            "sheet_title": "DETAILS",
            "sheet_type": "details",
            "regions": [
                {
                    "region_type": "detail",
                    "title": "CONCRETE FLUME",
                    "detail_number": "4",
                    "bbox": [40, 40, 480, 420],
                },
                {
                    "region_type": "title_block",
                    "title": "DETAILS",
                    "bbox": [680, 760, 980, 980],
                },
            ],
        }
    )


def test_missing_openrouter_key_fails(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(VlmError, match="OPENROUTER_API_KEY"):
        require_credential(PlansheetOptions.from_mapping({}))


def test_convert_fills_pdf_text_and_stores_callouts(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(VlmClient, "complete_json", _fake_complete)
    ensure_registered()
    try:
        pdf = tmp_path / "sheet.pdf"
        out = tmp_path / "sheet.vera"
        _sheet(pdf)
        convert(
            str(pdf),
            str(out),
            model="hashing",
            parser="plansheet",
            pipeline_options=_PIPELINE,
        )
        document = VeraDocument.open(str(out))
        try:
            info = document.inspect()
            assert info["parser_name"] == "plansheet"
            assert info["cd_callouts_attachment_id"] == "cd_callouts"
            callouts = json.loads(document.get_attachment("cd_callouts").data)
            assert callouts[0]["detail_number"] == "4"
            assert callouts[0]["sheet_number"] == "C-501"
            assert callouts[0]["resolved_chunk_id"]
            hits = document.search("CONCRETE FLUME", mode="keyword", top_k=3)
            assert hits
            detail = next(hit for hit in hits if "DETAIL 4" in hit.text)
            assert "4 INCH CONCRETE" in detail.text
            assert "Concrete flume carrying runoff" not in detail.text
            assert detail.record.metadata["record_type"] == "detail"
            assert detail.record.metadata["record_label"] == "CONCRETE FLUME"
            assert detail.record.metadata["cd_description"] == "Concrete flume carrying runoff."
            assert detail.record.metadata["cd_detail_type"] == "flume"
            assert detail.record.metadata["cd_sheet_number"] == "C-501"
            assert detail.record.metadata["cd_purpose_basis"] == "observed"
            assert detail.record.metadata["cd_callouts_from"]
        finally:
            document.close()
    finally:
        reset_ingest_pipeline_registry()


def test_layout_description_skips_the_crop_call(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    calls = {"n": 0}

    def fake(self, images, prompt, *, validate):
        del self, images
        calls["n"] += 1
        assert "cropped" not in prompt
        return validate(
            {
                "sheet_number": "C-501",
                "sheet_title": "DETAILS",
                "sheet_type": "details",
                "regions": [
                    {
                        "region_type": "detail",
                        "title": "CONCRETE FLUME",
                        "detail_number": "4",
                        "description": "Concrete flume carrying runoff.",
                        "detail_type": "manhole",
                        "bbox": [40, 40, 480, 420],
                    },
                    {
                        "region_type": "title_block",
                        "title": "DETAILS",
                        "bbox": [680, 760, 980, 980],
                    },
                ],
            }
        )

    monkeypatch.setattr(VlmClient, "complete_json", fake)
    ensure_registered()
    try:
        pdf = tmp_path / "sheet.pdf"
        out = tmp_path / "sheet.vera"
        _sheet(pdf)
        convert(
            str(pdf),
            str(out),
            model="hashing",
            parser="plansheet",
            pipeline_options=_PIPELINE,
        )
        document = VeraDocument.open(str(out))
        try:
            hits = document.search("CONCRETE FLUME", mode="keyword", top_k=3)
            detail = next(hit for hit in hits if "DETAIL 4" in hit.text)
            assert "4 INCH CONCRETE" in detail.text
            assert detail.record.metadata["cd_description"] == "Concrete flume carrying runoff."
            assert detail.record.metadata["cd_detail_type"] == "flume"
            assert detail.record.metadata["cd_purpose_basis"] == "inferred"
            assert detail.record.metadata["cd_sheet_number"] == "C-501"
        finally:
            document.close()
        assert calls["n"] == 1
    finally:
        reset_ingest_pipeline_registry()


def test_rate_limit_is_retried_then_accepted(monkeypatch):
    import httpx

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    sleeps: list[float] = []
    monkeypatch.setattr("vera_ingest_plansheet.vlm.time.sleep", sleeps.append)
    request = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    limited = httpx.Response(429, headers={"retry-after": "2"}, text="slow down", request=request)
    ok = httpx.Response(
        200,
        json={"choices": [{"message": {"content": '{"ok": true}'}}]},
        request=request,
    )
    calls = {"n": 0}

    def post(url, json, headers, timeout):
        del url, json, headers, timeout
        calls["n"] += 1
        return limited if calls["n"] == 1 else ok

    monkeypatch.setattr(httpx, "post", post)
    client = VlmClient(PlansheetOptions.from_mapping({}))
    assert client._openai_compatible([b"png"], "prompt") == '{"ok": true}'
    assert calls["n"] == 2
    assert sleeps == [2.0]


def test_rate_limit_failure_names_the_limit(monkeypatch):
    import httpx

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr("vera_ingest_plansheet.vlm.time.sleep", lambda _seconds: None)
    request = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    limited = httpx.Response(
        429,
        json={
            "error": {
                "message": "Provider returned error",
                "code": 429,
                "metadata": {
                    "raw": "qwen/qwen3-vl-8b-instruct is temporarily rate-limited upstream. Please retry shortly.",
                    "provider_name": "Parasail",
                    "is_byok": False,
                },
            }
        },
        request=request,
    )
    monkeypatch.setattr(httpx, "post", lambda *args, **kwargs: limited)
    client = VlmClient(PlansheetOptions.from_mapping({}))
    with pytest.raises(VlmError, match="rate-limited \\(429\\)") as exc_info:
        client._openai_compatible([b"png"], "prompt")
    message = str(exc_info.value)
    assert "temporarily rate-limited upstream" in message
    assert "Parasail" in message
    assert "Provider returned error" not in message


def test_openrouter_request_tries_a_second_vision_model(monkeypatch):
    import httpx

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    request = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    ok = httpx.Response(
        200,
        json={"model": "qwen/qwen2.5-vl-72b-instruct", "choices": [{"message": {"content": "{}"}}]},
        request=request,
    )
    captured: dict = {}

    def post(url, json, headers, timeout):
        del url, headers, timeout
        captured.update(json)
        return ok

    monkeypatch.setattr(httpx, "post", post)
    client = VlmClient(PlansheetOptions.from_mapping({}))
    assert client._openai_compatible([b"png"], "prompt") == "{}"
    assert captured["model"] == "google/gemini-3-flash-preview"
    assert captured["models"] == ["qwen/qwen2.5-vl-72b-instruct"]
    assert client.served_models == {"qwen/qwen2.5-vl-72b-instruct"}


def test_openrouter_backup_model_is_the_one_you_set(monkeypatch):
    import httpx

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    request = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    ok = httpx.Response(
        200,
        json={"model": "google/gemini-3.6-flash", "choices": [{"message": {"content": "{}"}}]},
        request=request,
    )
    captured: dict = {}

    def post(url, json, headers, timeout):
        del url, headers, timeout
        captured.update(json)
        return ok

    monkeypatch.setattr(httpx, "post", post)
    client = VlmClient(
        PlansheetOptions.from_mapping(
            {
                "vlm_model": "google/gemini-3-flash-preview",
                "vlm_fallback_model": "google/gemini-3.6-flash",
            }
        )
    )
    assert client._openai_compatible([b"png"], "prompt") == "{}"
    assert captured["model"] == "google/gemini-3-flash-preview"
    assert captured["models"] == ["google/gemini-3.6-flash"]


def test_openrouter_request_omits_a_backup_when_it_is_none(monkeypatch):
    import httpx

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    request = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    ok = httpx.Response(
        200,
        json={"choices": [{"message": {"content": "{}"}}]},
        request=request,
    )
    captured: dict = {}

    def post(url, json, headers, timeout):
        del url, headers, timeout
        captured.update(json)
        return ok

    monkeypatch.setattr(httpx, "post", post)
    client = VlmClient(PlansheetOptions.from_mapping({"vlm_fallback_model": ""}))
    assert client._openai_compatible([b"png"], "prompt") == "{}"
    assert "models" not in captured
    same = VlmClient(
        PlansheetOptions.from_mapping(
            {
                "vlm_model": "google/gemini-3-flash-preview",
                "vlm_fallback_model": "google/gemini-3-flash-preview",
            }
        )
    )
    captured.clear()
    assert same._openai_compatible([b"png"], "prompt") == "{}"
    assert "models" not in captured


def test_crop_outside_the_page_is_skipped():
    from vera_ingest_plansheet.extract import render_crop

    document = fitz.open()
    page = document.new_page(width=500, height=400)
    assert render_crop(page, (5000, 5000, 5100, 5200), 150) is None
    assert render_crop(page, (500, 10, 500, 100), 150) is None
    png = render_crop(page, (40, 40, 200, 180), 72)
    assert png is not None and png.startswith(b"\x89PNG")
    document.close()


def test_scrambled_scan_keeps_the_printed_title_and_drops_the_stamp(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")

    def fake(self, images, prompt, *, validate):
        del self, images
        if "cropped" in prompt or "scrambled" in prompt:
            return validate(
                {
                    "printed_title": "CURB DETAIL",
                    "description": "Concrete curb along the sidewalk.",
                    "detail_type": "other",
                    "detail_type_label": "curb",
                }
            )
        return validate(
            {
                "sheet_number": "C-701",
                "sheet_title": "DETAILS",
                "sheet_type": "details",
                "regions": [
                    {
                        "region_type": "detail",
                        "title": "CURB DETAIL",
                        "detail_number": "2",
                        "bbox": [40, 40, 480, 420],
                    },
                    {
                        "region_type": "title_block",
                        "title": "DETAILS",
                        "bbox": [680, 760, 980, 980],
                    },
                ],
            }
        )

    monkeypatch.setattr(VlmClient, "complete_json", fake)
    ensure_registered()
    try:
        pdf = tmp_path / "scan.pdf"
        document = fitz.open()
        page = document.new_page(width=1000, height=800)
        page.insert_text((80, 160), "(a) 8 N LL) a KE ow 5 LHE")
        page.insert_text((920, 770), "C-701")
        page.insert_text((700, 790), "LICENSED PROFESSIONAL ENGINEER STAMP AND SEAL")
        document.save(pdf)
        document.close()
        out = tmp_path / "scan.vera"
        convert(
            str(pdf),
            str(out),
            model="hashing",
            parser="plansheet",
            pipeline_options=_PIPELINE,
        )
        archive = VeraDocument.open(str(out))
        try:
            hits = archive.search("CURB DETAIL", mode="keyword", top_k=5)
            assert hits
            assert any("CURB DETAIL" in hit.text for hit in hits)
            stored = "\n".join(hit.text for hit in archive.search("C-701", mode="keyword", top_k=5))
            assert "ENGINEER STAMP" not in stored
        finally:
            archive.close()
    finally:
        reset_ingest_pipeline_registry()


def test_layout_and_describe_schemas_reject_empty_payloads():
    with pytest.raises(Exception):
        validate_layout({"regions": []})
    with pytest.raises(Exception):
        validate_describe({"description": ""})


def test_describe_accepts_a_description_under_another_name():
    titled = validate_describe({"Description": "Concrete flume carrying runoff."})
    assert titled["description"] == "Concrete flume carrying runoff."
    inferred = validate_describe({"purpose": "Carries parking-lot runoff.", "detail_type": "flume"})
    assert inferred["description"] == "Carries parking-lot runoff."
    assert inferred["detail_type"] == "flume"


def test_detail_type_follows_the_title_not_the_model_guess():
    assert detail_type_from_title("DUCTILE IRON PIPE BURIAL DETAIL") == "pipe_bedding"
    assert detail_type_from_title("SILT FENCE - TYPE SENSITIVE") == "silt_fence"
    assert detail_type_from_title('STANDARD 24" CURB & GUTTER DETAIL') == "curb_gutter"
    assert detail_type_from_title('CURB INLET FILTER "PIGS IN BLANKET"') == "inlet_protection"
    assert detail_type_from_title("DOGHOUSE MANHOLE DETAIL") == "manhole"
    assert detail_type_from_title("JUST BELOW STD HC SIGN") == ""
    prompt = describe_prompt(
        region_type="detail",
        pdf_text="PIPE BURIAL",
        sheet_number="C100",
        sheet_title="DETAILS",
    )
    assert "pipe_bedding" in prompt
    assert "silt_fence" in prompt


def test_untitled_detail_is_labeled_with_its_number():
    record = RegionRecord(
        page_number=2,
        region_type="detail",
        label="",
        title="",
        detail_number="4",
        bbox=(0, 0, 10, 10),
        pdf_text="BACKFILL WITH STONE",
    )
    assert _record_label(record, {"sheet_number": "C100"}, "detail") == "DETAIL 4"


def test_cover_index_sheet_number_and_title_outside_the_box(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    layouts = {"n": 0}

    def fake(self, images, prompt, *, validate):
        del self, images
        if "cropped" in prompt:
            return validate(
                {
                    "description": "Trench for a ductile iron pipe.",
                    "detail_type": "manhole",
                    "purpose": "Protects the pipe.",
                    "evidence_quote": "not printed here",
                }
            )
        layouts["n"] += 1
        if layouts["n"] == 1:
            return validate(
                {
                    "sheet_number": "B12",
                    "sheet_title": "COVER",
                    "sheet_type": "cover",
                    "regions": [
                        {
                            "region_type": "title_block",
                            "title": "COVER",
                            "bbox": [800, 850, 990, 990],
                        }
                    ],
                }
            )
        return validate(
            {
                "sheet_number": "B12",
                "sheet_title": "DETAILS",
                "sheet_type": "details",
                "regions": [
                    {
                        "region_type": "detail",
                        "title": "PIPE BURIAL DETAIL",
                        "bbox": [40, 40, 400, 300],
                    },
                    {
                        "region_type": "detail",
                        "title": "INVENTED TITLE",
                        "bbox": [420, 40, 700, 250],
                    },
                    {
                        "region_type": "title_block",
                        "title": "DETAILS",
                        "bbox": [800, 850, 990, 990],
                    },
                ],
            }
        )

    monkeypatch.setattr(VlmClient, "complete_json", fake)
    ensure_registered()
    try:
        pdf = tmp_path / "set.pdf"
        document = fitz.open()
        cover = document.new_page(width=1000, height=800)
        cover.insert_text((80, 80), "C000")
        cover.insert_text((80, 110), "C100")
        cover.insert_text((80, 140), "C200")
        cover.insert_text((80, 170), "C701")
        cover.insert_text((920, 770), "C000")
        sheet = document.new_page(width=1000, height=800)
        sheet.insert_text((80, 120), "BACKFILL WITH STONE")
        sheet.insert_text((80, 400), "PIPE BURIAL DETAIL")
        sheet.insert_text((460, 100), "NOTE ABOUT STONE")
        sheet.insert_text((400, 400), "B12")
        sheet.insert_text((920, 770), "C100")
        document.save(pdf)
        document.close()
        out = tmp_path / "set.vera"
        convert(
            str(pdf),
            str(out),
            model="hashing",
            parser="plansheet",
            pipeline_options=_PIPELINE,
        )
        archive = VeraDocument.open(str(out))
        try:
            burial = archive.search("PIPE BURIAL DETAIL", mode="keyword", top_k=3)
            assert burial
            assert burial[0].record.metadata["record_label"] == "PIPE BURIAL DETAIL"
            assert burial[0].record.metadata["cd_detail_type"] == "pipe_bedding"
            assert burial[0].record.metadata["cd_sheet_number"] == "C100"
            invented = archive.search("INVENTED TITLE", mode="keyword", top_k=3)
            assert invented
            assert invented[0].record.metadata["record_label"] == "INVENTED TITLE"
            assert "NOTE ABOUT STONE" not in invented[0].record.metadata["record_label"]
            sheets = [
                hit.record.metadata.get("cd_sheet_number")
                for hit in archive.search("C000", mode="keyword", top_k=5)
            ]
            assert "C000" in sheets
            assert "B12" not in sheets
        finally:
            archive.close()
        warnings = read_ingest_warnings(out)
        assert any("INVENTED TITLE" in item for item in warnings)
        assert not any("PIPE BURIAL" in item for item in warnings)
    finally:
        reset_ingest_pipeline_registry()


def test_document_conflict_is_resolved_and_logged_on_the_archive(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    state = {"layout": 0}

    def fake(self, images, prompt, *, validate):
        del self, images
        if "cropped" in prompt:
            return validate(
                {
                    "description": "Unused.",
                    "detail_type": "other",
                    "feature_type": "other",
                    "purpose": "",
                    "evidence_quote": "",
                }
            )
        state["layout"] += 1
        if state["layout"] == 1:
            return {
                "sheet_number": "C-000",
                "sheet_title": "COVER",
                "sheet_type": "cover",
                "regions": [
                    {
                        "region_type": "title_block",
                        "title": "COVER",
                        "bbox": [40, 40, 960, 760],
                    }
                ],
                "attributes": [
                    {"name": "city", "value": "Peachtree City", "quote": "Peachtree City"}
                ],
            }
        return {
            "sheet_number": "C-100",
            "sheet_title": "DETAILS",
            "sheet_type": "details",
            "regions": [
                {
                    "region_type": "title_block",
                    "title": "DETAILS",
                    "bbox": [40, 40, 960, 760],
                }
            ],
            "attributes": [
                {"name": "city", "value": "Atlanta", "quote": "Atlanta"},
                {"name": "scale", "value": "1\"=20'", "quote": ""},
            ],
        }

    monkeypatch.setattr(VlmClient, "complete_json", fake)
    ensure_registered()
    try:
        document = fitz.open()
        cover = document.new_page(width=1000, height=800)
        cover.insert_text((80, 140), "COVER")
        cover.insert_text((80, 180), "Peachtree City")
        details = document.new_page(width=1000, height=800)
        details.insert_text((80, 140), "DETAILS")
        details.insert_text((80, 180), "Atlanta")
        pdf = tmp_path / "set.pdf"
        out = tmp_path / "set.vera"
        document.save(pdf)
        document.close()
        convert(
            str(pdf),
            str(out),
            model="hashing",
            parser="plansheet",
            pipeline_options=_PIPELINE,
        )
        archive = VeraDocument.open(str(out))
        try:
            cover_hit = archive.search("COVER", mode="keyword", top_k=3)
            detail_hit = archive.search("DETAILS", mode="keyword", top_k=3)
            assert cover_hit and detail_hit
            assert cover_hit[0].record.metadata["document"]["city"] == "Peachtree City"
            assert detail_hit[0].record.metadata["document"]["city"] == "Peachtree City"
            assert "scale" not in cover_hit[0].record.metadata.get("sheet", {})
            assert detail_hit[0].record.metadata["sheet"]["scale"] == "1\"=20'"
            logged = archive.metadata["ocr"]["document_discrepancies"]
            assert len(logged) == 1
            assert logged[0]["field"] == "city"
            assert logged[0]["chosen"] == "Peachtree City"
            pages = {item["page_number"]: item["value"] for item in logged[0]["readings"]}
            assert pages[1] == "Peachtree City"
            assert pages[2] == "Atlanta"
        finally:
            archive.close()
        warnings = read_ingest_warnings(out)
        assert any("Document field city differs across pages" in item for item in warnings)
        assert any("page 1" in item and "page 2" in item for item in warnings)
    finally:
        reset_ingest_pipeline_registry()
