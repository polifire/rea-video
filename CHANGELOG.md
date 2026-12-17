# Changelog

## Unreleased

- Resolve public share pages, including Douyin short links, in the desktop app. Buffer video in memory and keep only the combined prompt text for links. Local clips retain their full output packages.

- Add a Windows desktop window with startup diagnostics, local file and public link input, automatic selection of available local models and a combined Chinese prompt text file.

- Distinguish the exclusive cut boundary from the last visible frame. Show millisecond timestamps, local range files and review reminders for short shots and inferred transitions.
- Stream ffprobe frame metadata and preserve integer PTS, frame counts and alignment checks. Fall back to the three keyframes if any cached tracking image is missing.
- Use `local-zh-v3` for new and refreshed prompts. Describe apparent scale changes conservatively when motion cannot be separated. Flag mask disagreements, clarify lighting and colour summaries, and show which descriptions still need review.
- Pass independent masks, selected text and tracking evidence to the existing local vision model. Keep manual values and the original measurements when refreshing. To upgrade saved prompts, run `shot-prompts` on a working copy before export.

## v0.1.0 · 2026-12-17

First local release candidate for the offline shot-prompt workflow, based on [JuneYaooo/rea-video at 5a36dda](https://github.com/JuneYaooo/rea-video/tree/5a36ddadd7e6eb91f6031775dc02a00ab88f5500). Existing breakdown commands and the Apache-2.0 attribution are retained.

### Shot workflow

1. Extract start, midpoint and last-in-range frames with FFmpeg. Save frame numbers, original PTS, timestamps, thumbnails, `shots.json` and `shots.md`. Leave the source video untouched.
2. Detect cuts locally or accept manually supplied half-open intervals via `--ranges`.
3. Measure composition, overall camera motion, light and colour for each shot.
4. Generate Chinese prompts with deterministic local rules. Refresh prompts from saved analysis using `shot-prompts`.
5. Add editable subject, scene, action, material and style fields. Generate separate text-to-video, image-to-video and negative prompts.
6. Opt in to local Ollama `qwen3-vl:4b-instruct` to fill blanks. Preserve nonempty manual overrides.
7. Use PP-OCRv5 Mobile and SAM 2.1 Small with `--enhance` to retain text candidates, manual text corrections and foreground masks.
8. Track one candidate inside each shot, estimate background motion, record trajectories and flag unreliable separation. Reuse sampled frames during enhanced refresh.
9. Export portable shot packages with `shot-export`, run serial batches with `shot-batch`, distinguish draft and edited fields, and optionally produce measurement-based `notes.md`.

### Release engineering

- Add `--version` and `doctor` with separate base and enhanced checks. Resolve optional worker locations through `REA_LOCAL_AI_HOME` or `~/.rea-video/local-ai`.
- Include isolated CPU environment setup and verified model installation from official files or offline archives. Keep all optional models disabled by default.
- Handle Chinese and spaced paths, including Windows OCR weights and relative working directories on Python 3.10/3.11. Show filenames and safe failure descriptions in batch summaries.
- Add an English and Chinese quick start, a reproducible synthetic example, updated agent instructions, discoverable pytest coverage and a Windows/Linux CI definition.
- Preserve existing report fields. The exporter reads old reports without tracking or per-field provenance. Unknown provenance from older model reports remains a draft.

### Known limits

Cut detection, camera motion and attention regions are estimates. Tracking does not assign multiple IDs or reconnect identities across shots. Obstruction, severe deformation and weak background texture can invalidate motion separation. Text timing is limited to sampled frames. Model-generated semantics require review. No generative video platform or real generation model was used to measure reconstruction fidelity.
