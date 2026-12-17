# rea-video · Offline shot prompts

Turn a local video into an editable, shot-by-shot set of reference frames, image-to-video prompts and text-to-video prompts.

[中文说明](i18n/README_zh.md) · [完整使用流程 (Chinese workflow)](docs/workflow.md) · [Worked example](examples/README.md) · [Local models](docs/local-models.md) · [Release notes](docs/releases/v0.1.0.md)

This v0.1.0 fork builds on [JuneYaooo/rea-video](https://github.com/JuneYaooo/rea-video). The `shot-*` workflow runs locally. Automatic cuts, frame extraction, measurement, editing, packaging, batch processing and study notes work without model weights, accounts or API keys. The CLI has English help. Shot reports and prompt templates are in Chinese.

## Try it with a generated clip

Download this fork's source or unpack its release archive. Open a terminal in the folder containing `pyproject.toml`. Use Python **3.10+** and put **ffmpeg** and **ffprobe** on PATH. The first installation uses the Python package index. Once installed, all the steps below work offline.

**Windows PowerShell** · [Install FFmpeg](https://ffmpeg.org/download.html) or run `winget install Gyan.FFmpeg` and reopen PowerShell. The PATH change applies only to this session.

```powershell
python -m venv .venv
$env:Path = (Resolve-Path ".venv\Scripts").Path + ";" + $env:Path
python -m pip install .
rea-video --version
rea-video --lang en doctor --base
```

**Linux / macOS** · Install FFmpeg using your package manager, for example `sudo apt install ffmpeg` or `brew install ffmpeg`.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
rea-video --lang en doctor --base
```

**Run the same commands on either system.** The example creates a two-second video in `out/` using FFmpeg. No personal footage is needed.

```sh
python examples/make_demo.py
rea-video shot-frames "out/red blue.mp4" -o out/auto
rea-video shot-prompts out/auto/shots.json --notes
rea-video shot-export out/auto/shots.json --notes
```

Open `out/auto/shots-export/prompts.md` in a Markdown viewer. The thumbnails below come from that run.

| Shot 001 · 0–1 s | Shot 002 · 1–2 s |
| --- | --- |
| ![Frame from the red shot](examples/red.jpg) | ![Frame from the blue shot](examples/blue.jpg) |
| Start, middle, last frame at 0.0, 0.5, 0.9 s | Start, middle, last frame at 1.0, 1.5, 1.9 s |

The colour changes at 1 second. Intervals include the start and exclude the end. The last frame of the red shot stays red. Compare the saved timestamps with the [expected output](examples/README.md).

## Review, then export

For your own clip, replace `"out/red blue.mp4"` with its path and use a new output folder. Check `shots.md` for missed or spurious cuts. Edit `descriptions.json` beside `shots.json` to describe the subject, scene, action, material and style. Run `shot-prompts` to update the working report, then `shot-export` to create a portable copy.

```sh
rea-video shot-frames "out/red blue.mp4" --ranges examples/ranges.json -o out/manual
rea-video shot-prompts out/manual/shots.json --descriptions examples/review.json
rea-video shot-export out/manual/shots.json -o out/reviewed --notes
rea-video shot-batch --manifest examples/batch.json -o out/batch --notes
```

- [Ranges](examples/ranges.json) use seconds. [Review fields](examples/review.json) are matched by shot ID and checked against frame bounds. Human edits take priority. Automatic descriptions only fill blanks. The exported review table marks model drafts and uncertain motion.
- **Start with image-to-video.** Pair `shot_001/start.jpg` with `image_to_video_prompt.txt`. Add `middle.jpg` and `end.jpg` if your generator accepts more references. For text-only generation, supply and review semantic descriptions first. Geometry and colours alone cannot identify a subject or its actions.
- A package contains `prompts.md`, `prompts.json` and one folder per shot with three frames, three prompt files including a negative prompt, `analysis.md` and any available masks or trajectory plot. Keep the package together when moving it. Export needs the saved report and frame files, without the original video, FFmpeg or a model run.
- The [batch manifest](examples/batch.json) resolves `video` and optional `ranges` relative to the manifest. Each `out` is a separate subdirectory under the batch root. You can also pass several videos directly for automatic cuts. Inspect `batch-summary.md` for timings, links and failures. A failed task leaves the rest running.

## Commands

| Command | Purpose |
| --- | --- |
| `rea-video doctor [--base \| --enhance]` | Check the installation. Default diagnostics include optional models. Only `--enhance` requires them. |
| `rea-video shot-frames VIDEO [-o DIR] [--ranges FILE]` | Detect cuts or use manual intervals. Save actual frame timestamps and measure composition, motion, light and colour. |
| `rea-video shot-prompts REPORT [--descriptions FILE]` | Rebuild prompts and Markdown in place. Default mode needs only JSON. |
| `rea-video shot-export REPORT [-o DIR]` | Create a portable package beside the report by default. Edited files in an existing package are protected. |
| `rea-video shot-batch VIDEO... -o DIR` | Process videos serially, or use `--manifest FILE`. Returns 1 for task failures and 2 for invalid input configuration. |
| `--notes` | Add study notes to any of the four shot commands. Facts, terminology and reproduction advice are derived from measurements. |

## Optional local enhancement

Follow [the installation and verification guide](docs/local-models.md) for the local [Ollama model](https://ollama.com/library/qwen3-vl:4b-instruct), PaddleOCR and SAM 2. Set `REA_LOCAL_AI_HOME` to the directory containing `envs/` and `models/`, or use `~/.rea-video/local-ai`. The setup script can install two isolated CPU environments and verify model checksums.

```sh
rea-video doctor --enhance
rea-video shot-frames "out/red blue.mp4" -o out/enhanced --enhance --notes
rea-video shot-export out/enhanced/shots.json --notes
```

`--auto-describe` uses only `qwen3-vl:4b-instruct` on loopback. `--enhance` adds PP-OCRv5 Mobile text recognition, SAM 2.1 Small segmentation and within-shot tracking before filling missing descriptions. Both options are off by default and work on `shot-frames`, `shot-prompts` and `shot-batch`. Export always uses saved evidence.

## Limits and verification

Cuts and camera motion are estimates. Review gradual transitions with `--ranges`. Tracking follows one candidate per shot. Occlusion, deformation, sparse backgrounds or multiple subjects can make motion separation unreliable. OCR can locate text only at sampled frames. Review all model drafts. No real video generator was used to measure reproduction fidelity.

Run `python -m pip install ".[dev]"` and `python -m pytest -q`, or use `python scripts/check_shot_frames.py` with the base install. Tests create temporary footage and need no local models.

See the [field reference in Chinese](docs/shot-frames.md), [agent skill](skills/rea-video/SKILL.md), [changelog](CHANGELOG.md) and [original CLI guide](docs/en/cli.md). The upstream breakdown and remake commands have separate configuration and may use network services. They are outside this offline quick start.

## Attribution

Modified from [JuneYaooo/rea-video](https://github.com/JuneYaooo/rea-video), licensed under [Apache-2.0](LICENSE). See [NOTICE](NOTICE). External tools and model weights are obtained separately and retain their own terms. The example uses synthetic colours generated by FFmpeg.
