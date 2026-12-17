# 完整使用流程

**只想生成提示词文件？** 请先看 [Windows 窗口使用说明](../使用说明.md)。安装后双击 `rea-video-desktop.exe`，粘贴链接或选择文件，按回车。环境自检和自动切镜在窗口中完成。结果目录里的 `提示词.txt` 可以直接阅读，`逐镜头` 包含成品和参考图。

**接着校对窗口输出**时，从下文第 3 步开始，将示例中的 `.\输出\示例` 换成该次任务的 `分析报告` 文件夹路径。第 4 步会新建导出包，保留窗口原来生成的汇总文本。重新指定切点仍需从原视频开始。

本文按顺序说明从准备环境到导出逐镜头成品包的完整操作。命令以 Windows PowerShell 为例，Linux / macOS 将 `.\.venv\Scripts\python.exe` 换成 `.venv/bin/python`、路径分隔符换成 `/` 即可。中文说明另见 [README](../i18n/README_zh.md)，字段和降级规则见 [shot-frames.md](shot-frames.md)，可选模型安装见 [local-models.md](local-models.md)。

## 0. 准备环境（一次）

在包含 `pyproject.toml` 的目录中：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

准备 Python 3.10+ 和带 `ffprobe` 的 FFmpeg。检查基础环境：

```powershell
.\.venv\Scripts\python.exe -m rea_video doctor --base
```

如果要用本地增强（Qwen3-VL 描述、PaddleOCR 文字识别、SAM 2 分割与跟踪），按 [local-models.md](local-models.md) 安装本机模型，并把 `REA_LOCAL_AI_HOME` 指向包含 `envs` 与 `models` 的目录（默认 `~/.rea-video/local-ai`）：

```powershell
$env:REA_LOCAL_AI_HOME = "<本地模型目录>"
& "<本地模型目录>\Start-Ollama.cmd"   # 若 Ollama 尚未启动
.\.venv\Scripts\python.exe -m rea_video doctor --enhance
```

`REA_LOCAL_AI_HOME` 只对当前窗口生效；需要长期生效可运行 `setx REA_LOCAL_AI_HOME "<本地模型目录>"`，重新打开终端后生效。

## 1. 分析视频

自动切镜 + 完整增强：

```powershell
.\.venv\Scripts\python.exe -m rea_video shot-frames "D:\视频\示例.mp4" -o ".\输出\示例" --enhance --notes
```

常用变体：

- 只做基础分析（不需要本地模型，速度最快）：去掉 `--enhance`；
- 只开 Qwen3-VL 自动描述：把 `--enhance` 换成 `--auto-describe`；
- 手动指定镜头区间：加 `--ranges 区间.json`。区间文件是 JSON 数组，单位为秒，按时间先后排列且不要重叠：

```json
[
  {"start": 0, "end": 1.767},
  {"start": 1.767, "end": 20}
]
```

```powershell
.\.venv\Scripts\python.exe -m rea_video shot-frames "D:\视频\示例.mp4" --ranges ".\区间.json" -o ".\输出\示例-手动" --enhance --notes
```

## 2. 查看结果

输出目录中的文件：

| 文件或目录 | 内容 |
| --- | --- |
| `shots.md` | 逐镜头报告：实际时间区间、首中尾帧、构图/运镜/光影/色彩、主体跟踪、文字识别、提示词 |
| `shots.json` | 结构化数据，供重生成提示词和二次开发使用 |
| `descriptions.json` | 主体、场景、动作、材质、风格五项描述及 `text_override` |
| `notes.md` | 拉片笔记：测得事实、镜头术语、复现建议 |
| `frames/`、`thumbs/` | 原尺寸关键帧、缩略图和主色色板 |
| `masks/`、`tracks/` | 增强模式下生成的主体蒙版、跟踪蒙版和轨迹图 |

用 VS Code 或 Markdown 预览工具打开 `shots.md`；如果中文显示乱码，在编辑器右下角选择 **Reopen with Encoding → UTF-8**，不要用乱码状态保存。

## 3. 人工校对描述

自动生成的主体、场景、动作、材质和风格是草稿，复杂画面需要对照缩略图复核。打开 `descriptions.json`，修改对应镜头的字段（只改需要的项，保留 `id`、`start_frame`、`end_frame`），以 UTF-8 保存：

- 只改想改的字段即可，非空字段优先，自动识别只补空字段；
- `text_override` 为 `null` 时自动选取画面文字；改成字符串可指定文字；改成 `""` 可关闭 OCR 文字指令。

保存后重新生成提示词，不需要原视频，也不需要重跑模型：

```powershell
.\.venv\Scripts\python.exe -m rea_video shot-prompts ".\输出\示例\shots.json"
```

如果只想重新识别被清空的字段，在命令末尾加 `--enhance`（或 `--auto-describe`）。

## 4. 导出逐镜头成品包

```powershell
.\.venv\Scripts\python.exe -m rea_video shot-export ".\输出\示例\shots.json" --notes
```

默认在报告旁生成 `shots-export/`：

- `prompts.md`、`prompts.json`：全部镜头的提示词总览，标注描述来源和不可靠的运动结论；
- `notes.md`：可选的拉片笔记；
- 每个镜头的 `shot_00X/`：首中尾参考帧、`image_to_video_prompt.txt`、`text_to_video_prompt.txt`、`negative_prompt.txt`、`analysis.md`，以及可用的蒙版和轨迹图。

优先使用图生视频：把参考帧和 `image_to_video_prompt.txt` 一起交给支持参考图的生成工具。纯文生视频请先校对语义描述。导出只读取已保存的报告和文件，不读取原视频、不调用 FFmpeg 或模型。

## 5. 批量处理（可选）

```powershell
.\.venv\Scripts\python.exe -m rea_video shot-batch --manifest ".\批量清单.json" -o ".\输出\批量" --notes
```

清单中每项可写 `video`、可选的 `ranges` 和 `out`，相对路径按清单所在目录解析。也可以直接传入多个视频自动切镜。根目录的 `batch-summary.md` 记录每个任务的状态、镜头数、耗时和报告链接；单个任务失败不影响其他任务。

## 常见问题

- **找不到本地模型**：`--enhance` 依赖 `REA_LOCAL_AI_HOME`；未配置时默认 `~/.rea-video/local-ai`。只做基础分析可省略 `--enhance`。
- **本地 Ollama 未启动**：先运行模型目录里的启动脚本，再执行 `doctor --enhance` 确认 `qwen3-vl:4b-instruct` 可用。
- **自动切镜误切**：对照 `shots.md` 中的缩略图，按秒填写区间文件后加 `--ranges` 重新分析。
- **主体跟踪中断**：报告会写明“无法可靠分离”或“运动结论不可靠”，提示词退回保守表述，请人工复核该镜头动作。
- **提示词过长或不准**：修改 `descriptions.json` 中对应字段，或缩短 `action` 描述后重跑 `shot-prompts`。

## 一句话流程

**doctor 检查 → shot-frames 分析（自动切镜或 --ranges）→ 看 shots.md/notes.md → 改 descriptions.json → shot-prompts 更新 → shot-export 导出 → 拿参考帧和提示词去生成视频。**
