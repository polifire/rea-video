"""Portable, offline per-shot generation packages built from a saved report."""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory

from .media import MediaError
from .shot_analysis import _plain, analysis_summary
from .shot_descriptions import FIELDS, SOURCE_LABELS, description_source, field_sources, load_descriptions
from .shot_evidence import ROLES, mask_warning, selected_text
from .shot_frames import publish_files
from .shot_notes import motion_warning, render_notes
from .shot_prompts import add_prompts
from .util import fmt_shot_time as fmt_time, shot_span, write_json

FORMAT = "rea-video/shot-export-v1"
PROMPTS = {"image_to_video_prompt": "图生视频", "text_to_video_prompt": "文生视频",
           "negative_prompt": "负面提示词"}
DIMENSIONS = {"composition": "构图", "camera": "运镜", "lighting": "光影", "color": "色彩"}
ASSET_DIRS = ("frames", "thumbs", "masks", "tracks")
_GENERATED = re.compile(
    r"(?:prompts|notes)\.md|shot_\d+/(?:analysis\.md|(?:image_to_video|text_to_video|negative)_prompt\.txt|"
    r"(?:(?:thumbs/|masks/)?(?:start|middle|end)|trajectory|masks/tracks/(?:lost/)?\d+)\.(?:png|jpg|jpeg|webp))"
)


def _asset(root: Path, value: str, directory: str) -> Path:
    """Never follow a report asset outside its approved local subdirectory."""
    rel = PureWindowsPath(value)
    if (rel.anchor or len(rel.parts) < 2 or rel.parts[0] != directory or ".." in rel.parts
            or ":" in value or rel.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp")):
        raise MediaError(f"素材路径必须指向报告的 {directory}/ 目录内的图片（{value}）")
    path = root.joinpath(*rel.parts)
    if path.resolve() != path:
        raise MediaError(f"不允许通过链接读取报告素材（{value}）")
    return path


def _prepare(path: Path) -> dict:
    report = json.loads(path.read_text(encoding="utf-8-sig"))
    if (not isinstance(report, dict) or report.get("mode") not in ("auto", "manual")
            or not isinstance(report.get("shots"), list) or not report["shots"]):
        raise MediaError("请选择有效的 shots.json，报告须包含非空 shots 数组")
    rows = report["shots"]
    for row in rows:
        if not isinstance(row, dict) or type(row.get("id")) is not int or row["id"] < 1:
            raise MediaError("报告中的每个镜头都需要正整数 id")
    if len({row["id"] for row in rows}) != len(rows):
        raise MediaError("报告中存在重复镜头编号")
    defaults = path.parent / "descriptions.json"
    if defaults.resolve() != defaults or defaults == path:
        raise MediaError("描述文件必须是独立的本地 descriptions.json")
    baseline = [(r.get("description", {}), r.get("text_override")) for r in rows]
    if report.get("description_input") != "custom":
        load_descriptions(report, path.parent, None, overlay=True)
    # Preserve existing prompt text verbatim unless a field was edited or a prompt is missing.
    changed = []
    for row, (old, old_text) in zip(rows, baseline):
        if (any(row["description"][k] != old.get(k, "") for k in FIELDS)
                or row.get("text_override") != old_text or not all(row.get(k) for k in PROMPTS)):
            changed.append(row)
    if changed:
        add_prompts({**report, "shots": changed})
    return report


def _copy_assets(shot: dict, root: Path, folder: Path, warnings: list) -> tuple[dict, dict]:
    def copy(value, directory, name, required=False):
        if not value and not required:
            return None
        source = _asset(root, value, directory)
        if not source.is_file() or not source.stat().st_size:
            if required:
                raise MediaError(f"镜头 {shot['id']} 缺少参考帧 {value}")
            warnings.append(f"缺少可选素材 {value}")
            return None
        dest = folder / (name + source.suffix.lower())
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
        return dest.relative_to(folder.parent).as_posix()

    frames = {}
    for role in ROLES:
        frame = shot["frames"][role]
        ts = frame["timestamp"]
        if not math.isfinite(ts) or not shot["start"] <= ts < shot["end"]:
            raise MediaError(f"镜头 {shot['id']} 的 {role} 时间戳不在镜头区间内")
        seg = frame.get("segmentation") or {}
        frames[role] = dict(timestamp=ts, frame_index=frame["frame_index"], pts=frame.get("pts"),
                            image=copy(frame["image"], "frames", role, True),
                            thumbnail=copy(frame.get("thumbnail"), "thumbs", "thumbs/" + role),
                            mask=copy(seg.get("mask"), "masks", "masks/" + role))
    data = shot.get("tracking") or {}
    warning = motion_warning(data)
    if caution := mask_warning(shot):
        warning = warning + caution
    if warning:
        warnings.insert(0, warning)
    track = {k: data[k] for k in ("sample_count", "valid_samples", "background_pairs", "camera", "camera_phrase",
                                  "subject_phrase", "relative_delta", "relative_area_ratio", "start_center",
                                  "end_center", "start_coverage", "end_coverage") if k in data}
    track.update(status=data.get("status", "missing"), separation=data.get("separation", "unknown"),
                 summary=data.get("summary", "未提供跟踪摘要"), reliable=not warning, warning=warning,
                 plot=copy(data.get("plot"), "tracks", "trajectory"), masks=[])
    for i, sample in enumerate(data.get("samples") or []):
        status = sample.get("status", "unknown")
        part = "" if status == "ok" else "lost/"
        mask = copy(sample.get("mask"), "tracks", f"masks/tracks/{part}{i:04d}")
        if mask:
            track["masks"].append(dict(frame_index=sample["frame_index"], timestamp=sample["timestamp"],
                                        status=status, mask=mask))
    return frames, track


def _review(row: dict) -> list[str]:
    lines = [f"**描述来源**　{SOURCE_LABELS[row['description_source']]}", ""]
    if row["is_auto_draft"]:
        lines += ["请对照画面复核动作、材质与主体身份。", ""]
    for warning in row["warnings"]:
        lines.extend([f"> **复核提示**　{_plain(warning)}", ""])
    return lines


def _analysis(row: dict) -> str:
    lines = [f"# 镜头 {row['id']:03d} · 分析与校对", "", *_review(row)]
    for key, label in DIMENSIONS.items():
        lines += [f"**{label}**　{_plain(row['analysis'][key])}", ""]
    track = row["tracking"]
    lines += ["## 主体跟踪", "", _plain(track["summary"]), ""]
    if "sample_count" in track:
        lines += [f"有效样本 {track.get('valid_samples', 0)}/{track['sample_count']} · "
                  f"可靠背景帧对 {track.get('background_pairs', 0)}", ""]
    if track["plot"]:
        lines += [f"![重心轨迹与面积变化]({Path(track['plot']).name})", ""]
    valid = [m for m in track["masks"] if m["status"] == "ok"]
    if valid:
        first = valid[0]["mask"].split("/", 1)[1]
        lines += [f"保留 {len(valid)} 张有效跟踪蒙版。[查看第一张]({first})，时间索引见上级目录的 prompts.json。", ""]
    if len(valid) < len(track["masks"]):
        lines += ["跟踪丢失时的蒙版单独放在 `masks/tracks/lost/`，仅供核查。", ""]
    lines += ["## 参考帧", "", "| 位置 | 实际时间 | 独立分割 |", "|---|---|---|"]
    for role, name in ROLES.items():
        f = row["frames"][role]
        mask = f"[蒙版]({f['mask'].split('/', 1)[1]})" if f["mask"] else "—"
        lines.append(f"| [{name}]({Path(f['image']).name}) | {fmt_time(f['timestamp'])} | {mask} |")
    lines += ["", "## 描述校对", "", "| 字段 | 来源 | 内容 |", "|---|---|---|"]
    for key, label in FIELDS.items():
        origin = SOURCE_LABELS[row["description_sources"][key]]
        lines.append(f"| {label} | {origin} | {_plain(row['description'][key]) or '—'} |")
    if row["text_override"] is not None or row["screen_text"]:
        label = "人工指定" if row["text_override"] is not None else "OCR 候选，需复核"
        value = "、".join(_plain(t) for t in row["screen_text"]) or "不保留画面文字"
        lines.append(f"| 画面文字 | {label} | {value} |")
    return "\n".join(lines) + "\n"


def _overview(bundle: dict, notes: bool) -> str:
    lines = ["# 逐镜头提示词", "", f"**{_plain(bundle['source']['filename'])}**　共 {len(bundle['shots'])} 个镜头", "",
             "推荐图生视频。点击缩略图查看原尺寸参考帧，按需选用开头、中间和结尾。"
             "区间不含终点，尾图为区间内最后一帧。纯文生视频请先校对主体、场景与动作。", ""]
    if notes:
        lines += ["[拉片笔记](notes.md)", ""]
    for row in bundle["shots"]:
        track = row["tracking"]
        links = f"[分析与校对]({row['analysis_file']})"
        if track["plot"]:
            links += f" · [轨迹图]({track['plot']})"
        lines += [f"## 镜头 {row['id']:03d} · 首末帧 {shot_span(row)}", "",
                  *_review(row)]
        if track["status"] != "missing":
            lines += ["**主体跟踪**　" + _plain(track["summary"]), ""]
        lines += [links, "", "| 开头 | 中间 | 结尾 |", "|:---:|:---:|:---:|"]
        cells = []
        for f in row["frames"].values():
            label = fmt_time(f["timestamp"])
            if f["thumbnail"]:
                cells.append(f"[![{label}]({f['thumbnail']})]({f['image']})<br>{label}")
            else:
                cells.append(f"[{label}]({f['image']})")
        lines += ["| " + " | ".join(cells) + " |", ""]
        for key, label in PROMPTS.items():
            lines += [f"### [{label}]({row['prompt_files'][key]})", "", f"> {_plain(row['prompts'][key])}", ""]
    return "\n".join(lines)


def _write_shot(shot: dict, root: Path, work: Path) -> dict:
    folder = work / f"shot_{shot['id']:03d}"
    folder.mkdir()
    warnings = []
    frames, tracking = _copy_assets(shot, root, folder, warnings)
    sources = field_sources(shot)
    drafts = {key: origin == "auto_draft" for key, origin in sources.items()}
    row = dict(id=shot["id"], start=shot["start"], end=shot["end"],
               timestamps={role: f["timestamp"] for role, f in frames.items()}, frames=frames,
               description=shot["description"], description_source=description_source(shot),
               text_override=shot.get("text_override"), screen_text=selected_text(shot),
               vision_model=shot.get("vision_model"), is_auto_draft=any(drafts.values()),
               description_sources=sources, field_is_auto_draft=drafts,
               prompts={key: shot[key] for key in PROMPTS}, prompt_files={},
               analysis={k: analysis_summary(shot["analysis"], k) for k in DIMENSIONS},
               analysis_file=f"{folder.name}/analysis.md", tracking=tracking, warnings=warnings)
    for key, value in row["prompts"].items():
        file = folder / f"{key}.txt"
        file.write_text(value, encoding="utf-8", newline="")
        row["prompt_files"][key] = file.relative_to(work).as_posix()
    (folder / "analysis.md").write_text(_analysis(row), encoding="utf-8")
    return row


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _manifest_digest(bundle):
    raw = json.dumps(bundle, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def package_files(work: Path, dest: Path) -> set[Path]:
    """Return managed files eligible for replacement; leave every other file untouched."""
    marker = dest / "prompts.json"
    owned = {}
    if marker.exists():
        if marker.resolve() != marker:
            raise MediaError("导出目录内的 prompts.json 不能是链接")
        previous = json.loads(marker.read_text(encoding="utf-8-sig"))
        if not isinstance(previous, dict) or previous.get("format") != FORMAT:
            raise MediaError("输出目录已有其他 prompts.json，请另选目录")
        if previous.pop("manifest_digest", None) != _manifest_digest(previous):
            raise MediaError("已有 prompts.json 被修改，请保留该文件并另选输出目录")
        if previous["source"] != json.loads((work / marker.name).read_bytes())["source"]:
            raise MediaError("已有导出包属于其他视频，请另选输出目录")
        owned = previous["file_hashes"]
    # Unrelated files stay in place. Never silently clobber locally edited prompts.
    stale = set()
    for name, digest in owned.items():
        if not _GENERATED.fullmatch(name):
            raise MediaError(f"已有导出清单包含无效路径 {name}")
        old = dest / name
        if old.exists():
            if old.resolve() != old or not old.is_file() or _digest(old) != digest:
                raise MediaError(f"已有导出文件已修改，请保留该文件并另选输出目录（{old}）")
            stale.add(old)
    for file in work.rglob("*"):
        if file.is_file():
            target = dest / file.relative_to(work)
            if target.exists() and target != marker and target not in stale:
                raise MediaError(f"导出会覆盖已有文件 {target}，请另选目录")
    return stale


def export_package(path: Path, out: Path | None = None, *, notes: bool = False) -> Path:
    """Never open the original video or run any extraction, recognition or tracking."""
    try:
        if path.suffix.lower() != ".json" or not path.is_file():
            raise MediaError(f"请指定已有的 shots.json 报告文件（{path}）")
        root = path.parent.resolve()
        if path.resolve() != root / path.name:
            raise MediaError("请直接指定本地报告，不能通过链接读取 shots.json")
        path = root / path.name
        dest = (out or root / f"{path.stem}-export").resolve()
        if (dest == root or dest in root.parents or (dest.exists() and not dest.is_dir())
                or any(dest.is_relative_to(root / name) for name in
                       (*ASSET_DIRS, "descriptions.json", "notes.md", path.with_suffix(".md").name))):
            raise MediaError("请选择独立的导出目录，不能覆盖报告目录、输入文件或素材目录")
        report = _prepare(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=dest.parent, prefix=".shot-export-") as tmp:
            work = Path(tmp) / "package"
            work.mkdir()
            # Older or hand-extended reports can contain private file locations or account metadata.
            source = {k: report["source"][k] for k in ("width", "height", "duration", "frame_count",
                                                        "time_base", "first_pts") if k in report["source"]}
            source["filename"] = PureWindowsPath(report["source"]["filename"]).name
            bundle = dict(format=FORMAT, source=source, mode=report["mode"],
                          shots=[_write_shot(s, root, work) for s in report["shots"]])
            (work / "prompts.md").write_text(_overview(bundle, notes), encoding="utf-8")
            if notes:
                (work / "notes.md").write_text(render_notes(report), encoding="utf-8")
            bundle["file_hashes"] = {p.relative_to(work).as_posix(): _digest(p)
                                    for p in sorted(work.rglob("*")) if p.is_file()}
            bundle["manifest_digest"] = _manifest_digest(bundle)
            write_json(work / "prompts.json", bundle)
            if dest.exists():
                publish_files(work, dest, set(), {}, package_files(work, dest))
            else:
                work.replace(dest)
        return dest
    except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError, OverflowError) as exc:
        raise MediaError(f"导出失败，请检查报告和素材 {path}（{exc}）") from exc
