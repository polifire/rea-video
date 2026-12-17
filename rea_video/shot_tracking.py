"""Shot-local SAM 2 propagation and masked background motion estimation."""
from __future__ import annotations

import math
from bisect import bisect_left
from pathlib import Path
import shutil

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .media import MediaError, extract_frames
from . import shot_evidence
from .shot_evidence import ROLES, frame_path
from .util import fmt_shot_time as fmt_time


def sample_indices(shot: dict, times: list[float]) -> list[int]:
    """Select by presentation time, retaining all distinct key frames and bounding model RAM."""
    first, stop = shot["start_frame"], shot["end_frame"]
    picks = {f["frame_index"] for f in shot["frames"].values()}
    span = times[stop - 1] - times[first]
    intervals = min(stop - first - 1, 92, math.ceil(span * 6))
    for i in range(1, intervals):
        t = times[first] + span * i / intervals
        n = min(stop - 1, bisect_left(times, t, first, stop))
        picks.add(n - 1 if n > first and t - times[n - 1] < times[n] - t else n)
    return sorted(picks)


def _background(mask: np.ndarray) -> np.ndarray:
    # Keep optical flow windows off the foreground, including its silhouette.
    return cv2.bitwise_not(cv2.dilate(mask, np.ones((23, 23), np.uint8)))


def background_transform(prev, curr, mask0, mask1):
    """Estimate the background's image-plane similarity transform, not physical camera pose."""
    h, w = prev.shape
    p = cv2.goodFeaturesToTrack(prev, 450, .012, 8, mask=_background(mask0))
    if p is None or len(p) < 12:
        return None
    opts = dict(winSize=(21, 21), maxLevel=3)
    q, found, err = cv2.calcOpticalFlowPyrLK(prev, curr, p, None, **opts)
    back, returned, _ = cv2.calcOpticalFlowPyrLK(curr, prev, q, None, **opts)
    p, q, back = (a.reshape(-1, 2) for a in (p, q, back))
    keep = (found.ravel() > 0) & (returned.ravel() > 0) & (err.ravel() < 16)
    keep &= np.linalg.norm(back - p, axis=1) < 1.2
    keep &= (q[:, 0] >= 0) & (q[:, 0] < w) & (q[:, 1] >= 0) & (q[:, 1] < h)
    p, q = p[keep], q[keep]
    x, y = q.astype(int).T
    keep = _background(mask1)[y, x] > 0
    p, q = p[keep], q[keep]
    if len(p) < 12:
        return None
    matrix, inliers = cv2.estimateAffinePartial2D(
        p, q, method=cv2.RANSAC, ransacReprojThreshold=2.0)
    if matrix is None or inliers.sum() < 12 or inliers.mean() < .65:
        return None
    hull = cv2.convexHull(p[inliers.ravel() > 0])
    scale = math.hypot(*matrix[:2, 0])
    if cv2.contourArea(hull) < .15 * w * h or not .75 < scale < 1.33:
        return None
    return matrix, int(inliers.sum())


def _read(path):
    image = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if image is None:
        raise MediaError(f"无法读取跟踪采样图 {path.name}")
    return image


def _points(job, samples, work):
    previous = None
    for i, sample in enumerate(samples):
        n = sample["frame_index"]
        image = _read(work / sample["image"])
        path = Path(job["output"]) / f"{i:04d}.png"
        mask = _read(path)
        if image.shape != mask.shape:
            raise MediaError(f"视频帧与蒙版尺寸不同，帧号 {n}")
        h, w = image.shape
        coverage = cv2.countNonZero(mask) / mask.size
        row = dict(sample, mask=path.relative_to(work).as_posix())
        if not .001 <= coverage <= .95:
            previous = None
            yield dict(row, status="lost")
            continue
        m = cv2.moments(mask)
        center = np.array([m["m10"], m["m01"]]) / m["m00"]
        xy = center / (w, h)
        x, y, bw, bh = cv2.boundingRect(mask)
        row.update(status="ok", center=xy.round(5).tolist(), coverage=round(coverage, 6),
                   bbox=[round(v, 5) for v in (x/w, y/h, (x+bw)/w, (y+bh)/h)])
        if previous is None and i:
            row["break_before"] = True
        if previous is not None:
            gray, old_mask, old_center, old_area = previous
            ratio = coverage / old_area
            if np.linalg.norm((center - old_center) / (w, h)) > .28 or not .32 < ratio < 3.1:
                row["break_before"] = True
            else:
                fit = background_transform(gray, image, old_mask, mask)
                if fit is not None:
                    matrix, count = fit
                    expected = matrix @ np.append(old_center, 1.)
                    delta = (center - expected) / (w, h)
                    scale = math.hypot(*matrix[:, 0])
                    row["background"] = dict(matrix=matrix.round(7).tolist(), inliers=count)
                    row["relative_delta"] = delta.round(6).tolist()
                    row["relative_area_ratio"] = round(ratio / scale**2, 6)
        yield row
        previous = image, mask, center, coverage


def _direction(x, y):
    return ("右" if x > 0 else "左") if abs(x) > abs(y) else ("下" if y > 0 else "上")


def _movement(path, extent):
    """Describe visible travel, including a reversal that would cancel in the net delta."""
    peak = max(path, key=lambda p: math.hypot(*p))
    end = path[-1]
    moved = math.hypot(*peak) >= .025
    words = []
    if moved:
        words.append(f"向{_direction(*peak)}移动")
        if math.hypot(*(peak - end)) >= .04:
            words.append(f"再向{_direction(*(end - peak))}移动")
    if abs(extent[-1] - 1) >= .15:
        words.append("可见面积增大" if extent[-1] > 1 else "可见面积减小")
    elif max(extent) - min(extent) > .25:
        words.append("可见面积有起伏")
    return "，".join(words)


def summarize(points, size):
    valid = [p for p in points if p["status"] == "ok"]
    fits = [p for p in valid if "background" in p]
    breaks = sum(bool(p.get("break_before")) for p in valid)
    complete = len(points) == len(valid) and not breaks
    out = dict(status="ok" if complete else "partial", sample_count=len(points), valid_samples=len(valid),
               background_pairs=len(fits), breaks=breaks, separation="unknown")
    if len(valid) < 2:
        return dict(out, summary="有效跟踪点不足，无法判断运动")
    first, last = valid[0], valid[-1]
    out.update(start_center=first["center"], end_center=last["center"],
               start_coverage=first["coverage"], end_coverage=last["coverage"])
    centers = np.array([p["center"] for p in valid])
    areas = [p["coverage"] for p in valid]
    out.update(screen_delta=(centers[-1] - centers[0]).round(5).tolist(),
               area_range=[min(areas), max(areas)], screen_area_ratio=round(areas[-1] / areas[0], 4))
    visible = (f"重心从（{centers[0,0]:.1%}，{centers[0,1]:.1%}）到（{centers[-1,0]:.1%}，{centers[-1,1]:.1%}），"
               f"占比从 {first['coverage']:.1%} 到 {last['coverage']:.1%}")
    if not complete:
        # Reappearance does not establish identity across a gap. Do not present
        # disconnected observations as a single continuous displacement.
        out["summary"] = (f"首末有效观察（{fmt_time(first['timestamp'])} 至 {fmt_time(last['timestamp'])}）"
                          f"的{visible}。中断前后可能不是同一主体")
    else:
        out["summary"] = visible
    if not complete or len(fits) < max(2, .8 * (len(points) - 1)):
        reason = "跟踪有中断或轮廓突变" if not complete else "可靠背景特征不足"
        out["summary"] += f"。{reason}，无法可靠区分主体和机位运动"
        if complete:
            motion = _movement(centers - centers[0], np.array(areas) / areas[0])
            out["screen_motion"] = motion
        return out

    # Only integrate supported steps. Keep unsupported intervals explicit in the samples.
    transform = np.eye(3)
    mid = np.array(size) / 2
    bg_path = [np.zeros(2)]
    scale = [1.]
    relative = [np.zeros(2)]
    extent = [1.]
    for row in fits:
        matrix = np.vstack([row["background"]["matrix"], [0, 0, 1]])
        transform = matrix @ transform
        bg_path.append(((transform @ np.append(mid, 1))[:2] - mid) / size)
        scale.append(math.hypot(*transform[:2, 0]))
        relative.append(relative[-1] + row["relative_delta"])
        extent.append(extent[-1] * row["relative_area_ratio"])
    angle = math.degrees(math.atan2(transform[1, 0], transform[0, 0]))
    subject = _movement(relative, extent)
    camera = _movement(bg_path, [1.])
    zoom = max(scale, key=lambda s: abs(s - 1))
    traj, phrase = "static", "机位基本稳定"
    if abs(zoom - 1) >= .06:
        traj, phrase = ("push_in", "镜头推进") if zoom > 1 else ("pull_out", "镜头拉远")
        if abs(zoom - scale[-1]) >= .06:
            phrase += "后反向调整"
    elif camera:
        peak = max(bg_path, key=lambda p: math.hypot(*p))
        direction = _direction(*(-peak))
        traj = {"左": "pan_left", "右": "pan_right", "上": "tilt_up", "下": "tilt_down"}[direction]
        phrase = f"镜头向{direction}摇移" + ("后折返" if "再向" in camera else "")
    elif abs(angle) >= 3:
        traj, phrase = "rotation", "画面有整体旋转"
    camera_moves = traj != "static"
    category = ("both" if subject else "camera") if camera_moves else ("subject" if subject else "static")
    action = ("主体相对背景" + subject) if subject else "主体与背景相对位置和可见面积基本稳定"
    out.update(separation=category, camera=traj, camera_phrase=phrase,
               background_delta=bg_path[-1].round(5).tolist(), background_scale=round(scale[-1], 5),
               rotation_deg=round(angle, 3), relative_delta=relative[-1].round(5).tolist(),
               relative_area_ratio=round(extent[-1], 4), subject_phrase=action,
               summary=f"{visible}。{phrase}，{action}")
    return out


def _plot(points, path):
    """A normalized image-plane path and an area-over-time strip, with gaps left open."""
    chart = Image.new("RGB", (640, 312), "#121e2e")
    pen = ImageDraw.Draw(chart)
    for i in range(5):
        pen.line((20 + i*150, 12, 20 + i*150, 232), fill="#34445a")
        pen.line((20, 12 + i*55, 620, 12 + i*55), fill="#34445a")
    start, span = points[0]["timestamp"], points[-1]["timestamp"] - points[0]["timestamp"]
    last = first = None
    for i, p in enumerate(points):
        if p["status"] != "ok":
            last = None
            continue
        x, y = p["center"]
        xy = (20 + x * 600, 12 + y * 220)
        t = (p["timestamp"] - start) / span if span else i / max(1, len(points) - 1)
        color = (int(48 + t*207), int(220 - t*105), int(185 - t*88))
        if last and not p.get("break_before"):
            pen.line([last, xy], fill=color, width=3)
        pen.ellipse((xy[0]-3, xy[1]-3, xy[0]+3, xy[1]+3), fill=color)
        pen.line((20 + t*600, 300, 20 + t*600, 300 - p["coverage"]*56), fill=color, width=4)
        last = xy
        first = first or xy
    for xy, r, color in ((first, 10, "#30dcb9"), (last, 6, "#ff7361")):
        if xy:
            x, y = xy
            pen.ellipse((x-r, y-r, x+r, y+r), outline=color, width=2)
    chart.save(path)


def _saved_samples(shot, images, directory, work):
    """Reuse only this shot's own numbered JPEGs, never arbitrary report paths."""
    cache = images.resolve() / directory.relative_to(work)
    prior = shot.get("tracking", {}).get("samples", [])
    keys = {f["frame_index"]: role for role, f in shot["frames"].items()}
    rows = []
    for i, point in enumerate(prior):
        path = cache / f"{i:04d}.jpg"
        n = point["frame_index"]
        if (not path.is_file() or path.resolve() != path or
                not shot["start_frame"] <= n < shot["end_frame"] or
                not shot["start"] <= point["timestamp"] < shot["end"] or
                (rows and n <= rows[-1]["frame_index"])):
            break
        rows.append({k: point[k] for k in ("frame_index", "pts", "timestamp")})
    if len(rows) == len(prior) and keys.keys() <= {r["frame_index"] for r in rows}:
        for i in range(len(rows)):
            name = f"{i:04d}.jpg"
            shutil.copyfile(cache / name, directory / name)
        return rows, "cached" if len(rows) > 3 else "keyframes"
    # A partial cache must not prepend stale samples to the three fallback frames.
    rows = []
    for i, (n, role) in enumerate(sorted(keys.items())):
        f = shot["frames"][role]
        with Image.open(frame_path(shot, role, images)) as im:
            im.thumbnail((768, 768))
            im.convert("RGB").save(directory / f"{i:04d}.jpg", quality=94)
        rows.append({k: f[k] for k in ("frame_index", "pts", "timestamp")})
    return rows, "keyframes"


def track_shots(report, work, images, timeline=None):
    """Stage propagation before calling the language model, even on a JSON refresh."""
    jobs, pending, picks = [], [], []
    work = work.resolve()
    for number, shot in enumerate(report["shots"], 1):
        frames = shot["frames"]
        seeds = []
        for role in ROLES:
            seg = frames[role]["segmentation"]
            if seg["status"] == "ok":
                with Image.open(work / seg["mask"]) as mask:
                    if mask.getextrema() == (0, 255):
                        seeds.append(frames[role])
        if not seeds:
            uniform = all(f["segmentation"]["status"] == "uniform" for f in frames.values())
            shot["tracking"] = dict(status="uniform" if uniform else "no_seed", samples=[],
                                    sample_count=0, valid_samples=0, background_pairs=0, separation="unknown",
                                    summary="采样图为纯色，无独立主体" if uniform
                                    else "没有可靠的初始主体蒙版，未跟踪")
            continue
        seed = seeds[0]
        output = work / "tracks" / f"shot_{number:03d}"
        directory = output / "frames"
        directory.mkdir(parents=True)
        if timeline is not None:
            video, pts, times = timeline
            samples = [dict(frame_index=n, timestamp=times[n], pts=pts[n])
                       for n in sample_indices(shot, times)]
            origin = "video"
        else:
            samples, origin = _saved_samples(shot, images, directory, work)
        for i, sample in enumerate(samples):
            path = directory / f"{i:04d}.jpg"
            sample["image"] = path.relative_to(work).as_posix()
            if timeline is not None:
                picks.append((sample["frame_index"], path))
        jobs.append(dict(directory=str(directory), output=str(output), count=len(samples),
                         mask=str(work / seed["segmentation"]["mask"]),
                         seed=next(i for i, s in enumerate(samples) if s["frame_index"] == seed["frame_index"])))
        pending.append((shot, samples, output, origin))
    if not jobs:
        return
    if timeline is not None:
        source = report["source"]
        width = max(2, int(source["width"] * min(1, 768 / max(source["width"], source["height"]))) // 2 * 2)
        extract_frames(video, picks, width=width, strict=True)
    results = shot_evidence._batch("track", jobs, work)
    for job, (shot, samples, output, origin), result in zip(jobs, pending, results):
        points = list(_points(job, samples, work))
        with Image.open(output / "0000.png") as img:
            size = img.size
        stats = summarize(points, size)
        chart = output / "trajectory.png"
        _plot(points, chart)
        shot["tracking"] = dict(**stats, samples=points, seed_frame=samples[job["seed"]]["frame_index"],
                                sampling=origin, size=list(size), device=result["device"],
                                plot=chart.relative_to(work).as_posix())
    report["local_models"]["tracking"] = "SAM 2.1 Small video predictor"
