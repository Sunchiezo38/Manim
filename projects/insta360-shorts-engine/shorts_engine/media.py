from __future__ import annotations

import json
import subprocess
from pathlib import Path


VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".lrv"}


def run(command: list[str], *, capture: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, check=True, text=True, capture_output=capture)


def discover_videos(value: str | Path) -> list[Path]:
    path = Path(value).resolve()
    if path.is_file() and path.suffix.lower() in VIDEO_EXTENSIONS:
        return [path]
    if path.is_dir():
        return sorted(p for p in path.rglob("*") if p.suffix.lower() in VIDEO_EXTENSIONS)
    raise FileNotFoundError(f"No supported video input at {path}")


def probe(path: str | Path) -> dict:
    result = run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)])
    return json.loads(result.stdout)


def video_info(path: str | Path) -> dict:
    data = probe(path)
    stream = next(s for s in data["streams"] if s["codec_type"] == "video")
    num, den = (stream.get("avg_frame_rate") or "0/1").split("/")
    return {
        "duration": float(data["format"].get("duration", stream.get("duration", 0))),
        "width": int(stream["width"]),
        "height": int(stream["height"]),
        "fps": float(num) / max(float(den), 1.0),
        "codec": stream["codec_name"],
        "is_equirectangular": int(stream["width"]) >= int(stream["height"]) * 1.8,
    }
