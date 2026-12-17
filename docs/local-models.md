# Optional local models · 可选本机模型

Install the [base CLI](../README.md) first. Run commands from the repository root. `rea-video doctor --base` only checks Python packages, FFmpeg and ffprobe. The four default shot commands work without this guide. The installation steps below fetch software and model files when explicitly requested. Inference stays on the local computer.

基础命令不需要以下模型。仅在要自动填写描述或需要 OCR、分割、跟踪时安装。以下示例在 Windows PowerShell 使用独立的 Python 3.12 解释器安装模型依赖，主程序仍可用 Python 3.10+。模型文件和环境均不随发行包分发。

## 1. Choose a directory · 选择目录

By default the root is `~/.rea-video/local-ai`. Set `REA_LOCAL_AI_HOME` **in the terminal running rea-video** to reuse another location. It must point to the parent of `envs` and `models`. The CLI never searches other drives or downloads weights during analysis.

```powershell
# Optional. Replace this value to reuse an existing installation.
$env:REA_LOCAL_AI_HOME = Join-Path $HOME ".rea-video\local-ai"
```

```sh
export REA_LOCAL_AI_HOME="$HOME/.rea-video/local-ai"
```

```text
local-ai/
  envs/
    ocr/       Scripts/python.exe (Windows) or bin/python (Linux/macOS)
    vision/    Scripts/python.exe (Windows) or bin/python (Linux/macOS)
  models/
    ocr/
      PP-OCRv5_mobile_det_infer/
        inference.json  inference.yml  inference.pdiparams
      PP-OCRv5_mobile_rec_infer/
        inference.json  inference.yml  inference.pdiparams
    sam2/
      sam2.1_hiera_small.pt
```

如果此目录已准备好，直接跳到第 4 步。环境变量仅在当前会话有效。已有独立环境时切勿把路径指向 `models` 子目录。Ollama 使用自己的模型存储。

## 2. Qwen3-VL through Ollama · 自动描述

Install [Ollama](https://ollama.com/download) and use the exact [qwen3-vl:4b-instruct tag](https://ollama.com/library/qwen3-vl:4b-instruct). In the **server** terminal, set [local-only mode](https://docs.ollama.com/faq) before starting the service. Restart an existing service with the same settings if necessary. Run only one server on port 11434.

```powershell
$env:OLLAMA_HOST = "127.0.0.1:11434"
$env:OLLAMA_NO_CLOUD = "1"
ollama serve
```

```sh
OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NO_CLOUD=1 ollama serve
```

In a second terminal use the local client. Download the tag once during installation. If it is already present, just run `ollama list`.

```sh
ollama pull qwen3-vl:4b-instruct
ollama list
rea-video doctor
```

仅使用 `--auto-describe` 时可到此为止。程序只连接 `127.0.0.1:11434`，忽略代理和其他服务地址，不跟随重定向。只有缺少描述的镜头会提交首、中、尾图到本机服务。手工改过的非空字段优先。模型标签缺失或服务不可达会明确报错。

## 3. PaddleOCR and SAM 2 · 可选增强

### Isolated CPU workers

The installer creates two independent virtual environments and calls pip. Use a Python 3.12 interpreter with `venv` support. No global Python packages are modified. Use `python3.12` instead of `py -3.12` on Linux/macOS where supported by the upstream wheels.

```powershell
py -3.12 scripts/setup_local_models.py --envs both
```

- `--envs ocr` installs PaddlePaddle 3.4.0 from the [Paddle CPU wheel index](https://www.paddlepaddle.org.cn/packages/stable/cpu/) and PaddleOCR 3.8.0. This is separate from the upstream CLI's optional RapidOCR extra.
- `--envs vision` installs [PyTorch 2.9.1 and torchvision 0.24.1 CPU wheels](https://pytorch.org/get-started/previous-versions/), OpenCV and [SAM 2 at the tested revision](https://github.com/facebookresearch/sam2/tree/2b90b9f5ceec907a1c18123530e92e794ad901a4). It disables the optional custom CUDA build.
- Existing environments are protected. If the **new** OCR installation was interrupted, resume it explicitly with `--envs ocr --resume`. Use `vision` for the other environment. This flag allows pip to modify that environment. Prefer a new home when changing configurations.
- For an existing GPU setup, keep its matching PyTorch and torchvision builds. The worker uses CUDA when available with enough free memory. Otherwise it uses the CPU. No model is substituted. CPU tracking can be slow. Package availability varies with OS, processor and Python version. The CPU setup was tested on Windows x64.

### Model files

To install from the publishers' static file servers, run the following **only during setup**. It stages the files and compares all seven SHA-256 checksums before installation.

```sh
python scripts/setup_local_models.py --download
```

也可以在可联网机器上准备下面三个文件，放在同一目录中。不要自行改名或解压。在离线机器上使用 `--archives`。官方链接旁列出对应项目的说明。

| File | Publisher |
| --- | --- |
| [PP-OCRv5_mobile_det_infer.tar](https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/PP-OCRv5_mobile_det_infer.tar) | [PaddleOCR detection](https://www.paddleocr.ai/main/en/version3.x/module_usage/text_detection.html) |
| [PP-OCRv5_mobile_rec_infer.tar](https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/PP-OCRv5_mobile_rec_infer.tar) | [PaddleOCR recognition](https://www.paddleocr.ai/main/en/version3.x/module_usage/text_recognition.html) |
| [sam2.1_hiera_small.pt](https://dl.fbaipublicfiles.com/segment_anything_2/092824/sam2.1_hiera_small.pt) | [Meta SAM 2 checkpoints](https://github.com/facebookresearch/sam2#download-checkpoints) |

```sh
python scripts/setup_local_models.py --archives "local downloads"
```

脚本仅安装指定文件，不会覆盖校验不一致的旧权重。若官方更新文件导致哈希不同，请保留旧目录、核对来源和版本。无参数执行只读校验，可用 `--home DIR` 临时指定目录。若使用 `--home`，随后运行 CLI 前还需把 `REA_LOCAL_AI_HOME` 指向同一位置。

## 4. Verify · 验证

```sh
python scripts/setup_local_models.py
rea-video doctor --enhance
python examples/make_demo.py
rea-video shot-frames "out/red blue.mp4" -o out/enhanced --enhance --notes
rea-video shot-export out/enhanced/shots.json --notes
```

`doctor` checks actual Python imports, executable versions, worker imports, the SAM configuration, model file SHA-256 checksums and the local [Ollama model list](https://docs.ollama.com/api/tags). It never sends images or starts a model. The separate checksum script verifies file contents. `doctor --base` skips optional checks. `doctor` treats optional failures as advisory. `doctor --enhance` exits with code 1 when any required or optional check fails.

纯色示例应得到两镜，`tracking.status` 为 `uniform`。要实际测试主体传播，请使用一段拥有清楚前景和纹理背景的本地视频，在新目录执行 `shot-frames ... --enhance`。打开 `shots.md` 核对主体蒙版、重心轨迹、有效样本和背景帧对。`partial`、`no_seed` 或 `unknown` 表示不宜据此断定运动来源。

### Troubleshooting · 排查

| Symptom | Action |
| --- | --- |
| `ffmpeg` or `ffprobe` missing | Install the complete FFmpeg tools, reopen the terminal and run `doctor --base`. |
| Worker missing | Compare the directory tree with `REA_LOCAL_AI_HOME`. Check that the worker interpreter exists and the packages import in that environment. |
| Ollama unreachable | Check the local server, port and exact tag. Run `ollama list` from a second terminal. |
| Invalid ranges | Supply sorted non-overlapping intervals in seconds and include at least one displayed frame per interval. |
| Missing weights or inference failure | Keep the previous report. Check the SHA-256 results and available memory before retrying. To run without models, omit both model flags. |

The setup script does not download Ollama, start services, upload media or modify Git. Model providers' licences and terms apply separately from the repository licence.
