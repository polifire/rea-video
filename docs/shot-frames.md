# 逐镜头分析与视频生成提示词

`rea-video shot-frames` 默认使用 rea-video 在本地自动切镜，再用 ffprobe 和 FFmpeg 导出每段的首、中、尾帧。传入 `--ranges` 会跳过自动检测，完全按手动区间抽帧。两种模式都逐镜头分析构图、运镜、光影和色彩，并按本地规则生成中文提示词。默认不调用模型。加上 `--auto-describe` 可用本机视觉模型补全描述。

**建议先用图生视频。** 按首、中、尾的实际画面顺序提供参考图，配合 `image_to_video_prompt`。纯文生视频应先补齐主体、场景和动作等语义。缺少这些信息时，优先转用带参考帧的方式。尚未用真实生成模型验证还原效果。

## 选择入口

| 已有材料 | 推荐入口 | 依赖与输出 |
| --- | --- | --- |
| 本地视频 | `shot-frames 视频路径 -o 目录`，需要手动切点时加 `--ranges 区间.json` | Python 包、FFmpeg、ffprobe，默认不开模型 |
| 只有工作报告 | `shot-prompts shots.json --notes` | 更新 JSON、同名 Markdown 和测量笔记。不会尝试补回缺失图片 |
| 工作报告与参考帧 | `shot-export shots.json --notes` | 保持输入不变，在报告旁的 `shots-export/` 打包 |
| 一组视频或任务清单 | `shot-batch --manifest 任务.json -o 批量` | 每个成功任务单独保留工作报告和成品包 |

参见[双镜头示例](../examples/README.md)、[基础安装](../i18n/README_zh.md)和[可选本地模型](local-models.md)。以下 `shot-*` 命令与上游完整拆解流程分开，不需要设置云端密钥。

## 在 Windows 上运行

使用 Python 3.10 或更高版本。从视频开始分析时，请确认 PowerShell 能找到 `ffmpeg` 和 `ffprobe`。如果缺少这两个程序，可执行 `winget install Gyan.FFmpeg`，完成后重新打开 PowerShell。只处理已有报告的 `shot-export` 和普通 `shot-prompts` 无需安装 FFmpeg。

已有本地可编辑安装时，直接用 `rea-video shot-frames --help` 查看参数。首次安装时，在包含此命令的源码目录（有 `pyproject.toml`）执行以下命令。

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m rea_video doctor --base
.\.venv\Scripts\python.exe -m rea_video shot-frames --help
```

在支持这些依赖的 Linux 和 macOS 上，使用 `python3 -m venv .venv`、`. .venv/bin/activate` 和 `python -m pip install .`。命令行可用 `rea-video --version` 确认版本。`doctor --base` 只检查 Python、软件包与两个可执行程序。`doctor` 同时检查可选组件，基础通过即可返回 0。`doctor --enhance` 要求所有检查通过，检查失败时返回 1。模型自检不发送图片，也不替代真实推理。

### 从报告导出成品包

已有 `shots.json` 和首中尾原图时可直接导出。建议优先用**图生视频**。打开 `prompts.md`，核对开头、中间和结尾的构图与时间，用首帧配合 `image_to_video_prompt.txt`。如果工具支持多张参考图，可按时间顺序加入中间帧和尾帧。需要负面提示词时另取 `negative_prompt.txt`。纯文生视频应先补齐并校对主体、场景、动作等语义描述。仅有构图和色值难以确定画面内容，缺少描述时建议使用参考图。

```powershell
rea-video shot-export ".\out\自动\shots.json"
rea-video shot-export ".\out\手动\shots.json" -o ".\成品\手动 版本" --notes
```

默认在报告旁创建 `<报告文件名去掉扩展名>-export\`。例如 `shots.json` 对应以下目录。

```text
shots-export/
  prompts.md                     逐镜总览、可点击的参考帧、提示词和复核提示
  prompts.json                   结构化索引，文件路径以成品包根目录为基准
  notes.md                       使用 --notes 时生成
  shot_001/
    start.jpg  middle.jpg  end.jpg
    image_to_video_prompt.txt
    text_to_video_prompt.txt
    negative_prompt.txt
    analysis.md                  四项分析、跟踪摘要、描述校对表
    thumbs/                      首中尾缩略图（如有）
    masks/                       首中尾分割蒙版（如有）
      tracks/                    有效跟踪蒙版，丢失时的蒙版单放在 lost/ 供核查
    trajectory.png               主体轨迹图（如有）
  shot_002/
    ...
```

- `shot-export` 仅从报告以及同目录的 `frames/`、`thumbs/`、`masks/`、`tracks/` 和可选的 `descriptions.json` 取材。无需原视频、FFmpeg、Ollama 或模型推理。输入报告和素材保持原样。缺少必要原图或帧时间越界会停止导出。缺少已引用的可选图片会显示复核提示，仍可使用原图。
- `prompts.json` 保留 `source`、`mode` 和 `shots`。各镜头的 `id`、`start`、`end`、`timestamps` 和 `frames` 给出区间、三帧的实际秒数、原帧号、PTS 与相对路径。`prompts` 保存三份原文，`prompt_files` 给出文件位置。`analysis` 保存四项摘要，`tracking` 保存状态、分离结论、摘要、采样数、复核提示和可用素材索引。
- 跟踪中断、无法分离、纯色、缺少起始蒙版或没有跟踪数据时，`tracking.reliable` 为 `false`。请查看 `tracking.warning`、`warnings` 和逐镜头复核提示。原有提示词中的运镜可能只反映整体画面变化。
- 先在临时目录完成所有镜头。新包整目录发布，更新旧包时校验清单和文件摘要，逐文件备份与替换，写入失败则回滚。未纳入包的文件保留。若旧包内容被编辑、同名文件有冲突或来源不同，请另选 `-o` 目录。建议从描述文件维护文案，直接在 TXT 中修改的内容不会回写到报告。

### 导出字段与共享范围

| 字段 | 如何核对 |
| --- | --- |
| `format`、`mode`、`source` | 格式为 `rea-video/shot-export-v1`，切镜方式和来源元数据沿用工作报告。生成的新报告只写视频文件名 |
| `shots[].frames.<位置>` | `timestamp`、`frame_index`、`pts` 与原报告一致。`image` 必须存在，`thumbnail`、`mask` 缺失时为 `null` |
| `prompts`、`prompt_files`、`analysis_file` | 两种正向提示词、负面提示词和对应的相对文件路径。`analysis.md` 提供五项来源及可用的文字校对 |
| `description`、`description_sources`、`field_is_auto_draft` | 生效描述、逐项来源和布尔草稿标记。`vision_model` 记录已使用过的模型 |
| `screen_text`、`text_override` | 导出包的 `screen_text` 是提示词采用的文字列表。工作报告的同名字段保留原识别证据。`text_override` 可人工替换或抑制文字 |
| `tracking`、`warnings` | 状态、可靠性、摘要、起止重心与面积、位移、轨迹和蒙版索引按证据提供。已丢失的蒙版保留其状态，仅供排查 |
| `file_hashes`、`manifest_digest` | 包内文件及清单的 SHA-256 用于发现本地修改，无法证明作者身份 |

批量汇总用视频名和区间文件名，详细本地路径及底层工具诊断只在当前终端查看。输出保留素材文件名、参考帧、识别文字和人工描述。共享前仍需复核内容。旧报告不会自动重写，历史汇总里的绝对路径应在副本中处理。

### 人工校对与拉片笔记

逐镜查看 `analysis.md` 中的五项描述和来源。修改原报告旁的 `descriptions.json` 后可以直接重新导出。非空人工修改优先，空白项沿用报告中已有的描述。修改了描述或画面文字覆盖的镜头会按本地模板更新提示词，其余已有提示词原样导出。若要明确清空某项，先运行 `shot-prompts` 把修改写回报告。使用只读 `--descriptions` 的非模型刷新会将所选描述保存在报告里，导出时优先采用这次选择。要改回默认描述，使用不带 `--descriptions` 的 `shot-prompts`。

`description_sources` 逐字段标记 `auto_draft`（模型草稿）、`manual`（人工填写或修改）或 `empty`（未填写）。导出时 `field_is_auto_draft` 给出对应的布尔值。`description_source` 汇总全镜头来源，人工和自动内容并存时为 `mixed`。只要还有草稿，`is_auto_draft` 就为真。旧报告只有 `vision_model` 时，无法追溯已写回的人工修改，未检测到变化的非空字段按草稿处理。模型仍只补空字段。

```powershell
rea-video shot-prompts ".\out\自动\shots.json" --notes
rea-video shot-export ".\out\自动\shots.json" --notes
```

第一条按原流程更新工作报告并在其旁生成 `notes.md`，无需图片。第二条仅在成品包内生成笔记。两个命令的笔记均按“测得事实 / 镜头术语 / 复现建议”分层，仅使用已保存的数值、画面类别与跟踪结论。跟踪证据不足时明确提示无法可靠分离运动。笔记不引用模型故事描述，不推测人物身份或拍摄动机。`--notes` 默认关闭，也可用于 `shot-frames` 和 `shot-batch`。如只需要离线笔记，不加任何模型选项。

### 批量处理视频

```powershell
rea-video shot-batch ".\第一段.mp4" ".\第二 段.mp4" -o ".\批量输出" --notes
rea-video shot-batch --manifest ".\任务 清单.json" -o ".\清单输出"
```

多个视频路径默认逐个自动切镜。也可以把一份 JSON 数组清单作为唯一位置参数。清单采用 UTF-8，每项写一个视频，省略 `ranges` 表示自动检测。手动区间可填 `--ranges` 使用的区间文件路径或直接填写数组，时间单位为秒，含起点、不含终点。

```json
[
  {"video": "素材/第一段.mp4", "out": "第一段 自动"},
  {"video": "素材/第一段.mp4", "ranges": "区间/第一段.json", "out": "第一段 手动"},
  {"video": "素材/第二 段.mp4", "ranges": [{"start": 0, "end": 1}, {"start": 1, "end": 2}]}
]
```

`video` 和 `ranges` 的相对路径以清单所在目录为准。JSON 中的 Windows 路径可用正斜杠。每项的 `out` 是批量根目录 `-o` 下的相对子目录，不能越界、重复或相互嵌套。省略 `out` 时按视频文件名建目录，重名依次加 `-2`、`-3`。默认批量根目录为当前工作目录的 `out/batch`。

批量命令需要本地视频和 FFmpeg。各项串行调用 `shot-frames` 的分析流程，默认不调用模型。可按需加 `--auto-describe` 或 `--enhance`。每项成功后同时发布工作报告和 `shots-export/` 成品包，重新运行时读取同目录的手改描述。单项失败会保留该项原有输出并继续。根目录的 `batch-summary.md` 记录视频、区间、状态、镜头数、耗时、成功链接或错误原因。全部成功返回 0，有任务失败返回 1，命令或清单整体无效返回 2。

### 用本机视觉模型填写五项描述

先在本机安装 Ollama 和 `qwen3-vl:4b-instruct`，用 `ollama list` 确认模型已在本地。仅在安装阶段需要下载模型。为本地服务设置 `OLLAMA_NO_CLOUD=1` 并监听 `127.0.0.1:11434`。程序直连该地址，忽略代理、其他主机和 HTTP 重定向，无法推理时明确报错，不切换云端服务。

```powershell
rea-video shot-frames ".\示例.mp4" -o ".\out\自动" --auto-describe
rea-video shot-frames ".\示例.mp4" --ranges ".\区间.json" -o ".\out\手动" --auto-describe
rea-video shot-prompts ".\out\自动\shots.json" --auto-describe
```

对有空字段的镜头，程序按时间顺序向模型传入首、中、尾三张缩放图片。第三条命令使用报告旁的 `frames`，无需原视频。识别出的主体、场景、动作、材质和风格写入 `descriptions.json`，再结合镜头分析生成两类提示词。三张图可能遗漏短暂动作，材质、风格和运动过程需要人工复核。

直接修改 `descriptions.json`，保存后运行不带 `--auto-describe` 的 `shot-prompts` 即可更新报告。若要重新识别某项，把该字段改成空字符串再加上 `--auto-describe`。每次只补空项，全部填好时无需启动 Ollama。要从头识别，可另选空输出目录。

开启自动补全时，`--descriptions` 可提供另一份只读覆盖文件。优先采用该文件的非空字段，其次采用默认文件的非空字段，最后用模型补齐。合并结果写入默认文件。请勿将默认文件本身作为覆盖文件。推理、输出校验或读取图片失败时，不发布本次报告。

### 加入 PaddleOCR 和 SAM 2

`--enhance` 包含 `--auto-describe`，适用于自动切镜、手动区间和已有抽帧的报告。三种调用方式如下。

```powershell
rea-video shot-frames ".\示例.mp4" -o ".\out\自动" --enhance
rea-video shot-frames ".\示例.mp4" --ranges ".\区间.json" -o ".\out\手动" --enhance
rea-video shot-prompts ".\out\自动\shots.json" --enhance
```

程序使用 `REA_LOCAL_AI_HOME`，默认目录为 `~/.rea-video/local-ai`。路径可包含中文和空格。以下列出 Windows 布局，Linux/macOS 环境解释器位于 `bin/python`。按[本机模型安装说明](local-models.md)设置两个环境，执行 `python scripts/setup_local_models.py` 校验权重和 `rea-video doctor --enhance` 检查可用性。Qwen3-VL 仍通过本机 Ollama 运行。

| 本地文件或目录 | 用途 |
| --- | --- |
| `envs\ocr\Scripts\python.exe` | Python 3.12，PaddleOCR 3.8.0、PaddlePaddle 3.4.0 CPU、NumPy、OpenCV |
| `models\ocr\PP-OCRv5_mobile_det_infer` 和 `models\ocr\PP-OCRv5_mobile_rec_infer` | 各自包含 inference.json、inference.yml 和 inference.pdiparams |
| `envs\vision\Scripts\python.exe` | Python 3.12，PyTorch、torchvision、SAM 2、NumPy、OpenCV。空闲显存较少时使用 CPU |
| `models\sam2\sam2.1_hiera_small.pt` | SAM 2.1 Small 本地权重，使用随包的 hiera_s 配置 |

程序按批次分别启动两个本地环境。增强模式依次执行镜头分析、三张关键帧的 OCR 与分割、SAM 2 镜头内跟踪、Qwen3-VL 描述补全和提示词生成。Qwen3-VL 接收三张图片、对应采样位置的入选文字或人工校正文字、各帧独立分割结果和轨迹摘要。低分 OCR 候选仅留在报告，不送入描述模型。开头主体、结束场景和三个时刻的变化分别描述，材质与风格优先写可见特征。已有非空描述始终保留。想重新生成全部描述时，请另选空输出目录。缺少依赖、权重或关键帧时会报错，模型推理失败时不替换旧报告。

- `frames.<位置>.ocr` 保存文字候选、识别分数和原图像素四边形。长边超过 1280 的画面还会缩小识别一次。分数低于 0.65 的候选舍弃。分数至少 0.95，且文字框占画面至少 0.2% 或在两张不同采样帧重复出现的候选，才进入 `screen_text`。按最大框面积选取最多五项。采样位置只说明在哪张图上检出，无法确定字幕的准确起止时间。
- `frames.<位置>.segmentation` 中的 `mask` 是相对路径，白色为候选主体。`bbox` 是像素框，右下边界不含在内。`coverage` 是白色面积占比，`center` 是归一化重心。程序从边缘色差、饱和色块和构图焦点生成候选框。纯色帧标为 `uniform`，未找到可信前景时标为 `uncertain`，都不输出假蒙版。各帧独立分割，多主体场景可能选中不同物体。开头蒙版评分至少 0.85 才可能用于提示词。轨迹中断、运动来源未知或同帧分割与跟踪明显矛盾时，报告和成品包提示蒙版可能对应不同物体。此时两类模板均省略有疑问的蒙版重心、面积和清晰区域占比。原始测量仍保留供核对。
- `descriptions.json` 的 `text_override` 默认是 `null`。非空字符串替换整镜自动选字，空字符串关闭 OCR 生成的文字指令。原始识别结果始终留在报告里供核对。如描述本身含文字，仍可逐项修改。开启增强时也能用 `--descriptions` 指定只读覆盖文件，例如 `{"shots":[{"id":2,"text_override":"片名","subject":"红纸折成的立体城市"}]}`。

### 镜头内单主体跟踪

`--enhance` 自动启用跟踪，每个镜头重置一次 SAM 2 视频预测器的记忆。优先用最早可用的关键帧蒙版初始化。如果起始帧没有主体，程序从后续可用帧向前和向后传播同一对象。各镜头之间不沿用身份。三个独立分割结果仍放在 `masks/`，视频跟踪结果放在 `tracks/shot_XXX/`。

从视频导出时按显示时间约每秒采 6 帧，保留首、中、尾帧并去重。单镜最多 94 个采样点，长镜头会加大间隔。采样图的长边约 768 像素以内。每对相邻有效帧先排除两帧中的主体区域，再在背景上做双向光流跟踪，用 RANSAC 估计平移、旋转与尺度变化。用背景变换预测重心位置，并用尺度的平方校正可见面积。剩余变化用于估计主体相对背景的运动。面积变化也可能来自折叠、遮挡或形变，不能单独证明镜头推拉。

每个镜头的 `tracking` 字段包含以下信息。

| 字段 | 含义 |
| --- | --- |
| `status`、`separation` | 跟踪完整性和运动来源。详见下表 |
| `sample_count`、`valid_samples`、`background_pairs`、`breaks` | 总采样数、有效蒙版数、可靠背景帧对数和断点数 |
| `seed_frame`、`device`、`size`、`sampling` | 初始化帧号、推理设备、跟踪图宽高、来源（video、cached 或 keyframes） |
| `samples[]` | 帧号、原始 PTS、相对秒数、采样图与蒙版路径。有效帧含归一化框 `bbox`、重心 `center` 和面积占比 `coverage`，左上角为原点。丢失点标为 `lost`，断点标为 `break_before` |
| `samples[].background` | 可靠帧对有 2×3 背景变换矩阵（采样图像素坐标）和内点数。同一采样点上的 `relative_delta` 和 `relative_area_ratio` 是相邻帧扣除背景运动后的变化 |
| `start_center`、`end_center`、`start_coverage`、`end_coverage` | 首末有效观察的位置和占比。断点前后的主体身份需人工核对 |
| `screen_delta`、`area_range`、`screen_area_ratio` | 画面中的首末位移、面积占比范围和末初比 |
| `background_delta`、`background_scale`、`rotation_deg`、`relative_delta`、`relative_area_ratio` | 可分离时的背景位移、尺度、旋转和主体相对位移、面积比，只累计可靠帧对 |
| `plot`、`summary` | 轨迹图路径与摘要。图上方显示重心，青色为起点，橙色为终点，下方为随时间变化的面积占比。点击报告采样表中的帧号与蒙版可核对 |

| 判断 | 两类提示词如何使用 |
| --- | --- |
| `subject` | 机位稳定，描述主体相对背景的移动或可见面积变化 |
| `camera` | 沿用运镜分析，提醒模型避免把画面位移写成主体自行移动 |
| `both` | 同时描述镜头与主体运动 |
| `static` | 保持机位、主体位置与画面占比 |
| `unknown` 或状态为 `partial`、`no_seed`、`uniform` | 背景证据不足、轨迹中断、没有可靠初始蒙版或纯色无主体。缩放仅描述画面尺度及变化幅度，不推断机位推拉。无跟踪的旧报告同样处理 |

同一关键帧的独立分割与跟踪蒙版若重心距离超过 0.28（归一化坐标），或面积比不在 (0.32, 3.1) 内，会提示人工核对。这是漂移线索，不能据此验证主体身份。

每对背景匹配至少需要 12 个内点、65% 内点比例和 15% 的画面覆盖。可靠帧对不足两对或少于相邻采样对的 80% 时不归因。遮挡、多主体交叉、纹理稀少、极快动作和大幅形变可能导致蒙版漂移或中断。仅跟踪一个候选主体，不做多目标 ID 或跨镜重识别。结果为二维图像运动估计，不能还原真实摄影机位姿。

`shot-prompts shots.json --enhance` 使用保存的采样图重新识别和跟踪。旧报告没有采样缓存或缓存不全时，降级使用首、中、尾三张图，可能遗漏中间运动。要恢复密集采样，请用原视频重新执行 `shot-frames`。成功发布后清理 `masks/` 和 `tracks/` 下本工具命名的过期结果，保留其他文件。请将报告、`frames/`、`thumbs/`、`masks/`、`tracks/` 和 `descriptions.json` 一起移动。旧版 JSON 仍可直接生成提示词。

PaddleOCR 和 SAM 2 首次加载依赖、权重较慢。OCR 在 CPU 上运行。SAM 2 在 CUDA 可用且启动时空闲显存超过 3 GiB 时使用 GPU，否则使用 CPU。运行中显存耗尽仍可能报错。耗时随解码、采样数、分辨率和设备而变，短片也可能需要几十秒，CPU 跟踪可能更慢。仅编辑文字时，使用下方不带增强参数的命令即可。

### 已有 shots.json 时直接生成提示词

```powershell
.\.venv\Scripts\python.exe -m rea_video shot-prompts ".\out\自动\shots.json"
```

该命令只读取 JSON，在原目录更新 JSON 和同名 Markdown。无需原片、图片或 FFmpeg。适用于已包含 `shots[].analysis` 的报告。若只有切点和抽帧信息，请先用下方的完整流程。重跑时会重写生成的提示词和 Markdown，手工改过的文案请另存。报告内的图片仍使用原相对路径。

### 逐镜头补充描述

第一次执行 `shot-frames` 或 `shot-prompts` 时，程序会在报告目录创建 `descriptions.json`。如果报告中已保存描述，会用已有内容初始化。打开该文件，按镜头填写五个文本字段，保存为 UTF-8，再运行 `shot-prompts`。下面演示一段 60 fps、2 秒的视频。

```json
{
  "source": "示例.mp4",
  "shots": [
    {
      "id": 1,
      "start_frame": 0,
      "end_frame": 120,
      "subject": "一张朱红方纸平铺在桌面中央",
      "scene": "桌面呈浅杏色，四周留白",
      "action": "细金线沿纸面勾出拱窗，纸角随即向内折起",
      "material": "细密的纸纤维间散布微小金点",
      "style": "中式立体纸艺动画"
    }
  ]
}
```

| 输入字段 | 填写建议 |
| --- | --- |
| `subject` 主体 | 写清谁或什么物体入画，包括数量、外形和初始状态。 |
| `scene` 场景 | 说明地点、前景与背景的相对位置。 |
| `action` 动作 | 按时间先后描述动作和结束状态。镜头运动由分析结果提供。 |
| `material` 材质 | 写出纹理、反光、表面或边缘的细节。 |
| `style` 风格 | 指定视觉表现方式，如水彩、纸雕、纪实摄影。 |

建议主体 `subject` 8–25 字、场景 `scene` 10–30 字、动作 `action` 15–60 字、材质 `material` 6–20 字、风格 `style` 6–20 字。这些是编辑建议，不会截断手填文字。五项都可留空。建议每项写成能独立成句的短语。模板会省略空项，缺少主体或动作时，文生视频版可能只包含画面技术要求。手动文字与测量值同时进入提示词，若两者冲突，请在描述中调整。程序不会自动识别故事内容。

程序用 `id` 匹配每个镜头，无需按编号排序。自动生成的文件包含来源文件名和起止帧，用于检查镜头是否对应。请保留这些字段。切点变化时可用新输出目录生成新模板，再按画面迁移描述。不同分镜版本宜使用不同目录。

默认文件由工具自动读取。显式把同一个 `descriptions.json` 传给 `--descriptions` 会报错，省略参数即可。未开启自动补全时，向任一命令传入 `--descriptions` 会直接读取指定文件，不会覆盖该文件或修改默认描述文件。自定义文件可只包含 `shots` 数组，每项至少有整数 `id`。只有提供来源和帧范围时才能校验它们。未列出的镜头、未填的字段均按空白处理。重用自定义文件时继续传入该参数。

```powershell
rea-video shot-prompts ".\out\自动\shots.json" --descriptions ".\自定 镜头描述.json"
```

### 自动切镜

```powershell
.\.venv\Scripts\python.exe -m rea_video shot-frames "out/red blue.mp4" -o ".\out\自动"
```

程序调用 `rea_video.shots.build_track` 和 `detect_shots`，使用默认检测参数。每个切点按新镜头第一帧的实际显示时间划分。没有检测到切点时，整片输出为一镜。自动报告会在同目录、`手动/` 或 `manual/` 中查找名称含“区间”“手动”“切点”“切镜”、`range`、`manual` 或 `cut` 的有效 JSON 文件，找到后显示第一个入口。文件内容需自行确认是否对应本片，工具不会自动应用。擦除等非硬切边界会在报告顶部标注。遇到非硬切或不足 0.5 秒的短镜头，请对照前镜尾图、后镜首图检查描述是否跨越切点。自动区间连续覆盖视频，首帧编号从 0 开始。折纸、遮挡等连续动作有时会被判为转场，可以对照相邻镜头的尾图、首图复核。

### 手动指定区间

假设两秒视频在第 1 秒切换画面，把下面内容保存成 UTF-8 的 `镜头 区间.json`。

```json
[
  {"start": 0, "end": 1},
  {"start": 1, "end": 2}
]
```

```powershell
.\.venv\Scripts\python.exe -m rea_video shot-frames "out/red blue.mp4" --ranges ".\镜头 区间.json" -o ".\out\手动"
```

如果要保留整片一镜的效果，只填写一项，起点为 0，终点为视频时长。省略 `-o` 时，输出到当前目录下的 `out/<视频名>-shots`。同目录重跑会更新同名报告和图片。旧报告中多出的图片会保留，当前结果以 `shots.json` 为准。

## 选帧规则

时间以首个视频帧为零点，单位为秒。每个区间满足 `0 <= start < end <= 视频时长`，按时间排列，允许留空隙，不可重叠。选帧只考虑 `start <= timestamp < end` 的帧。

| 位置 | 选择方式 |
| --- | --- |
| start | 第一帧 |
| middle | 实际显示时间最接近区间中点的帧 |
| end | 结束时间之前的最后一帧 |

极短区间内可能重复选中同一帧。如果区间内没有帧，命令会指出镜头编号和区间。缺少工具、时间段无效或无法确定时间戳时，命令向标准错误写入原因并返回退出码 2。

## 基础字段与增强字段

同一个工作目录可在后续阶段继续更新。`shot-frames` 从视频重新抽帧和测量，`shot-prompts` 更新工作报告，`shot-export` 单独写成品包。需要保留旧结果时请先复制工作目录。切点改变时另选目录，避免把旧描述套到新镜头上。

| 层级 | 数据 |
| --- | --- |
| 基础 | 顶层 `source`、`mode`、`shots`、`prompt_template`。单镜含 `id`、秒和帧区间、三张 `frames`、`analysis`、`description`、`description_sources`、提示词。自动切镜另含 `transition_in` 和 `boundary_score` |
| 自动描述 | 模型实际填写后有 `vision_model`。逐字段来源以 `description_sources` 为准，标记人工、草稿或空白 |
| 增强 | 顶层 `local_models`。各采样图有 `ocr`、`segmentation`。单镜有 `screen_text`、`tracking`，可在描述文件中设置 `text_override` |
| 导出包 | `prompts.json` 另含 `description_source`、`field_is_auto_draft`、`tracking.reliable` 和 `tracking.warning` |

四维 `analysis` 先于 OCR、分割和跟踪测得。增强和提示词刷新不会改写这四项测量或原有摘要。旧报告中写成推拉的尺度估计会在 Markdown 和刷新后的模板中采用保守措辞。直接导出会保留未编辑的旧提示词，升级模板请先在工作副本上执行 `shot-prompts`。

## 查看结果

- `shots.md` 展示每个镜头的三张缩略图和毫秒级时间，点击可查看原尺寸 JPEG。移动报告时一起保留 `frames/` 和 `thumbs/`。
- `shots.json` 记录首个非封面视频流的尺寸、时长、帧数、时间基和首帧 PTS。每个镜头包含区间和三个位置的图片路径、从 0 开始的帧序号 `frame_index`、整数显示时间戳 `pts` 和相对秒数 `timestamp`。
- `mode` 为 `auto` 或 `manual`。每段的帧号区间为 `[start_frame, end_frame)`。自动模式另有入镜转场类型 `transition_in` 和算法给出的边界分数 `boundary_score`，分数不代表正确率。第一段的 `start` 表示片头。
- 相对秒数由 `(pts - source.first_pts) × source.time_base` 得到。时间轴、检测和抽帧使用同一视频流。手动修正时请从 JSON 复制完整精度的边界时间，Markdown 中的时间仅用于阅读。展示时间向下截取到毫秒，区间右边界不含在镜头内。标题与表格的首末帧时间均取图像实际时间，不能用末帧时间替换区间右边界。ffprobe 按显示顺序逐行读取帧记录，仍保存完整 PTS 和时间数组，并核对自动检测的帧数。

## 逐镜头分析

在 `shots.md` 的缩略图表下方查看逐镜头分析和主色色条。程序将对应的结构化数据写到 `shots.json` 的 `shots[].analysis`，每一项都有中文 `summary`。

| 字段 | 含义与限制 |
| --- | --- |
| `composition` | 画幅方向、清晰区域位置、中心及面积占比。坐标原点在有效画面左上角，范围为 0 到 1。景别按清晰区域面积粗估，复杂背景可能影响结果。 |
| `camera` | 画面整体运动轨迹、有效跟踪帧对数、估计尺度变化百分比和旋转速度。结合相邻帧特征点跟踪和跨帧光流，稳定的平面横移或纵移优先用相邻帧方向。动画和主体动作也会影响运动估计。 |
| `lighting` | 各采样帧平均明度 L* 的中位数（0 到 100）、亮部（L* 大于 80）和暗部（L* 小于 11）占比。清晰区域可测时记录左右明暗比和上下亮度比。左右明暗比不超过 1.10 记为接近，超过后标出较亮侧。明度、亮暗比均为像素统计，不能据此认定实际灯位。左右明暗比至少为 1.4 且测得过渡宽度时才估计光质。 |
| `color` | 冷暖倾向、饱和度、对比度和最多五个主色。对比度按 L* 标准差除以 100 计算。主色在所有采样帧上聚类，保留占比至少 1% 的色组。占比取整，色条按保留色组的相对比例绘制。 |

分析使用 rea-video 的 `collect_all_samples`、`motion_summary`、`kinematics_summary`、`aspects.measure_shot` 和 `motion.palette`。每段最多均匀采样 16 帧用于画面分析，另选最多 24 对相邻帧估计运动。超过 12 帧的区间在分析时跳过首尾各两帧，以减小转场影响。导出的三张图片仍按原区间选择。`sample_times` 保存画面采样帧的实际相对秒数。

构图、光影和色彩测量会排除检测到的固定黑边。构图依据纹理细节，不使用人脸模型。单帧、低纹理、纯色等情况下，无法可靠判断的项目用 `null` 和文字说明表示。实际机位、灯位和拍摄设备需要另行确认。

## 使用提示词

在 `shots.md` 的每个镜头下按需复制提示词。顶层 `prompt_template` 记录本地模板版本，当前为 `local-zh-v3`。缩放归因需要可靠跟踪。景别按清晰区域粗估，多主体和满屏动画可能失准。提示词按占比选最多四种不同色名，同名色只展示占比最大的色值，其余保留在 `analysis.color.palette` 和报告色条中。

| 每个镜头的 JSON 字段 | 使用方式 |
| --- | --- |
| `description` | 本次使用的五项描述。编辑输入时优先改 `descriptions.json`。 |
| `text_to_video_prompt` | 独立的文生视频指令，结合镜头描述、构图、运动、光影与主色。 |
| `image_to_video_prompt` | 配合首帧、中间帧和尾帧使用，重复参考帧自动合并。中间帧时点从本镜头开头算起。 |
| `negative_prompt` | 两种方式共用的负面提示词。 |
| `prompt_type`、`prompt` | 保留旧读取方式。普通镜头为 `reference`，默认取图生视频版。纯色镜头为 `solid_color`，默认取文生视频版。 |

模板从画幅、时长和四项分析的结构化字段生成取景、运动、明暗和配色要求。主色名称为近似描述，括号内保留十六进制色值。负面提示词按镜头运动和画面类型列出希望避免的变化。规则不会根据文件名猜测人物、地点和情节，也不会把检测到的入镜转场重复写进单镜头内部。实际生成时，主体与动作依赖参考图或另行提供的描述。不同工具支持的参考图数量、时长和负面提示词可能不同。

## 能力边界

提示词用于辅助复现。尚未使用真实视频生成模型测量还原效果。自动语义描述一律视为草稿，请重点校对主体身份、动作、材质和画面文字。OCR 时间精度仅到采样图。主体交错、突然遮挡或大幅变形时，不能用首末重心推断连续动作。运动不可靠时请结合三张图或手动区间复核。

## 验证

从源码根目录执行 `python -m pip install ".[dev]"` 后可直接运行 `python -m pytest -q`。持续集成仅运行基础检查和合成用例，未安装或调用可选视觉模型。`doctor` 检查、缺模型、Ollama 不可达和写入中断通过隔离目录或模拟故障验证。

在源码目录用已安装本项目的解释器执行 `python scripts/check_shot_frames.py`。若虚拟环境与仓库并列，在其父目录执行 `.\.venv\Scripts\python.exe .\rea-video\scripts\check_shot_frames.py`。用例包含带 BOM 的 UTF-8、非法 JSON、缺少端点、非数字、同路径描述冲突、特殊字符、三种文字覆盖、缓存缺页和低可信运动降级。测试使用红蓝两镜头、左右摇移和偏左明暗图案检查自动切点、手动覆盖、构图、运动方向、亮度、色值和缩略图。另覆盖非整数毫秒切点、多视频流、非均匀帧间隔、非零起始 PTS、中文和空格路径、无效区间及 FFmpeg 缺失。

提示词测试会核对正负提示词在两份报告中的一致性、镜头内相对时间、运动方向、纯色画面的色值、仅用 JSON 重跑的结果和异常输入时的文件保护。

手动描述测试还覆盖模板创建、部分填写、乱序匹配、自定义文件、重复运行、字段错误和帧范围不匹配。

导出测试会删除临时源视频并清空子进程的 PATH，检查独立包、图片和提示词、路径安全、重复导出、写入中断回滚、逐字段来源和运动降级。批量测试覆盖重名、相对路径、内联与文件区间、失败后继续、汇总链接和人工校对复用。笔记测试使用只有 JSON 的目录，检查自由文本不会混进测量结论。
