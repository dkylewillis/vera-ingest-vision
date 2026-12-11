"""Construction plan-sheet ingest pipeline for VERA.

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

from .options import PROVIDER, PlansheetOptions, describe_pipeline
from .pipeline import plansheet_pipeline
from .preview import preview_page

plansheet_pipeline.preview_extraction = preview_page  # type: ignore[attr-defined]

__all__ = [
    "PROVIDER",
    "PlansheetOptions",
    "create_descriptor",
    "create_pipeline",
    "describe_pipeline",
    "ensure_registered",
    "plansheet_pipeline",
]


def create_pipeline(variant: str = "default") -> IngestPipeline:
    """Entry-point factory for ``vera.ingest_pipelines`` provider ``plansheet``."""
    describe_pipeline(variant)
    return plansheet_pipeline


def create_descriptor(variant: str = "default") -> PipelineDescriptor:
    """Entry-point factory for ``vera.ingest_pipeline_descriptors``."""
    return describe_pipeline(variant)


def ensure_registered(*, replace: bool = True) -> None:
    """Register ``plansheet`` for callers that import this package without its metadata."""
    register_ingest_pipeline(PROVIDER, create_pipeline, replace=replace)
    register_ingest_pipeline_descriptor(PROVIDER, create_descriptor, replace=replace)
