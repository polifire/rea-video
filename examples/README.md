# Two shots from scratch · 两镜头示例

Start at the repository root after [installing the CLI](../README.md). The demo uses only FFmpeg's colour source. No original footage or model weights are included.

从仓库根目录运行以下命令。脚本会在 `out/` 生成 400 × 240、10 fps 的红蓝视频，已有同名文件会保留。

```sh
python examples/make_demo.py
rea-video shot-frames "out/red blue.mp4" -o out/auto
rea-video shot-prompts out/auto/shots.json --notes
rea-video shot-export out/auto/shots.json --notes
```

## What to check · 验收点

| Shot | Preview | Range in seconds | Zero-based frame numbers | Actual frame times |
| --- | --- | --- | --- | --- |
| 001 | ![Red](red.jpg) | [0, 1) | 0, 5, 9 | 0.0, 0.5, 0.9 |
| 002 | ![Blue](blue.jpg) | [1, 2) | 10, 15, 19 | 1.0, 1.5, 1.9 |

Open `out/auto/shots-export/prompts.md`. Both cuts are measured from the first displayed frame. Check the last red frame at 0.9 seconds, then the first blue frame at 1 second. In `prompts.json`, look for `shots[0].timestamps.end` and `shots[1].timestamps.start`. A solid colour has no separate foreground to track. Colour values may vary slightly by decoder.

实际导出的第一镜图生视频提示词见 `shot_001/image_to_video_prompt.txt`。色值可能因解码器略有差异。

> 5:3 横幅，时长 1 秒。以首帧为准，保持满幅红色（#fe0000）静止不变，直至尾帧。

Use `shot_001/start.jpg` as the image reference. `middle.jpg` and `end.jpg` are available for tools that accept more references. The negative prompt is stored separately. The package includes a review table in `analysis.md` and an optional three-layer study in `notes.md`.

## Edit and compare · 人工校对

```sh
rea-video shot-frames "out/red blue.mp4" --ranges examples/ranges.json -o out/manual
rea-video shot-prompts out/manual/shots.json --descriptions examples/review.json
rea-video shot-export out/manual/shots.json -o out/reviewed --notes
rea-video shot-batch --manifest examples/batch.json -o out/batch --notes
```

[Manual ranges](ranges.json) should reproduce both automatic intervals. [The review file](review.json) supplies the subject and action. The resulting `out/reviewed/prompts.json` marks them `manual` and the other three fields `empty`. The first text-to-video instruction starts with these words.

> 5:3 横幅，时长 1 秒。均匀的红色色块铺满画面。保持静止。

编辑自己的工作报告时，通常直接修改 `descriptions.json`。此示例使用单独的只读覆盖文件，因此再次刷新时也要传入 `--descriptions examples/review.json`。导出时会采用已选中的覆盖内容。

The [batch manifest](batch.json) runs both methods in separate folders. Expect two successes with two shots each. Open `out/batch/batch-summary.md` and follow the report and package links. Nothing needs to be uploaded.
