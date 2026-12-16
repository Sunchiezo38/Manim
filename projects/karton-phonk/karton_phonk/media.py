"""Source inventory and timestamped visual evidence, independent of any LLM."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import subprocess

import numpy as np
from PIL import Image

VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".mts"}


def save_json(path: Path, data: dict | list) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    tmp.replace(path)


def read_json(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def probe(path: Path) -> dict:
    result = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(Path(path).resolve())], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    if result.returncode:
        raise ValueError(f"ffprobe failed for {path}: {result.stderr[-1500:]}")
    data = json.loads(result.stdout)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    duration = float(data.get("format", {}).get("duration") or (video or {}).get("duration") or 0)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError(f"No positive finite duration: {path}")
    if video:
        fraction = str(video.get("avg_frame_rate") or "0/1").split("/")
        fps = float(fraction[0]) / max(1, float(fraction[1])) if len(fraction) == 2 else float(fraction[0])
        return {"duration": duration, "width": int(video["width"]), "height": int(video["height"]), "fps": fps, "audio": any(s.get("codec_type") == "audio" for s in data.get("streams", []))}
    return {"duration": duration, "audio": True}


def discover(paths: list[Path]) -> list[Path]:
    found: set[Path] = set()
    for path in paths:
        path = Path(path).expanduser().resolve()
        if path.is_dir():
            found.update(p.resolve() for p in path.rglob("*") if p.is_file() and p.suffix.lower() in VIDEO_SUFFIXES)
        elif path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES:
            found.add(path)
        else:
            raise ValueError(f"Not a video file or directory: {path}")
    if not found:
        raise ValueError("No videos found in input. Add Ray-Ban .mp4/.mov files first.")
    return sorted(found, key=str)


def _fingerprint(path: Path) -> str:
    # Reading the complete source avoids stale frame caches after in-place edits.
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def sample_frame(path: Path, time: float, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-threads", "2", "-ss", f"{time:.6f}", "-i", str(path), "-frames:v", "1", "-vf", "scale=384:384:force_original_aspect_ratio=decrease", "-threads", "1", str(output)], capture_output=True, timeout=90)
    if result.returncode or not output.is_file():
        raise RuntimeError(f"Frame extraction failed at {time:.3f}s in {path}: {result.stderr.decode(errors='replace')[-1000:]}")


def prepare_media(paths: list[Path], work_dir: Path, sample_step: float = 1.0, max_frames: int = 180) -> dict:
    if not math.isfinite(sample_step) or sample_step <= 0 or max_frames < 2:
        raise ValueError("sample_step must be positive and max_frames >= 2")
    work_dir = Path(work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    assets = []
    for i, path in enumerate(discover(paths)):
        metadata = probe(path)
        if "width" not in metadata:
            raise ValueError(f"No video stream: {path}")
        digest = _fingerprint(path)
        asset_id = f"v{i + 1:04d}"
        frame_dir = work_dir / "frames" / digest[:20]
        count = min(max_frames, max(2, math.ceil(metadata["duration"] / sample_step)))
        last = max(0, metadata["duration"] - max(0.08, 2 / max(1, metadata["fps"])))
        times = np.linspace(0, last, count)
        samples, previous = [], None
        for time in times:
            output = frame_dir / f"{time:.6f}.jpg"
            if not output.is_file():
                sample_frame(path, float(time), output)
            with Image.open(output) as picture:
                gray = np.array(picture.convert("L").resize((64, 64)), dtype=float) / 255
            motion = 0.0 if previous is None else min(1.0, float(np.mean(np.abs(gray - previous))) * 4)
            samples.append({"time": round(float(time), 6), "image": str(output), "motion": motion, "brightness": float(gray.mean())})
            previous = gray
        assets.append({"id": asset_id, "path": str(path), "sha256": digest, **metadata, "samples": samples,
                       "sampling_step_seconds": float(times[1] - times[0]) if len(times) > 1 else 0})
        print(f"Sampled {path.name}: {len(samples)} frames, {metadata['duration']:.1f}s", flush=True)
    manifest = {"version": 1, "work_dir": str(work_dir), "assets": assets,
                "evidence": "timestamped sampled frames; frame differences are a motion proxy, not semantic understanding"}
    save_json(work_dir / "manifest.json", manifest)
    return manifest


def refine_media(manifest: dict, analysis: dict, work_dir: Path, step: float = 0.2, max_frames_per_moment: int = 24) -> dict:
    """Densify only candidate intervals. Preserve IDs and source-relative time."""
    assets = []
    for original in manifest["assets"]:
        asset = dict(original)
        moments = [m for m in analysis["moments"] if m["asset_id"] == asset["id"]]
        if not moments:
            continue
        asset["review_intervals"] = [{"start": float(m["start"]), "end": float(m["end"])} for m in moments]
        samples = {}
        for moment in moments:
            begin, end = float(moment["start"]), min(float(moment["end"]), asset["duration"] - 0.08)
            n = min(max_frames_per_moment, max(2, int((end - begin) / step) + 1))
            for time in np.linspace(begin, end, n):
                key = round(float(time), 6)
                cache_key = asset.get("sha256") or _fingerprint(Path(asset["path"]))
                output = Path(work_dir) / "refined_frames" / cache_key[:20] / f"{key:.6f}.jpg"
                if not output.is_file():
                    sample_frame(Path(asset["path"]), key, output)
                samples[key] = {"time": key, "image": str(output), "motion": 0.0, "brightness": 0.5}
        asset["samples"] = sorted(samples.values(), key=lambda s: s["time"])
        assets.append(asset)
    refined = {**manifest, "assets": assets, "refinement_of": analysis, "evidence": "dense sampled frames within first-pass candidates; not a continuous video stream"}
    save_json(Path(work_dir) / "refined_manifest.json", refined)
    return refined


def heuristic_analysis(manifest: dict) -> dict:
    """Explicit preview mode. It never claims to understand video events."""
    moments = []
    for asset in manifest["assets"]:
        duration = float(asset["duration"])
        # Long candidate handles support real overlapping moving footage.
        window = min(10.0, duration)
        starts = np.arange(0, max(0.01, duration - window + 0.01), max(1.0, window))
        for start in starts:
            end = min(duration, float(start) + window)
            samples = [s for s in asset["samples"] if start <= s["time"] <= end]
            motion = float(np.mean([s["motion"] for s in samples])) if samples else 0.0
            moments.append({"asset_id": asset["id"], "start": float(start), "end": end, "score": min(1.0, 0.3 + motion), "energy": min(1.0, motion),
                            "label": "Motion-only preview", "reason": "Heuristic frame-difference score; no semantic analysis", "focus_x": 0.5, "focus_y": 0.5})
    return {"version": 1, "mode": "heuristic-preview", "moments": moments,
            "source_fingerprints": {a["id"]: a["sha256"] for a in manifest["assets"] if a.get("sha256")},
            "warnings": ["Codex was not used. This preview does not select moments by meaning."]}
