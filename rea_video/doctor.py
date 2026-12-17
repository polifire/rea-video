"""Local installation diagnostics. No video, credentials, model loading or downloads."""
from __future__ import annotations

import http.client
import importlib
import importlib.metadata
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys

from .i18n import U
from .shot_local import (MODEL, OLLAMA_HOST, OLLAMA_PORT, WEIGHTS, digest, missing, model_home,
                         model_paths, worker_env, worker_python)


PACKAGES = (
    ("numpy", "numpy"), ("opencv-python-headless", "cv2"), ("Pillow", "PIL.Image"),
    ("PyYAML", "yaml"), ("onnxruntime", "onnxruntime"), ("videomd", "videomd"),
)
WORKERS = {
    "ocr": ("PaddleOCR", "import cv2, numpy, paddle; from paddleocr import PaddleOCR"),
    "vision": ("SAM 2", "import cv2, numpy, torch, torchvision; "
               "from sam2.build_sam import build_sam2, build_sam2_video_predictor; "
               "from sam2.sam2_image_predictor import SAM2ImagePredictor; "
               "from importlib.resources import files; "
               "assert files('sam2').joinpath('configs/sam2.1/sam2.1_hiera_s.yaml').is_file()"),
}


def _row(label: str, ready: bool, message: str = "") -> bool:
    state = U("正常", "OK") if ready else U("缺失", "MISSING")
    print(f"[{state}] {label}" + (f" · {message}" if message else ""), flush=True)
    return ready


def _executable(name: str) -> bool:
    exe = shutil.which(name)
    if exe:
        try:
            p = subprocess.run([exe, "-version"], capture_output=True, timeout=10)
            words = p.stdout.decode("utf-8", "replace").split()
            if p.returncode == 0 and len(words) >= 3 and words[:2] == [name, "version"]:
                return _row(name, True, words[2])
        except (OSError, subprocess.TimeoutExpired):
            pass
    return _row(name, False, U("请安装 FFmpeg 并将 ffmpeg、ffprobe 加入 PATH，重新打开终端。",
                               "Install FFmpeg, put ffmpeg and ffprobe on PATH and reopen the terminal."))


def _packages() -> list[bool]:
    states = []
    for package, module in PACKAGES:
        try:
            importlib.import_module(module)
            version = importlib.metadata.version(package)
        except Exception as exc:  # Include incompatible binaries and missing DLLs in the result.
            hint = U("请在项目根目录运行 python -m pip install .，再检查 python -m pip check。",
                     "Run python -m pip install . at the project root, then python -m pip check.")
            states.append(_row(package, False, f"{type(exc).__name__} · {hint}"))
        else:
            states.append(_row(package, True, version))
    return states


def _worker(home: Path, worker: str) -> list[bool]:
    label, check = WORKERS[worker]
    python = worker_python(home, worker)
    ready = False
    if python.is_file():
        try:
            proc = subprocess.run([str(python), "-I", "-X", "utf8", "-c", check],
                                  capture_output=True, env=worker_env(), timeout=60)
            ready = proc.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            pass
    hint = U("检查 REA_LOCAL_AI_HOME，按 docs/local-models.md 安装独立环境和依赖。",
             "Check REA_LOCAL_AI_HOME and install the worker as described in docs/local-models.md.")
    states = [_row(f"{label} · envs/{worker}", ready, "" if ready else hint)]
    folder, paths = model_paths(home, worker)
    groups = (sorted({p.parent for p in paths}) if worker == "ocr" else [folder])
    for group in groups:
        files = [p for p in paths if p == group or p.parent == group]
        absent = missing(files)
        mismatch = [p for p in files if p not in absent and
                    digest(p) != WEIGHTS[p.relative_to(home / "models").as_posix()]]
        hint = U("请按 docs/local-models.md 安装模型并核对 REA_LOCAL_AI_HOME。",
                 "Install the model per docs/local-models.md and check REA_LOCAL_AI_HOME.")
        if mismatch:
            hint = U("SHA-256 不符。核对权重来源，按 docs/local-models.md 安装到新目录。",
                     "SHA-256 mismatch. Check the source and use a fresh model directory.")
        details = ", ".join(p.name for p in absent + mismatch if p != group)
        message = f"{details} · {hint}" if details else hint
        states.append(_row(group.name, not (absent or mismatch), message if absent or mismatch else "SHA-256"))
    return states


def _ollama() -> list[bool]:
    """Read the exact local tag. Ignore proxies, redirects and environment host overrides."""
    conn = http.client.HTTPConnection(OLLAMA_HOST, OLLAMA_PORT, timeout=3)
    label = f"Ollama {OLLAMA_HOST}:{OLLAMA_PORT}"
    try:
        conn.request("GET", "/api/tags")
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("HTTP status")
        models = json.loads(response.read(2_000_000))["models"]
        if not isinstance(models, list):
            raise ValueError("models")
        available = any(isinstance(m, dict) and MODEL in (m.get("name"), m.get("model")) for m in models)
    except (OSError, http.client.HTTPException, KeyError, TypeError, ValueError):
        return [_row(label, False, U("请安装 Ollama 并运行 ollama serve。", "Install Ollama and run ollama serve.")),
                _row(MODEL, False, U("服务不可达，请启动后用 ollama list 核对。",
                                     "Service unavailable. Start it and check ollama list."))]
    finally:
        conn.close()
    hint = U("安装时运行 ", "To install, run ") + f"ollama pull {MODEL}"
    return [_row(label, True), _row(MODEL, available, "" if available else hint)]


def diagnose(*, base_only: bool = False, require_enhance: bool = False) -> int:
    print(U("基础环境", "Base installation"))
    base = [_row("Python " + platform.python_version(), sys.version_info >= (3, 10), ">= 3.10"),
            *_packages(), _executable("ffmpeg"), _executable("ffprobe")]
    extra = []
    if not base_only:
        default = "~/.rea-video/local-ai"
        print(U(f"\n可选增强（REA_LOCAL_AI_HOME，默认 {default}）",
                f"\nOptional local models (REA_LOCAL_AI_HOME, default {default})"))
        for worker in WORKERS:
            try:
                extra.extend(_worker(model_home(), worker))
            except (OSError, ValueError, RuntimeError):
                extra.append(_row(WORKERS[worker][0], False,
                                  U("请检查 REA_LOCAL_AI_HOME 和文件权限。",
                                    "Check REA_LOCAL_AI_HOME and file permissions.")))
        extra.extend(_ollama())
    if not all(base):
        print(U("基础检查未通过，请先处理上述缺失项。", "Base checks failed. Fix the missing items above."))
        return 1
    if not all(extra):
        print(U("基础环境正常。可跳过 --auto-describe 和 --enhance 运行。",
                "Base installation ready. You can run without --auto-describe and --enhance."))
        return int(require_enhance)
    print(U("所选检查全部通过。", "All selected checks passed."))
    return 0
