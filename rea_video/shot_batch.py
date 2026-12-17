"""Serial local shot analysis and packaging with one publication boundary per video."""
from __future__ import annotations

import json
from pathlib import Path, PureWindowsPath
import re
import shutil
from tempfile import TemporaryDirectory
from time import perf_counter
from urllib.parse import quote

from .media import MediaError
from .shot_analysis import _plain
from .shot_export import export_package, package_files
from .shot_frames import export_shots, publish_files
from .shot_notes import render_notes
from .util import write_json


def _tasks(videos: list[Path], manifest: Path | None):
    if bool(videos) == bool(manifest):
        raise MediaError("请传入一个或多个本地视频，或单独使用 --manifest 清单.json")
    if not manifest:
        return [{"video": str(p)} for p in videos], Path.cwd()
    try:
        items = json.loads(manifest.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise MediaError(f"无法读取批量清单 {manifest}（{exc}）") from exc
    if not isinstance(items, list) or not items:
        raise MediaError("批量清单必须是非空 JSON 数组，每项至少包含 video")
    return items, manifest.resolve().parent


def _directory(root: Path, video: Path, name, used: set[Path]) -> Path:
    if name is not None and (not isinstance(name, str) or not name.strip()):
        raise MediaError("out 必须是非空子目录路径")
    rel = Path(name or video.stem)
    if rel.anchor or ".." in rel.parts or not rel.parts:
        raise MediaError("out 必须是批量根目录内的相对子目录")
    dest = root / rel
    if name is None:
        suffix = 2
        while dest in used:
            dest = root / f"{video.stem}-{suffix}"
            suffix += 1
    if dest.resolve() != dest or rel.parts[0].lower() == "batch-summary.md":
        raise MediaError(f"无效输出目录或目录链接 {dest}")
    if any(dest.is_relative_to(p) or p.is_relative_to(dest) for p in used):
        raise MediaError(f"任务输出目录重复或嵌套 {dest}")
    used.add(dest)
    return dest


def _run_task(item, base, root, used, inputs, *, notes, auto_describe, enhance):
    if not isinstance(item, dict) or not isinstance(item.get("video"), str) or not item["video"].strip():
        raise MediaError("清单条目缺少有效的 video 路径")
    unknown = item.keys() - {"video", "ranges", "out"}
    if unknown:
        raise MediaError(f"无法识别清单字段 {', '.join(sorted(unknown))}")
    video = (base / item["video"]).resolve()
    if not video.is_file():
        raise MediaError(f"找不到本地视频 {video}")
    dest = _directory(root, video, item.get("out"), used)
    if dest.exists() and not dest.is_dir():
        raise MediaError(f"任务输出与已有文件同名 {dest}")
    if any(p.is_relative_to(dest) for p in inputs):
        raise MediaError(f"批量输出目录不能包含输入视频或清单文件 {dest}")
    with TemporaryDirectory(dir=root, prefix=".shot-batch-") as tmp:
        ranges = item.get("ranges")
        if isinstance(ranges, list):
            ranges = write_json(Path(tmp) / "ranges.json", ranges)
        elif isinstance(ranges, str):
            ranges = (base / ranges).resolve()
            if not ranges.is_file():
                raise MediaError(f"找不到镜头区间文件 {ranges}")
        elif ranges is not None:
            raise MediaError("ranges 需要区间文件路径或区间数组")
        work = Path(tmp) / "task"
        work.mkdir()
        # Carry the editable input forward without publishing anything on a failed task.
        previous = None
        for name in ("shots.json", "descriptions.json"):
            old = dest / name
            if old.exists():
                if old.resolve() != old:
                    raise MediaError(f"不能读取链接文件 {old}")
                if name == "shots.json":
                    if not (dest / "shots-export" / "prompts.json").is_file():
                        raise MediaError(f"保留已有独立报告，请另选批量目录 {old}")
                    previous = json.loads(old.read_bytes())
                    if previous["source"]["filename"] != video.name:
                        raise MediaError(f"目标已有其他视频的报告 {old}")
                shutil.copyfile(old, work / name)
        count = export_shots(video, ranges, work, auto_describe=auto_describe, enhance=enhance, notes=notes)
        package = export_package(work / "shots.json", notes=notes)
        if dest.exists():
            stale = package_files(package, dest / package.name)
            old_notes = dest / "notes.md"
            if old_notes.is_file():
                if (previous and old_notes.resolve() == old_notes
                        and old_notes.read_text(encoding="utf-8-sig") == render_notes(previous)):
                    stale.add(old_notes)
                elif notes:
                    raise MediaError(f"保留已有笔记，请另选批量目录 {old_notes}")
            if previous is None:
                for p in work.rglob("*"):
                    target = dest / p.relative_to(work)
                    if p.is_file() and target.exists() and target != dest / "descriptions.json":
                        raise MediaError(f"输出会覆盖已有文件 {target}")
            editable = dest / "descriptions.json"
            if editable.is_file() and (work / editable.name).read_bytes() == editable.read_bytes():
                (work / editable.name).unlink()  # Keep the original file and modification time.
            publish_files(work, dest, inputs, {}, stale)
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            work.replace(dest)
    return count, dest.relative_to(root).as_posix()


def _cell(value) -> str:
    return _plain(" ".join(str(value).splitlines()))


def _filename(value) -> str:
    # Handle both Windows and POSIX names even when a manifest changes machines.
    if not isinstance(value, str) or not value.strip() or "://" in value:
        return "路径无效"
    return PureWindowsPath(value).name or "路径无效"


def _public_error(exc: Exception) -> str:
    """Do not copy absolute paths, subprocess logs or model responses into the report."""
    if not isinstance(exc, MediaError):
        return f"任务失败（{type(exc).__name__}），请在本机检查文件和权限"
    message = str(exc)
    # These validation errors only contain the shot number, interval and duration.
    if re.match(r"镜头 \d+ (时间段|需要 start|的 start|与前一镜头)", message):
        return message
    for prefix in (
        "找不到本地视频", "找不到镜头区间文件", "无法解析镜头区间 JSON", "镜头区间必须是非空 JSON 数组",
        "任务输出目录重复或嵌套", "无效输出目录或目录链接", "任务输出与已有文件同名",
        "批量输出目录不能包含输入视频或清单文件", "保留已有独立报告", "目标已有其他视频的报告",
        "已有导出文件已修改", "已有 prompts.json 被修改", "已有导出包属于其他视频", "保留已有笔记",
        "输出会覆盖已有文件", "清单条目缺少有效的 video 路径", "无法识别清单字段",
        "out 必须是非空子目录路径", "out 必须是批量根目录内的相对子目录", "ranges 需要区间文件路径或区间数组",
        "找不到 ffmpeg", "找不到 ffprobe", "ffprobe 无法读取视频", "没有可解码的视频帧",
    ):
        if message.startswith(prefix):
            return prefix
    if message.startswith(("PaddleOCR", "SAM 2")) or "本地 Ollama" in message:
        return "本地模型不可用或推理失败，请运行 rea-video doctor --enhance"
    if "描述" in message:
        return "镜头描述无效，请检查文件名、镜头编号和帧区间"
    return "处理失败，请在本机查看命令行报错"


def run_batch(videos: list[Path], manifest: Path | None, out: Path, *, notes=False,
              auto_describe=False, enhance=False) -> tuple[Path, int, int]:
    if not manifest and len(videos) == 1 and videos[0].suffix.lower() == ".json":
        manifest, videos = videos[0], []
    items, base = _tasks(videos, manifest)
    try:
        root = out.resolve()
        root.mkdir(parents=True, exist_ok=True)
        summary = root / "batch-summary.md"
        inputs = {manifest.resolve()} if manifest else set()
        for item in items:
            if isinstance(item, dict):
                for key in ("video", "ranges"):
                    if isinstance(item.get(key), str):
                        try:
                            inputs.add((base / item[key]).resolve())
                        except (OSError, ValueError):
                            pass  # The task will report the invalid path independently.
        if summary in inputs or summary.resolve() != summary:
            raise MediaError(f"汇总文件与输入或链接冲突 {summary}")
        if summary.exists() and not summary.read_text(encoding="utf-8-sig").startswith("# 批量处理汇总\n"):
            raise MediaError(f"保留已有汇总文件，请另选批量目录 {summary}")
        used = set()
        rows = []
        failed = 0
        for i, item in enumerate(items, 1):
            entry = item if isinstance(item, dict) else {}
            video = _filename(entry.get("video"))
            ranges = entry.get("ranges")
            mode = "自动切镜" if ranges is None else ("内联区间" if isinstance(ranges, list) else _filename(ranges))
            started = perf_counter()
            reason = ""
            try:
                count, folder = _run_task(item, base, root, used, inputs, notes=notes,
                                          auto_describe=auto_describe, enhance=enhance)
                link = quote(folder, safe="/")
                result = f"[报告]({link}/shots.md) · [成品包]({link}/shots-export/prompts.md)"
                status = "成功"
            except Exception as exc:  # A corrupt video or model failure must not stop the next task.
                failed += 1
                status, count, result = "失败", "—", _cell(_public_error(exc))
                reason = f" · {mode} · {str(exc) or type(exc).__name__}"
            seconds = perf_counter() - started
            print(f"[{i}/{len(items)}] {status} · {video} · {seconds:.2f} 秒{reason}", flush=True)
            rows.append(f"| {i} | {_cell(video)} | {_cell(mode)} | {status} | {count} | {seconds:.2f} | {result} |")
        lines = ["# 批量处理汇总", "", f"共 {len(items)} 项，成功 {len(items)-failed} 项，失败 {failed} 项。", "",
                 "| 序号 | 视频 | 区间 | 状态 | 镜头数 | 耗时（秒） | 输出或错误信息 |",
                 "|---:|---|---|---|---:|---:|---|", *rows, ""]
        with TemporaryDirectory(dir=root) as tmp:
            staged = Path(tmp) / summary.name
            staged.write_text("\n".join(lines), encoding="utf-8")
            staged.replace(summary)
        return summary, len(items), failed
    except (OSError, ValueError) as exc:
        raise MediaError(f"无法写入批量目录 {out}（{exc}）") from exc
