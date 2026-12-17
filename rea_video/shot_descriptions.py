"""Editable per-shot descriptions, independent of regenerated analysis and prompts."""
from __future__ import annotations

import json
from pathlib import Path

from .media import MediaError

FIELDS = {"subject": "主体", "scene": "场景", "action": "动作", "material": "材质", "style": "风格"}
KEYS = ("id", "start_frame", "end_frame")
SOURCE_LABELS = {"auto_draft": "自动模型草稿，需复核", "manual": "人工填写或修改",
                 "mixed": "人工修改与自动草稿并存，需复核", "empty": "未填写"}


def description_row(shot: dict) -> dict:
    row = {**{k: shot[k] for k in KEYS}, **shot["description"]}
    if "screen_text" in shot or "text_override" in shot:
        row["text_override"] = shot.get("text_override")
    return row


def _fields(values: dict, sid: int) -> dict:
    if not isinstance(values, dict):
        raise MediaError(f"镜头 {sid} 的描述应为 JSON 对象")
    unknown = values.keys() - FIELDS.keys()
    if unknown:
        raise MediaError(f"镜头 {sid} 的描述字段无法识别：{', '.join(sorted(unknown))}")
    result = {}
    for key, label in FIELDS.items():
        value = values.get(key, "")
        if not isinstance(value, str):
            raise MediaError(f"镜头 {sid} 的{label}（{key}）必须是字符串，可以留空")
        result[key] = " ".join(value.splitlines()).strip()
    return result


def field_sources(shot: dict) -> dict:
    """Old reports only recorded the model, so treat unchanged model text as unreviewed."""
    recorded = shot.get("description_sources", {})
    default = "auto_draft" if shot.get("vision_model") else "manual"
    return {k: ("empty" if not shot.get("description", {}).get(k) else
                recorded[k] if recorded.get(k) in ("manual", "auto_draft") else default)
            for k in FIELDS}


def description_source(shot: dict) -> str:
    kinds = set(field_sources(shot).values()) - {"empty"}
    return "mixed" if len(kinds) > 1 else next(iter(kinds), "empty")


def restore_sources(report: dict, folder: Path) -> None:
    """Keep review history when re-extracting the exact same source and frame intervals."""
    old = folder / "shots.json"
    if not (folder / "descriptions.json").is_file() or not old.is_file():
        return
    if old.resolve() != folder.resolve() / old.name:
        raise MediaError(f"不能从链接恢复描述来源 {old}")
    try:
        prior = json.loads(old.read_bytes())
        if prior["source"] != report["source"] or prior.get("description_input") == "custom":
            return
        by_range = {tuple(s[k] for k in KEYS): s for s in prior["shots"]}
    except (KeyError, ValueError, TypeError) as exc:
        raise MediaError(f"已有报告损坏，请保留原件并使用新输出目录 {old}") from exc
    for shot in report["shots"]:
        previous = by_range.get(tuple(shot[k] for k in KEYS), {})
        for key in ("description", "description_sources", "vision_model"):
            if key in previous:
                shot[key] = previous[key]


def _apply(shot: dict, row: dict, *, custom: bool, overlay: bool) -> None:
    sid = shot["id"]
    override = row.get("text_override")
    if override is not None and not isinstance(override, str):
        raise MediaError(f"镜头 {sid} 的 text_override 必须是字符串或 null")
    if not overlay:
        shot.pop("text_override", None)
    if "text_override" in row:
        shot["text_override"] = " ".join(override.split()) if override is not None else None
    values = _fields({k: v for k, v in row.items() if k not in KEYS and k != "text_override"}, sid)
    previous = _fields(shot.get("description", {}), sid)
    sources = field_sources(shot)
    for key, value in values.items():
        if overlay and not value:
            values[key] = previous[key]
        elif not value:
            sources[key] = "empty"
        elif custom or value != previous[key]:
            sources[key] = "manual"
    shot["description"] = values
    shot["description_sources"] = sources


def load_descriptions(report: dict, folder: Path, custom: Path | None, *, overlay: bool = False) -> dict | None:
    """Apply descriptions by ID. Return a template only on first use of the default path."""
    path = custom or folder / "descriptions.json"
    shots = {s["id"]: s for s in report["shots"]}
    if len(shots) != len(report["shots"]):
        raise MediaError("报告中存在重复镜头编号")
    name = report["source"]["filename"]
    if custom is None and not path.exists():
        rows = []
        for sid, shot in shots.items():
            shot["description"] = _fields(shot.get("description", {}), sid)
            shot["description_sources"] = field_sources(shot)
            rows.append(description_row(shot))
        return {"source": name, "shots": rows}

    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise MediaError(f"无法读取镜头描述 {path}（{exc}）") from exc
    if not isinstance(data, dict) or not isinstance(data.get("shots"), list):
        raise MediaError(f"镜头描述 {path} 必须包含 shots 数组")
    if data.get("source", name) != name:
        raise MediaError(f"描述文件与当前视频 {name} 不匹配，请检查 {path}")
    seen = set()
    for row in data["shots"]:
        if not isinstance(row, dict) or type(row.get("id")) is not int:
            raise MediaError("镜头描述的每一项都需要整数 id")
        sid = row["id"]
        if sid in seen or sid not in shots:
            raise MediaError(f"镜头描述编号 {sid} 重复或不存在，请检查 {path}")
        seen.add(sid)
        shot = shots[sid]
        for key in ("start_frame", "end_frame"):
            if key in row and (type(row[key]) is not int or row[key] != shot[key]):
                raise MediaError(f"镜头 {sid} 的帧区间与描述文件不匹配，请核对 {path} 或使用新输出目录")
        _apply(shot, row, custom=custom is not None, overlay=overlay)
    for sid in shots.keys() - seen:
        _apply(shots[sid], {}, custom=False, overlay=overlay)
    return None
