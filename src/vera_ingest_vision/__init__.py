"""Vision ingest pipeline for VERA.

An LLM detects layout features and fills custom metadata.

Convert requires a vision model. The default backend is OpenRouter
(``OPENROUTER_API_KEY``). Searchable note and title text comes from the PDF,
not from the model's transcription.
"""

from __future__ import annotations

from vera_ingest.pipeline import (
    IngestPipeline,
    register_ingest_pipeline,
    register_ingest_pipeline_descriptor,
)
from vera_ingest.descriptors import PipelineDescriptor

from .options import PROVIDER, VisionOptions, describe_pipeline
from .pipeline import vision_pipeline
from .preview import preview_page

vision_pipeline.preview_extraction = preview_page  # type: ignore[attr-defined]

__all__ = [
    "PROVIDER",
    "VisionOptions",
    "create_descriptor",
    "create_pipeline",
    "describe_pipeline",
    "ensure_registered",
    "vision_pipeline",
]


def create_pipeline(variant: str = "default") -> IngestPipeline:
    """Entry-point factory for ``vera.ingest_pipelines`` provider ``vision``."""
    describe_pipeline(variant)
    return vision_pipeline


def create_descriptor(variant: str = "default") -> PipelineDescriptor:
    """Entry-point factory for ``vera.ingest_pipeline_descriptors``."""
    return describe_pipeline(variant)


def ensure_registered(*, replace: bool = True) -> None:
    """Register ``vision`` for callers that import this package without its metadata."""
    register_ingest_pipeline(PROVIDER, create_pipeline, replace=replace)
    register_ingest_pipeline_descriptor(PROVIDER, create_descriptor, replace=replace)
