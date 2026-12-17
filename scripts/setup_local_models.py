"""Explicit, opt-in local setup. No network or changes when run without options."""
from __future__ import annotations

import argparse
import http.client
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import urllib.request
import venv

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rea_video.shot_local import OCR_FILES, OCR_MODELS, SAM_FILE, WEIGHTS, digest, model_home, worker_python

SAM_REV = "2b90b9f5ceec907a1c18123530e92e794ad901a4"
OCR_BASE = "https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/"
SAM_BASE = "https://dl.fbaipublicfiles.com/segment_anything_2/092824/"


def verify(models: Path, *, quiet: bool = False) -> bool:
    ok = True
    for rel, expected in WEIGHTS.items():
        path = models / rel
        state = "缺失" if not path.is_file() else "正常" if digest(path) == expected else "校验失败"
        if not quiet or state != "正常":
            print(f"[{state}] {rel}")
        ok &= state == "正常"
    return ok


def download(url: str, target: Path) -> None:
    """Retry transient failures in the staging directory. Check the final SHA-256 before publishing."""
    for attempt in range(1, 4):
        try:
            print(f"下载 {target.name}（{attempt}/3）", flush=True)
            with urllib.request.urlopen(url, timeout=90) as response, target.open("wb") as dest:
                limit = int(response.headers.get("Content-Length", "0"))
                next_report = 16 * 1024**2
                while block := response.read(256 * 1024):
                    dest.write(block)
                    if dest.tell() >= next_report:
                        print(f"  {dest.tell() // 1024**2} MiB", flush=True)
                        next_report += 16 * 1024**2
                if limit and dest.tell() != limit:
                    raise OSError("文件长度不完整")
            return
        except (OSError, http.client.HTTPException) as exc:
            if attempt == 3:
                raise OSError(f"下载 {target.name} 失败。可改用 --archives 离线安装（{exc}）") from exc


def install_weights(home: Path, archives: Path | None) -> None:
    """Stage the seven known files, validate them all and never replace existing weights."""
    home.mkdir(parents=True, exist_ok=True)
    models = home / "models"
    for rel, expected in WEIGHTS.items():
        target = models / rel
        if target.resolve() != target or (target.exists() and digest(target) != expected):
            raise ValueError(f"保留已有文件或链接，请改用独立模型目录（{rel}）")
    if all((models / rel).is_file() for rel in WEIGHTS):
        return
    with TemporaryDirectory(dir=home, prefix=".weights-") as tmp:
        work = Path(tmp)

        def get(name: str, base: str) -> Path:
            if archives:
                return archives / name
            download(base + name, work / name)
            return work / name

        for model in OCR_MODELS:
            folder = work / "ocr" / model
            folder.mkdir(parents=True)
            with tarfile.open(get(model + ".tar", OCR_BASE)) as archive:
                for name in OCR_FILES:
                    member = archive.getmember(f"{model}/{name}")
                    if not member.isfile() or member.size > 64 * 1024**2:
                        raise ValueError(f"模型文件无效 {name}")
                    with archive.extractfile(member) as stream, (folder / name).open("xb") as dest:
                        shutil.copyfileobj(stream, dest)
        (work / "sam2").mkdir()
        shutil.copyfile(get(SAM_FILE, SAM_BASE), work / "sam2" / SAM_FILE)
        if not verify(work, quiet=True):
            raise ValueError("模型文件与 v0.1.0 的 SHA-256 不符，未安装")
        for rel in WEIGHTS:
            target = models / rel
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                (work / rel).replace(target)


def install_env(home: Path, worker: str, resume: bool) -> None:
    folder = home / "envs" / worker
    if folder.resolve() != folder:
        raise ValueError("请使用独立环境目录，不能指向其他环境的链接")
    if folder.exists():
        if not (resume and (folder / "pyvenv.cfg").is_file()):
            raise ValueError(f"保留已有 envs/{worker}。仅在确认要继续安装同一虚拟环境时加 --resume。")
    else:
        venv.EnvBuilder(with_pip=True).create(folder)
    python = worker_python(home, worker)
    env = dict(os.environ, SAM2_BUILD_CUDA="0", PIP_DISABLE_PIP_VERSION_CHECK="1")

    def pip(*args: str) -> None:
        subprocess.run([str(python), "-m", "pip", *args], env=env, check=True)

    if worker == "ocr":
        with TemporaryDirectory(dir=home) as tmp:
            pip("download", "--no-deps", "-d", tmp, "--index-url",
                "https://www.paddlepaddle.org.cn/packages/stable/cpu/", "paddlepaddle==3.4.0")
            wheel, = Path(tmp).glob("*.whl")
            pip("install", str(wheel), "paddleocr==3.8.0")
    else:
        pip("install", "torch==2.9.1", "torchvision==0.24.1", "--index-url", "https://download.pytorch.org/whl/cpu")
        pip("install", "setuptools>=68,<82", "wheel", "opencv-python-headless>=4.8,<5")
        pip("install", "--no-build-isolation", f"https://github.com/facebookresearch/sam2/archive/{SAM_REV}.zip")
    pip("check")


def main() -> int:
    parser = argparse.ArgumentParser(description="默认仅在本机校验 OCR 和 SAM 2 权重的 SHA-256")
    parser.add_argument("--home", type=Path, help="覆盖本次使用的 REA_LOCAL_AI_HOME")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--archives", type=Path, help="从含两份 OCR tar 和 SAM 2 权重的目录离线安装")
    action.add_argument("--download", action="store_true", help="从官方静态下载地址获取并校验模型")
    action.add_argument("--envs", choices=("ocr", "vision", "both"), help="在独立环境中用 pip 安装 CPU 依赖")
    parser.add_argument("--resume", action="store_true", help="允许向 --envs 指定的已有虚拟环境继续安装")
    args = parser.parse_args()
    if args.resume and not args.envs:
        parser.error("--resume 仅适用于 --envs")
    home = args.home.expanduser().resolve() if args.home else model_home()
    try:
        if args.envs:
            for worker in (("ocr", "vision") if args.envs == "both" else (args.envs,)):
                install_env(home, worker, args.resume)
            return 0
        if args.archives or args.download:
            install_weights(home, args.archives)
        return 0 if verify(home / "models") else 1
    except (OSError, tarfile.TarError, KeyError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"安装或校验失败，请检查 docs/local-models.md（{exc}）", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
