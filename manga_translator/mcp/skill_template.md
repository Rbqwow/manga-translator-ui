---
name: manga-translate
description: >-
  Translate manga chapters, folders, and archives using the local manga-translator
  MCP server without external LLM API keys. Use when the user asks to translate
  manga pages via Manga Translator UI or its local MCP service.
---

# Manga Translator MCP Workflow

All computer vision (upscaling, colorization, detection, OCR, inpainting) and Qt
rendering run locally inside **Manga Translator UI**. You perform all translation,
vision-assisted OCR correction, `[BR]` line-breaking, and glossary extraction
through the local MCP tools with zero external API keys.

## Communication & Execution Rules

- **Silent execution**: During an active job, do **not** send mid-job progress updates
  (e.g., "batch 2 complete", "X/Y pages translated", "moving to the next batch"),
  workspace summaries, or full original/translated text dumps to the user. The
  desktop UI already shows live progress and logs.
- **No unnecessary confirmations**: Do not ask the user to confirm GUI settings
  returned by `get_workspace_info()`, and do not pause between batches or relay
  subagent rounds. Only stop and message the user when blocked (`api_conflicts`,
  `busy == true`, missing inputs, or an unrecoverable error).
- **Never call or ask about `unload_models()`**: Post-job model unloading is
  governed automatically by `app.unload_models_after_translation`, matching normal
  GUI translation. Never call `unload_models()` and never ask at the end whether
  to unload models unless the user explicitly requested it in a separate instruction.

## 1. Preflight & Job Creation

1. Call `get_workspace_info()` first:
   - If `api_conflicts` is non-empty, **stop immediately** and tell the user which
     pipeline settings (`ocr.ocr`, `ocr.secondary_ocr`, `render.renderer`,
     `colorizer.colorizer`) must be switched back to local models in Settings.
   - If `busy` is `true`, stop and tell the user `busy_reason`.
   - If the user did not supply `inputs` and (`use_gui_files_by_default == false`
     or `gui_file_count == 0`), stop and ask the user to add files in the desktop
     GUI or provide input paths.
2. Silently call `create_translation_job(...)`:
   - Pass explicit parameters (`inputs`, `output_dir`, `target_lang`,
     `translation_mode`, `allow_on_demand_image`, `overwrite`, `retranslate_json`,
     etc.) only when requested by the user; otherwise rely on GUI workspace state.
   - Retain `job_id`, `guidelines`, and initial `glossary` (returned once per job
     and valid for every batch).
   - If `pending_pages == 0` or `status == "completed"`, do **not** call
     `next_translation_batch(job_id)`; go straight to Section 5.

## 2. Translation Loop

1. Call `next_translation_batch(job_id, worker_id=...)` to lease the first batch.
2. Translate every bubble in `pages[].regions` into `target_lang`, honoring:
   - `guidelines` (custom prompts, tone, formatting, and `[BR]` rules)
   - `glossary` + incremental `glossary_delta`
   - `prev_context` (previous completed pages in whole-book reading order;
     `page_index` / `source_order` is the 0-based source reading order, not the
     pending queue index)
   - Treat `progress` fields as internal orchestration data only; never echo them
     to the user.
3. Respect `effective_mode`:
   - **`hq`**: Full-page numbered box images are attached to every batch.
     Cross-check OCR text against each numbered box in the image, fix OCR errors
     from visual context, and reflect speaker emotion/action.
   - **`text_on_demand`**: Text and confidence metadata are provided first.
     Whenever a region ID appears in `low_confidence_ids`, looks like garbled OCR,
     contains SFX/onomatopoeia, or lacks speaker/subject clarity, call
     `get_page_preview(job_id, page_index, region_ids=[...])` (set `high_res=True`
     for tiny or blurry text) before finalizing that batch.
   - **`text_only`**: Translate strictly from text and `prev_context`; do not call
     `get_page_preview`.
4. **Disk fallback images**: Whenever a page reports `image_delivery_mode == "file_path"`
   or `get_page_preview` returns `delivery_mode == "file_path"`, read
   `preview_path` / `file_path` using your host's local file/image viewing tool.
5. **Line breaks (`[BR]`) & Glossary**:
   - When `ai_line_break_enabled == true`: add explicit `[BR]` markers between
     lines for multi-line bubbles (`original_region_count >= 2`), and keep
     single-line bubbles (`original_region_count == 1`) free of `[BR]`.
   - When `extract_glossary == true`: return genuinely new recurring proper nouns
     in `new_terms` following the schema in `guidelines`.
6. Submit via `submit_translation_batch(job_id, batch_id, translations, new_terms=..., return_next=True)`:
   - Each entry in `translations` is `{"id": <int>, "translation": "<str>"}`.
   - Continue silently with `next_batch` until `done == true`.
   - If `next_batch.waiting == true`:
     - When `waiting_reason` is `"preprocessing_in_progress"` or `"finalizing_render"`,
       immediately call `next_translation_batch(job_id, worker_id=...)` again (the
       call itself blocks until ready; do not poll `get_job_status` or report waiting).
     - When `waiting_reason` is `"waiting_for_leased_batches"` or
       `"max_parallel_batches_leased"` (parallel workers), exit that worker cleanly
       if no more ready work remains.

## 3. Partial Self-Healing Retry

If `submit_translation_batch` returns `status == "retry_needed"`:
- Inspect `errors` (`missing_id`, `missing_br_marker`, `repetition_hallucination`,
  `target_language_ratio_low`, etc.).
- Repair only the problematic IDs (or batch language ratio) and immediately
  resubmit the complete batch silently without notifying the user.

## 4. Long Manga & Subagent Orchestration

- **`pending_pages <= 12`**: Complete the entire loop silently in the main session.
- **`pending_pages > 12` and `max_parallel_batches == 1`** (Sequential Relay):
  - Create the job in the main session and retain `job_id`, `guidelines`, and
    the latest `glossary`.
  - If your host supports spawning subagents, dispatch clean sequential relay
    subagents passing `job_id`, `guidelines`, and current `glossary`. Instruct each
    subagent to silently translate **3–4 batches**: pass `return_next=True` for
    intermediate batches, and **always pass `return_next=False` on its final
    batch submission** (or call `release_batch` on any leased, untranslated batch)
    so no orphaned lease blocks the next relay round until `lease_timeout_seconds`.
  - Each subagent returns only `done`, newly added `new_terms` (so the parent can
    merge them into the glossary passed to the next round), and any errors. Launch
    the next relay round immediately without posting mid-book updates to the user.
    If the final batch of the book was submitted with `return_next=False`, call
    `next_translation_batch(job_id)` once to confirm `done == true` and collect
    the completion summary.
  - If your host only supports a single session, process batches sequentially in
    the main session, or resume with `job_id` via `next_translation_batch`.
- **`max_parallel_batches >= 2`** (Parallel Workers):
  - If your host supports spawning subagents, launch up to `max_parallel_batches`
    worker subagents concurrently, each with a distinct `worker_id` (e.g.,
    `"worker-1"`, `"worker-2"`), passing `job_id`, `guidelines`, and initial
    `glossary`.
  - Each worker must poll `next_translation_batch` with its own distinct
    `worker_id`, must not poll again while holding a lease, and must call
    `release_batch(job_id, batch_id)` before exiting early while holding a lease.
    Wait silently until all workers finish before reporting completion.
  - If your host only supports a single session, process batches sequentially in
    the main session.

## 5. Completion

Only after `done == true` (or `pending_pages == 0`):
- Output a concise 1–2 line summary with total, translated, skipped, and failed
  page counts plus `output_dir`. Only list individual filenames and errors when
  `failed_pages > 0`.
- Do not list all output file paths, dump translations or the full glossary,
  call or ask about `unload_models()`, or append unnecessary follow-up questions.
