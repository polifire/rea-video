"""Deterministic Chinese generation prompts from shot-frames measurements."""
from __future__ import annotations

import colorsys
import math
import re

from .media import MediaError
from .shot_analysis import SIMILAR_LIGHT_RATIO, scale_summary
from .shot_evidence import mask_warning, prompt_details, reliable_motion

TEMPLATE = "local-zh-v3"
MOVES = {
    "static": "保持机位稳定，让变化发生在画框内",
    "push_in": "向前推进，逐渐放大主体细节，让周边景物自然出画",
    "pull_out": "向后拉远，随主体在画面中缩小，逐步显露周围环境",
    "pan_left": "向左摇移，左侧景物逐渐入画，原有画面向右滑出",
    "pan_right": "向右摇移，右侧景物逐渐入画，原有画面向左滑出",
    "tilt_up": "镜头向上摇，逐渐显露画面上方的内容",
    "tilt_down": "镜头向下摇，逐渐显露画面下方的内容",
    "handheld": "采用轻微手持起伏，运动连续克制",
}


def _seconds(t: float) -> str:
    return f"{t:.3f}".rstrip("0").rstrip(".") if t >= 0.001 else f"{t:g}"


def _color_name(value: str) -> str:
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError("主色必须为 #RRGGBB")
    h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in bytes.fromhex(value[1:])))
    if v < 0.08:
        return "黑色"
    if s < 0.10:
        return "白色" if v > 0.94 else "浅灰色" if v > 0.65 else "深灰色" if v < 0.4 else "灰色"
    h *= 360
    if 15 <= h < 46 and s < 0.6:
        return "浅杏色" if v >= 0.82 else "棕色" if v < 0.62 else "浅棕色"
    hue = next(name for limit, name in (
        (15, "红"), (46, "橙"), (68, "黄"), (160, "绿"), (195, "青"),
        (255, "蓝"), (290, "紫"), (345, "玫红"), (361, "红")) if h < limit)
    prefix = "灰" if s < 0.23 else "深" if v < 0.68 else "浅" if s < 0.45 else ""
    return f"{prefix}{hue}色"


def _framing(c: dict, uncertain: bool) -> str:
    if not c.get("subject"):
        return ""
    x, y, area = c["center_x"], c["center_y"], c["area"]
    horizontal = "偏左" if x < 0.38 else "偏右" if x > 0.62 else "居中"
    vertical = "偏上" if y < 0.43 else "偏下" if y > 0.57 else ""
    size = ""
    if c.get("shot_size"):
        size = f"景别粗估为{c['shot_size']}，"
    if uncertain:
        return size.rstrip("，")
    return f"{size}视觉重心{horizontal}{vertical}，清晰区域约占画面 {area:.0%}"


def _motion(camera: dict, *, reliable: bool = False) -> str:
    traj = camera.get("trajectory")
    if not reliable and traj in ("push_in", "pull_out"):
        return scale_summary(camera)
    move = MOVES.get(traj, "")
    if camera.get("motion") == "smooth_move" and traj in ("push_in", "pull_out", "pan_right", "pan_left"):
        move = "平稳" + move
    zoom = camera.get("net_zoom_pct")
    if traj in ("push_in", "pull_out") and zoom and 1 <= abs(zoom) < 100:
        move += f"。画面缩放幅度约 {abs(zoom):.0f}%"
    return move


def _tracked_motion(camera: dict, track: dict) -> tuple[str, str | None]:
    """Return a movement instruction and a consistent trajectory for the negative prompt."""
    kind = track.get("separation")
    if not reliable_motion(track):
        traj = camera.get("trajectory")
        return _motion(camera), None if traj in ("push_in", "pull_out") else traj
    if kind == "static":
        return "机位保持稳定，保持主体位置与画面占比", "static"
    subject = track.get("subject_phrase", "").replace("主体相对背景", "主体", 1)
    if kind == "subject":
        return f"机位稳定，{subject}", "static"
    move = _motion(camera, reliable=True) or track.get("camera_phrase", "")
    if kind == "both":
        move = "，".join(filter(None, (move, track.get("subject_phrase"))))
    return move, camera.get("trajectory")


def _light(light: dict) -> str:
    brightness = light["mean_l"]
    parts = ["整体明亮" if brightness >= 60 else "保留低调暗部层次" if brightness < 35 else "保持中间调层次"]
    focus = light.get("focus")
    if focus:
        if focus["ratio"] <= SIMILAR_LIGHT_RATIO:
            parts.append("左右亮度均衡")
        elif focus["balance"] in ("左侧较亮", "右侧较亮"):
            if focus["ratio"] < 1.35:
                parts.append(focus["balance"])
            else:
                parts.append("左侧亮、右侧暗" if focus["balance"] == "左侧较亮" else "右侧亮、左侧暗")
        if focus["top_bottom"] > 1.35:
            parts.append("画面上部比下部更亮")
        elif focus["top_bottom"] < 0.85:
            parts.append("下部更亮，上部收暗")
        if focus.get("quality_estimate"):
            parts.append(focus["quality_estimate"].split("（")[0])
    if light["bright_share"] > 0.1:
        parts.append("保留高光纹理，避免亮部过曝")
    if light["dark_share"] > 0.1:
        parts.append("暗部保留细节")
    return "，".join(parts)


def _grade(color: dict) -> str:
    sat, contrast = color["saturation"], color["contrast"]
    palette = sorted(color["palette"], key=lambda c: -c["share"])
    # Keep distinct colour families so adjacent shades don't displace an accent.
    selected = {}
    for entry in palette:
        value = entry["hex"]
        selected.setdefault(_color_name(value), value)
    swatches = [f"{name}（{value}）" for name, value in list(selected.items())[:4]]
    base = f"以{swatches[0]}为主"
    if len(swatches) > 1:
        base += "，辅以" + "、".join(swatches[1:])
    saturation = "降低饱和度" if sat < 0.20 else "保持高饱和度" if sat > 0.45 else "饱和度适中"
    contrast_text = "明暗对比柔和" if contrast < 0.16 else "明暗对比鲜明" if contrast > 0.28 else "明暗对比自然"
    return f"{base}。整体色调{color['tone']}，{saturation}，{contrast_text}"


def _sentences(*parts: str) -> str:
    return "".join(p if p.endswith(("。", "！", "？", ".", "!", "?")) else p + "。"
                   for p in parts if p)


def solid_color(analysis: dict) -> str | None:
    """Return a measured colour only for an untextured, single-colour shot."""
    color = analysis["color"]
    palette = color["palette"]
    if (len(palette) == 1 and palette[0]["share"] >= 0.99 and color["contrast"] < 0.01
            and not analysis["composition"].get("subject") and not analysis["camera"].get("trajectory")):
        return _color_name(palette[0]["hex"])
    return None


def _compose(source: dict, shot: dict) -> tuple[str, str, str, str]:
    a = shot["analysis"]
    c, cam, light, color = (a[key] for key in ("composition", "camera", "lighting", "color"))
    width, height = source["width"], source["height"]
    divisor = math.gcd(width, height)
    duration = shot["end"] - shot["start"]
    if not math.isfinite(duration) or duration <= 0 or width <= 0 or height <= 0:
        raise ValueError("时长或画幅尺寸无效")
    opening = f"{width // divisor}:{height // divisor} {c['orientation']}，时长 {_seconds(duration)} 秒。"
    frames = shot["frames"]
    first, mid, last = (frames[k] for k in ("start", "middle", "end"))
    palette = color["palette"]
    d = shot["description"]
    solid = solid_color(a)
    silhouette, lettering = prompt_details(shot)
    if solid and not any(d.values()) and not lettering:
        value = palette[0]["hex"]
        prompt = (opening + f"以{solid}（{value}）均匀铺满整个画面。"
                  "全程保持静止，色相、饱和度和亮度恒定，画面平整无纹理。")
        image = opening + f"以首帧为准，保持满幅{solid}（{value}）静止不变，直至尾帧。"
        return "solid_color", prompt, image, "渐变、暗角、阴影、噪点、亮度闪烁、镜头移动、文字、图形、水印"
    movement, trajectory = _tracked_motion(cam, shot.get("tracking", {}))
    framing = silhouette or _framing(c, bool(mask_warning(shot)))
    lighting = _light(light) if not solid else "保持画面亮度均匀"
    grade = _grade(color)
    # Text-to-video must stand alone. Frame alignment belongs only to image-to-video.
    text = opening + _sentences(d["style"], d["subject"], d["scene"], d["material"],
                                framing, movement, d["action"], lettering, lighting, grade)
    if first["frame_index"] == last["frame_index"]:
        anchor = "以首帧的构图、轮廓与纹理为起点" if d["action"] else "按首帧构图静止呈现，保留原始轮廓与纹理"
        finish = ""
    else:
        anchor = "以首帧为起点，保持主体轮廓与空间关系连贯" if not solid else "沿用首帧的构图和底色"
        finish = "自然衔接至尾帧构图" if not solid else "保持色彩连续，平稳过渡到尾帧"
        if not solid and first["frame_index"] < mid["frame_index"] < last["frame_index"]:
            t = _seconds(mid["timestamp"] - shot["start"])
            finish = f"在第 {t} 秒对齐中间帧的形态和位置，" + finish
    image = opening + _sentences(anchor, framing, d["subject"], d["action"], movement, finish,
                                 d["scene"], d["material"], d["style"], lettering, lighting, grade)
    avoid = {"static": "机位漂移、突然推拉", "push_in": "反向拉远、焦距跳变",
             "pull_out": "反向推进、焦距跳变"}.get(trajectory, "运动突变、画面跳切")
    return ("solid_color" if solid else "reference", text, image,
            avoid + "、轮廓抖动、纹理闪烁、曝光突变、色相漂移、额外字幕或水印")


def add_prompts(report: dict) -> None:
    """Only mutate generated fields. Never infer objects or actions from the filename."""
    if not isinstance(report, dict) or report.get("mode") not in ("manual", "auto"):
        raise MediaError("需要 shot-frames 导出的 shots.json，缺少有效的 mode")
    if not isinstance(report.get("shots"), list) or not report["shots"]:
        raise MediaError("shots.json 缺少有效镜头")
    for i, shot in enumerate(report["shots"], 1):
        try:
            kind, text, image, negative = _compose(report["source"], shot)
        except (KeyError, IndexError, TypeError, AttributeError, ValueError, OverflowError) as exc:
            raise MediaError(f"镜头 {i} 缺少有效的分析或帧信息（{exc}），请用 shot-frames 重新分析") from exc
        shot.update(prompt_type=kind, prompt=text if kind == "solid_color" else image,
                    text_to_video_prompt=text, image_to_video_prompt=image, negative_prompt=negative)
    report["prompt_template"] = TEMPLATE
