"""Local contact sheet for detected shots or manual ranges, with optional offline vision."""
from __future__ import annotations

import json
import math
import re
import subprocess
from bisect import bisect_left
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from urllib.parse import quote

from PIL import Image

from .media import MediaError, VideoInfo, extract_frames, require_tools, video_info
from .shot_analysis import analyze_shots, analysis_markdown, save_palette
from .shot_descriptions import load_descriptions, restore_sources
from .shot_prompts import add_prompts
from .util import fmt_shot_time as fmt_time, shot_span, write_json
from .web_video import MemoryVideo

ROLES = ("start", "middle", "end")
TRANSITIONS = {"start": "片头", "cut": "硬切", "jump": "跳切", "wipe": "擦除",
               "dissolve": "叠化", "fade": "淡入淡出", "slide": "滑动", "flash": "闪白"}


def _timeline(video: Path | MemoryVideo) -> tuple[dict, list[int], list[float]]:
    # Decode in presentation order, matching FFmpeg's select(n). Packet order can
    # differ with B-frames. Keep integer ticks so seconds never lose provenance.
    cmd = ["ffprobe", "-v", "error", "-select_streams", "V:0", "-show_entries",
           "stream=time_base,duration_ts,width,height:frame=pts,duration,pkt_duration",
           "-of", "compact=p=1:nk=0", str(video)]
    # Keep just one record at a time. Named fields allow different ffprobe
    # versions to expose either duration or pkt_duration, with optional side data.
    pts = []
    stream, last = {}, {}
    bad_pts = False
    with TemporaryFile() as errors:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errors, text=True,
                              encoding="utf-8", errors="replace") as proc:
            for line in proc.stdout:
                kind, _, fields = line.rstrip().partition("|")
                if kind not in ("frame", "stream"):
                    continue
                row = dict(item.split("=", 1) for item in fields.split("|") if "=" in item)
                if kind == "stream":
                    stream = row
                else:
                    last = row
                    try:
                        pts.append(int(row["pts"]))
                    except (KeyError, ValueError):
                        bad_pts = True
        size = errors.seek(0, 2)
        errors.seek(max(0, size - 2000))
        error = errors.read().decode("utf-8", "replace").strip()
    if proc.returncode or error:
        raise MediaError(f"ffprobe 无法读取视频 {video.name}：{error[-400:]}")
    if bad_pts:
        raise MediaError("视频缺少有效的帧时间戳，无法精确抽帧")
    if not stream or not pts:
        raise MediaError(f"没有可解码的视频帧：{video.name}")
    try:
        base = Fraction(stream["time_base"])
        width, height = int(stream["width"]), int(stream["height"])
        hold = int(last.get("duration") or last.get("pkt_duration") or 0)
        ticks = int(stream.get("duration_ts") or 0)
    except (KeyError, ValueError, ZeroDivisionError, TypeError) as exc:
        raise MediaError("视频缺少有效的帧时间戳或时间基，无法精确抽帧") from exc
    if base <= 0 or any(b < a for a, b in pairwise(pts)):
        raise MediaError("视频时间基无效或帧时间戳发生倒退")
    span = pts[-1] - pts[0]
    if ticks <= span:
        if hold <= 0:
            raise MediaError("无法确定视频最后一帧的结束时间")
        ticks = span + hold
    times = [float((p - pts[0]) * base) for p in pts]
    source = {"filename": video.name, "width": width, "height": height,
              "duration": float(ticks * base), "frame_count": len(pts),
              "time_base": str(base), "first_pts": pts[0]}
    return source, pts, times


def _ranges(path: Path, duration: float) -> list[tuple[float, float]]:
    try:
        rows = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise MediaError(f"无法解析镜头区间 JSON {path}：{exc}") from exc
    if not isinstance(rows, list) or not rows:
        raise MediaError("镜头区间必须是非空 JSON 数组，每项包含 start 和 end（秒）")
    ranges = []
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not {"start", "end"} <= row.keys():
            raise MediaError(f"镜头 {i} 需要 start 和 end（秒）")
        start, end = row["start"], row["end"]
        if not all(type(t) is int or (type(t) is float and math.isfinite(t)) for t in (start, end)):
            raise MediaError(f"镜头 {i} 的 start 和 end 必须是有限数字（秒）")
        if not 0 <= start < end <= duration:
            raise MediaError(f"镜头 {i} 时间段 [{start}, {end}) 无效，"
                             f"需要 0 <= start < end <= {duration} 秒")
        if ranges and start < ranges[-1][1]:
            raise MediaError(f"镜头 {i} 与前一镜头重叠或顺序错误，请按时间先后排列")
        ranges.append((start, end))
    return ranges


def _plan(ranges: list[tuple[float, float]], pts: list[int], times: list[float]) -> list[dict]:
    shots = []
    for i, (start, end) in enumerate(ranges, 1):
        first = bisect_left(times, start)
        stop = bisect_left(times, end)
        if first == stop:
            raise MediaError(f"镜头 {i} 时间段 [{start}, {end}) 内没有视频帧，请调整区间")
        midpoint = (start + end) / 2
        middle = min(range(first, stop), key=lambda n: abs(times[n] - midpoint))
        frames = {}
        for role, n in zip(ROLES, (first, middle, stop - 1)):
            name = f"shot_{i:03d}_{role}.jpg"
            frames[role] = {"frame_index": n, "pts": pts[n], "timestamp": times[n],
                            "image": f"frames/{name}", "thumbnail": f"thumbs/{name}"}
        shots.append({"id": i, "start": start, "end": end, "start_frame": first,
                      "end_frame": stop, "frames": frames})
    return shots


def _detect(video: Path | MemoryVideo, info: VideoInfo, duration: float, pts: list[int], times: list[float]) -> list[dict]:
    from .shots import build_track, detect_shots

    track = build_track(str(video), info, stream="V:0")
    if track.n != len(times):
        raise MediaError(f"自动切镜解码了 {track.n} 帧，时间轴有 {len(times)} 帧，无法对齐")
    detected = detect_shots(track)
    # Map cuts by frame number. Shot.to_dict() rounds seconds to milliseconds,
    # which can shift the first frame of the next shot by one.
    ranges = []
    previous = 0
    for shot in detected:
        a, b = shot.start_frame, shot.end_frame
        if a != previous or not a < b <= len(times):
            raise MediaError(f"自动切镜返回了不连续或无效的帧区间 [{a}, {b})")
        if a and times[a - 1] == times[a]:
            raise MediaError(f"第 {a} 帧与前一帧时间戳相同，无法按时间划分镜头")
        ranges.append((times[a], times[b] if b < len(times) else duration))
        previous = b
    if previous != len(times):
        raise MediaError("自动切镜结果未覆盖整段视频")
    shots = _plan(ranges, pts, times)
    for row, shot in zip(shots, detected):
        row.update(transition_in=shot.transition_in, boundary_score=float(shot.boundary_score))
    return shots


def _range_hint(folder: Path, duration: float) -> str:
    # Only link real, usable intervals in the report tree, never external paths.
    root = folder.resolve()
    for sub in ("", "手动", "manual"):
        parent = root / sub
        if not parent.is_dir() or parent.resolve() != parent:
            continue
        for path in sorted(parent.glob("*.json")):
            if not re.search(r"区间|手动|切点|切镜|ranges?|manual|cuts?", path.stem, re.I):
                continue
            try:
                if not path.is_file() or path.resolve() != path:
                    continue
                _ranges(path, duration)
            except (MediaError, OSError):
                continue
            rel = path.relative_to(root).as_posix()
            return f"可复核[手动区间文件]({quote(rel)})，确认对应本片后用 `--ranges` 指定该文件重新抽帧。"
    return "可将 `ranges.json` 放在报告目录或 `手动/` 子目录，使用 `--ranges` 手动覆盖。"


def _markdown(source: dict, shots: list[dict], mode: str, folder: Path) -> str:
    method = "采用手动指定的镜头区间，已跳过自动切镜。"
    if mode == "auto":
        method = "rea-video 本地自动切镜。" + _range_hint(folder, source["duration"])
        review = [f"{fmt_time(s['start'])}（{TRANSITIONS.get(s['transition_in'], s['transition_in'])}）"
                  for s in shots[1:] if s["transition_in"] != "cut"]
        if review:
            method += ("\n\n> **非硬切边界待复核**　" + "、".join(review)
                       + "。转场类型为算法判断，可对照切点附近帧并用手动 `--ranges` 区间覆盖。")
    short = [f"{s['id']:03d}" for s in shots if s["end"] - s["start"] < .5]
    if mode == "auto" or short:
        label = "短镜头 " + "、".join(short) + "。" if short else ""
        method += ("\n\n> " + label + "请对照相邻缩略图检查手动描述是否跨切点，尤其注意误切和短镜头。")
    lines = ["# 镜头分析", "", f"{source['filename']} · {source['width']} × {source['height']} · "
             f"{fmt_time(source['duration'])} · {len(shots)} 个镜头", "",
             method, "",
             "区间含起点不含终点，尾图为区间内最后一帧。首末帧时间从视频首帧算起，向下取到毫秒。区间边界以 `shots.json` 为准。点击缩略图查看原尺寸。",
             "", "| 镜头 / 区间 / 首末帧时间 | 开头 | 中间 | 结尾 |", "|---|:---:|:---:|:---:|"]
    for shot in shots:
        label = f"**{shot['id']:03d}**"
        if mode == "auto":
            kind = shot["transition_in"]
            label += f" · {TRANSITIONS.get(kind, kind)}"
        cells = [f"{label}<br>区间 [{fmt_time(shot['start'])}, {fmt_time(shot['end'])})<br>"
                 f"首末帧 {shot_span(shot)}<br>"
                 f"帧 {shot['start_frame']}–{shot['end_frame'] - 1}"]
        for frame in shot["frames"].values():
            time = fmt_time(frame["timestamp"])
            cells.append(f"[![{time}]({frame['thumbnail']})]({frame['image']})<br>{time}")
        lines.append("| " + " | ".join(cells) + " |")
    lines.extend(analysis_markdown(shots))
    return "\n".join(lines) + "\n"


def _write_reports(work: Path, report: dict, folder: Path, descriptions: Path | None,
                   vision_images: Path | None = None, enhance: bool = False, timeline=None,
                   notes: bool = False) -> None:
    if descriptions is not None and descriptions.resolve() == (folder / "descriptions.json").resolve():
        raise MediaError("默认 descriptions.json 会自动读取，请省略 --descriptions 或另选只读覆盖文件")
    if timeline is not None:
        restore_sources(report, folder)
    if vision_images is None:
        template = load_descriptions(report, folder, descriptions)
    else:
        from .shot_vision import fill_descriptions
        if enhance:
            from .shot_evidence import analyze_frames
            from .shot_tracking import track_shots
            analyze_frames(report, vision_images, work)
            track_shots(report, work, vision_images, timeline)
        template = fill_descriptions(report, folder, vision_images, descriptions)
    # A read-only custom file can take precedence over a different, older default file.
    if descriptions is not None and vision_images is None:
        report["description_input"] = "custom"
    else:
        report.pop("description_input", None)
    add_prompts(report)
    markdown = _markdown(report["source"], report["shots"], report["mode"], folder)
    if template is not None:
        write_json(work / "descriptions.json", template)
    write_json(work / "shots.json", report)
    (work / "shots.md").write_text(markdown, encoding="utf-8")
    if notes:
        from .shot_notes import render_notes
        (work / "notes.md").write_text(render_notes(report), encoding="utf-8")


_MANAGED = re.compile(
    r"masks/shot_\d+_(?:start|middle|end)\.png|"
    r"tracks/shot_\d+/(?:(?:trajectory|\d+)\.png|frames/\d+\.jpg)"
)


def _publish(work: Path, path: Path, protected: set[Path], enhance: bool) -> None:
    root = path.parent.resolve()
    names = {"shots.json": path.name, "shots.md": path.with_suffix(".md").name}
    if (work / "notes.md").is_file() and path.with_suffix(".md").name.lower() == "notes.md":
        raise MediaError("报告与拉片笔记不能同名，请更换报告文件名")
    stale = set()
    if enhance:
        for name in ("masks", "tracks"):
            base = root / name
            if base.resolve() != base:
                raise MediaError(f"{name} 必须位于报告目录内")
            for old in base.rglob("*"):
                if not _MANAGED.fullmatch(old.relative_to(root).as_posix()):
                    continue
                if old.resolve() == old and old.is_file() and old not in protected:
                    stale.add(old)
    publish_files(work, root, protected, names, stale)


def publish_files(work: Path, root: Path, protected: set[Path], names: dict, stale: set[Path]) -> None:
    """Publish a staged tree into an existing directory. Roll back on I/O errors."""
    updates = {}
    for file in work.rglob("*"):
        if file.is_file():
            rel = file.relative_to(work)
            dest = root / names.get(rel.as_posix(), rel)
            if dest.resolve() != dest or dest in protected or dest.is_dir():
                raise MediaError(f"输出会覆盖输入文件或经过链接，请检查 {dest}")
            updates[dest] = file
    stale = stale.difference(updates)
    backups, written, created = {}, [], set()
    try:
        for dest in [*stale, *updates]:
            if dest.exists():
                backup = work / "backup" / dest.relative_to(root)
                backup.parent.mkdir(parents=True, exist_ok=True)
                dest.replace(backup)
                backups[dest] = backup
            if dest in updates:
                parent = dest.parent
                while parent != root and not parent.exists():
                    created.add(parent)
                    parent = parent.parent
                dest.parent.mkdir(parents=True, exist_ok=True)
                updates[dest].replace(dest)
                written.append(dest)
    except BaseException:  # Also undo a user interrupt during publication.
        for dest in reversed(written):
            dest.replace(updates[dest])
        for dest, backup in backups.items():
            backup.replace(dest)
        for directory in sorted(created, key=lambda p: len(p.parts), reverse=True):
            try:
                directory.rmdir()
            except OSError:
                pass
        raise
    for directory in {f.parent for f in stale}:
        while directory != root and directory.is_relative_to(root):
            try:
                directory.rmdir()  # Only remove empty directories left by a managed file.
            except OSError:
                break
            directory = directory.parent


def refresh_prompts(path: Path, descriptions: Path | None = None, *, auto_describe: bool = False,
                    enhance: bool = False, notes: bool = False) -> int:
    """Refresh from JSON, only reading local frames when vision is requested."""
    if path.suffix.lower() != ".json":
        raise MediaError("请指定 shot-frames 导出的 shots.json 文件")
    if path.resolve() == (path.parent / "descriptions.json").resolve() or (
        descriptions and descriptions.resolve() in (path.resolve(), path.with_suffix(".md").resolve())
    ):
        raise MediaError("描述文件不能与报告同名")
    try:
        report = json.loads(path.read_text(encoding="utf-8-sig"))
        with TemporaryDirectory(dir=path.parent) as tmp:
            # On Python 3.10/3.11 TemporaryDirectory(dir=relative) also returns a relative path.
            # The OCR and SAM workers use their own working directories.
            work = Path(tmp).resolve()
            _write_reports(work, report, path.parent, descriptions,
                           path.parent if auto_describe or enhance else None, enhance, notes=notes)
            protected = {descriptions.resolve()} if descriptions else set()
            _publish(work, path, protected, enhance)
        return len(report["shots"])
    except (KeyError, IndexError, TypeError, AttributeError, ValueError, OverflowError) as exc:
        raise MediaError(f"无法读取镜头报告 {path}，请检查 JSON 和分析字段（{exc}）") from exc
    except OSError as exc:
        raise MediaError(f"无法读写镜头报告：{exc}") from exc


def export_shots(video: Path | MemoryVideo, ranges: Path | None, out: Path, descriptions: Path | None = None,
                 *, auto_describe: bool = False, enhance: bool = False, notes: bool = False) -> int:
    require_tools()
    if not isinstance(video, MemoryVideo):
        video = video.resolve()
        if not video.is_file():
            raise MediaError(f"找不到本地视频文件：{video}")
    try:
        source, pts, times = _timeline(video)
        info = video_info(video)
        if ranges is None:
            mode = "auto"
            shots = _detect(video, info, source["duration"], pts, times)
        else:
            mode = "manual"
            shots = _plan(_ranges(ranges, source["duration"]), pts, times)
        analyze_shots(video, info, shots, times)
        frames = [f for shot in shots for f in shot["frames"].values()]
        out.mkdir(parents=True, exist_ok=True)
        # Stage the complete export first. Only replace the named output files.
        with TemporaryDirectory(dir=out) as tmp:
            work = Path(tmp).resolve()
            picks = [(f["frame_index"], work / f["image"]) for f in frames]
            extract_frames(video, picks, strict=True)
            (work / "thumbs").mkdir()
            for shot in shots:
                save_palette(work, shot["analysis"]["color"])
            for frame in frames:
                with Image.open(work / frame["image"]) as image:
                    image.thumbnail((320, 320))
                    image.save(work / frame["thumbnail"], quality=88)
            _write_reports(work, {"source": source, "mode": mode, "shots": shots}, out, descriptions,
                           work if auto_describe or enhance else None, enhance, (video, pts, times), notes)
            protected = {p.resolve() for p in (video, ranges, descriptions) if isinstance(p, Path)}
            _publish(work, out / "shots.json", protected, enhance)
        return len(shots)
    except OSError as exc:
        raise MediaError(f"读写文件失败：{exc}") from exc
