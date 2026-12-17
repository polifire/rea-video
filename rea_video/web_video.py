"""Resolve one public video page, keeping the compressed media off the filesystem."""
from __future__ import annotations

from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import re
import secrets
from threading import Thread
from urllib.parse import urljoin, urlsplit
from urllib.request import Request as WebRequest, urlopen

MAX_VIDEO = 512 * 1024 * 1024
MAX_PAGE = 4 * 1024 * 1024


class LinkError(ValueError):
    """An error safe to display without exposing a signed URL or site response."""


@dataclass(frozen=True)
class DouyinShare:
    duration: float
    author: str

    def filter_prompts(self, shots):
        """Exclude a separate platform end card only when both metadata and OCR agree."""
        tail = shots[-1]
        words = "".join(t["text"] for t in tail.get("screen_text", []))
        if (len(shots) > 1 and self.duration > 0 and abs(tail["start"] - self.duration) < .25
                and 1 <= tail["end"] - tail["start"] <= 4
                and ("抖音搜索" in words or "发现更多创作者" in words)):
            shots.pop()

        def platform_label(text):
            value = re.sub(r"\s+", "", text)
            if value == "抖音" or re.match(r"^抖音号[:：]", value):
                return True
            return bool(self.author and value in {"Q" + self.author, "@" + self.author})

        for shot in shots:
            if "screen_text" in shot:
                shot["screen_text"] = [t for t in shot["screen_text"] if not platform_label(t["text"])]


def _http(url):
    target = urlsplit(url)
    if (target.scheme not in ("http", "https") or not target.hostname
            or target.username is not None or "\\" in url):
        raise LinkError("网页没有可用的 HTTP(S) 视频地址。")
    return url


class _Page(HTMLParser):
    """Handle pages that only declare an Open Graph or Twitter stream URL."""
    stream = None

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        key = fields.get("property") or fields.get("name") or ""
        if tag == "meta" and key.lower() in {
                "og:video:secure_url", "og:video:url", "og:video", "twitter:player:stream"}:
            self.stream = self.stream or fields.get("content")


def _douyin(dl, url):
    """Use the public mobile share page, including its original watermarked player URL."""
    from yt_dlp.networking import Request

    headers = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
               "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"}
    target = urlsplit(url)
    if target.hostname == "v.douyin.com":
        with dl.urlopen(Request(url, headers=headers)) as redirect:
            target = urlsplit(redirect.url)
    if target.hostname not in {"douyin.com", "www.douyin.com", "www.iesdouyin.com", "m.douyin.com"}:
        return None
    match = re.search(r"/(?:share/)?video/(\d+)(?:/|$)", target.path)
    if not match:
        return None
    video_id = match[1]
    page = f"https://www.iesdouyin.com/share/video/{video_id}/"
    with dl.urlopen(Request(page, headers=headers)) as response:
        html = response.read(MAX_PAGE).decode("utf-8", "replace")
    marker = re.search(r"window\._ROUTER_DATA\s*=\s*", html)
    if not marker:
        return None
    state = json.JSONDecoder().raw_decode(html[marker.end():])[0]
    for group in state["loaderData"].values():
        if not isinstance(group, dict):
            continue
        for item in (group.get("videoInfoRes") or {}).get("item_list") or []:
            if str(item.get("aweme_id")) != video_id:
                continue
            video = item.get("video") or {}
            player = video.get("play_addr") or {}
            author = (item.get("author") or {}).get("nickname") or ""
            share = DouyinShare(float(video.get("duration") or 0) / 1000, re.sub(r"\s+", "", author))
            for link in player.get("url_list") or []:
                if link.startswith("https://"):
                    return dict(url=link, protocol="https", http_headers=dict(headers, Referer=page),
                                share=share)


def _resolve(dl, url):
    from yt_dlp.utils import DownloadError, UnsupportedError

    if urlsplit(url).hostname in {"v.douyin.com", "douyin.com", "www.douyin.com",
                                  "www.iesdouyin.com", "m.douyin.com"}:
        try:
            player = _douyin(dl, url)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            player = None
        if player:
            return player
    try:
        info = dl.extract_info(url, download=False)
    except DownloadError as exc:
        # Only inspect public markup if the generic extractor didn't recognize it.
        if not exc.exc_info or not isinstance(exc.exc_info[1], UnsupportedError):
            raise
        with dl.urlopen(url) as page:
            parser = _Page()
            parser.feed(page.read(MAX_PAGE).decode("utf-8", "replace"))
            if not parser.stream:
                raise LinkError("网页中没有找到可播放的视频，请复制具体视频的分享链接。")
            stream = _http(urljoin(page.url, parser.stream))
        info = dl.extract_info(stream, download=False)
    if info and "entries" in info:
        info = next(iter(info["entries"]), None)
    if not info or not info.get("url") or info.get("vcodec") == "none":
        raise LinkError("未找到可读取的视频画面，请使用单条视频的公开链接。")
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise LinkError("暂不支持直播，请使用已发布的短视频。")
    if info.get("has_drm"):
        raise LinkError("无法读取受保护的视频。")
    return info


def _parts(dl, info):
    """Single files, DASH fragments, or unencrypted finite HLS playlists."""
    from yt_dlp.networking import Request

    url = _http(info["url"])
    protocol = info.get("protocol")
    if protocol in ("m3u8", "m3u8_native"):
        with dl.urlopen(Request(url, headers=info.get("http_headers"))) as playlist:
            content = playlist.read(MAX_PAGE + 1)
            url = playlist.url
        if len(content) > MAX_PAGE or b"#EXT-X-ENDLIST" not in content:
            raise LinkError("需要完整的点播视频，暂不支持直播或超长播放列表。")
        for line in content.decode("utf-8-sig").splitlines():
            line = line.strip()
            if line.startswith(("#EXT-X-KEY:", "#EXT-X-BYTERANGE:", "#EXT-X-STREAM-INF:")):
                raise LinkError("暂不支持此加密或分段播放格式，请尝试其他公开视频链接。")
            if line.startswith("#EXT-X-MAP:"):
                match = re.search(r'URI="([^"]+)"', line)
                if not match or "BYTERANGE=" in line:
                    raise LinkError("无法读取此视频的初始化分段。")
                line = match[1]
            if line and not line.startswith("#"):
                yield urljoin(url, line)
    elif protocol == "http_dash_segments":
        base = info.get("fragment_base_url") or url
        for part in info["fragments"]:
            yield urljoin(base, part.get("url") or part["path"])
    elif protocol in ("http", "https"):
        yield url
    else:
        raise LinkError("此网页的视频流格式暂不支持。")


def _read(response, data):
    limit = MAX_VIDEO - len(data)
    length = int(response.headers.get("Content-Length") or 0)
    error = "视频超过 512 MiB 内存上限，请使用较短的视频或较低清晰度的链接。"
    if length > limit:
        raise LinkError(error)
    start = len(data)
    while block := response.read(256 * 1024):
        if len(data) + len(block) > MAX_VIDEO:
            raise LinkError(error)
        data.extend(block)
    if len(data) == start or (length and len(data) - start != length):
        raise LinkError("视频流读取不完整，请检查网络后重试。")


def _player_bytes(info, progress):
    """Read finite ranges like a browser player and validate every response before appending."""
    data = bytearray()
    url = _http(info["url"])
    total = None
    while total is None or len(data) < total:
        start = len(data)
        end = min(start + 1024 * 1024, total or MAX_VIDEO) - 1
        headers = dict(info["http_headers"], Range=f"bytes={start}-{end}")
        for attempt in range(3):
            try:
                with urlopen(WebRequest(url, headers=headers), timeout=15) as response:
                    if response.status == 200 and not start:
                        _read(response, data)
                        return data
                    span = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
                    if response.status != 206 or not span:
                        raise LinkError("视频服务没有返回所需片段，请稍后重试。")
                    first, last, size = map(int, span.groups())
                    if first != start or last != min(end, size - 1) or (total is not None and total != size):
                        raise LinkError("网页视频分段发生变化，请重新获取分享链接。")
                    if size > MAX_VIDEO:
                        raise LinkError("视频超过 512 MiB 内存上限，请选择较短的作品。")
                    block = response.read(last - first + 1)
                    if len(block) != last - first + 1:
                        raise OSError("incomplete range")
                    data.extend(block)
                    total = size
                    url = _http(response.url)
                    break
            except OSError:
                # A server that ignores Range may have streamed part of a 200 response.
                # Roll it back before retrying the same bytes.
                del data[start:]
                if attempt == 2:
                    raise
                url = info["url"]
        progress(f"正在读取网页视频到内存…  {len(data) * 100 // total}%")
    return data


def read_page(url, progress):
    try:
        from yt_dlp import YoutubeDL
        from yt_dlp.networking import Request
    except ImportError:
        raise LinkError("缺少链接组件，请安装或更新 yt-dlp。") from None

    options = dict(noplaylist=True, playlist_items="1", cachedir=False, quiet=True,
                   no_warnings=True, socket_timeout=20, extractor_retries=2,
                   format="bv*[protocol^=http][height<=?1080][ext=mp4]/bv*[height<=?1080]/bv*/best")
    if urlsplit(_http(url)).hostname in {"127.0.0.1", "localhost", "::1"}:
        options["proxy"] = ""
    data = bytearray()
    try:
        # The extractor only looks up media metadata. Never invoke its file downloader.
        with YoutubeDL(options) as dl:
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                info = _resolve(dl, url)
            progress("已找到视频，正在读取到内存…")
            if info.get("share"):
                data = _player_bytes(info, progress)
            else:
                for part in _parts(dl, info):
                    with dl.urlopen(Request(_http(part), headers=info.get("http_headers"))) as response:
                        _read(response, data)
        if not data or data[:256].lstrip().lower().startswith((b"<", b"#extm3u", b"ffconcat")):
            raise LinkError("网页未返回可解码的视频，请检查分享链接或访问权限。")
    except LinkError:
        raise
    except MemoryError:
        raise LinkError("可用内存不足，请关闭其他程序或换用较短的视频。") from None
    except Exception:
        raise LinkError("未能读取网页视频。请检查网络、链接有效期及访问权限，登录或平台限制可能阻止读取。") from None
    return data, info.get("share")


class MemoryVideo(str):
    """Only the private FFmpeg input address is a string. Reports get a neutral label."""
    name = "链接视频"


@contextmanager
def seekable(data):
    """FFprobe and FFmpeg make independent seeks, including to MP4 indexes at EOF."""
    route = "/" + secrets.token_urlsafe(24)
    size = len(data)

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path != route:
                return self.send_error(404)
            start, stop = 0, size
            span = self.headers.get("Range")
            if span:
                match = re.fullmatch(r"bytes=(\d+)-(\d*)", span)
                if not match:
                    return self.send_error(416)
                start = int(match[1])
                if match[2]:
                    stop = min(size, int(match[2]) + 1)
                if start >= stop:
                    return self.send_error(416)
            self.send_response(206 if span else 200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(stop - start))
            if span:
                self.send_header("Content-Range", f"bytes {start}-{stop-1}/{size}")
            self.end_headers()
            try:
                self.wfile.write(memoryview(data)[start:stop])
            except (ConnectionError, TimeoutError):
                pass  # FFmpeg closes connections early when seeking.

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(.05,), daemon=True)
        thread.start()
        try:
            yield MemoryVideo(f"http://127.0.0.1:{server.server_port}{route}")
        finally:
            server.shutdown()
            thread.join()
