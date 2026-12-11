"""Resolve document-level attribute values after every page has been read."""

from __future__ import annotations

from typing import Any

from vera_ingest.extraction import coerce_number, normalize_string

from .vocab import coerce_enum


def coerce_attribute(definition: dict[str, Any], raw_value: Any) -> Any:
    """Return a scalar for ``definition`` or ``None`` when the value cannot be kept."""
    kind = str(definition.get("type") or "string")
    if kind == "number":
        return coerce_number(raw_value)
    if kind == "enum":
        allowed = tuple(str(item) for item in (definition.get("values") or ()))
        value, _label = coerce_enum(str(raw_value or ""), allowed)
        if value == "other" and "other" not in allowed:
            return None
        if not str(raw_value or "").strip():
            return None
        return value
    text = normalize_string(raw_value)
    return text or None


def _rank(candidate: dict[str, Any]) -> tuple[int, int, int]:
    sheet_type = str(candidate.get("sheet_type") or "")
    cover = 0 if sheet_type in {"cover", "index"} else 1
    observed = 0 if candidate.get("basis") == "observed" else 1
    page = int(candidate.get("page_number") or 0)
    return (cover, observed, page)


def _document_definitions(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(item["name"]): item
        for item in manifest.get("attributes") or []
        if item.get("scope") in {"set", "parent", "document"}
    }


def _collect_document_readings(
    manifest: dict[str, Any],
    pages: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Every non-empty document value, in the order the pages were read."""
    definitions = _document_definitions(manifest)
    readings: dict[str, list[dict[str, Any]]] = {}
    for page in pages:
        pdf_text = str(page.get("pdf_text") or "")
        folded = pdf_text.lower()
        sheet_type = str(page.get("sheet_type") or "")
        page_number = int(page.get("page_number") or 0)
        for raw in page.get("attributes") or []:
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("name") or "").strip()
            definition = definitions.get(name)
            if definition is None:
                continue
            value = coerce_attribute(definition, raw.get("value"))
            if value is None or value == "":
                continue
            quote = str(raw.get("quote") or "").strip()
            basis = "observed" if quote and quote.lower() in folded else "inferred"
            readings.setdefault(name, []).append(
                {
                    "value": value,
                    "quote": quote,
                    "basis": basis,
                    "page_number": page_number,
                    "sheet_type": sheet_type,
                }
            )
    return readings


def _distinct_values(readings: list[dict[str, Any]]) -> list[Any]:
    found: list[Any] = []
    for reading in readings:
        if all(reading["value"] != existing for existing in found):
            found.append(reading["value"])
    return found


def discrepancy_note(
    field: str,
    chosen: Any,
    chosen_page: int,
    readings: list[dict[str, Any]],
) -> str:
    """One review line: the field, each competing value, and its page."""
    parts = [f"page {item['page_number']} {item['value']!r}" for item in readings]
    return (
        f"Document field {field} differs across pages: {', '.join(parts)}. "
        f"Using {chosen!r} from page {chosen_page}."
    )


def resolve_document_attributes(
    manifest: dict[str, Any],
    pages: list[dict[str, Any]],
) -> dict[str, Any]:
    """Pick one document value for the set and keep every disagreement.

    Cover and index sheets outrank later pages. A quote found in the page
    text (``observed``) outranks a visual guess (``inferred``). Otherwise the
    earliest page wins. A cover sheet with scrambled CAD text is still
    eligible. Sheet and region fields are ignored here.

    When two or more pages return different non-empty values, ``discrepancies``
    records the field, each value, and the page it came from. The chosen value
    is still returned so the set can be searched.
    """
    chosen: dict[str, Any] = {}
    provenance: dict[str, dict[str, Any]] = {}
    discrepancies: list[dict[str, Any]] = []
    for name, readings in _collect_document_readings(manifest, pages).items():
        winner = min(readings, key=_rank)
        chosen[name] = winner["value"]
        provenance[name] = winner
        if len(_distinct_values(readings)) < 2:
            continue
        shown: list[dict[str, Any]] = []
        seen: set[tuple[int, str]] = set()
        for reading in readings:
            key = (int(reading["page_number"]), repr(reading["value"]))
            if key in seen:
                continue
            seen.add(key)
            shown.append(
                {
                    "page_number": reading["page_number"],
                    "value": reading["value"],
                    "sheet_type": reading["sheet_type"],
                    "basis": reading["basis"],
                }
            )
        note = discrepancy_note(name, winner["value"], int(winner["page_number"]), shown)
        discrepancies.append(
            {
                "field": name,
                "chosen": winner["value"],
                "chosen_page": winner["page_number"],
                "readings": shown,
                "note": note,
            }
        )
    return {"values": chosen, "provenance": provenance, "discrepancies": discrepancies}


def merge_set_attributes(
    manifest: dict[str, Any],
    pages: list[dict[str, Any]],
) -> dict[str, Any]:
    """Resolve document attributes. Same result as :func:`resolve_document_attributes`."""
    return resolve_document_attributes(manifest, pages)


def sheet_values_by_page(
    manifest: dict[str, Any],
    pages: list[dict[str, Any]],
) -> dict[int, dict[str, Any]]:
    """Sheet-level values read on each page. They are not merged across the set."""
    definitions = {
        str(item["name"]): item
        for item in manifest.get("attributes") or []
        if item.get("scope") == "sheet"
    }
    by_page: dict[int, dict[str, Any]] = {}
    for page in pages:
        page_number = int(page.get("page_number") or 0)
        values: dict[str, Any] = {}
        for raw in page.get("attributes") or []:
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("name") or "").strip()
            definition = definitions.get(name)
            if definition is None:
                continue
            value = coerce_attribute(definition, raw.get("value"))
            if value is None or value == "":
                continue
            values[name] = value
        by_page[page_number] = values
    return by_page


def stamp_levels(
    set_values: dict[str, Any],
    sheet_values: dict[str, Any],
) -> dict[str, Any]:
    """Nest document-level fields under ``document`` and sheet fields under ``sheet``.

    The same name can exist at both levels. Region fields stay on the chunk's
    ``regions`` entries and are not copied here.
    """
    stamped: dict[str, Any] = {}
    document = {key: value for key, value in set_values.items() if value not in (None, "")}
    sheet = {key: value for key, value in sheet_values.items() if value not in (None, "")}
    if document:
        stamped["document"] = document
    if sheet:
        stamped["sheet"] = sheet
    return stamped
