"""Run with the Python interpreter that has rea-video installed."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote

import cv2
import numpy as np
from PIL import Image


def make_two_shots(path: Path) -> None:
    subprocess.run([
        "ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "color=red:s=400x240:r=10:d=1",
        "-f", "lavfi", "-i", "color=blue:s=400x240:r=10:d=1",
        "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0", "-c:v", "mpeg4", str(path),
    ], check=True)


class ShotFramesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="镜头 检查 ")
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.video = cls.root / "红色 蓝色.mp4"
        make_two_shots(cls.video)

    def run_export(self, ranges=None, *, env=None, video=None, error=None, descriptions=None):
        out = self.root / ("报告 " + self._testMethodName)
        cmd = [sys.executable, "-m", "rea_video", "shot-frames", str(video or self.video), "-o", str(out)]
        if descriptions:
            cmd.extend(["--descriptions", str(descriptions)])
        if ranges is not None:
            config = self.root / "镜头 区间.json"
            config.write_text(json.dumps(ranges), encoding="utf-8-sig")
            cmd.extend(["--ranges", str(config)])
        proc = subprocess.run(cmd, capture_output=True, encoding="utf-8", env=env)
        if error:
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn(error, proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)
            self.assertFalse((out / "shots.json").exists())
            self.assertFalse((out / "shots.md").exists())
            return
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads((out / "shots.json").read_text(encoding="utf-8"))
        md = (out / "shots.md").read_text(encoding="utf-8")
        self.assertEqual(data["prompt_template"], "local-zh-v3")
        for heading in ("手动描述", "文生视频提示词", "图生视频提示词"):
            self.assertEqual(md.count("#### " + heading), len(data["shots"]))
        for shot in data["shots"]:
            self.assertEqual(set(shot["description"]), {"subject", "scene", "action", "material", "style"})
            self.assertNotEqual(shot["text_to_video_prompt"], shot["image_to_video_prompt"])
            self.assertNotRegex(shot["text_to_video_prompt"], "首帧|中间帧|尾帧|参考帧")
            self.assertIn("首帧", shot["image_to_video_prompt"])
            for key in ("prompt", "negative_prompt", "text_to_video_prompt", "image_to_video_prompt"):
                self.assertTrue(shot[key].strip())
                self.assertIn("> " + shot[key], md)
                self.assertNotIn("None", shot[key])
                self.assertNotIn(data["source"]["filename"], shot[key])
        return out, data

    def test_auto_two_shots(self):
        out, data = self.check_two_shots(None)
        self.assertEqual(data["mode"], "auto")
        self.assertEqual([s["transition_in"] for s in data["shots"]], ["start", "cut"])
        self.assertIn("硬切", (out / "shots.md").read_text(encoding="utf-8"))

    def test_desktop_input_and_mode(self):
        from rea_video.desktop_job import source, mode
        self.assertEqual(source(f'"{self.video}"'), self.video.resolve())
        url = "https://example.invalid/v?id=23&key=a"
        self.assertEqual(source(f"复制此分享文字 {url}，查看视频"), url)
        self.assertEqual(source(f"复制打开抖音，看看【示例作品】 [{url}]({url})\u00a0分享口令"), url)
        for invalid in ("", "ftp://example.invalid/path", "https://me:secret@host/v", f"{url} {url}"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                source(invalid)
        self.assertEqual(mode({}), "基础分析")
        self.assertEqual(mode(dict(vision=True, ocr=True)), "视觉描述")
        self.assertEqual(mode(dict(vision=True, ocr=True, sam=True)), "完整增强")

    def test_desktop_prompt_file_and_no_overwrite(self):
        from rea_video.desktop_job import generate
        out = self.root / "窗口 成品"
        with redirect_stdout(io.StringIO()):
            first = generate(str(self.video), out, {})
            file = Path(first["file"])
            self.assertEqual(first["count"], 2)
            text = file.read_text(encoding="utf-8-sig")
            for kind in ("图生视频", "文生视频", "负面提示词"):
                self.assertEqual(text.count(f"【{kind}】"), 2)
            self.assertTrue((file.parent / "逐镜头" / "prompts.md").is_file())
            self.assertTrue((file.parent / "分析报告" / "shots.json").is_file())
            file.write_text("人工修改", encoding="utf-8")
            other = generate(str(self.video), out, {})
            self.assertNotEqual(other["file"], first["file"])
            self.assertEqual(file.read_text(encoding="utf-8"), "人工修改")

    def test_desktop_link_cleanup_and_privacy(self):
        from rea_video.desktop_job import generate
        out = self.root / "链接 成品"
        url = "https://example.invalid/video?token=private-test"

        def fetch(link, progress):
            self.assertEqual(link, url)
            return self.video.read_bytes(), None

        with redirect_stdout(io.StringIO()), patch("rea_video.web_video.read_page", side_effect=fetch):
            row = generate(url, out, {"links": True})
        self.assertTrue(Path(row["file"]).is_file())
        self.assertTrue(row["text_only"])
        self.assertEqual(row["count"], 2)
        self.assertEqual([p for p in out.rglob("*") if p.is_file()], [Path(row["file"])])
        text = Path(row["file"]).read_text(encoding="utf-8-sig")
        self.assertIn("00:00.900", text)
        self.assertIn("00:01.900", text)
        self.assertNotIn("127.0.0.1", text)
        for kind in ("图生视频", "文生视频", "负面提示词"):
            self.assertEqual(text.count(f"【{kind}】"), 2)
        self.assertFalse(list(out.rglob("*.mp4")))
        self.assertFalse(any(b"private-test" in p.read_bytes() for p in out.rglob("*") if p.is_file()))
        with redirect_stdout(io.StringIO()), patch("rea_video.web_video.read_page", side_effect=ValueError):
            with self.assertRaises(ValueError):
                generate(url, out, {"links": True})
        self.assertEqual(list(out.iterdir()), [Path(row["file"]).parent])

    def test_desktop_memory_limit_and_short_read(self):
        from rea_video.web_video import _read, LinkError
        for length in (None, "12", "5"):
            response = io.BytesIO(b"abcd")
            response.headers = {"Content-Length": length}
            with patch("rea_video.web_video.MAX_VIDEO", 3 if length != "5" else 6):
                with self.assertRaises(LinkError):
                    _read(response, bytearray())

    def test_desktop_public_share_page(self):
        try:
            from yt_dlp import YoutubeDL
        except ImportError:
            self.skipTest("optional desktop dependencies")
        from rea_video.web_video import read_page
        link = "https://v.douyin.com/fixture/"
        video = "https://media.invalid/signed?key=private-test"
        item = {"aweme_id": "1234", "video": {"play_addr": {"url_list": [video]}}}
        state = {"loaderData": {"page": {"videoInfoRes": {"item_list": [item]}}}}
        page = "window._ROUTER_DATA = " + json.dumps(state) + ";</script>"
        body = self.video.read_bytes()
        requests = []

        def serve(request, **kwargs):
            requests.append(request.url if hasattr(request, "url") else request.full_url)
            response = io.BytesIO([b"", page.encode(), body][len(requests)-1])
            response.status = 206
            response.headers = {"Content-Range": f"bytes 0-{len(body)-1}/{len(body)}"}
            response.url = "https://www.douyin.com/video/1234"
            return response

        with patch.object(YoutubeDL, "urlopen", side_effect=serve), \
                patch("rea_video.web_video.urlopen", side_effect=serve):
            self.assertEqual(read_page(link, lambda text: None)[0], body)
        self.assertEqual(requests, [link, "https://www.iesdouyin.com/share/video/1234/", video])

    def test_desktop_inconsistent_player_range(self):
        from rea_video.web_video import _player_bytes, LinkError
        response = io.BytesIO(b"abc")
        response.status = 206
        response.headers = {"Content-Range": "bytes 1-3/4"}
        with patch("rea_video.web_video.urlopen", return_value=response), self.assertRaises(LinkError):
            _player_bytes(dict(url="https://media.invalid/movie", http_headers={}), lambda s: None)

    def test_desktop_retries_after_partial_response(self):
        from unittest.mock import MagicMock
        from rea_video.web_video import _player_bytes
        interrupted = MagicMock()
        interrupted.__enter__.return_value = interrupted
        interrupted.status = 200
        interrupted.headers = {}
        interrupted.read.side_effect = [b"abc", TimeoutError()]
        complete = io.BytesIO(b"abcdef")
        complete.status = 200
        complete.headers = {"Content-Length": "6"}
        with patch("rea_video.web_video.urlopen", side_effect=[interrupted, complete]):
            data = _player_bytes(dict(url="https://media.invalid/demo", http_headers={}), lambda s: None)
        self.assertEqual(data, b"abcdef")

    def test_desktop_share_end_card_requires_time_and_text(self):
        from rea_video.web_video import DouyinShare
        for duration, caption, expected in ((12, "抖音搜索", 1), (15, "抖音搜索", 2), (12, "片尾", 2)):
            with self.subTest(duration=duration, caption=caption):
                shots = [
                    {"start": 0, "end": 12, "screen_text": [{"text": text} for text in
                        ("夏日", "抖音号：测试", "Q 演示", "抖音")]},
                    {"start": 12, "end": 15, "screen_text": [{"text": caption}]},
                ]
                DouyinShare(duration, "演示").filter_prompts(shots)
                self.assertEqual(len(shots), expected)
                self.assertEqual(shots[0]["screen_text"], [{"text": "夏日"}])

    def test_desktop_embedded_public_video(self):
        import http.server
        import threading
        try:
            from yt_dlp import YoutubeDL
        except ImportError:
            self.skipTest("optional desktop dependencies")
        from rea_video.web_video import read_page
        media = self.video.read_bytes()

        class Page(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path == "/watch":
                    kind, payload = "text/html", b'<html><video src="/demo.mp4"></video></html>'
                elif self.path == "/demo.mp4":
                    kind, payload = "video/mp4", media
                else:
                    return self.send_error(404)
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch.object(YoutubeDL, "download", side_effect=AssertionError("no disk downloader")):
                    for page in ("watch", "demo.mp4"):
                        url = f"http://127.0.0.1:{server.server_port}/{page}"
                        self.assertEqual(read_page(url, lambda text: None)[0], media)
            finally:
                server.shutdown()
                thread.join()

    def test_manual_two_shots(self):
        _, data = self.check_two_shots([{"start": 0, "end": 1}, {"start": 1, "end": 2}])
        self.assertEqual(data["mode"], "manual")
        self.assertNotIn("transition_in", data["shots"][1])

    def check_two_shots(self, ranges):
        before = hashlib.sha256(self.video.read_bytes()).digest()
        out, data = self.run_export(ranges)
        self.assertEqual(before, hashlib.sha256(self.video.read_bytes()).digest())
        md = (out / "shots.md").read_text(encoding="utf-8")
        self.assertEqual(len(data["shots"]), 2)
        self.assertEqual(md.count("[!["), 6)
        for label in ("构图", "运镜", "光影", "色彩"):
            self.assertEqual(md.count(f"| {label} |"), 2)
        for i, shot in enumerate(data["shots"]):
            self.assertEqual((shot["start"], shot["end"]), (i, i + 1))
            self.assertEqual((shot["start_frame"], shot["end_frame"]), (i * 10, (i + 1) * 10))
            analysis = shot["analysis"]
            self.assertEqual(analysis["sample_times"], [j / 10 for j in range(i * 10, (i + 1) * 10)])
            self.assertIsNone(analysis["composition"]["subject"])
            self.assertIsNone(analysis["camera"]["trajectory"])
            self.assertIsNone(analysis["lighting"]["focus"])
            self.assertAlmostEqual(analysis["lighting"]["mean_l"], (53, 32)[i], delta=2)
            color = analysis["color"]
            self.assertEqual(color["tone"], ("偏暖", "偏冷")[i])
            self.assertGreater(color["saturation"], 0.98)
            self.assertAlmostEqual(color["contrast"], 0, delta=0.01)
            dominant = color["palette"][0]
            self.assertEqual(shot["prompt_type"], "solid_color")
            self.assertIn(dominant["hex"], shot["prompt"])
            self.assertIn(("红色", "蓝色")[i], shot["prompt"])
            self.assertNotIn(("蓝色", "红色")[i], shot["prompt"])
            self.assertIn("保持静止", shot["prompt"])
            self.assertNotIn("机位", shot["prompt"])
            self.assertIn(dominant["hex"], md)
            self.assertEqual(dominant["share"], 1)
            self.assertIn(color["swatch"], md)
            with Image.open(out / color["swatch"]) as bar:
                r, g, b = bar.getpixel((5, 5))
                self.assertGreater(r - b if not i else b - r, 235)
            for role, offset in (("start", 0), ("middle", 5), ("end", 9)):
                frame = shot["frames"][role]
                t = frame["timestamp"]
                self.assertTrue(i <= t < i + 1)
                self.assertEqual(frame["frame_index"], 10 * i + offset)
                self.assertEqual(t, (10 * i + offset) / 10)
                self.assertEqual(t, float(frame["pts"] * Fraction(data["source"]["time_base"])))
                for key in ("image", "thumbnail"):
                    self.assertIn(f"({frame[key]})", md)
                    with Image.open(out / frame[key]) as image:
                        self.assertEqual(image.size, (400, 240) if key == "image" else (320, 192))
                        red, _, blue = image.convert("RGB").getpixel((50, 50))
                        self.assertGreater(red - blue if i == 0 else blue - red, 200)
        return out, data

    def test_manual_overrides_detected_cut(self):
        _, data = self.run_export([{"start": 0, "end": 2}])
        self.assertEqual(data["mode"], "manual")
        shot, = data["shots"]
        self.assertEqual((shot["start_frame"], shot["end_frame"]), (0, 20))
        self.assertEqual(len(shot["analysis"]["color"]["palette"]), 2)

    def test_horizontal_motion(self):
        # Move a crop across a textured plane, then retrace it. No real camera required.
        video = self.root / "左右 摇移.mp4"
        texture = np.random.default_rng(123).integers(20, 235, (60, 135, 3), dtype=np.uint8)
        plane = cv2.resize(texture, (540, 240), interpolation=cv2.INTER_NEAREST)
        positions = list(range(0, 120, 2))
        pixels = b"".join(plane[:, x:x + 400].tobytes() for x in positions + positions[::-1])
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "rawvideo", "-s", "400x240", "-pix_fmt", "bgr24",
            "-r", "30", "-i", "-", "-c:v", "mpeg4", "-q:v", "3", str(video),
        ], input=pixels, check=True)
        _, data = self.run_export([{"start": 0, "end": 2}, {"start": 2, "end": 4}], video=video)
        self.assertEqual([s["analysis"]["camera"]["trajectory"] for s in data["shots"]],
                         ["pan_right", "pan_left"])
        for shot, direction in zip(data["shots"], ("向右摇移", "向左摇移")):
            self.assertIn(direction, shot["prompt"])
            self.assertEqual(shot["frames"]["middle"]["timestamp"] - shot["start"], 1)
            self.assertIn("第 1 秒", shot["prompt"])
            self.assertEqual(shot["prompt_type"], "reference")

    def test_off_center_light_and_shadow(self):
        video = self.root / "偏左 灰阶.mp4"
        gray = np.full((240, 400), 123, dtype=np.uint8)
        rng = np.random.default_rng(123)
        gray[45:195, 30:100] = rng.integers(165, 235, (150, 70), dtype=np.uint8)
        gray[45:195, 100:170] = rng.integers(25, 95, (150, 70), dtype=np.uint8)
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "rawvideo", "-s", "400x240", "-pix_fmt", "gray",
            "-r", "10", "-i", "-", "-c:v", "mpeg4", "-q:v", "2", str(video),
        ], input=gray.tobytes() * 10, check=True)
        _, data = self.run_export(video=video)
        shot, = data["shots"]
        a = shot["analysis"]
        self.assertEqual(a["composition"]["position"], "偏左")
        self.assertAlmostEqual(a["composition"]["center_x"], 0.25, delta=0.04)
        self.assertEqual(a["lighting"]["focus"]["balance"], "左侧较亮")
        self.assertGreater(a["lighting"]["focus"]["ratio"], 3)
        self.assertEqual(a["camera"]["trajectory"], "static")
        self.assertEqual(a["color"]["tone"], "近灰阶")
        for expected in ("偏左", "左侧亮、右侧暗", "机位稳定", "近灰阶"):
            self.assertIn(expected, shot["prompt"])

    def test_refresh_without_video_images_or_ffmpeg(self):
        _, data = self.run_export()
        # Simulate a third-milestone JSON with no generated prompt fields.
        data.pop("prompt_template")
        for shot in data["shots"]:
            for key in ("prompt", "negative_prompt", "prompt_type", "description",
                        "text_to_video_prompt", "image_to_video_prompt"):
                shot.pop(key)
        data["custom"] = "保留自定义字段"
        report = self.root / "仅用 JSON" / "shots.json"
        report.parent.mkdir()
        report.write_text(json.dumps(data), encoding="utf-8-sig")
        cmd = [sys.executable, "-m", "rea_video", "shot-prompts", str(report)]
        env = {**os.environ, "PATH": str(report.parent)}
        subprocess.run(cmd, env=env, capture_output=True, check=True)
        original = report.read_bytes(), report.with_suffix(".md").read_bytes()
        regenerated = json.loads(original[0])
        self.assertEqual(regenerated["custom"], data["custom"])
        for old, new in zip(data["shots"], regenerated["shots"]):
            self.assertEqual(old, {k: new[k] for k in old})
            self.assertIn(new["prompt"], original[1].decode("utf-8"))
        subprocess.run(cmd, env=env, capture_output=True, check=True)
        self.assertEqual(original, (report.read_bytes(), report.with_suffix(".md").read_bytes()))

    def test_edit_descriptions_and_rerun(self):
        out, old = self.run_export()
        path = out / "descriptions.json"
        template = json.loads(path.read_text(encoding="utf-8"))
        one, two = template["shots"]
        self.assertEqual((two["start_frame"], two["end_frame"]), (10, 20))
        fields = dict(subject="红纸", scene="浅色桌面", action="纸角翻起", material="洒金纸", style="剪纸动画")
        one.update(fields)
        two["subject"] = "蓝色天空"
        template["shots"].reverse()
        path.write_text(json.dumps(template, ensure_ascii=False), encoding="utf-8-sig")
        saved = path.read_bytes()
        cmd = [sys.executable, "-m", "rea_video", "shot-prompts", str(out / "shots.json")]
        subprocess.run(cmd, capture_output=True, check=True, env={**os.environ, "PATH": str(self.root)})
        refreshed = json.loads((out / "shots.json").read_text(encoding="utf-8"))
        a, b = refreshed["shots"]
        self.assertEqual(a["description"], fields)
        self.assertEqual(a["analysis"], old["shots"][0]["analysis"])
        for key in ("text_to_video_prompt", "image_to_video_prompt"):
            for value in fields.values():
                self.assertIn(value, a[key])
                self.assertNotIn(value, b[key])
            self.assertIn("蓝色天空", b[key])
            self.assertNotIn("蓝色天空", a[key])
            self.assertNotIn("保持静止", a[key])
        _, repeated = self.run_export()
        self.assertEqual(repeated, refreshed)
        self.assertEqual(path.read_bytes(), saved)

    def test_custom_descriptions_manual(self):
        path = self.root / "自定义 镜头描述.json"
        path.write_text(json.dumps({"shots": [{"id": 2, "action": "纸船驶向右方"}]}), encoding="utf-8")
        out, data = self.run_export([{"start": 0, "end": 1}, {"start": 1, "end": 2}], descriptions=path)
        self.assertNotIn("纸船", data["shots"][0]["text_to_video_prompt"])
        self.assertIn("纸船驶向右方", data["shots"][1]["image_to_video_prompt"])
        self.assertFalse((out / "descriptions.json").exists())

    def test_invalid_descriptions_preserve_reports(self):
        out, _ = self.run_export()
        report = out / "shots.json"
        original = report.read_bytes(), (out / "shots.md").read_bytes()
        path = self.root / "错位 描述.json"
        cmd = [sys.executable, "-m", "rea_video", "shot-prompts", str(report), "--descriptions", str(path)]
        for data, message in [
            ({"source": "另一条.mp4", "shots": []}, "不匹配"),
            ({"shots": [{"id": 1, "end_frame": 9}]}, "帧区间"),
            ({"shots": [{"id": 1}, {"id": 1}]}, "重复"),
            ({"shots": [{"id": 3}]}, "不存在"),
            ({"shots": [{"id": 1, "style": 5}]}, "字符串"),
            ({"shots": [{"id": 1, "subjec": "拼错"}]}, "subjec"),
        ]:
            with self.subTest(message=message):
                path.write_text(json.dumps(data), encoding="utf-8")
                result = subprocess.run(cmd, capture_output=True, encoding="utf-8")
                self.assertEqual(result.returncode, 2)
                self.assertIn(message, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(original, (report.read_bytes(), (out / "shots.md").read_bytes()))

    def test_invalid_analysis_leaves_reports_intact(self):
        out, data = self.run_export()
        del data["shots"][1]["analysis"]["lighting"]
        report = out / "shots.json"
        report.write_text(json.dumps(data), encoding="utf-8")
        before = report.read_bytes(), (out / "shots.md").read_bytes()
        proc = subprocess.run([sys.executable, "-m", "rea_video", "shot-prompts", str(report)],
                              capture_output=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("镜头 2", proc.stderr)
        self.assertIn("lighting", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertEqual(before, (report.read_bytes(), (out / "shots.md").read_bytes()))

    def test_auto_cut_between_milliseconds(self):
        video = self.root / "三十分之一秒.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "color=red:r=30:d=1",
            "-vf", "drawbox=c=blue:t=fill:enable='gte(n,17)'", "-c:v", "mpeg4", str(video),
        ], check=True)
        _, data = self.run_export(video=video)
        a, b = data["shots"]
        self.assertEqual((a["end"], b["start"]), (17 / 30, 17 / 30))
        self.assertEqual(a["frames"]["end"]["frame_index"], 16)
        self.assertEqual(b["frames"]["start"]["frame_index"], 17)

    def test_auto_uses_same_stream_as_extraction(self):
        video = self.root / "双流 视频.mp4"
        # FFmpeg would normally prefer the larger, static second stream.
        subprocess.run([
            "ffmpeg", "-v", "error", "-nostdin", "-i", str(self.video), "-f", "lavfi",
            "-i", "color=yellow:s=640x360:r=10:d=2", "-map", "0:v", "-map", "1:v",
            "-c:v", "mpeg4", "-disposition:v:0", "0", "-disposition:v:1", "default", str(video),
        ], check=True)
        _, data = self.run_export(video=video)
        self.assertEqual([s["start_frame"] for s in data["shots"]], [0, 10])
        self.assertEqual([s["analysis"]["color"]["tone"] for s in data["shots"]], ["偏暖", "偏冷"])

    def test_irregular_pts_and_nonzero_origin(self):
        video = self.root / "非均匀 帧间隔.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "testsrc2=r=10:d=1",
            "-vf", "select='eq(n,0)+eq(n,2)+eq(n,4)+eq(n,9)',setpts=PTS+2/TB",
            "-fps_mode", "passthrough", "-c:v", "mpeg4", str(video),
        ], check=True)
        _, data = self.run_export(video=video)
        self.assertEqual(data["source"]["frame_count"], 4)
        self.assertGreater(data["source"]["first_pts"], 0)
        frames = data["shots"][0]["frames"]
        self.assertEqual([f["timestamp"] for f in frames.values()], [0, 0.4, 0.9])
        self.assertEqual(data["shots"][0]["analysis"]["sample_times"], [0, 0.2, 0.4, 0.9])

    def test_subframe_boundaries(self):
        _, data = self.run_export([{"start": 0.01, "end": 0.99}, {"start": 0.99, "end": 1.01}])
        self.assertEqual([[f["timestamp"] for f in s["frames"].values()] for s in data["shots"]],
                         [[0.1, 0.5, 0.9], [1, 1, 1]])
        self.assertEqual(data["shots"][1]["analysis"]["sample_times"], [1])
        self.assertIn("仅有一帧", data["shots"][1]["analysis"]["camera"]["summary"])

    def test_bad_ranges(self):
        for start, end in ((-1, 1), (1, 1), (1, 0), (0, 2.01)):
            with self.subTest(start=start, end=end):
                self.run_export([{"start": start, "end": end}], error="镜头 1 时间段")
        self.run_export([], error="非空")
        self.run_export([{"start": False, "end": 1}], error="有限数字")
        self.run_export([{"start": 0.01, "end": 0.05}], error="没有视频帧")
        self.run_export([{"start": 0, "end": 1}, {"start": 0.8, "end": 2}], error="镜头 2 与前一镜头重叠")

    def test_missing_ffmpeg(self):
        self.run_export(env={**os.environ, "PATH": str(self.root)}, error="ffmpeg not found on PATH")

    def test_local_vision_fill_override_and_refresh(self):
        from rea_video.shot_frames import refresh_prompts
        from rea_video.shot_descriptions import FIELDS
        out, _ = self.run_export()
        path = out / "descriptions.json"
        report = out / "shots.json"
        custom = out / "外部 覆盖.json"
        custom.write_text(json.dumps({"shots": [{"id": 1, "style": "手写风格"}]}), encoding="utf-8")
        original = custom.read_bytes()
        data = json.loads(path.read_text(encoding="utf-8"))
        data["shots"][0]["subject"] = "手填主体"
        path.write_text(json.dumps(data), encoding="utf-8")
        with patch("rea_video.shot_vision._infer", return_value={k: "自动" + v for k, v in FIELDS.items()}) as model:
            refresh_prompts(report, custom, auto_describe=True)
            self.assertEqual(model.call_count, 2)
            self.assertEqual(len(model.call_args.args[0]), 3)
            self.assertEqual(custom.read_bytes(), original)
            rows = json.loads(path.read_text(encoding="utf-8"))["shots"]
            self.assertEqual(rows[0]["subject"], "手填主体")
            self.assertEqual(rows[0]["style"], "手写风格")
            self.assertEqual(rows[0]["action"], "自动动作")
            self.assertEqual(rows[1]["style"], "自动风格")
            path.write_text(path.read_text(encoding="utf-8").replace("自动动作", "人工动作"), encoding="utf-8")
            refresh_prompts(report, auto_describe=True)
            refresh_prompts(report)
            self.assertEqual(model.call_count, 2)
            for shot in json.loads(report.read_text(encoding="utf-8"))["shots"]:
                for key in ("text_to_video_prompt", "image_to_video_prompt"):
                    self.assertIn("人工动作", shot[key])

    def test_uniform_drafts_exclude_model_diagnostics(self):
        from rea_video.shot_frames import refresh_prompts
        out, _ = self.run_export()
        desc = out / "descriptions.json"
        desc.write_text(json.dumps({"shots": [{"id": 1, "scene": "人工场景", "action": "人工动作"}]}),
                        encoding="utf-8")
        prediction = dict(subject="主体", scene="无可靠分割主体", action="三帧画面完全一致",
                          material="无纹理", style="纯色")
        with patch("rea_video.shot_vision._infer", side_effect=lambda *args: prediction.copy()):
            refresh_prompts(out / "shots.json", auto_describe=True)
        first, second = json.loads(desc.read_bytes())["shots"]
        self.assertEqual((first["scene"], first["action"]), ("人工场景", "人工动作"))
        self.assertEqual((second["scene"], second["action"]), ("单一色面，无独立前景", "保持静止"))

    def test_local_vision_failed_response_keeps_reports(self):
        from rea_video.shot_frames import refresh_prompts
        from rea_video.media import MediaError
        out, _ = self.run_export()
        report = out / "shots.json"
        before = {p: p.read_bytes() for p in (report, out / "shots.md", out / "descriptions.json")}
        with patch("rea_video.shot_vision.http.client.HTTPConnection") as client:
            response = client.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"done":true,"message":{"content":"{}"}}'
            with self.assertRaisesRegex(MediaError, "模型输出无效"):
                refresh_prompts(report, auto_describe=True)
            client.assert_called_once_with("127.0.0.1", 11434, timeout=300)
            response.status = 307
            with self.assertRaisesRegex(MediaError, "HTTP 307"):
                refresh_prompts(report, auto_describe=True)
            client.return_value.request.side_effect = ConnectionRefusedError()
            with self.assertRaisesRegex(MediaError, "本地 Ollama"):
                refresh_prompts(report, auto_describe=True)
            for p, content in before.items():
                self.assertEqual(p.read_bytes(), content)
            (out / "frames" / "shot_001_start.jpg").unlink()
            with self.assertRaisesRegex(MediaError, "缺少本地图片"):
                refresh_prompts(report, auto_describe=True)

    def test_enhance_evidence_and_text_correction(self):
        from rea_video.shot_frames import refresh_prompts
        from rea_video.shot_descriptions import FIELDS
        out, _ = self.run_export()
        report = out / "shots.json"
        desc = out / "descriptions.json"
        data = json.loads(desc.read_bytes())
        before = [s["analysis"] for s in json.loads(report.read_bytes())["shots"]]
        data["shots"][0]["subject"] = "人工主体"
        desc.write_text(json.dumps(data), encoding="utf-8")

        def batch(mode, jobs, work):
            if mode == "ocr":
                return [[{"text": "招牌", "confidence": .99, "box": [[1, 1], [25, 1], [25, 5], [1, 5]]},
                         {"text": "误读", "confidence": .74, "box": [[0, 0], [40, 0], [40, 25], [0, 25]]}]
                        for _ in jobs]
            # The initial silhouette is usable only when a real foreground survives tracking.
            mask = Image.new("L", (400, 240))
            mask.paste(255, (100, 84, 300, 204))
            if mode == "track":
                for job in jobs:
                    for i in range(job["count"]):
                        mask.save(Path(job["output"]) / f"{i:04d}.png")
                return [dict(device="cpu") for _ in jobs]
            for job in jobs:
                mask.save(job["output"])
            return [dict(status="ok", center=[.5, .6], coverage=.25, score=.9) for _ in jobs]

        with patch("rea_video.shot_tracking.background_transform", return_value=(np.eye(2, 3), 30)), \
                patch("rea_video.shot_evidence._batch", side_effect=batch) as worker, \
                patch("rea_video.shot_vision._infer", return_value={k: v for k, v in FIELDS.items()}) as model:
            refresh_prompts(report, enhance=True)
            self.assertEqual([call.args[0] for call in worker.call_args_list], ["ocr", "sam2", "track"])
            self.assertEqual(model.call_count, 2)
            self.assertEqual(before, [s["analysis"] for s in json.loads(report.read_bytes())["shots"]])
            self.assertIn("SAM 2 跟踪", model.call_args.args[2])
            self.assertIn("结尾独立分割", model.call_args.args[2])
            self.assertIn("招牌", model.call_args.args[2])
            self.assertNotIn("误读", model.call_args.args[2])
            md = report.with_suffix(".md").read_text(encoding="utf-8")
            for expected in ("已入选 screen_text", "未达阈值", "无法确定准确起止", "人工填写或修改", "自动模型草稿"):
                self.assertIn(expected, md)
            self.assertIn("25%", model.call_args.args[2])
            shot = json.loads(report.read_bytes())["shots"][0]
            self.assertEqual(shot["description"]["subject"], "人工主体")
            self.assertTrue((out / shot["frames"]["start"]["segmentation"]["mask"]).is_file())
            for key in ("image_to_video_prompt", "text_to_video_prompt"):
                self.assertIn("招牌", shot[key])
                self.assertIn("25%", shot[key])
                self.assertNotIn("误读", shot[key])
            updated = json.loads(desc.read_bytes())
            updated["shots"][0]["text_override"] = "修正版"
            updated["shots"][1]["text_override"] = ""
            desc.write_text(json.dumps(updated), encoding="utf-8")
            refresh_prompts(report)
            self.assertEqual([call.args[0] for call in worker.call_args_list], ["ocr", "sam2", "track"])
            self.assertEqual(model.call_count, 2)
            first, second = json.loads(report.read_bytes())["shots"]
            for key in ("image_to_video_prompt", "text_to_video_prompt"):
                self.assertIn("修正版", first[key])
                self.assertNotIn("招牌", first[key])
                self.assertNotIn("招牌", second[key])

    def test_enhance_missing_install_preserves_files(self):
        from rea_video.media import MediaError
        from rea_video.shot_frames import refresh_prompts
        out, _ = self.run_export()
        before = {p: p.read_bytes() for p in out.rglob("*") if p.is_file()}
        with patch.dict(os.environ, REA_LOCAL_AI_HOME=str(out / "不存在")):
            with self.assertRaisesRegex(MediaError, "PaddleOCR 缺少本地文件"):
                refresh_prompts(out / "shots.json", enhance=True)
        self.assertEqual(before, {p: p.read_bytes() for p in out.rglob("*") if p.is_file()})

    def test_ocr_repeated_frame_not_independent_evidence(self):
        from rea_video.shot_evidence import _select_text
        candidate = {"text": "小字", "confidence": .99, "box": [[1, 1], [8, 1], [8, 5], [1, 5]]}
        shot = {"frames": {role: {"ocr": [candidate], "frame_index": 1}
                           for role in ("start", "middle", "end")}}
        self.assertEqual(_select_text(shot, 96000), [])
        shot["frames"]["end"]["frame_index"] = 2
        self.assertEqual(_select_text(shot, 96000)[0]["text"], "小字")


class TrackingTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="本地 跟踪 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_motion_ground_truth(self):
        """Feed known masks to the real optical flow and compensation code."""
        from rea_video.shot_tracking import _points, summarize
        from rea_video.shot_prompts import _tracked_motion
        bg = np.random.default_rng(17).integers(20, 200, (240, 416), dtype=np.uint8)
        bg = cv2.GaussianBlur(bg, (5, 5), 1)
        for kind, pan, move, growth in (("subject", 0, 8, 1), ("camera", 5, 0, 0),
                                        ("both", 5, 8, 1), ("static", 0, 0, 0)):
            with self.subTest(kind=kind):
                samples = []
                for i in range(9):
                    image = bg[:, i*pan:i*pan + 320].copy()
                    mask = np.zeros_like(image)
                    cv2.circle(mask, (120 + (move - pan)*i, 120), 25 + growth*i, 255, -1)
                    image[mask > 0] = 245
                    name = f"{i:04d}.jpg"
                    Image.fromarray(image).save(self.root / name, quality=96)
                    Image.fromarray(mask).save(self.root / f"{i:04d}.png")
                    samples.append(dict(image=name, frame_index=i, timestamp=i/6, pts=i))
                points = list(_points({"output": str(self.root)}, samples, self.root))
                t = summarize(points, (320, 240))
                self.assertEqual(t["separation"], kind, t)
                self.assertAlmostEqual(t["relative_delta"][0], move*8/320, delta=.012)
                self.assertAlmostEqual(t["background_delta"][0], -pan*8/320, delta=.012)
                self.assertAlmostEqual(t["relative_area_ratio"], ((25+8*growth)/25)**2, delta=.05)
                phrase, _ = _tracked_motion({"trajectory": "pan_right"}, t)
                self.assertEqual("向右摇移" in phrase, bool(pan))
                self.assertEqual("向右移动" in phrase, bool(move))
                self.assertEqual("面积增大" in phrase, bool(growth))

    def test_sampling_and_unknown_motion(self):
        from rea_video.shot_tracking import sample_indices, summarize
        from rea_video.shot_prompts import _motion, _tracked_motion
        times = [i / 30 for i in range(4000)]
        shot = dict(start_frame=4, end_frame=3784,
                    frames={k: {"frame_index": k} for k in (4, 1894, 3783)})
        indices = sample_indices(shot, times)
        self.assertEqual(indices, sorted(set(indices)))
        self.assertTrue({4, 1894, 3783} <= set(indices))
        self.assertLessEqual(len(indices), 94)
        self.assertTrue(all(4 <= n < 3784 for n in indices))
        points = [dict(status="ok", center=[.2, .5], coverage=.1, timestamp=0),
                  dict(status="ok", center=[.3, .5], coverage=.2, timestamp=.2)]
        camera = {"trajectory": "pull_out"}
        for extra in ([], [{"status": "lost"}]):
            track = summarize(points + extra, (320, 240))
            self.assertEqual(track["separation"], "unknown")
            self.assertEqual(_tracked_motion(camera, track)[0], _motion(camera))
        self.assertEqual(_tracked_motion(camera, {})[0], _motion(camera))

    def test_camera_zoom_and_geometric_caption(self):
        from rea_video.shot_tracking import summarize
        from rea_video.shot_vision import _ground_action
        points = [dict(status="ok", center=[.5, .5], coverage=.1)]
        for i in (1, 2):
            points.append(dict(status="ok", center=[.5, .5], coverage=.1*1.05**(2*i),
                               background={"matrix": [[1.05, 0, -8], [0, 1.05, -6]]},
                               relative_delta=[0., 0.], relative_area_ratio=1.))
        t = summarize(points, (320, 240))
        self.assertEqual(t["separation"], "camera")
        self.assertEqual(t["camera"], "push_in")
        self.assertAlmostEqual(t["relative_area_ratio"], 1.)
        self.assertIn("相对位置", _ground_action("主体位置未变", t))
        self.assertEqual("人物抬手", _ground_action("人物抬手", t))
        self.assertEqual("主体位置未变", _ground_action("主体位置未变", {}))

    def test_uniform_and_missing_seed(self):
        from rea_video.shot_tracking import track_shots
        from rea_video.shot_evidence import guidance
        for status, expected in (("uniform", "uniform"), ("uncertain", "no_seed")):
            shot = {"frames": {k: {"segmentation": {"status": status}}
                               for k in ("start", "middle", "end")}}
            with patch("rea_video.shot_evidence._batch") as batch:
                track_shots({"shots": [shot]}, self.root, self.root)
                batch.assert_not_called()
            self.assertEqual(shot["tracking"]["status"], expected)
            self.assertEqual(shot["tracking"]["samples"], [])
            self.assertIn("unknown", guidance(shot))

    def _report(self):
        from rea_video.shot_frames import export_shots
        source = self.root / "红 蓝.mp4"
        make_two_shots(source)
        folder = self.root / "报告"
        export_shots(source, None, folder)
        return folder, folder / "shots.json"

    def test_missing_sam_leaves_old_report(self):
        from rea_video.media import MediaError
        from rea_video.shot_frames import refresh_prompts
        from rea_video.shot_evidence import _batch
        folder, report = self._report()
        before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}

        def no_sam(mode, jobs, work):
            return [[] for _ in jobs] if mode == "ocr" else _batch(mode, jobs, work)

        with patch.dict(os.environ, REA_LOCAL_AI_HOME=str(self.root / "不存在")), \
                patch("rea_video.shot_evidence._batch", side_effect=no_sam):
            with self.assertRaisesRegex(MediaError, "SAM 2 缺少本地文件"):
                refresh_prompts(report, enhance=True)
        self.assertEqual(before, {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()})

    def test_partial_track_cache_falls_back_without_duplicate_samples(self):
        from rea_video.shot_tracking import _saved_samples
        folder, report = self._report()
        shot = json.loads(report.read_bytes())["shots"][0]
        prior = [dict(shot["frames"][k]) for k in ("start", "middle", "end")]
        shot["tracking"] = {"samples": prior}
        work = self.root / "新结果"
        rel = Path("tracks/shot_001/frames")
        (work / rel).mkdir(parents=True)
        (folder / rel).mkdir(parents=True)
        shutil.copyfile(folder / prior[0]["image"], folder / rel / "0000.jpg")
        rows, origin = _saved_samples(shot, folder, work / rel, work)
        self.assertEqual(origin, "keyframes")
        self.assertEqual([row["frame_index"] for row in rows], [0, 5, 9])
        self.assertEqual(len(list((work / rel).glob("*.jpg"))), 3)

    def test_refresh_tracks_cleanup_and_old_report(self):
        from rea_video.shot_frames import refresh_prompts
        from rea_video.shot_descriptions import FIELDS
        folder, report = self._report()
        refresh_prompts(report)
        self.assertNotIn("tracking", json.loads(report.read_bytes())["shots"][0])
        keep = folder / "tracks" / "shot_001" / "笔记.txt"
        keep.parent.mkdir(parents=True)
        keep.write_text("keep")
        stale = [keep.parent / "0099.png", keep.parent / "frames" / "0099.jpg",
                 folder / "tracks/shot_009/trajectory.png", folder / "masks" / "shot_009_end.png"]
        for path in stale:
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"old")

        def batch(mode, jobs, work):
            if mode == "ocr":
                return [[] for _ in jobs]
            mask = np.zeros((240, 400), np.uint8)
            mask[80:150, 110:190] = 255
            if mode == "sam2":
                for job in jobs:
                    Image.fromarray(mask).save(job["output"])
                return [dict(status="ok", center=[.375, .48], coverage=.0583, score=.99) for _ in jobs]
            self.assertEqual(mode, "track")
            for job in jobs:
                self.assertEqual(job["seed"], 0)
                for i in range(job["count"]):
                    Image.fromarray(mask).save(Path(job["output"]) / f"{i:04d}.png")
            return [dict(device="cpu") for _ in jobs]

        with patch("rea_video.shot_evidence._batch", side_effect=batch), \
                patch("rea_video.shot_vision._infer", return_value=dict(FIELDS)) as model:
            refresh_prompts(report, enhance=True)
            self.assertIn("重心从", model.call_args.args[2])
            self.assertIn("占比从", model.call_args.args[2])
            self.assertEqual(model.call_count, 2)
            self.assertTrue(all(not p.exists() for p in stale))
            self.assertEqual(keep.read_text(), "keep")
            for shot in json.loads(report.read_bytes())["shots"]:
                track = shot["tracking"]
                self.assertEqual(track["sampling"], "keyframes")
                self.assertTrue((folder / track["plot"]).is_file())
                for row in track["samples"]:
                    self.assertTrue((folder / row["mask"]).is_file())
                    self.assertTrue((folder / row["image"]).is_file())
            self.assertIn("#### 主体跟踪", report.with_suffix(".md").read_text(encoding="utf-8"))
            refresh_prompts(report, enhance=True)
            self.assertEqual(model.call_count, 2)


class ShotOutputTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from rea_video.shot_frames import export_shots
        tmp = tempfile.TemporaryDirectory(prefix="成品包 测试 ")
        cls.addClassCleanup(tmp.cleanup)
        cls.base = Path(tmp.name)
        cls.fixture = cls.base / "离线样本"
        video = cls.base / "红色 蓝色.mp4"
        make_two_shots(video)
        export_shots(video, None, cls.fixture)
        video.unlink()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=self.base, prefix="校对 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "离线 报告"
        shutil.copytree(self.fixture, self.src)
        self.report = self.src / "shots.json"
        self.data = json.loads(self.report.read_bytes())
        self.package = self.root / "导出 成品"

    def cli(self, *args, code=0, offline=True):
        env = {**os.environ, "PYTHONUTF8": "1"}
        if offline:
            env["PATH"] = ""
        result = subprocess.run([sys.executable, "-m", "rea_video", *args], cwd=self.root,
                                env=env, encoding="utf-8", capture_output=True)
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        return result.stderr

    @staticmethod
    def tree(folder):
        return {p.relative_to(folder): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in folder.rglob("*") if p.is_file()}

    def check_links(self, folder):
        # Windows TEMP can use an 8.3 alias such as RUNNER~1. Compare canonical paths.
        folder = folder.resolve(strict=True)
        for md in folder.rglob("*.md"):
            for link in re.findall(r"\]\(([^)]+)\)", md.read_text(encoding="utf-8")):
                path = (md.parent / unquote(link)).resolve()
                self.assertTrue(path.is_relative_to(folder) and path.is_file(), f"{md} -> {link}")

    def test_link_check_resolves_package_root_and_rejects_escape(self):
        self.package.mkdir()
        nested = self.package / "nested"
        nested.mkdir()
        alias = nested / ".."
        page = self.package / "prompts.md"
        (nested / "frame.jpg").touch()
        page.write_text("[frame](nested/frame.jpg)", encoding="utf-8")
        self.check_links(alias)
        (self.root / "outside.jpg").touch()
        for bad in ("../outside.jpg", "nested/missing.jpg"):
            with self.subTest(link=bad), self.assertRaises(AssertionError):
                page.write_text(f"[frame]({bad})", encoding="utf-8")
                self.check_links(alias)

    def test_offline_package_and_reference_assets(self):
        self.assertFalse((self.base / self.data["source"]["filename"]).exists())
        shot = self.data["shots"][0]
        shot["custom"] = "旧字段"
        shot["image_to_video_prompt"] = "保留已有提示词，不重新生成"
        for name in ("masks/a.png", "tracks/a/trajectory.png", "tracks/a/0.png", "tracks/a/1.png"):
            asset = self.src / name
            asset.parent.mkdir(parents=True, exist_ok=True)
            Image.new("L", (10, 10), 192).save(asset)
        shot["frames"]["start"]["segmentation"] = {"mask": "masks/a.png"}
        shot["tracking"] = dict(status="partial", separation="unknown", summary="中断",
                                plot="tracks/a/trajectory.png", samples=[
                                    dict(frame_index=i, timestamp=i / 10, mask=f"tracks/a/{i}.png", status=state)
                                    for i, state in enumerate(("ok", "lost"))])
        self.report.write_text(json.dumps(self.data), encoding="utf-8-sig")
        before = self.tree(self.src)
        self.cli("shot-export", self.report, "-o", self.package, "--notes")
        self.assertEqual(before, self.tree(self.src))
        self.check_links(self.package)
        bundle = json.loads((self.package / "prompts.json").read_bytes())
        self.assertEqual(bundle["source"], self.data["source"])
        self.assertEqual(len(bundle["shots"]), 2)
        self.assertTrue((self.package / "notes.md").is_file())
        self.assertIn("运动结论不可靠", (self.package / "prompts.md").read_text(encoding="utf-8"))
        for key in ("masks/start.png", "trajectory.png", "masks/tracks/0000.png", "masks/tracks/lost/0001.png"):
            self.assertTrue((self.package / "shot_001" / key).is_file())
        for src, row in zip(self.data["shots"], bundle["shots"]):
            self.assertEqual(row["id"], src["id"])
            self.assertEqual(set(row["analysis"]), {"composition", "camera", "lighting", "color"})
            self.assertTrue((self.package / row["analysis_file"]).is_file())
            for role, frame in src["frames"].items():
                self.assertEqual(row["timestamps"][role], frame["timestamp"])
                for key in ("image", "thumbnail"):
                    self.assertEqual((self.package / row["frames"][role][key]).read_bytes(),
                                     (self.src / frame[key]).read_bytes())
            for key in ("text_to_video_prompt", "image_to_video_prompt", "negative_prompt"):
                self.assertEqual(src[key], row["prompts"][key])
                self.assertEqual(src[key], (self.package / row["prompt_files"][key]).read_text(encoding="utf-8"))

    def test_default_export_and_optional_files(self):
        report = self.report.rename(self.src / "带 空格.json")
        (self.src / "descriptions.json").unlink()
        (self.src / self.data["shots"][0]["frames"]["end"]["thumbnail"]).unlink()
        self.cli("shot-export", report)
        out = self.src / "带 空格-export"
        self.assertFalse((out / "notes.md").exists())
        self.assertFalse((self.src / "descriptions.json").exists())
        self.check_links(out)
        row = json.loads((out / "prompts.json").read_bytes())["shots"][0]
        self.assertIsNone(row["frames"]["end"]["thumbnail"])
        self.assertIn("缺少可选素材", " ".join(row["warnings"]))
        self.assertEqual(row["tracking"]["status"], "missing")
        self.assertFalse(row["is_auto_draft"])

    def test_invalid_input_and_output_are_isolated(self):
        from rea_video.media import MediaError
        from rea_video.shot_export import export_package
        before = self.tree(self.src)
        for target in (self.src, self.root, self.report, self.src / "frames", self.src / "masks" / "a"):
            with self.assertRaises(MediaError):
                export_package(self.report, target)
        self.assertEqual(before, self.tree(self.src))
        self.package.mkdir()
        other = self.package / "prompts.md"
        other.write_text("人工文件", encoding="utf-8")
        with self.assertRaisesRegex(MediaError, "覆盖"):
            export_package(self.report, self.package)
        self.assertEqual(other.read_text(encoding="utf-8"), "人工文件")
        self.assertEqual(list(self.package.iterdir()), [other])
        for bad in ("frames/missing.jpg", "frames/../secret.jpg", "thumbs/a.jpg", "C:/outside.jpg"):
            self.data["shots"][-1]["frames"]["end"]["image"] = bad
            self.report.write_text(json.dumps(self.data), encoding="utf-8")
            with self.assertRaises(MediaError):
                export_package(self.report)
            self.assertFalse((self.src / "shots-export").exists())
            self.assertFalse(list(self.src.glob(".shot-export-*")))

    def test_reexport_rollback_and_user_edits(self):
        from rea_video.media import MediaError
        from rea_video.shot_export import export_package
        dest = export_package(self.report, self.package, notes=True)
        extra = dest / "校对意见.txt"
        extra.write_bytes(b"keep")
        before = self.tree(dest)
        original = Path.replace

        def fail_once(path, target):
            if path.name == "prompts.md" and path.parent.name == "package":
                raise PermissionError("模拟写入中断")
            return original(path, target)

        with patch.object(Path, "replace", fail_once), self.assertRaisesRegex(MediaError, "模拟写入中断"):
            export_package(self.report, dest)
        self.assertEqual(before, self.tree(dest))
        export_package(self.report, dest)
        self.assertFalse((dest / "notes.md").exists())
        self.assertEqual(extra.read_bytes(), b"keep")
        edited = dest / "shot_001" / "image_to_video_prompt.txt"
        edited.write_text("手改文案", encoding="utf-8")
        before = self.tree(dest)
        with self.assertRaisesRegex(MediaError, "已修改"):
            export_package(self.report, dest)
        self.assertEqual(before, self.tree(dest))
        self.assertFalse(list(self.root.glob(".shot-export-*")))

    def test_manual_edits_and_draft_flags_survive_refresh(self):
        from rea_video.shot_export import export_package
        from rea_video.shot_frames import refresh_prompts
        first = self.data["shots"][0]
        # Simulate an older report which predates per-field provenance.
        first.pop("description_sources")
        first.update(vision_model="qwen3-vl:4b-instruct")
        first["description"].update(subject="自动主体", action="自动动作")
        self.report.write_text(json.dumps(self.data), encoding="utf-8")
        path = self.src / "descriptions.json"
        edits = json.loads(path.read_bytes())
        edits["shots"][0].update(subject="手改主体", action="自动动作", text_override="手改文字")
        edits["shots"][1].update(style="手工风格")
        path.write_text(json.dumps(edits), encoding="utf-8")
        before = self.tree(self.src)
        export_package(self.report, self.package)
        self.assertEqual(before, self.tree(self.src))
        a, b = json.loads((self.package / "prompts.json").read_bytes())["shots"]
        self.assertEqual((a["description_source"], b["description_source"]), ("mixed", "manual"))
        self.assertTrue(a["field_is_auto_draft"]["action"])
        self.assertFalse(a["field_is_auto_draft"]["subject"])
        self.assertEqual(a["description_sources"]["material"], "empty")
        self.assertFalse(b["is_auto_draft"])
        self.assertEqual(a["screen_text"], ["手改文字"])
        self.assertIn("人工指定", (self.package / "shot_001/analysis.md").read_text(encoding="utf-8"))
        for k in ("text_to_video_prompt", "image_to_video_prompt"):
            self.assertIn("手改主体", a["prompts"][k])
            self.assertIn("手改文字", a["prompts"][k])
            self.assertNotIn("自动主体", a["prompts"][k])
        refresh_prompts(self.report)
        refresh_prompts(self.report)
        self.assertEqual(json.loads(self.report.read_bytes())["shots"][0]["description_sources"],
                         a["description_sources"])
        custom = self.root / "只读 覆盖.json"
        custom.write_text(json.dumps({"shots": [{"id": 1, "subject": "另行选定的主体"}]}), encoding="utf-8")
        refresh_prompts(self.report, custom)
        export_package(self.report, self.package)
        row = json.loads((self.package / "prompts.json").read_bytes())["shots"][0]
        self.assertEqual(row["description"]["subject"], "另行选定的主体")
        self.assertEqual(row["description_source"], "manual")
        self.assertFalse(row["is_auto_draft"])

    def test_only_blanks_are_generated_and_drafts_survive_reextraction(self):
        from rea_video.shot_frames import export_shots, refresh_prompts
        from rea_video.shot_descriptions import FIELDS
        video = self.root / self.data["source"]["filename"]
        make_two_shots(video)
        path = self.src / "descriptions.json"
        data = json.loads(path.read_bytes())
        data["shots"][0]["action"] = "人工动作"
        path.write_text(json.dumps(data), encoding="utf-8")
        with patch("rea_video.shot_vision._infer", return_value={k: "草稿" + v for k, v in FIELDS.items()}) as model:
            refresh_prompts(self.report, auto_describe=True)
            model.reset_mock()
            export_shots(video, None, self.src, auto_describe=True)
            model.assert_not_called()
        first = json.loads(self.report.read_bytes())["shots"][0]
        self.assertEqual(first["description"]["action"], "人工动作")
        self.assertEqual(first["description_sources"]["action"], "manual")
        self.assertEqual(first["description_sources"]["style"], "auto_draft")
        self.assertIn("vision_model", first)

    def test_notes_use_only_measured_json(self):
        notes_dir = self.root / "只留 JSON"
        notes_dir.mkdir()
        source = notes_dir / "shots.json"
        sentinel = "虚构的剧情与拍摄动机"
        shot = self.data["shots"][0]
        shot["description"]["action"] = sentinel
        shot["analysis"]["composition"]["summary"] = sentinel
        shot["tracking"] = dict(status="ok", separation="subject", relative_delta=[.26, 0],
                                relative_area_ratio=1.35, samples=[], valid_samples=0, background_pairs=0,
                                summary=sentinel, subject_phrase=sentinel, camera_phrase=sentinel)
        source.write_text(json.dumps(self.data), encoding="utf-8")
        self.cli("shot-prompts", source, "--notes")
        notes = (notes_dir / "notes.md").read_text(encoding="utf-8")
        for label in ("测得事实", "镜头术语", "复现建议"):
            self.assertEqual(notes.count("### " + label), 2)
        self.assertIn("机位稳定，主体相对画面向右移动", notes)
        self.assertIn("主体可见面积增大", notes)
        self.assertIn(shot["analysis"]["color"]["palette"][0]["hex"], notes)
        self.assertNotIn(sentinel, notes)
        self.assertIn(sentinel, (notes_dir / "shots.md").read_text(encoding="utf-8"))
        self.assertFalse((notes_dir / "frames").exists())

    def test_degraded_tracking_never_asserts_a_direction(self):
        from rea_video.shot_export import export_package
        for status, separation in (("uniform", "unknown"), ("no_seed", "unknown"), ("partial", "subject"),
                                   ("degraded", "both"), ("ok", "unknown")):
            with self.subTest(status=status):
                self.data["shots"][0]["tracking"] = dict(status=status, separation=separation,
                                                        relative_delta=[.25, 0], samples=[])
                self.report.write_text(json.dumps(self.data), encoding="utf-8")
                export_package(self.report, self.package, notes=True)
                row = json.loads((self.package / "prompts.json").read_bytes())["shots"][0]
                self.assertFalse(row["tracking"]["reliable"])
                self.assertIn("无法可靠分离", row["tracking"]["warning"])
                for filename in ("prompts.md", "shot_001/analysis.md", "notes.md"):
                    text = (self.package / filename).read_text(encoding="utf-8")
                    self.assertIn("运动结论不可靠", text)
                    self.assertNotIn("向右移动", text)
                if status == "uniform":
                    self.assertIn("纯色", row["tracking"]["warning"])

    def test_manifest_continues_after_bad_ranges_and_missing_video(self):
        folder = self.root / "批量 清单"
        folder.mkdir()
        video = folder / "红 蓝.mp4"
        make_two_shots(video)
        ranges = folder / "手动 区间.json"
        ranges.write_text(json.dumps([dict(start=0, end=2)]), encoding="utf-8")
        manifest = folder / "清单.json"
        tasks = [dict(video=video.name, out="自动 结果"),
                 dict(video="缺少 视频.mp4"), dict(video=video.name, ranges=[dict(start=1, end=0)], out="坏区间"),
                 dict(video=video.name, ranges=ranges.name, out="手动/合并"),
                 dict(video=video.name, out="自动 结果"),
                 dict(video=video.name, out="内联", ranges=[dict(start=0, end=1), dict(start=1, end=2)])]
        manifest.write_text(json.dumps(tasks), encoding="utf-8-sig")
        before = self.tree(folder)
        self.cli("shot-batch", "--manifest", manifest, "-o", self.package, "--notes", code=1, offline=False)
        self.assertEqual(before, self.tree(folder))
        summary = (self.package / "batch-summary.md").read_text(encoding="utf-8")
        for expected in ("成功 3 项，失败 3 项", "缺少 视频.mp4", "时间段 [1, 0)", "重复", "耗时", "红 蓝.mp4"):
            self.assertIn(expected, summary.replace("\\", ""))
        for name, mode, count in (("自动 结果", "auto", 2), ("手动/合并", "manual", 1), ("内联", "manual", 2)):
            report = self.package / name
            data = json.loads((report / "shots.json").read_bytes())
            self.assertEqual((data["mode"], len(data["shots"])), (mode, count))
            self.assertTrue((report / "shots-export" / "prompts.json").is_file())
            self.assertEqual((report / "notes.md").read_bytes(), (report / "shots-export/notes.md").read_bytes())
        self.assertFalse((self.package / "坏区间").exists())
        self.assertFalse(list(self.package.glob(".shot-batch-*")))
        self.check_links(self.package)

    def test_batch_repeated_names_and_manual_reuse(self):
        video = self.root / "重名 视频.mp4"
        make_two_shots(video)
        self.cli("shot-batch", video, video, "-o", self.package, offline=False)
        for name in (video.stem, video.stem + "-2"):
            self.assertTrue((self.package / name / "shots-export" / "prompts.md").is_file())
            self.assertFalse((self.package / name / "notes.md").exists())
        out = self.package / video.stem
        edits = out / "descriptions.json"
        data = json.loads(edits.read_bytes())
        data["shots"][0]["subject"] = "人工填写的主体"
        edits.write_text(json.dumps(data), encoding="utf-8")
        saved = edits.read_bytes()
        self.cli("shot-batch", video, "-o", self.package, offline=False)
        self.assertEqual(saved, edits.read_bytes())
        prompt = out / "shots-export/shot_001/text_to_video_prompt.txt"
        self.assertIn("人工填写的主体", prompt.read_text(encoding="utf-8"))
        prompt.write_bytes(b"reviewed by hand")
        before = self.tree(out)
        self.cli("shot-batch", video, "-o", self.package, code=1, offline=False)
        self.assertEqual(before, self.tree(out))

    def test_batch_does_not_replace_a_standalone_report(self):
        video = self.root / self.data["source"]["filename"]
        make_two_shots(video)
        self.package.mkdir()
        out = self.package / video.stem
        shutil.copytree(self.src, out)
        before = self.tree(out)
        self.cli("shot-batch", video, "-o", self.package, code=1, offline=False)
        self.assertEqual(before, self.tree(out))
        self.assertIn("已有独立报告", (self.package / "batch-summary.md").read_text(encoding="utf-8"))

    def test_batch_notes_and_invalid_manifest(self):
        manifest = self.root / "清单.json"
        manifest.write_text("[]", encoding="utf-8")
        error = self.cli("shot-batch", manifest, "-o", self.package, code=2)
        self.assertIn("非空", error)
        self.assertFalse(self.package.exists())
        video = self.root / "例子.mp4"
        make_two_shots(video)
        manifest.write_text(json.dumps([dict(video=video.name)]), encoding="utf-8")
        self.cli("shot-batch", manifest, "-o", self.package, "--notes", offline=False)
        out = self.package / video.stem
        notes = out / "notes.md"
        self.assertTrue(notes.is_file())
        self.cli("shot-batch", manifest, "-o", self.package, offline=False)
        self.assertFalse(notes.exists())
        self.assertFalse((out / "shots-export/notes.md").exists())
        notes.write_text("个人笔记", encoding="utf-8")
        before = self.tree(out)
        self.cli("shot-batch", manifest, "-o", self.package, "--notes", code=1, offline=False)
        self.assertEqual(before, self.tree(out))

    def test_batch_summary_hides_paths_on_success_and_failure(self):
        private = self.root / "PrivateFolder 个人目录"
        private.mkdir()
        video = private / "色块 测试.mp4"
        make_two_shots(video)
        ranges = private / "坏区间.json"
        ranges.write_text('[{"start": 2, "end": 1}]', encoding="utf-8")
        corrupt = private / "损坏.mp4"
        corrupt.write_bytes(b"not a video")
        manifest = private / "任务.json"
        manifest.write_text(json.dumps([{"video": str(video)},
                                        {"video": str(video), "ranges": str(ranges)},
                                        {"video": str(corrupt)},
                                        {"video": str(private / "缺失.mp4")}]), encoding="utf-8")
        self.cli("shot-batch", manifest, "-o", self.package, code=1, offline=False)
        summary = (self.package / "batch-summary.md").read_text(encoding="utf-8")
        self.assertNotIn("PrivateFolder", summary)
        self.assertNotIn(self.root.name, summary)
        self.assertNotRegex(summary, r"(?i)(?:[a-z]:[\\/]|/home/|/users/|/tmp/)")
        for value in ("色块 测试.mp4", "坏区间.json", "时间段", "ffprobe 无法读取视频", "缺失.mp4"):
            self.assertIn(value, summary)
        self.check_links(self.package)

    def test_portable_package_omits_extra_private_metadata(self):
        (self.src / "descriptions.json").unlink()
        self.data["source"].update(filename=r"C:\PrivateFolder\clip.mp4",
                                   path="/PrivateFolder/clip.mp4", account="PrivateAccount")
        self.report.write_text(json.dumps(self.data), encoding="utf-8")
        before = self.tree(self.src)
        self.cli("shot-export", self.report, "-o", self.package, "--notes")
        self.assertEqual(self.tree(self.src), before)
        source = json.loads((self.package / "prompts.json").read_bytes())["source"]
        self.assertEqual(source["filename"], "clip.mp4")
        for path in self.package.rglob("*"):
            if path.suffix in (".md", ".json", ".txt"):
                self.assertNotIn("Private", path.read_text(encoding="utf-8"))

    def test_invalid_ranges_and_bom_preserve_existing_report(self):
        from rea_video.media import MediaError
        from rea_video.shot_frames import _ranges
        path = self.root / "手动 区间.json"
        path.write_text('[{"start":0,"end":1}]', encoding="utf-8-sig")
        self.assertEqual(_ranges(path, 2), [(0, 1)])
        video = self.root / "测试 片.mp4"
        make_two_shots(video)
        before = self.tree(self.src)
        for raw, message in (("not JSON", "无法解析镜头区间 JSON"), ('[{"end":1}]', "需要 start 和 end"),
                             ('[{"start":0}]', "需要 start 和 end"), ('[{"start":"0","end":1}]', "有限数字"),
                             ('[{"start":0,"end":null}]', "有限数字")):
            with self.subTest(raw=raw):
                path.write_text(raw, encoding="utf-8-sig")
                with self.assertRaisesRegex(MediaError, message):
                    _ranges(path, 2)
                result = self.cli("shot-frames", video, "--ranges", path, "-o", self.src, code=2, offline=False)
                self.assertIn(message, result)
                self.assertEqual(before, self.tree(self.src))

    def test_range_entry_cut_warning_and_last_displayed_time(self):
        from rea_video.shot_frames import refresh_prompts
        from rea_video.util import fmt_shot_time
        self.assertEqual(fmt_shot_time(59.9999), "00:59.999")
        self.assertEqual(fmt_shot_time(1.001), "00:01.001")
        path = self.src / "手动" / "镜头 区间.json"
        path.parent.mkdir()
        path.write_text('[{"start":0,"end":2}]', encoding="utf-8-sig")
        self.data["shots"][1]["transition_in"] = "wipe"
        self.data["shots"][1]["frames"]["end"]["timestamp"] = 1.9999
        self.report.write_text(json.dumps(self.data), encoding="utf-8")
        refresh_prompts(self.report)
        md = self.report.with_suffix(".md").read_text(encoding="utf-8")
        self.check_links(self.src)
        self.assertIn("手动/镜头 区间.json", unquote(md))
        self.assertEqual(md.count("首末帧 00:01.000 – 00:01.999"), 2)
        for expected in ("擦除", "转场类型为算法判断", "--ranges", "手动描述是否跨切点",
                         "尾图为区间内最后一帧", "运动分析采样", "导出关键帧 3 张"):
            self.assertIn(expected, md)
        self.assertEqual(json.loads(self.report.read_bytes())["shots"][1]["end"], 2)
        path.write_text("{}", encoding="utf-8")
        refresh_prompts(self.report)
        self.assertNotIn("[手动区间文件]", self.report.with_suffix(".md").read_text(encoding="utf-8"))
        video = self.root / "短镜头.mp4"
        make_two_shots(video)
        path.write_text('[{"start":0,"end":0.2}]', encoding="utf-8")
        self.cli("shot-frames", video, "--ranges", path, "-o", self.package, offline=False)
        self.assertIn("短镜头 001", (self.package / "shots.md").read_text(encoding="utf-8"))

    def test_partial_fields_override_and_conflicting_path(self):
        from rea_video.shot_frames import refresh_prompts
        from rea_video.media import MediaError
        path = self.src / "descriptions.json"
        line = '“纸|船” / [蓝] <&> *浪* `A` \\'
        path.write_text(json.dumps({"shots": [{"id": 1, "subject": line, "style": "", "scene": "  "}]}),
                        encoding="utf-8-sig")
        refresh_prompts(self.report)
        shot = json.loads(self.report.read_bytes())["shots"][0]
        self.assertEqual(shot["description"]["subject"], line)
        self.assertEqual(shot["description_sources"]["subject"], "manual")
        for key in ("scene", "action", "material", "style"):
            self.assertEqual(shot["description"][key], "")
        self.assertIn(line, shot["image_to_video_prompt"])
        self.assertIn(r"“纸\|船” / \[蓝\] &lt;&amp;&gt;", self.report.with_suffix(".md").read_text(encoding="utf-8"))
        before = self.tree(self.src)
        for opts in ({}, {"auto_describe": True}, {"enhance": True}):
            with self.subTest(flags=opts), self.assertRaisesRegex(MediaError, "省略 --descriptions"):
                refresh_prompts(self.report, path, **opts)
            self.assertEqual(before, self.tree(self.src))

    def test_text_override_null_replace_disable(self):
        from rea_video.shot_frames import refresh_prompts
        from rea_video.shot_evidence import guidance
        from rea_video.shot_export import export_package
        shot = self.data["shots"][0]
        auto = "港口"
        manual = "“码头”|A&B[01]"
        shot["screen_text"] = [{"text": auto, "roles": ["middle", "end"]}]
        for f in shot["frames"].values():
            f.update(ocr=[], segmentation={"status": "uniform"})
        self.report.write_text(json.dumps(self.data), encoding="utf-8")
        for value, used in ((manual, manual), ("", ""), (None, auto)):
            with self.subTest(value=value):
                (self.src / "descriptions.json").write_text(json.dumps(
                    {"shots": [{"id": 1, "text_override": value}]}), encoding="utf-8")
                refresh_prompts(self.report)
                cur = json.loads(self.report.read_bytes())["shots"][0]
                self.assertEqual(cur["screen_text"], shot["screen_text"])
                export_package(self.report, self.package)
                row = json.loads((self.package / "prompts.json").read_bytes())["shots"][0]
                self.assertEqual(row["screen_text"], [used] if used else [])
                for text in (guidance(cur), cur["image_to_video_prompt"], cur["text_to_video_prompt"]):
                    self.assertEqual(auto in text, value is None)
                    self.assertEqual(manual in text, value == manual)
                if value is None:
                    self.assertIn("中间、结尾保留画面文字", cur["image_to_video_prompt"])

    def test_unreliable_masks_and_zoom_never_become_motion_instructions(self):
        from rea_video.shot_frames import refresh_prompts
        from rea_video.shot_export import export_package
        from rea_video.shot_prompts import _tracked_motion
        shot = self.data["shots"][0]
        shot["frames"]["start"]["segmentation"] = dict(status="ok", score=.99, coverage=.62, center=[.2, .3])
        camera = shot["analysis"]["camera"]
        camera.update(trajectory="pull_out", net_zoom_pct=-22.2, summary="向后拉远")
        shot["analysis"]["composition"].update(subject="focus", area=.66, center_x=.5, center_y=.5)
        for status in ("partial", "uniform", "no_seed", "ok", "missing"):
            with self.subTest(status=status):
                shot["tracking"] = dict(status=status, separation="unknown", summary="待复核", samples=[])
                if status == "missing":
                    del shot["tracking"]
                self.report.write_text(json.dumps(self.data), encoding="utf-8")
                refresh_prompts(self.report)
                cur = json.loads(self.report.read_bytes())["shots"][0]
                self.assertEqual(cur["analysis"], shot["analysis"])
                for key in ("text_to_video_prompt", "image_to_video_prompt"):
                    self.assertIn("画面整体缩小约 22.2%", cur[key])
                    self.assertNotIn("向后拉远", cur[key])
                    if status != "missing":
                        self.assertNotRegex(cur[key], "重心位于|62%|66%")
                self.assertNotIn("反向推进", cur["negative_prompt"])
                self.assertNotIn("向后拉远", self.report.with_suffix(".md").read_text(encoding="utf-8"))
                if status == "partial":
                    export_package(self.report, self.package)
                    for p in (self.report.with_suffix(".md"), self.package / "prompts.md",
                              self.package / "shot_001/analysis.md", self.package / "prompts.json"):
                        self.assertIn("主体蒙版可能不是同一物体", p.read_text(encoding="utf-8"))
        for kind in ("camera", "both"):
            self.assertIn("向后拉远", _tracked_motion(camera, dict(status="ok", separation=kind))[0])

    def test_disagreement_between_frame_mask_and_track(self):
        from rea_video.shot_evidence import mask_warning, prompt_details, guidance
        shot = self.data["shots"][0]
        f = shot["frames"]["start"]
        f["segmentation"] = dict(status="ok", coverage=.25, score=.9, center=[.8, .7])
        sample = dict(frame_index=f["frame_index"], status="ok", coverage=.25, center=[.1, .2])
        shot["tracking"] = dict(status="ok", separation="camera", samples=[sample], valid_samples=1)
        self.assertIn("可能不是同一物体", mask_warning(shot))
        self.assertIn("可能不是同一物体", guidance(shot))
        self.assertEqual(prompt_details(shot)[0], "")

    def test_light_ratio_and_same_colour_names(self):
        from rea_video.shot_analysis import _lighting
        from rea_video.shot_prompts import _light, _grade
        for ratio, expected in ((1.1, "左右亮度接近"), (1.23, "右侧较亮"), (1.35, "右侧较亮")):
            light = _lighting(dict(mean_l=50, bright_share=0, dark_share=0),
                              dict(ratio=ratio, key_side="right", top_bottom=1, frames=3))
            self.assertEqual(light["focus"]["balance"], expected)
            self.assertEqual("均衡" in _light(light), ratio <= 1.1)
        color = dict(tone="偏暖", saturation=.5, contrast=.22, palette=[
            dict(hex="#ee0000", share=.1), dict(hex="#ff0000", share=.8), dict(hex="#0000ff", share=.1)])
        self.assertNotIn("#ee0000", _grade(color))
        self.assertIn("#ff0000", _grade(color))
        self.assertEqual(len(color["palette"]), 3)

    def test_release_failures_preserve_previous_report(self):
        from rea_video.media import MediaError
        from rea_video.shot_frames import refresh_prompts
        video = self.root / "合成 双镜头.mp4"
        make_two_shots(video)
        ranges = self.root / "坏区间.json"
        ranges.write_text('[{"start": 0.9, "end": 0.1}]', encoding="utf-8")
        before = self.tree(self.src)
        errors = self.cli("shot-frames", video, "-o", self.src, code=2)
        self.assertIn("找不到 ffmpeg", errors)
        self.assertEqual(before, self.tree(self.src))
        errors = self.cli("shot-frames", video, "--ranges", ranges, "-o", self.src, code=2, offline=False)
        self.assertIn("镜头 1 时间段", errors)
        self.assertEqual(before, self.tree(self.src))
        with patch.dict(os.environ, REA_LOCAL_AI_HOME=str(self.root / "未安装 模型")):
            errors = self.cli("shot-prompts", self.report, "--enhance", code=2)
            self.assertIn("PaddleOCR 缺少本地文件", errors)
            self.assertIn("doctor --enhance", errors)
        self.assertEqual(before, self.tree(self.src))
        with patch("rea_video.shot_vision.http.client.HTTPConnection.request", side_effect=ConnectionRefusedError):
            with self.assertRaisesRegex(MediaError, "无法访问本地 Ollama.*ollama serve"):
                refresh_prompts(self.report, auto_describe=True, notes=True)
        self.assertEqual(before, self.tree(self.src))


class ReleaseTest(unittest.TestCase):
    def test_doctor_base_needs_no_site_packages_to_report_failures(self):
        repo = Path(__file__).resolve().parents[1]
        env = {**os.environ, "PATH": "", "REA_VIDEO_LANG": "zh", "PYTHONUTF8": "1"}
        result = subprocess.run([sys.executable, "-S", "-m", "rea_video", "doctor", "--base"],
                                cwd=repo, env=env, capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 1, result.stderr)
        for label in ("[缺失] numpy", "[缺失] ffmpeg", "[缺失] ffprobe", "pip install"):
            self.assertIn(label, result.stdout)
        self.assertNotIn("Ollama", result.stdout)
        self.assertNotIn("Traceback", result.stderr)

    def test_doctor_base_and_enhance_exit_codes(self):
        from rea_video import doctor
        with patch.object(doctor, "_packages", return_value=[True]), \
                patch.object(doctor, "_executable", return_value=True), \
                patch.object(doctor, "_worker", return_value=[False]) as worker, \
                patch.object(doctor, "_ollama", return_value=[False, False]) as ollama, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(doctor.diagnose(base_only=True), 0)
            worker.assert_not_called()
            ollama.assert_not_called()
            self.assertEqual(doctor.diagnose(), 0)
            self.assertEqual(doctor.diagnose(require_enhance=True), 1)
            worker.return_value = [True]
            ollama.return_value = [True, True]
            self.assertEqual(doctor.diagnose(require_enhance=True), 0)

    def test_doctor_only_accepts_exact_local_model(self):
        from rea_video import doctor
        with patch.dict(os.environ, OLLAMA_HOST="https://invalid.example"), \
                patch("rea_video.doctor.http.client.HTTPConnection") as client, \
                redirect_stdout(io.StringIO()):
            response = client.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"models":[{"name":"qwen3-vl:other"}]}'
            self.assertEqual(doctor._ollama(), [True, False])
            client.assert_called_once_with("127.0.0.1", 11434, timeout=3)
            client.return_value.request.assert_called_once_with("GET", "/api/tags")
            response.read.return_value = b'{"models":[{"name":"qwen3-vl:4b-instruct"}]}'
            self.assertEqual(doctor._ollama(), [True, True])
            response.status = 302
            self.assertEqual(doctor._ollama(), [False, False])
            client.return_value.request.side_effect = ConnectionRefusedError()
            self.assertEqual(doctor._ollama(), [False, False])

    def test_portable_worker_layout_and_missing_models(self):
        from rea_video.shot_local import model_home, model_paths, worker_python, missing
        with tempfile.TemporaryDirectory(prefix="模型 检查 ") as directory:
            root = Path(directory).resolve()
            with patch.dict(os.environ, REA_LOCAL_AI_HOME=""), patch.object(Path, "home", return_value=root):
                self.assertEqual(model_home(), root / ".rea-video/local-ai")
            with patch.dict(os.environ, REA_LOCAL_AI_HOME=str(root)):
                self.assertEqual(model_home(), root)
            exe = "Scripts/python.exe" if os.name == "nt" else "bin/python"
            self.assertEqual(worker_python(root, "ocr"), root / "envs/ocr" / exe)
            self.assertEqual(worker_python(root, "vision"), root / "envs/vision" / exe)
            _, paths = model_paths(root, "ocr")
            self.assertEqual(len(missing(paths)), 6)
            paths[0].parent.mkdir(parents=True)
            paths[0].touch()
            self.assertEqual(len(missing(paths)), 6)
            paths[0].write_bytes(b"data")
            self.assertEqual(len(missing(paths)), 5)

    def test_ocr_worker_uses_relative_model_paths_and_absolute_jobs(self):
        from rea_video.shot_local import model_paths, worker_python
        from rea_video.shot_evidence import _batch
        with tempfile.TemporaryDirectory(prefix="中文 模型 ") as directory:
            root = Path(directory).resolve()
            model, paths = model_paths(root, "ocr")
            for path in [*paths, worker_python(root, "ocr")]:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"fixture")

            def worker(args, *, cwd, env, **kwargs):
                self.assertEqual(cwd, model)
                self.assertEqual(args[-3], ".")
                self.assertTrue(all(Path(p).is_absolute() for p in args[-2:]))
                self.assertEqual(env["HF_HUB_OFFLINE"], "1")
                Path(args[-1]).write_bytes(b"[[]]")
                return subprocess.CompletedProcess(args, 0)

            with patch.dict(os.environ, REA_LOCAL_AI_HOME=str(root)), \
                    patch("rea_video.shot_evidence.subprocess.run", side_effect=worker):
                self.assertEqual(_batch("ocr", [{}], root), [[]])

    def test_weight_check_does_not_download_or_replace_files(self):
        script = Path(__file__).with_name("setup_local_models.py")
        with tempfile.TemporaryDirectory(prefix="检查模型 ") as directory:
            root = Path(directory)
            weight = root / "models/sam2/sam2.1_hiera_small.pt"
            weight.parent.mkdir(parents=True)
            weight.write_bytes(b"local model")
            for args in ([], ["--archives", root / "offline"]):
                result = subprocess.run([sys.executable, script, "--home", root, *args], capture_output=True,
                                        encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"})
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertIn("校验失败" if not args else "保留已有文件", result.stdout + result.stderr)
            self.assertEqual(weight.read_bytes(), b"local model")

    def test_doctor_detects_corrupt_weight_even_if_present(self):
        from rea_video import doctor
        with tempfile.TemporaryDirectory(prefix="校验 模型 ") as directory:
            root = Path(directory)
            weight = root / "models/sam2/sam2.1_hiera_small.pt"
            weight.parent.mkdir(parents=True)
            weight.write_bytes(b"not an actual checkpoint")
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(doctor._worker(root, "vision"), [False, False])
            self.assertIn("SHA-256", output.getvalue())

    def test_weight_download_retries_truncation_without_network(self):
        with patch.object(sys, "path", sys.path.copy()):
            setup = runpy.run_path(str(Path(__file__).with_name("setup_local_models.py")))
        partial, whole = io.BytesIO(b"ab"), io.BytesIO(b"abcd")
        partial.headers = whole.headers = {"Content-Length": "4"}
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()), \
                patch("urllib.request.urlopen", side_effect=[partial, whole]) as get:
            dest = Path(folder) / "test.pt"
            setup["download"]("https://example.invalid/model", dest)
            self.assertEqual(get.call_count, 2)
            self.assertEqual(dest.read_bytes(), b"abcd")


if __name__ == "__main__":
    unittest.main(verbosity=2)
