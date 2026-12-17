"""Shared paths for the optional offline workers. Keep this module stdlib-only for doctor."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

MODEL = "qwen3-vl:4b-instruct"
OLLAMA_HOST = "127.0.0.1"
OLLAMA_PORT = 11434
OCR_MODELS = ("PP-OCRv5_mobile_det_infer", "PP-OCRv5_mobile_rec_infer")
OCR_FILES = ("inference.pdiparams", "inference.yml", "inference.json")
SAM_FILE = "sam2.1_hiera_small.pt"


# Hash the installed files, allowing for different tar metadata from the same publisher.
WEIGHTS = {
    f"sam2/{SAM_FILE}": "6d1aa6f30de5c92224f8172114de081d104bbd23dd9dc5c58996f0cad5dc4d38",
    "ocr/PP-OCRv5_mobile_det_infer/inference.json": "05feef1acb00aa4cd7362b15f7f501fc4f99d7b1fa73c1c871e0c7b1504b0f5c",
    "ocr/PP-OCRv5_mobile_det_infer/inference.pdiparams": "afa1820cb16c1fd0dad589d0f8b389139061c1ef6d68019685fd07be997dda5b",
    "ocr/PP-OCRv5_mobile_det_infer/inference.yml": "98069072e1b6b37d727fd9d9f11725faa46d6ea0de012f2ed26caea011c37699",
    "ocr/PP-OCRv5_mobile_rec_infer/inference.json": "24587345250c7332d0fc6f9a44e794d078cdaeb64c302fef906f325619de2569",
    "ocr/PP-OCRv5_mobile_rec_infer/inference.pdiparams": "2460da90875937c94db97eba74ae3d9e5d4c4c57c42f1f41531c09a26bcc771a",
    "ocr/PP-OCRv5_mobile_rec_infer/inference.yml": "5dfeb2777f6d0db8177d8128a8acfcf6e6276dc4ac73ea3bf0dc06d6a5e85d8e",
}


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        while data := stream.read(1024 * 1024):
            h.update(data)
    return h.hexdigest()


def model_home() -> Path:
    configured = os.environ.get("REA_LOCAL_AI_HOME", "").strip()
    base = Path(configured).expanduser() if configured else Path.home() / ".rea-video" / "local-ai"
    return base.resolve()


def worker_python(home: Path, worker: str) -> Path:
    return home / "envs" / worker / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def model_paths(home: Path, worker: str) -> tuple[Path, list[Path]]:
    if worker == "ocr":
        folder = home / "models" / "ocr"
        return folder, [folder / model / name for model in OCR_MODELS for name in OCR_FILES]
    checkpoint = home / "models" / "sam2" / SAM_FILE
    return checkpoint, [checkpoint]


def worker_env() -> dict[str, str]:
    return dict(os.environ, HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="True")


def missing(paths: list[Path]) -> list[Path]:
    return [p for p in paths if not p.is_file() or not p.stat().st_size]
