"""Hidden desktop worker. The URL travels over stdin and is never a report filename."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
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


def download(url: str, folder: Path) -> Path:
    try:
        from yt_dlp import YoutubeDL
    except ImportError:
        raise ValueError("缺少 yt-dlp 链接组件，请先选择本地视频。") from None

    def reject_live(info, *, incomplete=False):
        if info.get("is_live") or info.get("live_status") == "is_upcoming":
            return "暂不支持直播"

    options = dict(outtmpl=str(folder / "video.%(ext)s"), noplaylist=True, playlist_items="1",
                   format="bv*[ext=mp4]/bv*/best", quiet=True, no_warnings=True,
                   noprogress=True, cachedir=False, socket_timeout=20, retries=2,
                   fragment_retries=2, match_filter=reject_live, windowsfilenames=True)
    if urlsplit(url).hostname in {"127.0.0.1", "localhost", "::1"}:
        options["proxy"] = ""
    try:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()), YoutubeDL(options) as dl:
            dl.download([url])
    except Exception:
        # Download errors may contain cookies, signed URLs or remote page text.
        raise ValueError("链接读取失败。请检查网络、链接有效期及访问权限。需要登录或平台限制时，请选择本地视频。") from None
    files = [p for p in folder.glob("video.*") if p.is_file() and p.suffix not in (".part", ".ytdl")]
    if len(files) != 1 or not files[0].stat().st_size:
        raise ValueError("未取得可用视频。请选择单条非直播视频，或使用本地文件。")
    return files[0]


def generate(value: str, output: Path, ready: dict):
    from .shot_export import export_package, PROMPTS
    from .shot_frames import export_shots
    from .util import shot_span

    item = source(value)
    output.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=output, prefix=".rea-") as tmp:
        work = Path(tmp)
        if isinstance(item, str):
            if not ready.get("links"):
                raise ValueError("链接组件不可用，请选择本地文件，或在环境详情中查看安装提示。")
            emit("progress", text="正在读取视频链接并下载临时副本…")
            video = download(item, work)
            title = "链接视频"
        else:
            video, title = item, item.stem[:32]
        emit("progress", text="正在自动切镜，分析构图、运镜、光影与色彩…")
        package = work / "result"
        report = package / "分析报告"
        level = mode(ready)
        count = export_shots(video, None, report, enhance=level == "完整增强",
                             auto_describe=level == "视觉描述")
        emit("progress", text="正在整理逐镜头提示词与参考帧…")
        bundle = export_package(report / "shots.json", package / "逐镜头")
        data = json.loads((bundle / "prompts.json").read_text(encoding="utf-8"))
        lines = [f"{title}  ·  {count} 个镜头  ·  {level}",
                 "自动草稿，请结合参考帧核对动作与材质。" if ready.get("vision") else
                 "仅使用画面测量和规则，请补充主体、场景与动作。", ""]
        for shot in data["shots"]:
            lines += [f"镜头 {shot['id']:03d}    {shot_span(shot)}", ""]
            for key, label in PROMPTS.items():
                lines += [f"【{label}】", shot["prompts"][key], ""]
            if shot["warnings"]:
                lines += ["复核提示  " + " ".join(shot["warnings"]), ""]
        result = package / "提示词.txt"
        result.write_text("\n".join(lines), encoding="utf-8-sig")
        dest = output / f"{title}_{datetime.now():%Y%m%d_%H%M%S_%f}"
        package.rename(dest)
    return dict(file=str(dest / result.name), count=count, level=level)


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
