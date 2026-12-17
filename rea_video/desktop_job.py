"""Hidden desktop worker. The URL travels over stdin and is never a report filename."""
from __future__ import annotations

from contextlib import redirect_stdout
from datetime import datetime
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlsplit

from . import doctor
from .shot_local import model_home


def emit(kind, **data):
    print("REA " + json.dumps(dict(kind=kind, **data), ensure_ascii=False), flush=True)


def _ollama():
    state = doctor._ollama()
    home = model_home()
    exe = home / "Ollama" / "ollama.exe"
    models = home / "models" / "ollama"
    if state[0] or not (exe.is_file() and models.is_dir()):
        return state
    # Start only the locally configured installation. Never pull a model.
    env = dict(os.environ, OLLAMA_HOST="127.0.0.1:11434", OLLAMA_MODELS=str(models),
               OLLAMA_NO_CLOUD="1", OLLAMA_CONTEXT_LENGTH="4096", OLLAMA_KEEP_ALIVE="2m")
    proc = subprocess.Popen([str(exe), "serve"], cwd=exe.parent, env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(30):
        time.sleep(.5)
        with redirect_stdout(io.StringIO()) as status:
            state = doctor._ollama()
        if state[0] or proc.poll() is not None:
            print(status.getvalue())
            break
    return state


def check(output: Path):
    def base():
        states = [sys.version_info >= (3, 10), *doctor._packages(),
                  doctor._executable("ffmpeg"), doctor._executable("ffprobe")]
        output.mkdir(exist_ok=True, parents=True)
        with TemporaryDirectory(dir=output):
            pass
        return states

    def links():
        from yt_dlp import YoutubeDL, version
        print("yt-dlp", version.__version__)
        return [bool(YoutubeDL)]

    ready = {}
    for name, probe in (("base", base), ("links", links), ("vision", _ollama),
                        ("ocr", lambda: doctor._worker(model_home(), "ocr")),
                        ("sam", lambda: doctor._worker(model_home(), "vision"))):
        detail = io.StringIO()
        with redirect_stdout(detail):
            try:
                ready[name] = all(probe())
            except Exception as exc:
                ready[name] = False
                print("链接组件不可用，请安装 yt-dlp。" if name == "links" else str(exc))
        emit("check", name=name, ok=ready[name], detail=detail.getvalue().strip())
    return ready


def mode(ready):
    if not ready.get("vision"):
        return "基础分析"
    return "完整增强" if ready.get("ocr") and ready.get("sam") else "视觉描述"


def source(value: str) -> Path | str:
    value = value.strip().strip('"').strip()
    if not value:
        raise ValueError("请粘贴视频链接，或选择本地视频。")
    # Share sheets often include a title, a short URL and instructions.
    value = re.sub(r"\[([^\]]*)\]\((https?://[^\s)]+)\)", r" \2 ", value, flags=re.I)
    urls = re.findall(r"""https?://[^\s<>"'，。！？、；【】（）“”]+""", value, re.I)
    if len(urls) > 1:
        raise ValueError("一次只能处理一个视频，请保留一条链接。")
    if urls:
        url = urls[0].rstrip(".,;!")
        parsed = urlsplit(url)
        if not parsed.hostname or parsed.username is not None or "\\" in url:
            raise ValueError("请输入完整的视频链接，不要包含账号密码。")
        return url
    if "://" in value:
        raise ValueError("链接需以 https:// 或 http:// 开头。")
    path = Path(value).expanduser()
    if not path.is_file():
        raise ValueError("找不到视频，请检查路径，或用「选择文件」打开本地视频。")
    return path.resolve()


def generate(value: str, output: Path, ready: dict):
    from .shot_evidence import mask_warning
    from .shot_export import export_package, PROMPTS
    from .shot_frames import export_shots
    from .shot_notes import motion_warning
    from .util import shot_span
    from .web_video import read_page, seekable

    item = source(value)
    output.mkdir(exist_ok=True, parents=True)
    online = isinstance(item, str)
    title = "链接视频" if online else item.stem[:32]
    level = mode(ready)

    def progress(text):
        emit("progress", text=text)

    with TemporaryDirectory(dir=output, prefix=".rea-") as tmp:
        work = Path(tmp)
        package = work / "result"
        package.mkdir()
        report = (work if online else package) / "分析报告"

        def analyze(video):
            progress("正在自动切镜，分析构图、运镜、光影与色彩…")
            return export_shots(video, None, report, enhance=level == "完整增强",
                                auto_describe=level == "视觉描述")

        if online:
            if not ready.get("links"):
                raise ValueError("链接组件不可用，请在环境详情中查看安装提示。")
            progress("正在解析分享链接，查找网页中的视频…")
            media, share = read_page(item, progress)
            with seekable(media) as video:
                count = analyze(video)
        else:
            count = analyze(item)
            progress("正在整理逐镜头提示词与参考帧…")
            export_package(report / "shots.json", package / "逐镜头")
        data = json.loads((report / "shots.json").read_text(encoding="utf-8"))
        if online and share:
            from .shot_prompts import add_prompts
            share.filter_prompts(data["shots"])
            count = len(data["shots"])
            add_prompts(data)
        lines = [f"{title}  ·  {count} 个镜头  ·  {level}",
                 "自动草稿，请对照原片核对动作与材质。" if ready.get("vision") else
                 "仅使用画面测量和规则，请补充主体、场景与动作。", ""]
        for shot in data["shots"]:
            lines += [f"镜头 {shot['id']:03d}    {shot_span(shot)}", ""]
            for key, label in PROMPTS.items():
                lines += [f"【{label}】", shot[key], ""]
            warning = motion_warning(shot.get("tracking") or {}) + mask_warning(shot)
            if warning:
                lines += ["复核提示  " + warning, ""]
        result = package / "提示词.txt"
        result.write_text("\n".join(lines), encoding="utf-8-sig")
        dest = output / f"{title}_{datetime.now():%Y%m%d_%H%M%S_%f}"
        package.rename(dest)
    return dict(file=str(dest / result.name), count=count, level=level, text_only=online)


def main():
    try:
        task = json.load(sys.stdin)
        output = Path(task["output"]).resolve()
        if "value" in task:
            emit("result", **generate(task["value"], output, task["ready"]))
        else:
            emit("ready", ready=check(output))
    except Exception as exc:
        emit("error", text=str(exc)[:700] or type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
