"""Install, credentials, and what `plansheet` writes into a `.vera` archive."""

# vera-ingest-plansheet

Ingest pipeline for construction drawing sets. It is a separate package from
VERA. Convert sends each sheet to a vision model, then fills every region with
the PDF's own text.

`--parser plansheet` is never chosen from the file extension.

## What convert does

For each sheet:

1. Render the sheet once and read vector text (and OCR when the sheet has almost no text).
2. Ask the vision model for typed regions and boxes (title block, notes, details, views, schedules). For a detail or view, the model also returns the printed label, a type, and a short description.
3. Put the PDF text that falls inside each box into the chunk. When that text is readable, the model does not supply note wording. When it is a scrambled scan, the printed title read from the image is what search can match.
4. When a drawing has no description from that pass, crop it and ask the model again. The title block chunk stores the sheet id, not the repeated engineer stamp.
5. Parse callouts such as `SEE DET 4/C-501` from the PDF text.

Search uses the PDF text when it is readable, and the printed title when the scan text is scrambled. Semantic search also uses the description. `--regions` highlights the box. `--figures` returns the crops. Each region chunk stores `record_type` (`detail`, `sheet`, `feature`, or the region name), `record_label`, and `cd_description` when the vision model wrote one. `vera filter plans.vera --type detail --json` lists those records with the sheet, page, and box.

The sheet number is the id printed in the bottom-right corner. When a cover sheet lists the set, a corner id on that list is preferred, so a stray token in the corner is not the sheet number. A page with nothing in that corner has no sheet number. A detail keeps the title the model read. The title is checked against the whole page, and a title that is still not in the PDF text is kept and reported. A detail with no title is labeled `DETAIL` plus its number. When the title names a known type, such as pipe burial or silt fence, that type is stored instead of the model's guess.

The default backend is OpenRouter (`https://openrouter.ai/api/v1`, model `qwen/qwen3-vl-8b-instruct`). Drawings leave the machine. That is required for this default; there is no offline fallback. That model is hosted by one provider. When the provider rate-limits it, the same request tries `qwen/qwen2.5-vl-72b-instruct`. A remaining rate limit (`429`) or brief outage (`503`) is retried with backoff. Finished vision calls are cached, so a later convert of the same file skips them.

## Credentials

The plugin reads `OPENROUTER_API_KEY` from the environment. It does not accept the key as a pipeline option.

```bash
set OPENROUTER_API_KEY=...
vera convert plans.pdf plans.vera --parser plansheet
```

Desktop: save a personal OpenRouter key under **Settings → AI providers**. The app copies it into the sidecar environment as `OPENROUTER_API_KEY` (not the VERA Pro subscription key). Point **Settings → Plugins → Separate Python environment** at a venv that has this package installed. Do not use **Install from file**; that path cannot bring in the HTTP client.

Ollama is optional: `--pipeline-option vlm_backend=ollama --pipeline-option vlm_base_url=http://127.0.0.1:11434 --pipeline-option vlm_model=qwen3-vl:8b`. The descriptor still advertises `OPENROUTER_API_KEY` because OpenRouter is the default.

## Install

```bash
pip install "vera-ingest-plansheet[vlm]"
```

From a checkout, install the folder in the same environment as `vera`, or set `VERA_PIPELINE_PYTHON` to an environment that has both.

Library folder rule:

```bash
vera library pipeline ./library --folder "Projects/*/Plans" --parser plansheet
```
