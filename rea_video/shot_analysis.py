"""Offline measurements for shot-frames, independent of the model and report pipelines."""
from __future__ import annotations

import html
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from . import aspects
from .features import (ShotSamples, collect_all_samples, crop_box, kinematics_summary,
                       motion_summary, picture_box)
from .media import MediaError, VideoInfo
from .motion import palette
from .shot_descriptions import FIELDS, SOURCE_LABELS, description_source, field_sources
from .shot_evidence import ROLES, SEPARATION, mask_warning, reliable_motion, selected_text
from .shots import Shot
from .util import fmt_shot_time as fmt_time, shot_span

SIMILAR_LIGHT_RATIO = 1.10
TRAJECTORIES = {
    "static": "整体画面基本稳定", "pan_left": "向左摇移", "pan_right": "向右摇移",
    "tilt_up": "向上摇移", "tilt_down": "向下摇移", "push_in": "向前推进",
    "pull_out": "向后拉远", "handheld": "画面有手持式晃动",
}


def _composition(frames: list, framing: dict) -> dict:
    h, w = frames[0].shape[:2]
    orientation = "横幅" if w > h else "竖幅" if w < h else "方形"
    # The detector's fallback is a fixed centre rectangle, not a measured subject.
    if framing.get("subject") != "focus":
        return {"orientation": orientation, "subject": None, "shot_size": None,
                "summary": f"{orientation}，未找到明确的清晰主体，景别无法判断"}
    x, y = framing["center_x"], framing["center_y"]
    return {**framing, "orientation": orientation,
            "summary": f"{orientation}，清晰区域{framing['position']}，中心位于画面宽 {x:.0%}、高 {y:.0%} 处。"
                       f"区域占画面约 {framing['area']:.0%}，景别粗估为{framing['shot_size']}"}


def scale_summary(camera: dict) -> str:
    zoom = camera.get("net_zoom_pct")
    change = "画面整体尺度有变化"
    if zoom:
        change = f"画面整体{'放大' if zoom > 0 else '缩小'}约 {abs(zoom):.1f}%"
    return change + "，可能来自机位或主体变化"


def analysis_summary(analysis: dict, key: str) -> str:
    """Render old measurements conservatively without rewriting saved analysis."""
    item = analysis[key]
    if key == "camera" and item.get("trajectory") in ("push_in", "pull_out"):
        return scale_summary(item)
    text = item["summary"]
    if key == "lighting" and item.get("focus") and item["focus"]["ratio"] > SIMILAR_LIGHT_RATIO:
        text = text.replace("左右亮度接近，", "")
    return text


def _camera(samples: ShotSamples, features: dict, camera: dict) -> dict:
    pairs = features["motion_pairs"]
    if not pairs:
        if not samples.pair_mad:
            text = "仅有一帧，无法判断运镜"
        elif max(samples.pair_mad) < 0.15:
            text = "未见明显画面变化，纹理不足，无法判断机位"
        else:
            text = "画面有变化，可跟踪的特征点不足，无法判断运镜"
        return {"trajectory": None, "motion_pairs": 0, "summary": text}
    traj = camera["trajectory"]
    zoom = features["net_zoom_pct"]
    # A widely spaced flow estimate can lose a fast scrolling texture. Prefer
    # the consecutive-frame fit when a rigid plane is translating steadily.
    method = "kinematics_summary"
    if (camera["motion"] == "planar_zoom_pan" and pairs >= 3 and features["trans_cv"] < 0.3
            and features["pan_px_per_s"] > 6 and abs(features["zoom_per_s"]) < 0.01
            and abs(features["rot_deg_per_s"]) < 0.5):
        angle = features["pan_dir_deg"]
        # Camera travel is opposite the pixel displacement (positive y is down).
        if 45 <= abs(angle) < 135:
            traj = "tilt_up" if angle > 0 else "tilt_down"
        else:
            traj = "pan_left" if abs(angle) < 45 else "pan_right"
        method = "motion_summary"
    summary = TRAJECTORIES.get(traj, "轨迹不明确")
    if traj in ("push_in", "pull_out"):
        summary = scale_summary({"net_zoom_pct": zoom})
    if camera["motion"] == "static_with_subject_motion":
        summary += "，局部有运动"
    return {"trajectory": traj, "method": method, "motion": camera["motion"], "motion_pairs": pairs,
            "net_zoom_pct": zoom, "rotation_deg_per_s": round(features["rot_deg_per_s"], 3),
            "summary": summary}


def _lighting(grade: dict, light: dict) -> dict:
    text = (f"平均明度 L* {grade['mean_l']:.1f}，亮部 {grade['bright_share']:.1%}，"
            f"暗部 {grade['dark_share']:.1%}")
    detail = None
    if light:
        ratio = light["ratio"]
        side = "左侧较亮" if light["key_side"] == "left" else "右侧较亮"
        balance = "左右亮度接近" if ratio <= SIMILAR_LIGHT_RATIO else side
        # frame_light only measures shadow ramps on frames with a ratio >= 1.4.
        # A few such frames should not determine the quality of an evenly lit shot.
        quality = aspects.lighting.words(light)["quality"] if ratio >= 1.4 and "transition" in light else None
        top_bottom = light["top_bottom"]
        detail = {"ratio": ratio, "balance": balance, "top_bottom": top_bottom,
                  "quality_estimate": quality, "frames": light["frames"]}
        text += f"。清晰区域{balance}，较亮侧与较暗侧亮度比约 {ratio:.2f}∶1"
        if top_bottom > 1.35 or top_bottom < 0.85:
            text += "，上部较亮" if top_bottom > 1 else "，下部较亮"
        if quality:
            text += f"，光质估计为{quality}"
    else:
        text += "。无法判断主光方向和软硬"
    return {"mean_l": grade["mean_l"], "bright_share": grade["bright_share"],
            "dark_share": grade["dark_share"], "focus": detail, "summary": text}


def _measure(samples: ShotSamples, shot: Shot) -> dict:
    frames = samples.frames
    bars = picture_box(frames)
    pic = [crop_box(f, bars["box"]) for f in frames] if bars else frames
    features = motion_summary(samples.motion, shot.fps)
    features.update(kinematics_summary(frames, samples.frame_times, features))
    # Use every sampled frame and the focus-based subject fallback. No face
    # model is loaded or fetched, even on a machine with an empty cache.
    picks = {"frames": [{"i": i} for i in range(len(pic))]}
    raw = aspects.measure_shot(pic, picks, features, shot.duration)
    measured = {k: v["measured"] for k, v in raw.items()}
    grade = measured["grade"]
    words = aspects.grade.words(grade)
    # Equal area per sampled frame, so the palette represents the whole shot.
    colors = palette(np.vstack(pic), k=5)["colours"]
    tone = "近灰阶" if grade["sat"] < 0.06 else words["tone"]
    return {
        "sample_times": samples.frame_times,
        "composition": _composition(pic, measured["framing"]),
        "camera": _camera(samples, features, measured["camera"]),
        "lighting": _lighting(grade, measured.get("lighting", {})),
        "color": {"tone": tone, "saturation": grade["sat"], "contrast": grade["contrast"],
                  "palette": colors, "swatch": f"thumbs/shot_{shot.index:03d}_palette.png",
                  "summary": f"{tone}，{words['saturation']}（{grade['sat']:.1%}），{words['contrast']}"},
    }


def analyze_shots(video: Path | str, info: VideoInfo, rows: list[dict], times: list[float]) -> None:
    # Both modes use the same half-open frame bounds and actual presentation times.
    timeline = np.asarray(times)
    shots = [Shot(r["id"], r["start_frame"], r["end_frame"], info.fps, times=timeline,
                  last_frame_end=r["end"]) for r in rows]
    try:
        batches = collect_all_samples(str(video), info, shots, stream="V:0", strict=True)
        for row, shot in zip(rows, shots):
            samples = batches[shot.index]
            if not samples.frames:
                raise MediaError(f"镜头 {shot.index} 分析帧不完整，无法对齐时间轴")
            row["analysis"] = _measure(samples, shot)
    except cv2.error as exc:
        raise MediaError(f"本地画面分析失败：{exc}") from exc


def save_palette(root: Path, color: dict) -> None:
    bar = Image.new("RGB", (480, 22))
    colors = color["palette"]
    total = sum(c["share"] for c in colors)
    left, cumulative = 0, 0.0
    for c in colors:
        cumulative += c["share"]
        right = round(bar.width * cumulative / total)
        bar.paste(c["hex"], (left, 0, right, bar.height))
        left = right
    bar.save(root / color["swatch"])


def _plain(value: str) -> str:
    # Manual descriptions are prose, including any literal Markdown syntax.
    value = html.escape(value, quote=False)
    for char in ("\\", "[", "]", "*", "_", "`", "|"):
        value = value.replace(char, "\\" + char)
    return value


def _tracking_markdown(track: dict) -> list[str]:
    points = track.get("samples") or []
    n = track.get("sample_count", len(points))
    label = SEPARATION[track["separation"] if reliable_motion(track) else "unknown"]
    lines = ["#### 主体跟踪", "", f"**{label}**　{track.get('summary', '未提供跟踪摘要')}", "",
             f"有效样本 {track.get('valid_samples', 0)}/{n} · "
             f"可靠背景帧对 {track.get('background_pairs', 0)}/{max(n-1, 0)}", ""]
    if not points:
        return lines
    if track.get("sampling") == "keyframes":
        lines += ["仅使用现存关键帧，无法还原帧间的快速动作。", ""]
    if track.get("plot"):
        lines += [f"![主体重心轨迹和面积变化]({track['plot']})", "",
                  "上图为画面内重心，青色起点，橙色终点。下方竖线从左到右表示各时刻的面积占比。断点不连线。", ""]
    lines += ["| 时间 | 帧号 | 重心（横、纵） | 面积占比 | 背景内点 | 蒙版 |",
              "|---|---:|---|---:|---:|---|"]
    for point in points:
        if point["status"] == "ok":
            x, y = point["center"]
            pos = f"{x:.1%}、{y:.1%}" + ("（断点）" if point.get("break_before") else "")
            area = f"{point['coverage']:.1%}"
        else:
            pos, area = "丢失", "—"
        inliers = point.get("background", {}).get("inliers", "—")
        lines.append(f"| {fmt_time(point['timestamp'])} | [{point['frame_index']}]({point['image']}) "
                     f"| {pos} | {area} | {inliers} | [查看]({point['mask']}) |")
    return lines + [""]


def analysis_markdown(shots: list[dict]) -> list[str]:
    lines = ["", "## 逐镜头分析", "",
             "景别按清晰区域粗估，多主体或满屏动画可能失准。运镜描述的是画面整体运动，物体运动和动画也可能产生相似效果。"
             "光影数值来自画面像素，无法据此确定实际灯位。主色占比已取整。提示词按占比选最多四种不同色名，同名色保留占比最高的色值，完整色值见色条下方。", ""]
    for shot in shots:
        a = shot["analysis"]
        lines += [f"### 镜头 {shot['id']:03d} · 首末帧 {shot_span(shot)}", "",
                  f"运动分析采样 {len(a['sample_times'])} 帧 · 导出关键帧 3 张 · 有效运动跟踪 {a['camera']['motion_pairs']} 对相邻帧", "",
                  "| 项目 | 本地分析 |", "|---|---|"]
        for key, name in (("composition", "构图"), ("camera", "运镜"), ("lighting", "光影"), ("color", "色彩")):
            lines.append(f"| {name} | {analysis_summary(a, key)} |")
        color = a["color"]
        lines.extend(["", f"![镜头 {shot['id']:03d} 主色占比]({color['swatch']})", "",
                      " · ".join(f"`{c['hex']}` {c['share']:.0%}" for c in color["palette"]), ""])
        if "screen_text" in shot:
            lines += ["#### 文字与主体分割", "",
                      "PaddleOCR 仅说明在哪张采样图检出文字，无法确定准确起止时间。"
                      "入选同时考虑分数、字框面积、跨帧重复和数量上限。SAM 2 按帧独立分割，白色区域为候选主体。", "",
                      "| 采样 | 画面文字候选 | 主体蒙版与画面占比 |", "|---|---|---|"]
            for role, label in ROLES.items():
                frame = shot["frames"][role]
                chosen = {r["text"] for r in shot["screen_text"] if role in r["roles"]}
                candidates = []
                for t in frame["ocr"]:
                    state = "已入选 screen_text" if t["text"] in chosen and t["confidence"] >= .95 else "未达阈值"
                    candidates.append(f"{_plain(t['text'])}（{t['confidence']:.1%}，{state}）")
                texts = "、".join(candidates)
                seg = frame["segmentation"]
                if seg["status"] == "ok":
                    mask = f"[查看蒙版]({seg['mask']}) · {seg['coverage']:.1%} · 分数 {seg['score']:.2f}"
                else:
                    mask = "纯色画面，无独立主体" if seg["status"] == "uniform" else "未找到可靠主体"
                lines.append(f"| {label} | {texts or '未检出'} | {mask} |")
            used = "、".join(_plain(t) for t in selected_text(shot))
            lines += ["", "**提示词采用的文字**　" + (used or "无"), ""]
        if warning := mask_warning(shot):
            lines += [f"> **主体复核**　{warning}", ""]
        if shot.get("tracking"):
            lines.extend(_tracking_markdown(shot["tracking"]))
        description = shot["description"]
        if description_source(shot) in ("auto_draft", "mixed"):
            lines += ["#### 镜头描述", "", "**自动描述为草稿，需复核。** 请对照画面检查动作、材质与主体身份，手动修改会保留。", ""]
        else:
            lines += ["#### 手动描述", ""]
        origins = field_sources(shot)
        if any(description.values()):
            for key, label in FIELDS.items():
                if description[key]:
                    lines.append(f"- **{label}**　{_plain(description[key])}（{SOURCE_LABELS[origins[key]]}）")
        else:
            lines.append("尚未填写。可在描述文件中补充主体、场景、动作、材质和风格。")
        lines += ["", "#### 文生视频提示词", "", f"> {_plain(shot['text_to_video_prompt'])}", "",
                  "#### 图生视频提示词", ""]
        refs = []
        seen = set()
        for key, label in (("start", "首帧"), ("middle", "中间帧"), ("end", "尾帧")):
            frame = shot["frames"][key]
            if key == "middle" and frame["frame_index"] == shot["frames"]["end"]["frame_index"]:
                continue
            if frame["frame_index"] not in seen:
                refs.append(f"[{label}]({frame['image']})")
                seen.add(frame["frame_index"])
        lines += ["参考图按时间排列　" + " → ".join(refs), "", f"> {_plain(shot['image_to_video_prompt'])}",
                  "", "**负面提示词**", "", f"> {shot['negative_prompt']}", ""]
    return lines
