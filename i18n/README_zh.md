# rea-video · 视频转逐镜头提示词

**双击打开窗口 → 粘贴整段抖音分享文字、网页链接或选择本地文件 → 按回车 → 自动打开 `提示词.txt`。** 每个镜头都有图生视频、文生视频和负面提示词。

[窗口使用说明](../使用说明.md) · [English](../README.md) · [完整使用流程](../docs/workflow.md) · [示例与预期结果](../examples/README.md) · [字段和降级规则](../docs/shot-frames.md) · [可选模型安装](../docs/local-models.md) · [更新记录](../CHANGELOG.md)

此版本基于 [JuneYaooo/rea-video](https://github.com/JuneYaooo/rea-video) 修改。基础流程在本机运行，无需账号、密钥或模型权重。自动切镜、手动区间、逐镜分析、人工校对、批量处理和打包均可离线使用。提示词和报告使用中文。

## 第一次使用

窗口版请下载 **main 分支**源码，旧版 v0.1.0 发布包不含窗口。进入包含 `pyproject.toml` 的目录。基础命令行需要 Python **3.10 或更高版本**，Windows 窗口推荐使用带 Tcl/Tk 的 Python 3.12。准备带 **ffprobe** 的 [FFmpeg](https://ffmpeg.org/download.html)。安装后可以断网处理本地文件。

**Windows PowerShell** · 缺少 FFmpeg 时可运行 `winget install Gyan.FFmpeg`，随后重开终端。下面的 PATH 调整仅在当前窗口生效。

```powershell
python -m venv .venv
$env:Path = (Resolve-Path ".venv\Scripts").Path + ";" + $env:Path
python -m pip install ".[desktop]"
rea-video --version
rea-video doctor --base
```

**Linux / macOS** · 先用系统包管理器安装 FFmpeg，例如 `sudo apt install ffmpeg` 或 `brew install ffmpeg`。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
rea-video doctor --base
```

### Windows 交互窗口

在抖音点「分享 → 复制链接」，将含一个短链接的整段文字粘贴到「视频地址」即可，无需先保存原视频。公开分享页可用时，窗口会自动解析播放地址。

完成上面的 Windows 安装后，双击 `.venv\Scripts\rea-video-desktop.exe`，也可以为它创建桌面快捷方式。以后打开窗口无需运行命令。只想安装基础命令行时，可将 Windows 安装命令中的 `".[desktop]"` 换成 `.`。

1. 打开后自动检查 Python 依赖、FFmpeg、输出权限、yt-dlp 和本机模型。可在自检时直接粘贴一条分享文字或视频地址，按回车或点「生成提示词」。本地视频可粘贴完整路径，或点「选择文件」。
2. 链接输入只保留 `提示词.txt`。本地视频还会生成 `逐镜头` 成品包和 `分析报告`。点「打开输出目录」查看结果，默认写入用户目录下的 `rea-video\输出`，每次新建文件夹。可在快捷方式目标末尾追加 `--output "输出目录"` 和 `--model-home "本机模型目录"`，已有的 `REA_LOCAL_AI_HOME` 优先。
3. 组件齐全时使用 Qwen3-VL、PaddleOCR 和 SAM 2。已配置的模型目录下若有 `Ollama\ollama.exe` 和 `models\ollama`，窗口会在本机服务不可达时尝试启动它。缺 OCR 或 SAM 2 时只用可用的 Qwen3-VL，缺 Qwen3-VL 时使用基础分析。可在「查看详情」核对，修复后点「重新检查」。自动内容需复核。

本地文件无需联网。链接模式自动解析公开分享页，压缩视频只缓存在内存中（上限 512 MiB），结束后清理临时分析图和报告。只处理你有权使用的公开内容。站点限制和链接有效期会影响读取。不读取浏览器登录信息，不上传素材。需要手动区间、人工覆盖或批量处理时使用以下命令行流程。

### 用两秒示例验证安装

以下命令可在上述任一终端执行。示例脚本用 FFmpeg 生成一秒红色和一秒蓝色，无需准备素材。

```sh
python examples/make_demo.py
rea-video shot-frames "out/red blue.mp4" -o out/auto
rea-video shot-prompts out/auto/shots.json --notes
rea-video shot-export out/auto/shots.json --notes
```

打开 `out/auto/shots-export/prompts.md`，可看到以下实测缩略图。点击报告中的缩略图查看原尺寸图片。

| 镜头 001 · 0–1 秒 | 镜头 002 · 1–2 秒 |
| --- | --- |
| ![第一镜红色参考图](../examples/red.jpg) | ![第二镜蓝色参考图](../examples/blue.jpg) |
| 首中尾时间为 0.0、0.5、0.9 秒 | 首中尾时间为 1.0、1.5、1.9 秒 |

区间含起点、不含终点。红色镜头的尾图停在 0.9 秒，第 1 秒属于蓝色镜头。纯色画面没有可独立跟踪的主体。

### 换成自己的视频并校对

将命令里的 `"out/red blue.mp4"` 换成本地视频路径，使用新的输出目录。先看 `shots.md` 中的切点和三张图。自动切错时按秒填写[手动区间](../examples/ranges.json)，用 `--ranges` 重新抽帧。下面继续使用内置示例演示完整操作。

```sh
rea-video shot-frames "out/red blue.mp4" --ranges examples/ranges.json -o out/manual
rea-video shot-prompts out/manual/shots.json --descriptions examples/review.json
rea-video shot-export out/manual/shots.json -o out/reviewed --notes
rea-video shot-batch --manifest examples/batch.json -o out/batch --notes
```

- **校对**　日常编辑报告旁的 `descriptions.json`，填写主体、场景、动作、材质和风格。保存后用 `shot-prompts` 更新报告。也可用 `--descriptions` 传入[另一份描述](../examples/review.json)。按镜头编号和帧区间匹配，人工内容优先，自动识别只补空项。
- **优先图生视频**　打开 `shot_001/start.jpg`，配合 `image_to_video_prompt.txt`。支持多张参考图时补充 `middle.jpg` 和 `end.jpg`。纯文生视频需先校对语义描述，缺少主体或动作信息时建议配合参考图。
- **打包**　顶层有 `prompts.md`、`prompts.json` 和可选的 `notes.md`。各镜头目录含三张图、图生与文生两份提示词、`negative_prompt.txt`、`analysis.md`、可用的蒙版与轨迹图。整包复制即可使用。导出不读取原片，不启动 FFmpeg 或模型。
- **批量**　传入多个视频可自动切镜。也可用[清单](../examples/batch.json)混合自动和手动任务。`video` 和 `ranges` 相对清单目录解析，`out` 相对批量根目录解析。根目录的 `batch-summary.md` 记录文件名、区间、状态、镜头数、耗时及报告链接。单项失败后继续。

## 命令一览

| 命令 | 用途 |
| --- | --- |
| `rea-video doctor` | 逐项自检。`--base` 只查基础环境，`--enhance` 要求增强项也齐全 |
| `rea-video shot-frames VIDEO [-o DIR] [--ranges FILE]` | 自动切镜或使用手动区间，抽帧并测量构图、运镜、光影和色彩 |
| `rea-video shot-prompts REPORT [--descriptions FILE]` | 原地更新报告和提示词。普通刷新仅需 JSON |
| `rea-video shot-export REPORT [-o DIR]` | 默认在报告旁生成 `shots-export`。若同名成品被改过会停止并保留原件 |
| `rea-video shot-batch VIDEO... -o DIR` | 逐个分析和打包。也可用 `--manifest FILE`。全部成功、单项失败、参数或清单无效的退出码分别为 0、1、2 |
| `--notes` | 四个镜头命令均可选。笔记按测得事实、镜头术语和复现建议分层 |

## 可选本机模型

按[安装与校验说明](../docs/local-models.md)准备本机 Ollama、两个独立 Python 环境和相应权重。`REA_LOCAL_AI_HOME` 设为包含 `envs` 与 `models` 的目录，默认使用 `~/.rea-video/local-ai`。安装脚本支持 CPU 环境及离线权重校验。

```sh
rea-video doctor --enhance
rea-video shot-frames "out/red blue.mp4" -o out/enhanced --enhance --notes
rea-video shot-export out/enhanced/shots.json --notes
```

`--auto-describe` 通过回环地址调用 [qwen3-vl:4b-instruct](https://ollama.com/library/qwen3-vl:4b-instruct)。`--enhance` 先用 PaddleOCR PP-OCRv5 Mobile 识别文字，用 SAM 2.1 Small 分割、跟踪单一候选主体，再让 Qwen3-VL 补全描述。两个选项默认关闭，可用于 `shot-frames`、`shot-prompts` 和 `shot-batch`。`shot-export` 始终复用已有信息。

## 局限与测试

自动切镜可能误判渐变和连续动作。OCR 只能说明在哪张采样图上检测到文字。遮挡、形变、多主体交叉和背景纹理不足时，主体运动与镜头运动可能无法可靠分离。模型描述是待校对的草稿。尚未使用真实视频生成模型验证还原效果。

基础环境运行 `python scripts/check_shot_frames.py`。开发者可执行 `python -m pip install ".[dev]"` 和 `python -m pytest -q`。测试使用临时合成素材，无需安装本地模型。

参见[逐镜头手册](../docs/shot-frames.md)、[技能入口](../skills/rea-video/SKILL.md)和[原项目命令](../docs/cli.md)。上游的完整拆解与复刻命令有独立配置，可能访问网络服务。本文离线流程仅使用上表中的命令。

## 许可与来源

本项目基于 [JuneYaooo/rea-video](https://github.com/JuneYaooo/rea-video)，保留 [Apache-2.0 许可](../LICENSE) 和 [NOTICE](../NOTICE)。外部工具与模型权重需另行获取，各自适用其许可。示例图由本地 FFmpeg 合成片抽取。
