"""Create a two-shot, two-second example using only FFmpeg's built-in colour source."""
from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import tempfile


def main() -> None:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise SystemExit("找不到 FFmpeg。Install FFmpeg and put ffmpeg and ffprobe on PATH.")
    dest = Path("out/red blue.mp4")
    if dest.exists():
        print(f"Keeping {dest}. Run in a new folder to create a fresh demo.")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        video = Path(tmp) / dest.name
        subprocess.run([
            exe, "-v", "error", "-nostdin",
            "-f", "lavfi", "-i", "color=red:s=400x240:r=10:d=1",
            "-f", "lavfi", "-i", "color=blue:s=400x240:r=10:d=1",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0", "-c:v", "mpeg4", str(video),
        ], check=True)
        video.rename(dest)
    print(dest)


if __name__ == "__main__":
    main()
