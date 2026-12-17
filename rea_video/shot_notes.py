"""Offline study notes. Use measurements and enumerated terms, never semantic captions."""
from __future__ import annotations

import re

from .shot_evidence import SEPARATION
from .util import fmt_time


CAMERA_TERMS = {
    "static": "机位稳定", "pan_left": "镜头向左摇移", "pan_right": "镜头向右摇移",
    "tilt_up": "镜头上摇", "tilt_down": "镜头下摇", "push_in": "镜头推进",
    "pull_out": "镜头拉远", "rotation": "画面旋转", "handheld": "手持式晃动",
}
RELIABLE = {"subject", "camera", "static", "both"}


def motion_warning(track: dict) -> str:
    """Describe limits without turning a failed separation into a camera instruction."""
    status = track.get("status")
    if status == "ok" and track.get("separation") in RELIABLE:
        return ""
    reasons = {
        "uniform": "纯色画面，无独立主体",
        "no_seed": "没有可靠的初始主体蒙版",
        "partial": "主体轨迹中断或轮廓突变",
        "degraded": "跟踪证据不足",
    }
    reason = reasons.get(status, "未提供跟踪数据" if not track else "背景或运动证据不足")
    return f"运动结论不可靠。{reason}，无法可靠分离主体运动与镜头运动。"


def _motion_term(track: dict) -> str:
    warning = motion_warning(track)
    if warning:
        return warning
    kind = track["separation"]
    if kind == "static":
        return "机位稳定，主体相对背景基本静止"
    camera = CAMERA_TERMS.get(track.get("camera"), "镜头有整体运动")
    if kind == "camera":
        return f"{camera}，主体与背景的相对位置基本稳定"
    if kind == "subject":
        camera = "机位稳定"
    clauses = [camera]
    delta = track.get("relative_delta")
    if delta:
        x, y = delta
        if x*x + y*y >= .025**2:
            direction = ("右" if x > 0 else "左") if abs(x) >= abs(y) else ("下" if y > 0 else "上")
            reference = "画面" if kind == "subject" else "背景"
            clauses.append(f"主体相对{reference}向{direction}移动")
    ratio = track.get("relative_area_ratio")
    if ratio is not None and abs(ratio - 1) >= .15:
        clauses.append("主体可见面积" + ("增大" if ratio > 1 else "减小"))
    if len(clauses) == 1:
        clauses.append(SEPARATION[kind])
    return "，".join(clauses)


def _terms(analysis: dict, track: dict) -> str:
    composition = analysis["composition"]
    terms = []
    if composition.get("orientation") in ("横幅", "竖幅", "方形"):
        terms.append(composition["orientation"])
    if composition.get("position") in ("居中", "偏左", "偏右", "偏上", "偏下"):
        terms.append("清晰区域" + composition["position"])
    tone = analysis["color"].get("tone")
    if tone in ("偏暖", "偏冷", "中性", "近灰阶"):
        terms.append("色调" + tone)
    layout = "，".join(terms) + "。" if terms else ""
    return layout + _motion_term(track).rstrip("。") + "。"


def _measurements(shot: dict, track: dict) -> list[str]:
    a = shot["analysis"]
    c, cam, light, color = (a[k] for k in ("composition", "camera", "lighting", "color"))
    lines = [f"时长 {shot['end'] - shot['start']:.3f} 秒，"
             f"整体运动分析使用 {cam.get('motion_pairs', 0)} 对相邻帧。"]
    if c.get("center_x") is not None and c.get("center_y") is not None:
        lines.append(f"清晰区域中心位于画面宽度的 {c['center_x']:.1%}、高度的 {c['center_y']:.1%}。")
    if cam.get("net_zoom_pct") is not None:
        lines.append(f"画面整体尺度变化估计为 {cam['net_zoom_pct']:+.2f}%。")
    if all(light.get(k) is not None for k in ("mean_l", "bright_share", "dark_share")):
        lines.append(f"平均明度 L* {light['mean_l']:.1f}，亮部 {light['bright_share']:.1%}，"
                     f"暗部 {light['dark_share']:.1%}。")
    if color.get("palette"):
        dominant = max(color["palette"], key=lambda p: p["share"])
        if re.fullmatch(r"#[0-9a-fA-F]{6}", dominant["hex"]):
            lines.append(f"主色 `{dominant['hex']}` 约占 {dominant['share']:.1%}。")
    if track:
        total = track.get("sample_count", len(track.get("samples", [])))
        lines.append(f"主体有效采样 {track.get('valid_samples', 0)}/{total}，"
                     f"可靠背景帧对 {track.get('background_pairs', 0)}。")
        if track.get("start_center") and track.get("end_center"):
            x0, y0 = track["start_center"]
            x1, y1 = track["end_center"]
            lines.append(f"首末有效观察的重心分别为（{x0:.1%}，{y0:.1%}）和（{x1:.1%}，{y1:.1%}）。")
        if track.get("start_coverage") is not None and track.get("end_coverage") is not None:
            lines.append(f"首末有效蒙版占比分别为 {track['start_coverage']:.1%} 和 {track['end_coverage']:.1%}。")
    return lines


def render_notes(report: dict) -> str:
    lines = ["# 拉片笔记", "", "仅依据已保存的测量和跟踪结果。重心以画面左上角为原点，区间不含终点。", ""]
    tips = {
        "subject": "先固定机位，按重心轨迹与轮廓占比安排主体变化，避免把面积变化直接做成推拉。",
        "camera": "先对齐背景运动，再保持主体相对背景的位置，避免重复叠加位移。",
        "both": "先对齐背景的整体运动，再叠加扣除背景后的主体运动。",
        "static": "保持机位与主体外轮廓稳定，逐帧检查是否出现漂移。",
    }
    for s in report["shots"]:
        track = s.get("tracking") or {}
        facts = _measurements(s, track)
        tip = ("对照首、中、尾图核对机位与主体，暂不指定运动方向。"
               if motion_warning(track) else tips[track["separation"]])
        if track.get("status") == "uniform":
            tip = "以参考图的主色和亮度为准，保持色面均匀，检查有无闪烁。"
        lines += [f"## 镜头 {s['id']:03d} · {fmt_time(s['start'])} – {fmt_time(s['end'])}", "",
                  "### 测得事实", "", *[f"- {line}" for line in facts], "",
                  "### 镜头术语", "", _terms(s["analysis"], track), "",
                  "### 复现建议", "", tip, ""]
    return "\n".join(lines)
