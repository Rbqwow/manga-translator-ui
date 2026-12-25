---
name: manga-translate
description: >-
  Translate manga chapters, folders, and archives using the local manga-translator
  MCP server without external LLM API keys. Use when the user asks to translate
  manga pages via Manga Translator UI or its local MCP service.
---

# Manga Translator MCP Workflow

All computer vision (upscaling, colorization, detection, OCR, inpainting) and Qt
rendering run locally inside **Manga Translator UI**. You perform translation
through the local MCP tools with zero external API keys.

## Communication & Execution Rules

- **Silent execution**: During an active job, keep execution silent—skip mid-job
  progress updates, workspace summaries, and text dumps (the desktop UI already
  displays live progress and logs).
- **Autonomous flow**: Proceed directly using the GUI workspace settings without
  asking for confirmation between steps or subagent rounds. Pause only when
  blocked (`api_conflicts`, `busy == true`, missing inputs, or an unrecoverable
  error).
- **Automatic model unloading**: Post-job unloading is governed automatically by
  `app.unload_models_after_translation`; invoke `unload_models()` only if the
  user explicitly asks to unload models.

## 1. Preflight & Job Creation

1. Call `get_workspace_info()` first:
   - If `api_conflicts` is non-empty, stop and report which pipeline settings
     (`ocr.ocr`, `ocr.secondary_ocr`, `render.renderer`, `colorizer.colorizer`)
     must be switched back to local models in Settings.
   - If `busy` is `true`, stop and report `busy_reason`.
   - If the user did not supply `inputs` and (`use_gui_files_by_default == false`
     or `gui_file_count == 0`), stop and ask the user to add files in the desktop
     GUI or provide input paths.
2. Call `create_translation_job(...)`:
   - Pass explicit parameters (`inputs`, `output_dir`, `target_lang`,
     `translation_mode`, `allow_on_demand_image`, `overwrite`, `retranslate_json`,
     etc.) only when requested by the user; otherwise rely on GUI workspace state.
   - Retain `job_id`, `guidelines`, and initial `glossary` (returned once per job
     and valid for every batch). `guidelines` already contains only the active
     rules for this job (custom prompts, tone, and—only when enabled—`[BR]` line
     breaks or glossary extraction).
   - If `pending_pages == 0` or `status == "completed"`, jump straight to
     Section 5.

## 2. Translation Loop

1. Call `next_translation_batch(job_id, worker_id=...)` to lease the first batch.
2. Translate every bubble in `pages[].regions` into `target_lang`, honoring:
   - `guidelines` (follow only the rules present in `guidelines`)
   - `glossary` + incremental `glossary_delta`
   - `prev_context` (previous completed pages in whole-book reading order;
     `page_index` / `source_order` is the 0-based source reading order, not the
     pending queue index)
3. Respect `effective_mode`:
   - **`hq`**: Full-page numbered box images are attached to every batch.
     Cross-check OCR text against each numbered box in the image, fix OCR errors
     from visual context, and reflect speaker emotion/action.
   - **`text_on_demand`**: Text and confidence metadata are provided first.
     Whenever a region ID appears in `low_confidence_ids`, looks like garbled OCR
     or an ambiguous SFX fragment, or lacks speaker/subject clarity, call
     `get_page_preview(job_id, page_index, region_ids=[...])` (batch multiple IDs
     from the same page into one call; set `high_res=True` for tiny or blurry
     text) before finalizing that batch.
   - **`text_only`**: Translate strictly from text and `prev_context`.
4. **Disk fallback images**: Whenever a page reports `image_delivery_mode == "file_path"`
   or `get_page_preview` returns `delivery_mode == "file_path"`, read
   `preview_path` / `file_path` using your host's local file/image viewing tool.
5. Submit via `submit_translation_batch(job_id, batch_id, translations, return_next=True)`
   (include `new_terms` only when `guidelines` includes glossary extraction):
   - Each entry in `translations` is `{"id": <int>, "translation": "<str>"}`.
   - Continue silently with `next_batch` until `done == true`.
   - If `next_batch.waiting == true`:
     - When `waiting_reason` is `"preprocessing_in_progress"` or `"finalizing_render"`,
       immediately call `next_translation_batch(job_id, worker_id=...)` again (the
       call itself blocks until ready).
     - When `waiting_reason` is `"waiting_for_leased_batches"` or
       `"max_parallel_batches_leased"` (parallel workers), exit that worker cleanly
       if no more ready work remains.

## 3. Partial Self-Healing Retry

If `submit_translation_batch` returns `status == "retry_needed"`:
- Inspect `errors` (`missing_id`, `missing_br_marker`, `repetition_hallucination`,
  `target_language_ratio_low`, etc.).
- Repair only the problematic IDs (or batch language ratio) and immediately
  resubmit the complete batch silently.

## 4. Long Manga & Subagent Orchestration

When delegating batches to subagents, pass only the active task context (`job_id`,
`effective_mode`, `guidelines`, and `glossary` if non-empty); omit disabled
optional flags and skip negative instructions about unused features.

- **`pending_pages <= batch_size`**, or **`max_parallel_batches == 1` and
  `pending_pages <= 12`**: Complete the entire loop silently in the main session.
- **`max_parallel_batches >= 2` and `pending_pages > batch_size`** (Parallel
  Workers):
  - If your host supports spawning subagents, launch up to
    `min(max_parallel_batches, ceil(pending_pages / batch_size))` worker
    subagents concurrently, each with a distinct `worker_id` (e.g., `"worker-1"`,
    `"worker-2"`).
  - Each worker polls `next_translation_batch` with its own distinct `worker_id`
    (one lease at a time) and calls `release_batch(job_id, batch_id)` if exiting
    early while holding a lease. Wait silently until all workers finish; if no
    worker returned the final `done == true` summary, call
    `next_translation_batch(job_id)` once to confirm completion and collect the
    summary before reporting.
  - If your host only supports a single session, process batches sequentially in
    the main session.
- **`max_parallel_batches == 1` and `pending_pages > 12`** (Sequential Relay):
  - Create the job in the main session and retain `job_id`, `guidelines`, and
    the latest `glossary`.
  - If your host supports spawning subagents, dispatch clean sequential relay
    subagents. Instruct each subagent to silently translate **3–4 batches**: pass
    `return_next=True` for intermediate batches, and **always pass
    `return_next=False` on its final batch submission** (or call `release_batch`
    on any leased, untranslated batch) so no orphaned lease blocks the next relay
    round until `lease_timeout_seconds`.
  - Each subagent returns only `done`, any errors, and (when glossary extraction
    is enabled) newly added `new_terms`. Launch the next relay round immediately.
    If the final batch of the book was submitted with `return_next=False`, call
    `next_translation_batch(job_id)` once to confirm `done == true` and collect
    the completion summary.
  - If your host only supports a single session, process batches sequentially in
    the main session, or resume with `job_id` via `next_translation_batch`.

## 5. Completion

Once `done == true` (or `pending_pages == 0`), output only a concise 1–2 line
summary with total, translated, skipped, and failed page counts plus `output_dir`
(listing individual filenames and errors only when `failed_pages > 0`).
