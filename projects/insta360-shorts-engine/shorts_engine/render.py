from __future__ import annotations

import json
import subprocess
from pathlib import Path

from .media import probe, video_info
from .models import EditPlan


def _run(command: list[str]) -> None:
    result = subprocess.run(command, text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"FFmpeg failed ({result.returncode}):\n{result.stderr[-4000:]}")


def render(plan: EditPlan, job_dir: Path, config: dict) -> dict:
    parts = job_dir / ".render_parts"
    parts.mkdir(exist_ok=True)
    width, height, fps = config["output_width"], config["output_height"], config["output_fps"]
    manifest = {"backend": "ffmpeg_v360_or_flat", "clips": []}
    files: list[Path] = []
    for index, clip in enumerate(plan.clips):
        output = parts / f"clip_{index:04d}.mp4"
        info = video_info(clip.source)
        if Path(clip.source).suffix.lower() == ".lrv":
            vf = (f"v360=input=dfisheye:output=flat:yaw={clip.camera.yaw_start}:pitch={clip.camera.pitch_start}:"
                  f"h_fov={clip.camera.fov_start}:v_fov={clip.camera.fov_start},scale={width}:{height}:force_original_aspect_ratio=increase,"
                  f"crop={width}:{height},fps={fps},format=yuv420p")
            backend = "ffmpeg_v360_dfisheye_lrv"
        elif info["is_equirectangular"]:
            vf = (f"v360=input=equirect:output=flat:yaw={clip.camera.yaw_start}:pitch={clip.camera.pitch_start}:"
                  f"h_fov={clip.camera.fov_start}:v_fov={clip.camera.fov_start},scale={width}:{height}:force_original_aspect_ratio=increase,"
                  f"crop={width}:{height},fps={fps},format=yuv420p")
            backend = "ffmpeg_v360"
        else:
            vf = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},fps={fps},format=yuv420p"
            backend = "flat_center_crop"
        command = ["ffmpeg", "-y", "-v", "error", "-ss", str(clip.source_start), "-t", str(clip.source_end-clip.source_start),
                   "-i", clip.source, "-an", "-vf", vf, "-c:v", "libx264", "-preset", config["render"]["preset"],
                   "-crf", str(config["render"]["crf"]), "-pix_fmt", "yuv420p", str(output)]
        _run(command)
        files.append(output)
        manifest["clips"].append({"path": str(output), "backend": backend, "command": command})
    concat = parts / "concat.txt"
    concat.write_text("".join(f"file '{p.as_posix()}'\n" for p in files), encoding="utf-8")
    silent = parts / "video.mp4"
    _run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat), "-c", "copy", str(silent)])
    final = job_dir / "final.mp4"
    _run(["ffmpeg", "-y", "-v", "error", "-i", str(silent), "-stream_loop", "-1", "-i", plan.music,
          "-map", "0:v:0", "-map", "1:a:0", "-t", str(plan.duration), "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
          "-movflags", "+faststart", str(final)])
    data = probe(final)
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    audio = next((s for s in data["streams"] if s["codec_type"] == "audio"), None)
    validation = {"path": str(final), "exists": final.exists(), "duration": float(data["format"]["duration"]),
                  "width": video["width"], "height": video["height"], "video_codec": video["codec_name"],
                  "audio_codec": audio["codec_name"] if audio else None, "has_audio": audio is not None}
    if not (validation["duration"] > 0 and validation["width"] == width and validation["height"] == height and audio):
        raise RuntimeError(f"Render validation failed: {validation}")
    manifest["validation"] = validation
    return manifest
