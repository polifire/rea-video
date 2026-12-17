"""Batch worker launched by shot_evidence in the isolated OCR or SAM interpreter."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

import cv2
import numpy as np


def read_image(path):
    image = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"无法解码图片 {path}")
    return image


def recognize(models, jobs):
    os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
    os.environ.setdefault("PADDLE_PDX_CACHE_HOME", str(models / "cache"))
    from paddleocr import PaddleOCR

    engine = PaddleOCR(
        device="cpu", cpu_threads=4, enable_mkldnn=False,
        text_detection_model_name="PP-OCRv5_mobile_det",
        text_recognition_model_name="PP-OCRv5_mobile_rec",
        text_detection_model_dir=str(models / "PP-OCRv5_mobile_det_infer"),
        text_recognition_model_dir=str(models / "PP-OCRv5_mobile_rec_infer"),
        use_doc_orientation_classify=False, use_doc_unwarping=False,
        use_textline_orientation=False,
    )
    for job in jobs:
        image = read_image(job["image"])
        h, w = image.shape[:2]
        # A reduced copy helps with oversized title glyphs, full resolution with shop signs.
        scales = [1.0]
        if max(h, w) > 1280:
            scales.append(1024 / max(h, w))
        best = {}
        for scale in scales:
            view = image if scale == 1 else cv2.resize(
                image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            for r in engine.predict(view):
                for text, score, poly in zip(r["rec_texts"], r["rec_scores"], r["rec_polys"]):
                    text = " ".join(text.split())
                    if not text or not 0.65 <= score <= 1 or not any(c.isalnum() for c in text):
                        continue
                    points = np.asarray(poly) * [w / view.shape[1], h / view.shape[0]]
                    box = np.clip(np.rint(points), 0, [w - 1, h - 1]).astype(int)
                    # Combine the same glyphs from two resolutions at the same location.
                    cx, cy = box.mean(axis=0)
                    key = (text, round(cx / w * 20), round(cy / h * 20))
                    if key not in best or score > best[key]["confidence"]:
                        best[key] = dict(text=text, confidence=round(float(score), 4), box=box.tolist())
        yield sorted(best.values(), key=lambda r: (r["box"][0][1], r["box"][0][0]))


def proposals(image, focus):
    """Try border contrast, prominent colour regions and the measured focus."""
    h, w = image.shape[:2]
    small = cv2.resize(image, (256, 256), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(small, cv2.COLOR_BGR2LAB).astype(np.float32)
    border = np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]])
    delta = np.linalg.norm(lab - np.median(border, axis=0), axis=2)
    for fg in (delta > max(22, np.percentile(delta, 65) * 0.45),
               cv2.cvtColor(small, cv2.COLOR_BGR2HSV)[:, :, 1] > 150):
        fg = cv2.morphologyEx(fg.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
        stats = cv2.connectedComponentsWithStats(fg)[2]
        for x, y, bw, bh, area in sorted(stats[1:], key=lambda s: -s[4])[:2]:
            if 0.025 < area / 65536 < 0.85 and bw * bh < 0.94 * 65536:
                yield [int(max(0, x - 4) * w / 256), int(max(0, y - 4) * h / 256),
                       int(min(256, x + bw + 4) * w / 256), int(min(256, y + bh + 4) * h / 256)]
    x, y = focus
    yield [int(max(0, x - .32) * w), int(max(0, y - .36) * h),
           int(min(1, x + .32) * w), int(min(1, y + .36) * h)]


def segment(checkpoint, jobs):
    import torch
    from sam2.build_sam import build_sam2
    from sam2.sam2_image_predictor import SAM2ImagePredictor

    # Leave room for Ollama on cards with limited free VRAM.
    cuda = torch.cuda.is_available() and torch.cuda.mem_get_info()[0] > 3 * 1024**3
    device = "cuda" if cuda else "cpu"
    torch.set_num_threads(min(6, torch.get_num_threads()))
    predictor = None
    with torch.inference_mode():
        for job in jobs:
            image = read_image(job["image"])
            if image.std(axis=(0, 1)).max() < 1.5:
                yield {"status": "uniform"}
                continue
            if predictor is None:
                net = build_sam2("configs/sam2.1/sam2.1_hiera_s.yaml", str(checkpoint),
                                 device=device, apply_postprocessing=False)
                predictor = SAM2ImagePredictor(net)
            predictor.set_image(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
            best = None
            for candidate in proposals(image, job["focus"]):
                masks, scores, _ = predictor.predict(box=np.array(candidate, np.float32), multimask_output=False)
                score = float(scores[0])
                coverage = float((masks[0] > 0).mean())
                if not np.isfinite(score) or score < .65 or not .003 <= coverage <= .93:
                    continue
                if best is None or score > best[0]:
                    best = score, coverage, candidate, (masks[0] > 0).astype(np.uint8)
                if score >= .9:
                    break
            if best is None:
                yield {"status": "uncertain"}
                continue
            score, coverage, box, mask = best
            x, y, width, height = cv2.boundingRect(mask)
            moments = cv2.moments(mask)
            center = [round(moments[k] / moments["m00"] / size, 4)
                      for k, size in zip(("m10", "m01"), (mask.shape[1], mask.shape[0]))]
            ok, data = cv2.imencode(".png", mask * 255)
            if not ok:
                raise ValueError("SAM 2 蒙版编码失败")
            data.tofile(job["output"])
            yield dict(status="ok", device=device, prompt_box=box, score=round(score, 4),
                       bbox=[x, y, x + width, y + height], center=center, coverage=round(coverage, 5))


def propagate(checkpoint, jobs):
    """Use one video model, but an independent memory bank and mask seed per shot."""
    import torch
    from sam2.build_sam import build_sam2_video_predictor

    cuda = torch.cuda.is_available() and torch.cuda.mem_get_info()[0] > 3 * 1024**3
    device = "cuda" if cuda else "cpu"
    torch.set_num_threads(min(6, torch.get_num_threads()))
    with torch.inference_mode():
        predictor = build_sam2_video_predictor(
            "configs/sam2.1/sam2.1_hiera_s.yaml", str(checkpoint),
            device=device, apply_postprocessing=False)
        for job in jobs:
            state = predictor.init_state(job["directory"], offload_video_to_cpu=True,
                                         offload_state_to_cpu=True)
            seed = job["seed"]
            mask = read_image(job["mask"])[:, :, 0] > 127
            predictor.add_new_mask(state, frame_idx=seed, obj_id=1, mask=mask)
            saved = set()
            for reverse in ([False, True] if seed else [False]):
                for index, ids, logits in predictor.propagate_in_video(
                        state, start_frame_idx=seed, reverse=reverse):
                    if index in saved:
                        continue
                    tracked = (logits[ids.index(1), 0] > 0).cpu().numpy().astype(np.uint8)
                    ok, encoded = cv2.imencode(".png", tracked * 255)
                    if not ok:
                        raise ValueError("跟踪蒙版编码失败")
                    encoded.tofile(str(Path(job["output"]) / f"{index:04d}.png"))
                    saved.add(index)
            if saved != set(range(job["count"])):
                raise ValueError("SAM 2 未返回全部采样帧")
            predictor.reset_state(state)
            del state
            yield {"device": device}


if __name__ == "__main__":
    mode, model_path, request, response = sys.argv[1:]
    os.environ["PADDLE_PDX_CACHE_HOME"] = str(Path(request).parent / "cache")
    jobs = json.loads(Path(request).read_text(encoding="utf-8"))
    run = {"ocr": recognize, "sam2": segment, "track": propagate}[mode]
    result = list(run(Path(model_path), jobs))
    Path(response).write_text(json.dumps(result, ensure_ascii=False, allow_nan=False), encoding="utf-8")
