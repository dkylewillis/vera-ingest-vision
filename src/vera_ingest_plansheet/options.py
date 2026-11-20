"""Plansheet convert settings. The API key is never a pipeline option."""

from __future__ import annotations

from dataclasses import dataclass, field

from vera_ingest.descriptors import (
    PipelineCapabilities,
    PipelineDescriptor,
    fields_from_dataclass,
)
from vera_ingest.pipeline_options import PipelineOptions

PROVIDER = "plansheet"
CREDENTIAL_ENV = "OPENROUTER_API_KEY"


@dataclass(frozen=True)
class PlansheetOptions(PipelineOptions):
    """Vision-backed plan-sheet conversion. Secrets stay in the environment."""

    options_label = "Plansheet"

    vlm_backend: str = field(
        default="openai_compatible",
        metadata={
            "label": "Vision backend",
            "type": "enum",
            "description": "OpenRouter (OpenAI-compatible) is the default. Ollama is local.",
            "choices": (
                ("openai_compatible", "OpenRouter / OpenAI-compatible"),
                ("ollama", "Ollama"),
            ),
        },
    )
    vlm_model: str = field(
        default="qwen/qwen3-vl-8b-instruct",
        metadata={
            "label": "Vision model",
            "description": (
                "OpenRouter model id, or an Ollama model name when the backend is Ollama. "
                "If OpenRouter rate-limits this model, the request also tries "
                "qwen/qwen2.5-vl-72b-instruct."
            ),
        },
    )
    vlm_base_url: str = field(
        default="https://openrouter.ai/api/v1",
        metadata={
            "label": "Vision base URL",
            "description": "OpenRouter default. For Ollama use http://127.0.0.1:11434.",
        },
    )
    tile_px: int = field(
        default=2048,
        metadata={
            "label": "Sheet image size",
            "description": "Longest side of the one sheet image sent for layout, in pixels.",
            "unit": "px",
            "minimum": 512,
            "maximum": 4096,
            "step": 128,
        },
    )
    layout_dpi: int = field(
        default=72,
        metadata={
            "label": "Layout render DPI",
            "unit": "dpi",
            "minimum": 36,
            "maximum": 150,
            "step": 6,
        },
    )
    crop_dpi: int = field(
        default=150,
        metadata={
            "label": "Detail crop DPI",
            "unit": "dpi",
            "minimum": 72,
            "maximum": 300,
            "step": 6,
        },
    )
    ocr_dpi: int = field(
        default=200,
        metadata={
            "label": "Drawn-text OCR DPI",
            "description": "Used only when a sheet has almost no vector text.",
            "unit": "dpi",
            "minimum": 72,
            "maximum": 400,
            "step": 10,
        },
    )
    cache: bool = field(
        default=True,
        metadata={
            "label": "Cache vision responses",
            "description": "Reuse layout and description JSON when the sheet bytes and model are unchanged.",
        },
    )


def describe_pipeline(variant: str = "default") -> PipelineDescriptor:
    """GUI/CLI metadata. Import-light: does not open a model client."""
    normalized = (variant or "default").strip().lower()
    if normalized not in {"", "default"}:
        from vera_ingest.pipeline import UnknownIngestPipelineError

        raise UnknownIngestPipelineError(
            f"Unknown plansheet pipeline variant {variant!r}; use 'plansheet'."
        )
    return PipelineDescriptor(
        provider=PROVIDER,
        variant="",
        spec=PROVIDER,
        label="plansheet — construction plan sheets",
        description=(
            "Vision layout of each sheet, exact PDF text inside each region, "
            "detail and view crops, descriptions, and callouts. "
            f"Requires {CREDENTIAL_ENV} for the default OpenRouter backend. "
            "Drawings are sent to that backend."
        ),
        capabilities=PipelineCapabilities(
            chunk_unit="words",
            overlap_supported=False,
            ocr_supported=False,
            ocr_dpi_supported=False,
            store_original_supported=True,
            source_formats=("pdf",),
            requires_api_key=True,
            credential_env=CREDENTIAL_ENV,
        ),
        fields=fields_from_dataclass(PlansheetOptions),
        notes=(
            f"Set {CREDENTIAL_ENV} in the environment. The desktop app fills it from "
            "the personal OpenRouter key under Settings → AI providers.",
            "Select this pipeline with --parser plansheet. It is never chosen from the file extension.",
        ),
    )
