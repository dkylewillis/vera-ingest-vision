"""Description prompt for a cropped detail or view."""

from __future__ import annotations

from .schema import DESCRIBE_PROMPT_VERSION
from .vocab import DETAIL_TYPES, FEATURE_TYPES

__all__ = ["DESCRIBE_PROMPT_VERSION", "describe_prompt"]


def describe_prompt(
    *,
    region_type: str,
    pdf_text: str,
    sheet_number: str,
    sheet_title: str,
    text_reliable: bool = True,
) -> str:
    if text_reliable:
        authority = (
            "The PDF text inside this crop is authoritative. "
            "Do not invent notes or dimensions that are not in that text or clearly drawn."
        )
        source = f"PDF text:\n{pdf_text or '(no text extracted)'}"
    else:
        authority = (
            "The extracted text is scrambled from a scan. Read the printed title and "
            "what the drawing shows from the image. Do not copy the scrambled text."
        )
        source = "Extracted text is unusable."
    detail_types = ", ".join(DETAIL_TYPES)
    feature_types = ", ".join(FEATURE_TYPES)
    return f"""You are looking at a cropped {region_type.replace("_", " ")} from construction sheet {sheet_number} ({sheet_title}).
{authority}

{source}

Return JSON with:
- printed_title: the title printed on this drawing, else ""
- description: one or two sentences about what the drawing shows
- detail_type: one of {detail_types}. Match the printed title. Use other when none fit.
- detail_type_label: free label when detail_type is other, else ""
- feature_type: one of {feature_types}
- feature_type_label: free label when needed, else ""
- material: short material if shown, else ""
- structure_type: short structure type if shown, else ""
- pipe_size: pipe size if shown, else ""
- purpose: why this item is here, in one sentence
- evidence_quote: a short quote copied from the PDF text that supports the type, or ""

Return JSON only."""
