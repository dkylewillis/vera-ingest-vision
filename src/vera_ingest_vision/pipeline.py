"""Convert a PDF into region chunks, crops, and custom metadata."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from vera_ingest.cancellation import raise_if_cancelled
from vera_ingest.extraction import ExtractionManifestError, pop_extraction_manifest
from vera_ingest.types import (
    IngestAttachment,
    IngestBlock,
    IngestChunk,
    IngestRequest,
    IngestResult,
    ParsedPage,
    ensure_ingest_request,
)

from .attributes import resolve_document_attributes, sheet_values_by_page, stamp_levels
from .cache import ResponseCache
from .callouts import Callout, find_callouts
from .describe_vlm import DESCRIBE_PROMPT_VERSION, describe_prompt
from .extract import TextSpan, extract_spans, render_crop, render_sheet
from .layout_vlm import LAYOUT_PROMPT_VERSION, layout_prompt, regions_from_sheet
from .manifest import (
    is_inputs_instance,
    is_inputs_schema,
    load_inputs,
    metadata_map_document,
    runtime_manifest,
)
from .options import VisionOptions
from .schema import validate_describe, validate_layout
from .sheets import cover_index, sheet_number_for_page
from .text_fill import join_spans, snap_bbox, spans_in_bbox, text_is_scrambled, title_in_text
from .vlm import VlmClient, VlmError, require_credential
from .vocab import DETAIL_SYNONYMS, DRAWING_REGION_TYPES, SHEET_TITLE_HINTS, detail_type_from_title

_PROJECT_NUMBER = re.compile(r"\b(\d{3,4}\.\d{3,4})\b")
_PHASES = (
    ("as-built", "asbuilt"),
    ("asbuilt", "asbuilt"),
    ("conformed", "conformed"),
    ("permit", "permit"),
    ("bid", "bid"),
    ("ifc", "ifc"),
)
PARSER_VERSION = "0.2.0"


@dataclass
class _PageGeometry:
    page_number: int
    width: float
    height: float
    spans: list[TextSpan]


@dataclass
class RegionRecord:
    page_number: int
    region_type: str
    label: str
    title: str
    detail_number: str
    bbox: tuple[float, float, float, float]
    pdf_text: str
    description: str = ""
    tags: dict[str, str] = field(default_factory=dict)
    basis: str = ""
    image_bytes: bytes | None = None
    chunk_id: str = ""
    scrambled: bool = False


def _iou(
    left: tuple[float, float, float, float], right: tuple[float, float, float, float]
) -> float:
    x0 = max(left[0], right[0])
    y0 = max(left[1], right[1])
    x1 = min(left[2], right[2])
    y1 = min(left[3], right[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    if inter <= 0:
        return 0.0
    area_left = max(0.0, left[2] - left[0]) * max(0.0, left[3] - left[1])
    area_right = max(0.0, right[2] - right[0]) * max(0.0, right[3] - right[1])
    union = area_left + area_right - inter
    return inter / union if union else 0.0


def _dedupe(regions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    for region in regions:
        if any(
            region["region_type"] == other["region_type"]
            and _iou(region["bbox"], other["bbox"]) > 0.5
            for other in kept
        ):
            continue
        kept.append(region)
    return kept


def _path_facets(source_path: str) -> dict[str, str]:
    text = source_path.replace("\\", " ").replace("/", " ")
    facets: dict[str, str] = {}
    project = _PROJECT_NUMBER.search(text)
    if project:
        facets["cd_project_number"] = project.group(1)
    lowered = text.lower()
    for needle, phase in _PHASES:
        if needle in lowered:
            facets["cd_phase"] = phase
            break
    return facets


def _sheet_type_from_title(title: str, fallback: str) -> str:
    lowered = title.lower()
    for needle, sheet_type in SHEET_TITLE_HINTS:
        if needle in lowered:
            return sheet_type
    return fallback or "other"


def _open_pdf(path: str) -> Any:
    try:
        import fitz
    except ImportError as exc:
        raise VlmError("PyMuPDF is required to convert plan sheets.") from exc
    return fitz.open(path)


def _cache(config: VisionOptions) -> ResponseCache | None:
    if not config.cache:
        return None
    root = Path.home() / ".cache" / "vera"
    current = root / "vision.sqlite"
    previous = root / "plansheet.sqlite"
    path = previous if not current.exists() and previous.exists() else current
    return ResponseCache(path)


def _remember(cache: ResponseCache | None, key: str, payload: dict[str, Any]) -> None:
    if cache is not None:
        cache.put(key, payload)


def _recall(cache: ResponseCache | None, key: str) -> dict[str, Any] | None:
    if cache is None:
        return None
    return cache.get(key)


def vision_pipeline(source_path: str, options: IngestRequest) -> IngestResult:
    """Layout each sheet with a VLM, fill boxes from PDF text, and describe crops."""
    request = ensure_ingest_request(options)
    raw_options = dict(request.pipeline_options)
    incoming = load_inputs(raw_options.get("extraction_manifest"))
    if is_inputs_schema(incoming) or is_inputs_instance(incoming):
        if is_inputs_instance(incoming):
            raw_options.update(incoming["settings"])
        raw_options["extraction_manifest"] = runtime_manifest(incoming)
    supplied = pop_extraction_manifest(raw_options, require_regions=True)
    if supplied is None:
        raise ExtractionManifestError(
            "vision has no built-in fields. Pass extraction_manifest from a saved config."
        )
    parsed_manifest = supplied
    manifest = parsed_manifest.as_dict()
    manifest_hash = parsed_manifest.content_hash()
    config = VisionOptions.from_mapping(raw_options)
    require_credential(config)
    source = Path(source_path)
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    client = VlmClient(config)
    cache = _cache(config)
    path_facets = _path_facets(str(source))
    mismatches: list[dict[str, Any]] = []
    notes: list[str] = []
    attribute_pages: list[dict[str, Any]] = []
    pages: list[ParsedPage] = []
    regions: list[RegionRecord] = []
    callouts: list[Callout] = []
    geometries: list[_PageGeometry] = []

    document = _open_pdf(str(source))
    try:
        for index, page in enumerate(document, start=1):
            raise_if_cancelled(request.cancel)
            if page.rotation:
                page.remove_rotation()
            width = float(page.rect.width)
            height = float(page.rect.height)
            page_rect = (
                float(page.rect.x0),
                float(page.rect.y0),
                float(page.rect.x1),
                float(page.rect.y1),
            )
            spans = extract_spans(page, config)
            geometries.append(_PageGeometry(index, width, height, spans))
            page_regions, sheet_hint, page_attributes = _layout_page(
                client,
                cache,
                config,
                source_hash,
                index,
                page,
                manifest,
                manifest_hash,
            )
            filled = _fill_page(
                page,
                index,
                spans,
                page_regions,
                sheet_hint,
                page_rect,
                notes,
                config,
                client,
                cache,
                source_hash,
                mismatches,
                manifest_hash,
            )
            regions.extend(filled)
            attribute_pages.append(
                {
                    "page_number": index,
                    "sheet_type": sheet_hint.get("sheet_type") or "",
                    "pdf_text": join_spans(spans),
                    "attributes": page_attributes,
                }
            )
            callouts.extend(find_callouts(index, spans))
            pages.append(
                ParsedPage(
                    page_number=index,
                    width=width,
                    height=height,
                    text=join_spans(sorted(spans, key=lambda span: (span.bbox[1], span.bbox[0]))),
                )
            )
    finally:
        document.close()

    if not regions:
        raise VlmError(f"vision found no regions in {source.name}")

    resolved = resolve_document_attributes(manifest, attribute_pages)
    set_facets = {**resolved["values"], **path_facets}
    return _package(
        regions,
        pages,
        callouts,
        set_facets,
        sheet_values_by_page(manifest, attribute_pages),
        manifest,
        mismatches,
        notes,
        resolved["discrepancies"],
        config,
        source_hash,
        client.served_models,
        geometries,
    )


def _layout_page(
    client: VlmClient,
    cache: ResponseCache | None,
    config: VisionOptions,
    source_hash: str,
    page_number: int,
    page: Any,
    manifest: dict[str, Any],
    manifest_hash: str,
) -> tuple[list[dict[str, Any]], dict[str, str], list[dict[str, Any]]]:
    prompt = layout_prompt(manifest)
    sheet = render_sheet(page, config)
    if sheet is None:
        raise VlmError(f"vision: page {page_number} produced no sheet image")
    key = ""
    if cache is not None:
        key = cache.make_key(
            source_hash=source_hash,
            page_number=page_number,
            task="layout",
            prompt_version=LAYOUT_PROMPT_VERSION,
            model=config.vlm_model,
            image_bytes=sheet.png,
            manifest_hash=manifest_hash,
        )
    payload = _recall(cache, key) if key else None
    if payload is None:
        payload = client.complete_json([sheet.png], prompt, validate=validate_layout)
        if key:
            _remember(cache, key, payload)
    mapped = regions_from_sheet(payload, sheet.clip, manifest)
    regions = _dedupe(mapped["regions"])
    if not regions:
        raise VlmError(f"vision: page {page_number} produced no layout regions")
    hint = {"sheet_number": "", "sheet_title": "", "sheet_type": "other"}
    for field_name in ("sheet_number", "sheet_title", "sheet_type"):
        value = str(mapped.get(field_name) or "")
        if value and value != "other":
            hint[field_name] = value
    return regions, hint, list(mapped.get("attributes") or [])


def _fill_page(
    page: Any,
    page_number: int,
    spans: list[TextSpan],
    raw_regions: list[dict[str, Any]],
    sheet_hint: dict[str, str],
    page_rect: tuple[float, float, float, float],
    notes: list[str],
    config: VisionOptions,
    client: VlmClient,
    cache: ResponseCache | None,
    source_hash: str,
    mismatches: list[dict[str, Any]],
    manifest_hash: str = "",
) -> list[RegionRecord]:
    filled: list[RegionRecord] = []
    page_text = join_spans(sorted(spans, key=lambda span: (round(span.bbox[1], 1), span.bbox[0])))
    page_scrambled = text_is_scrambled(page_text)
    for raw in raw_regions:
        title = str(raw.get("title") or "")
        bbox = snap_bbox(
            raw["bbox"],
            spans,
            title,
            page_rect=page_rect,
        )
        pdf_text = join_spans(spans_in_bbox(spans, bbox))
        scrambled = text_is_scrambled(pdf_text)
        detail_number = str(raw.get("detail_number") or "")
        if detail_number and pdf_text and not scrambled and detail_number not in pdf_text:
            detail_number = ""
        if title and page_text and not page_scrambled and not title_in_text(title, page_text):
            mismatches.append(
                {
                    "page_number": page_number,
                    "region_type": raw["region_type"],
                    "title": title,
                }
            )
        record = RegionRecord(
            page_number=page_number,
            region_type=str(raw["region_type"]),
            label=str(raw.get("label") or ""),
            title=title,
            detail_number=detail_number,
            bbox=bbox,
            pdf_text=pdf_text,
            scrambled=scrambled,
        )
        _apply_layout_drawing(record, raw)
        if record.region_type in DRAWING_REGION_TYPES:
            record.image_bytes = render_crop(page, bbox, config.crop_dpi)
            if record.image_bytes and not record.description.strip():
                _describe(
                    record, client, cache, config, source_hash, sheet_hint, notes, manifest_hash
                )
        _apply_detail_type(record)
        filled.append(record)
    _apply_sheet_hint(filled, sheet_hint)
    return filled


def _describe(
    record: RegionRecord,
    client: VlmClient,
    cache: ResponseCache | None,
    config: VisionOptions,
    source_hash: str,
    sheet_hint: dict[str, str],
    notes: list[str],
    manifest_hash: str = "",
) -> None:
    assert record.image_bytes is not None
    prompt = describe_prompt(
        region_type=record.region_type,
        pdf_text="" if record.scrambled else record.pdf_text,
        sheet_number=sheet_hint.get("sheet_number") or "",
        sheet_title=sheet_hint.get("sheet_title") or "",
        text_reliable=not record.scrambled,
    )
    key = ""
    if cache is not None:
        key = cache.make_key(
            source_hash=source_hash,
            page_number=record.page_number,
            task=f"describe:{record.region_type}:{int(record.bbox[0])}:{int(record.bbox[1])}",
            prompt_version=DESCRIBE_PROMPT_VERSION,
            model=config.vlm_model,
            image_bytes=record.image_bytes,
            manifest_hash=manifest_hash,
        )
    payload = _recall(cache, key) if key else None
    if payload is None:
        try:
            payload = client.complete_json([record.image_bytes], prompt, validate=validate_describe)
        except VlmError as exc:
            record.description = _fallback_description(record)
            record.basis = "inferred"
            notes.append(
                f"Page {record.page_number}: {record.region_type.replace('_', ' ')} "
                f"kept the PDF text because the vision description was unusable ({exc})."
            )
            return
        if key:
            _remember(cache, key, payload)
    else:
        payload = validate_describe(payload)
    record.description = payload["description"]
    printed = payload.get("printed_title", "")
    if printed and (record.scrambled or not record.title):
        record.title = printed
    record.tags = payload
    quote = payload["evidence_quote"]
    record.basis = "observed" if quote and quote.lower() in record.pdf_text.lower() else "inferred"


def _fallback_description(record: RegionRecord) -> str:
    """Text to keep when the describe model omits a description."""
    first = next((line.strip() for line in record.pdf_text.splitlines() if line.strip()), "")
    if first:
        return first[:240]
    if record.title:
        return record.title
    return record.region_type.replace("_", " ")


def _apply_layout_drawing(record: RegionRecord, raw: dict[str, Any]) -> None:
    """Copy the full-sheet label, type, and description onto a drawing region."""
    if record.region_type not in DRAWING_REGION_TYPES:
        return
    description = str(raw.get("description") or "").strip()
    if description:
        record.description = description
        record.basis = "inferred"
    for key in ("detail_type", "detail_type_label", "feature_type", "feature_type_label"):
        value = str(raw.get(key) or "").strip()
        if value:
            record.tags[key] = value


def _apply_detail_type(record: RegionRecord) -> None:
    """Prefer the type named by the title over the model's guess."""
    if record.region_type != "detail":
        return
    typed = detail_type_from_title(record.title)
    if not typed:
        return
    record.tags["detail_type"] = typed
    record.tags["detail_type_label"] = ""


def _apply_sheet_hint(regions: list[RegionRecord], hint: dict[str, str]) -> None:
    """Keep the model's sheet title. The sheet id is chosen later from the page text."""
    for region in regions:
        region.tags.setdefault("sheet_number_hint", str(hint.get("sheet_number") or "").upper())
        region.tags.setdefault("sheet_title_hint", hint.get("sheet_title", ""))
        region.tags.setdefault("sheet_type_hint", hint.get("sheet_type", "other"))


def _readable(record: RegionRecord, sheet_number: str, sheet_title: str = "") -> str:
    """Searchable text. A title block is the sheet id, not the repeated stamp.

    Scrambled scan text is left out. The printed title and the vision description
    are what a search for that detail can match.
    """
    if record.region_type == "title_block":
        lines = [sheet_number]
        short_title = sheet_title.strip()
        if short_title and len(short_title) <= 40 and not text_is_scrambled(short_title):
            lines.append(short_title)
        text = "\n".join(dict.fromkeys(line for line in lines if line))
        return text or f"title block page {record.page_number}"
    lines: list[str] = []
    if record.region_type == "detail" and record.detail_number and sheet_number:
        lines.append(f"DETAIL {record.detail_number} / {sheet_number} — {record.title}".strip(" —"))
    elif record.title:
        lines.append(record.title)
    elif record.label:
        lines.append(record.label)
    body = "" if record.scrambled else record.pdf_text
    if body and body not in "\n".join(lines):
        lines.append(body)
    if record.scrambled and record.description and record.description not in "\n".join(lines):
        lines.append(record.description)
    text = "\n".join(line for line in lines if line).strip()
    return text or f"{record.region_type.replace('_', ' ')} page {record.page_number}"


def _region_phrase(manifest: dict[str, Any], region_type: str) -> str:
    for item in manifest.get("regions") or []:
        if item.get("name") == region_type:
            return " ".join(str(item.get("hint") or "").split())
    return ""


def _embedding_text(
    text: str,
    record: RegionRecord,
    manifest: dict[str, Any],
    set_facets: dict[str, Any],
    sheet_facets: dict[str, Any] | None = None,
) -> str | None:
    extras = [record.description, record.tags.get("purpose", "")]
    phrase = _region_phrase(manifest, record.region_type)
    if phrase:
        extras.append(phrase)
    detail_type = record.tags.get("detail_type", "")
    if detail_type and detail_type != "other":
        extras.append(f"Type: {detail_type}")
        extras.extend(DETAIL_SYNONYMS.get(detail_type, ()))
    feature_type = record.tags.get("feature_type", "")
    if feature_type and feature_type != "other":
        extras.append(f"Feature: {feature_type}")
    sheet_facets = sheet_facets or {}
    for item in manifest.get("attributes") or []:
        if item.get("scope") not in {"set", "parent", "document", "sheet"} or not item.get("embed"):
            continue
        value = sheet_facets.get(str(item.get("name")))
        if value in (None, ""):
            value = set_facets.get(str(item.get("name")))
        if value not in (None, ""):
            extras.append(f"{item['name']}: {value}")
    joined = "\n".join(part for part in [text, *extras] if part)
    return joined if joined != text else None


def _record_label(record: RegionRecord, sheet: dict[str, str], record_kind: str) -> str:
    """Short name a list of records can show without the chunk body."""
    if record.region_type == "detail":
        if record.title.strip():
            return record.title.strip()
        if record.detail_number:
            return f"DETAIL {record.detail_number}"
        return "detail"
    if record_kind == "sheet" and sheet.get("sheet_number"):
        return sheet["sheet_number"]
    if record.title:
        return record.title
    if sheet.get("sheet_number"):
        return sheet["sheet_number"]
    return record.region_type.replace("_", " ")


def _metadata(
    record: RegionRecord,
    sheet: dict[str, str],
    set_facets: dict[str, str],
    sheet_facets: dict[str, Any] | None = None,
) -> dict[str, Any]:
    record_kind = {
        "title_block": "sheet",
        "detail": "detail",
        "plan_view": "feature",
    }.get(record.region_type, record.region_type)
    metadata: dict[str, Any] = {
        "cd_record": record_kind,
        "cd_region_type": record.region_type,
        "record_type": record_kind,
        "record_label": _record_label(record, sheet, record_kind),
        **stamp_levels(set_facets, sheet_facets or {}),
    }
    if record.description.strip():
        metadata["cd_description"] = record.description.strip()
    scalars = {
        "cd_sheet_number": sheet.get("sheet_number", ""),
        "cd_sheet_title": sheet.get("sheet_title", ""),
        "cd_sheet_type": sheet.get("sheet_type", ""),
        "cd_detail_number": record.detail_number,
        "cd_detail_title": record.title if record.region_type == "detail" else "",
        "cd_detail_type": record.tags.get("detail_type", "")
        if record.region_type == "detail"
        else "",
        "cd_detail_type_label": record.tags.get("detail_type_label", ""),
        "cd_feature_type": record.tags.get("feature_type", "")
        if record.region_type == "plan_view"
        else "",
        "cd_feature_type_label": record.tags.get("feature_type_label", ""),
        "cd_material": record.tags.get("material", ""),
        "cd_structure_type": record.tags.get("structure_type", ""),
        "cd_pipe_size": record.tags.get("pipe_size", ""),
        "cd_purpose": record.tags.get("purpose", ""),
        "cd_purpose_basis": record.basis,
    }
    for key, value in scalars.items():
        if value and value != "other":
            metadata[key] = value
        elif key in {"cd_detail_type", "cd_feature_type", "cd_sheet_type"} and value == "other":
            metadata[key] = value
    return metadata


def _sheet_for_page(records: list[RegionRecord], number: str) -> dict[str, str]:
    title_text = "\n".join(
        record.pdf_text for record in records if record.region_type == "title_block"
    )
    lines = [line.strip() for line in title_text.splitlines() if line.strip()]
    title = max(lines, key=len) if lines else ""
    hint_title = next((str(record.tags.get("sheet_title_hint") or "") for record in records), "")
    if hint_title and hint_title.upper() in title_text.upper():
        title = hint_title
    hint_type = next((str(record.tags.get("sheet_type_hint") or "") for record in records), "other")
    return {
        "sheet_number": number,
        "sheet_title": title,
        "sheet_type": _sheet_type_from_title(
            f"{title} {number}", hint_type if hint_type != "other" else ""
        ),
    }


def _package(
    regions: list[RegionRecord],
    pages: list[ParsedPage],
    callouts: list[Callout],
    set_facets: dict[str, Any],
    sheet_values: dict[int, dict[str, Any]],
    manifest: dict[str, Any],
    mismatches: list[dict[str, Any]],
    notes: list[str],
    document_discrepancies: list[dict[str, Any]],
    config: VisionOptions,
    source_hash: str,
    served_models: set[str],
    geometries: list[_PageGeometry],
) -> IngestResult:
    by_page: dict[int, list[RegionRecord]] = {}
    for region in regions:
        by_page.setdefault(region.page_number, []).append(region)
    index = cover_index([(item.spans, item.width, item.height) for item in geometries])
    numbers: dict[int, str] = {}
    for item in geometries:
        records = by_page.get(item.page_number, [])
        title_text = "\n".join(
            record.pdf_text for record in records if record.region_type == "title_block"
        )
        hinted = next((str(record.tags.get("sheet_number_hint") or "") for record in records), "")
        numbers[item.page_number] = sheet_number_for_page(
            item.spans,
            item.width,
            item.height,
            index,
            item.page_number,
            len(geometries),
            title_block_text=title_text,
            hinted=hinted,
        )
    sheet_by_page = {
        page: _sheet_for_page(items, numbers.get(page, "")) for page, items in by_page.items()
    }

    blocks: list[IngestBlock] = []
    chunks: list[IngestChunk] = []
    block_index = 0
    chunk_index = 0
    detail_ids: dict[tuple[str, str], str] = {}

    for region in regions:
        sheet = sheet_by_page[region.page_number]
        page_sheet_values = sheet_values.get(region.page_number, {})
        block_index += 1
        text_block_id = f"block_{block_index:06d}"
        block_type = (
            "table" if region.region_type in {"table", "schedule", "sheet_index"} else "paragraph"
        )
        text = _readable(region, sheet.get("sheet_number", ""), sheet.get("sheet_title", ""))
        blocks.append(
            IngestBlock(
                block_id=text_block_id,
                page_number=region.page_number,
                block_type=block_type,
                text=text,
                bbox=region.bbox,
            )
        )
        block_ids = [text_block_id]
        if region.image_bytes:
            block_index += 1
            image_id = f"block_{block_index:06d}"
            blocks.append(
                IngestBlock(
                    block_id=image_id,
                    page_number=region.page_number,
                    block_type="image",
                    text="",
                    bbox=region.bbox,
                    image_bytes=region.image_bytes,
                    image_ext="png",
                )
            )
            block_ids.append(image_id)
        chunk_index += 1
        chunk_id = f"chunk_{chunk_index:06d}"
        region.chunk_id = chunk_id
        if region.region_type == "detail" and region.detail_number and sheet.get("sheet_number"):
            detail_ids[(sheet["sheet_number"].upper(), region.detail_number)] = chunk_id
        heading = " > ".join(
            part
            for part in (
                sheet.get("sheet_number") or sheet.get("sheet_title"),
                region.title or region.region_type,
            )
            if part
        )
        chunks.append(
            IngestChunk(
                chunk_id=chunk_id,
                text=text,
                page_start=region.page_number,
                page_end=region.page_number,
                heading_path=heading,
                token_count=len(text.split()),
                block_ids=block_ids,
                embedding_text=_embedding_text(
                    text, region, manifest, set_facets, page_sheet_values
                ),
                metadata=_metadata(region, sheet, set_facets, page_sheet_values),
            )
        )

    callout_payload = []
    incoming: dict[str, list[str]] = {}
    for callout in callouts:
        target = detail_ids.get((callout.sheet_number.upper(), callout.detail_number), "")
        callout_payload.append(
            {
                "page_number": callout.page_number,
                "bbox": list(callout.bbox),
                "text": callout.text,
                "detail_number": callout.detail_number,
                "sheet_number": callout.sheet_number,
                "resolved_chunk_id": target,
            }
        )
        if target:
            incoming.setdefault(target, []).append(
                f"{callout.sheet_number} from page {callout.page_number}"
            )
    for chunk in chunks:
        refs = incoming.get(chunk.chunk_id)
        if refs:
            chunk.metadata["cd_callouts_from"] = "; ".join(refs)

    attachments: list[IngestAttachment] = []
    if callout_payload:
        attachments.append(
            IngestAttachment(
                id="cd_callouts",
                media_type="application/json",
                filename="cd_callouts.json",
                data=json.dumps(callout_payload, ensure_ascii=False).encode("utf-8"),
                metadata={"role": "cd_callouts"},
            )
        )
    return IngestResult(
        pages=pages,
        blocks=blocks,
        chunks=chunks,
        parser_name="vision",
        parser_version=PARSER_VERSION,
        chunking_strategy="vision_regions",
        diagnostics={
            "vlm_backend": config.vlm_backend,
            "vlm_model": config.vlm_model,
            "vlm_models_served": sorted(served_models),
            "vlm_base_url": config.vlm_base_url,
            "source_file_hash": source_hash,
            "extraction_id": str(manifest.get("id") or ""),
            "extraction_version": int(manifest.get("version") or 1),
            "prompt_versions": {
                "layout": LAYOUT_PROMPT_VERSION,
                "describe": DESCRIBE_PROMPT_VERSION,
            },
            "region_count": len(regions),
            "callout_count": len(callout_payload),
            "title_mismatches": mismatches,
            "document_discrepancies": document_discrepancies,
        },
        archive_metadata={
            key: value
            for key, value in {
                **set_facets,
                "extraction_id": str(manifest.get("id") or ""),
                "extraction_version": int(manifest.get("version") or 1),
            }.items()
            if value not in ("", None)
        },
        metadata_map=metadata_map_document(manifest),
        attachments=attachments,
        warnings=[
            f"Page {item['page_number']}: vision title {item['title']!r} was not in the PDF text"
            for item in mismatches
        ]
        + [str(item.get("note") or "") for item in document_discrepancies if item.get("note")]
        + list(notes)
        + [
            f"OpenRouter used {model} because {config.vlm_model} was unavailable."
            for model in sorted(served_models)
            if model != config.vlm_model
        ],
    )
