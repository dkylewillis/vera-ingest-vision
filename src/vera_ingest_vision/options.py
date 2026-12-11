"""Vision convert settings. The API key is never a pipeline option."""

from __future__ import annotations

from dataclasses import dataclass, field

from vera_ingest.descriptors import (
    ExtractionTemplate,
    PipelineCapabilities,
    PipelineDescriptor,
    fields_from_dataclass,
)
from vera_ingest.pipeline_options import PipelineOptions

from .manifest import CONSTRUCTION_ID, construction_manifest

PROVIDER = "vision"
CREDENTIAL_ENV = "OPENROUTER_API_KEY"
DEFAULT_VLM_MODEL = "google/gemini-3-flash-preview"
DEFAULT_VLM_FALLBACK_MODEL = "qwen/qwen2.5-vl-72b-instruct"
# Short list for the desktop picker. Custom still accepts any model id.
_VISION_MODELS = (
    ("qwen/qwen3-vl-8b-instruct", "Qwen3-VL 8B"),
    ("qwen/qwen3-vl-235b-a22b-instruct", "Qwen3-VL 235B"),
    (DEFAULT_VLM_FALLBACK_MODEL, "Qwen2.5-VL 72B"),
    (DEFAULT_VLM_MODEL, "Gemini 3 Flash"),
    ("google/gemini-3.6-flash", "Gemini 3.6 Flash"),
    ("google/gemini-3.8-flash", "Gemini 3.8 Flash"),
)


@dataclass(frozen=True)
class VisionOptions(PipelineOptions):
    """LLM layout and custom metadata. Secrets stay in the environment."""

    options_label = "Vision"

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
        default=DEFAULT_VLM_MODEL,
        metadata={
            "label": "Default vision model",
            "type": "enum",
            "description": (
                "Model that reads each sheet. OpenRouter model id, or an Ollama name "
                "when the backend is Ollama. Choose Custom to type another id."
            ),
            "choices": _VISION_MODELS,
            "allow_custom": True,
        },
    )
    vlm_fallback_model: str = field(
        default=DEFAULT_VLM_FALLBACK_MODEL,
        metadata={
            "label": "Backup vision model",
            "type": "enum",
            "description": (
                "OpenRouter tries this model when the default model is unavailable. "
                "None sends no backup. Ollama ignores this."
            ),
            "choices": (("", "None"), *_VISION_MODELS),
            "allow_custom": True,
            "allow_empty": True,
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
            f"Unknown vision pipeline variant {variant!r}; use 'vision'."
        )
    return PipelineDescriptor(
        provider=PROVIDER,
        variant="",
        spec=PROVIDER,
        label="vision — LLM layout and custom metadata",
        description=(
            "An LLM finds layout features on each page and fills the fields and "
            "regions in the selected template. The PDF's own text fills each box. "
            f"Requires {CREDENTIAL_ENV} for the default OpenRouter backend. "
            "Page images are sent to that backend."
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
            extraction_supported=True,
            extraction_regions_supported=True,
            extraction_preview_supported=True,
        ),
        fields=fields_from_dataclass(VisionOptions),
        extraction_templates=(
            ExtractionTemplate(
                id=CONSTRUCTION_ID,
                label="Construction plan set",
                description=(
                    "Project type, city, lot acreage, building area, sheet/detail "
                    "metadata, and drawing regions."
                ),
                manifest=construction_manifest(),
            ),
        ),
        notes=(
            f"Set {CREDENTIAL_ENV} in the environment. The desktop app fills it from "
            "the personal OpenRouter key under Settings → AI providers.",
            "Select this pipeline with --parser vision. It is never chosen from the file extension. "
            "--parser plansheet is the previous name.",
        ),
    )
