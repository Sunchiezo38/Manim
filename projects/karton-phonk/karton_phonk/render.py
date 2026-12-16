"""Render a beat timeline with live-frame overlaps and independent GPU encoders.

Effects and scaling use FFmpeg's CPU filters. NVENC only encodes; separate
normalisation jobs can use separate NVIDIA cards. VRAM is never pooled.
"""
from __future__ import annotations

import concurrent.futures
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
from typing import Any


NORMAL_TRANSITIONS = (
    "slideleft", "slideright", "slideup", "slidedown", "smoothleft",
    "smoothright", "circleopen", "circleclose", "radial", "distance",
    "wipeleft", "wiperight", "dissolve", "pixelize", "fadeblack", "fadewhite",
)
PSYCHEDELIC_TRANSITIONS = (
    "psychedelic_wave", "psychedelic_prism", "psychedelic_tunnel",
)
TRANSITIONS = ("cut",) + NORMAL_TRANSITIONS + PSYCHEDELIC_TRANSITIONS

# Xfade P decreases from 1 (outgoing A) to 0 (incoming B). Every expression
# returns live A/B samples at the current timestamp, never a frozen image.
_RADIUS = "sqrt(pow((X-W/2)/W,2)+pow((Y-H/2)/H,2))"
PSYCHEDELIC_EXPRESSIONS = {
    "psychedelic_wave": (
        "if(gt(X/W+0.14*sin(Y/H*25+P*24)*sin(PI*P),P),B,A)"
    ),
    "psychedelic_prism": (
        "clip(A*P+B*(1-P)+sin(PI*P)*"
        "if(eq(PLANE,0),30*sin((X+Y)/18+P*28),"
        "65*sin((X-Y)/24+P*35+PLANE*2.1)),0,255)"
    ),
    "psychedelic_tunnel": (
        f"if(gt({_RADIUS}*1.415+0.07*sin({_RADIUS}*80+P*30)*sin(PI*P),P),B,A)"
    ),
}


class RenderError(RuntimeError):
    """An invalid timeline, unavailable dependency or failed media command."""


def _run(args: list[str], *, timeout: float | None = None,
         log_file: Path | None = None) -> subprocess.CompletedProcess:
    result = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=timeout, shell=False,
                            stdin=subprocess.DEVNULL)
    if log_file is not None:
        output_path = Path(args[-1])
        log_file.write_text(json.dumps({"args": args, "returncode": result.returncode,
                                       "stderr": result.stderr,
                                       "output_size": output_path.stat().st_size
                                       if output_path.is_file() else None},
                                      ensure_ascii=False, indent=2), encoding="utf-8")
    if result.returncode:
        raise RenderError(f"{Path(args[0]).name} failed ({result.returncode}):\n"
                          + result.stderr[-6000:])
    return result


def probe_media(path: Path | str) -> dict:
    """Get stream metadata without decoding or launching a shell."""
    return json.loads(_run([
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json",
        str(Path(path).resolve()),
    ]).stdout)


def _duration(metadata: dict, kind: str) -> float:
    stream = next((s for s in metadata.get("streams", [])
                   if s.get("codec_type") == kind), None)
    if stream is None:
        raise RenderError(f"Media has no {kind} stream")
    for raw in (stream.get("duration"), metadata.get("format", {}).get("duration")):
        try:
            value = float(raw)
            if math.isfinite(value) and value > 0:
                return value
        except (TypeError, ValueError):
            pass
    raise RenderError(f"Cannot determine {kind} duration; remux this input first")


def _number(value: Any, name: str, low: float = 0, high: float = 1e7,
            *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        raise RenderError(f"{name} must be a finite number")
    result = float(value)
    if not math.isfinite(result) or result < low or result > high or (positive and result == 0):
        raise RenderError(f"{name} is outside [{low}, {high}]")
    return result


def validate_plan(plan: dict) -> None:
    """Validate timeline maths before any render starts (no silent trim/pad)."""
    if not isinstance(plan, dict) or plan.get("version") != 1:
        raise RenderError("Expected plan.version = 1")
    for key in ("width", "height"):
        value = plan.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 16 or value > 7680 or value % 2:
            raise RenderError(f"{key} must be an even integer between 16 and 7680")
    fps = _number(plan.get("fps"), "fps", 1, 120)
    clips = plan.get("clips")
    transitions = plan.get("transitions")
    if not isinstance(clips, list) or not 1 <= len(clips) <= 100:
        raise RenderError("Expected 1 to 100 clips")
    if not isinstance(transitions, list) or len(transitions) != len(clips) - 1:
        raise RenderError("Provide exactly one transition per clip boundary, including cuts")
    epsilon = 1e-5
    for i, clip in enumerate(clips):
        if not isinstance(clip, dict):
            raise RenderError(f"clips[{i}] must be an object")
        if not isinstance(clip.get("path"), str) or not clip["path"]:
            raise RenderError(f"clips[{i}].path must be a local media path")
        _number(clip.get("start"), f"clips[{i}].start")
        _number(clip.get("duration"), f"clips[{i}].duration", 1 / fps, 3600)
        _number(clip.get("timeline_start"), f"clips[{i}].timeline_start")
        for key in ("focus_x", "focus_y"):
            _number(clip.get(key, .5), f"clips[{i}].{key}", 0, 1)
    if abs(clips[0]["timeline_start"]) > epsilon:
        raise RenderError("First clip must start at timeline zero")
    for i, transition in enumerate(transitions):
        if not isinstance(transition, dict) or transition.get("boundary_index") != i:
            raise RenderError("Transitions must be ordered by boundary_index 0..N-2")
        name = transition.get("name")
        if name not in TRANSITIONS:
            raise RenderError(f"Unsupported transition: {name!r}")
        duration = _number(transition.get("duration"), f"transitions[{i}].duration", 0, 10)
        if (name == "cut") != (duration == 0):
            raise RenderError("cut must have duration 0; effects need a positive duration")
        if 0 < duration < 1 / fps - epsilon:
            raise RenderError("Transition is shorter than one output frame")
        if bool(transition.get("psychedelic", False)) != (name in PSYCHEDELIC_TRANSITIONS):
            raise RenderError("Transition psychedelic flag does not match its implementation")
        at = _number(transition.get("at"), f"transitions[{i}].at")
        expected = clips[i]["timeline_start"] + clips[i]["duration"] - duration
        if abs(at - expected) > epsilon or abs(at - clips[i + 1]["timeline_start"]) > epsilon:
            raise RenderError(f"Transition {i} timeline does not match the source overlap")
        if duration > min(clips[i]["duration"], clips[i + 1]["duration"]) + epsilon:
            raise RenderError("Transition does not fit both moving clips")
    for i in range(1, len(clips) - 1):
        if transitions[i - 1]["duration"] + transitions[i]["duration"] > clips[i]["duration"] + epsilon:
            raise RenderError("Transition windows overlap within a clip; lengthen that clip")
    duration = _number(plan.get("duration"), "duration", positive=True)
    if abs(duration - (clips[-1]["timeline_start"] + clips[-1]["duration"])) > epsilon:
        raise RenderError("plan.duration does not equal the final clip end")
    music = plan.get("music")
    if not isinstance(music, dict) or not isinstance(music.get("path"), str) or not music["path"]:
        raise RenderError("A music.path is required")
    _number(music.get("start", 0), "music.start")
    _number(music.get("gain_db", -3), "music.gain_db", -60, 12)


def detect_gpus(gpu_ids: list[int] | None = None, *, cpu: bool = False) -> dict:
    """Probe each requested NVENC device, rather than trusting the encoder list."""
    report: dict = {"requested": gpu_ids, "available": [], "usable": [], "notes": []}
    if cpu:
        report["notes"].append("CPU encoding explicitly selected")
        return report
    if shutil.which("nvidia-smi") is None:
        report["notes"].append("nvidia-smi unavailable: CPU encoding selected")
        return report
    try:
        raw = _run(["nvidia-smi", "--query-gpu=index", "--format=csv,noheader"], timeout=10).stdout
        available = [int(line.strip()) for line in raw.splitlines() if line.strip()]
    except (RenderError, ValueError, subprocess.TimeoutExpired) as error:
        report["notes"].append(f"Cannot enumerate NVIDIA devices: {error}")
        return report
    report["available"] = available
    requested = available if gpu_ids is None else list(dict.fromkeys(gpu_ids))
    if any(isinstance(i, bool) or not isinstance(i, int) or i < 0 for i in requested):
        raise RenderError("GPU IDs must be nonnegative integer NVIDIA device indices")
    for index in requested:
        if index not in available:
            report["notes"].append(f"GPU {index} not present: it will not receive jobs")
            continue
        try:
            _run([
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                "color=size=64x64:rate=10:duration=0.2", "-an", "-c:v", "h264_nvenc",
                "-gpu", str(index), "-preset", "p4", "-f", "null", "-",
            ], timeout=25)
            report["usable"].append(index)
        except (RenderError, subprocess.TimeoutExpired) as error:
            report["notes"].append(f"GPU {index} NVENC unavailable: {error}")
    if not report["usable"]:
        report["notes"].append("No usable NVENC device: CPU encoding selected")
    return report


def _codec(gpu: int | None) -> list[str]:
    if gpu is None:
        return ["-c:v", "libx264", "-preset", "fast", "-crf", "18", "-threads", "2"]
    return ["-c:v", "h264_nvenc", "-gpu", str(gpu), "-preset", "p4",
            "-rc", "vbr", "-cq", "19", "-b:v", "0"]


def build_filter_graph(plan: dict) -> str:
    """Create an xfade/concat graph. All offsets are absolute output times."""
    fps = plan["fps"]
    parts = [f"[{i}:v]setpts=PTS-STARTPTS,fps={fps},settb=expr=1/{fps},format=yuv420p[v{i}]"
             for i in range(len(plan["clips"]))]
    current = "v0"
    for i, transition in enumerate(plan["transitions"]):
        output = f"mix{i}"
        name = transition["name"]
        if name == "cut":
            parts.append(f"[{current}][v{i + 1}]concat=n=2:v=1:a=0,"
                         f"fps={fps},settb=expr=1/{fps}[{output}]")
        else:
            options = f"duration={transition['duration']:.8f}:offset={transition['at']:.8f}"
            if name in PSYCHEDELIC_EXPRESSIONS:
                expression = PSYCHEDELIC_EXPRESSIONS[name]
                options = f"transition=custom:{options}:expr='{expression}'"
            else:
                options = f"transition={name}:{options}"
            parts.append(f"[{current}][v{i + 1}]xfade={options}[{output}]")
        current = output
    parts.append(f"[{current}]format=yuv420p[vout]")
    music_index = len(plan["clips"])
    parts.append(f"[{music_index}:a]atrim=duration={plan['duration']:.8f},"
                 "asetpts=PTS-STARTPTS,"
                 f"volume={plan['music'].get('gain_db', -3):.4f}dB,"
                 "alimiter=limit=0.95:level=0:latency=1[aout]")
    return ";\n".join(parts)


def render_plan(plan: dict, output: Path, work_dir: Path | None = None,
                gpu_ids: list[int] | None = None, cpu: bool = False) -> dict:
    """Render MP4 atomically, returning truthful device/fallback diagnostics.

    No neural video synthesis is performed. Classical and psychedelic effects
    blend two live clips; both have source footage throughout their overlap.
    """
    validate_plan(plan)
    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            raise RenderError(f"{tool} is not installed or not in PATH")
    output = Path(output).resolve()
    if output.suffix.lower() != ".mp4":
        raise RenderError("Output must have a .mp4 extension")
    paths = [Path(c["path"]).resolve() for c in plan["clips"]]
    music_path = Path(plan["music"]["path"]).resolve()
    if output in paths or output == music_path:
        raise RenderError("Output must not overwrite an input media file")
    metadata: dict[Path, dict] = {}
    for path in dict.fromkeys(paths + [music_path]):
        if not path.is_file():
            raise RenderError(f"Input does not exist: {path}")
        metadata[path] = probe_media(path)
    frame_tolerance = 1 / float(plan["fps"]) + 1e-6
    for i, (clip, path) in enumerate(zip(plan["clips"], paths)):
        available = _duration(metadata[path], "video")
        if clip["start"] + clip["duration"] > available + frame_tolerance:
            raise RenderError(f"Clip {i} exceeds source video ({available:.3f}s); "
                              "choose an earlier start or shorter overlap, no freeze padding is used")
    available_audio = _duration(metadata[music_path], "audio")
    if plan["music"].get("start", 0) + plan["duration"] > available_audio + 1e-3:
        raise RenderError("Music is shorter than the output: choose a longer track/earlier start")
    gpu_report = detect_gpus(gpu_ids, cpu=cpu)
    usable: list[int] = gpu_report["usable"]
    output.parent.mkdir(parents=True, exist_ok=True)
    owned_temp = None
    report_root = None
    if work_dir is None:
        owned_temp = tempfile.TemporaryDirectory(prefix="karton-render-", dir=output.parent)
        stage = Path(owned_temp.name)
    else:
        report_root = Path(work_dir).resolve()
        report_root.mkdir(parents=True, exist_ok=True)
        # Every invocation owns its intermediates. A second render must never
        # truncate a segment that another FFmpeg process has already probed.
        stage = Path(tempfile.mkdtemp(prefix="session-", dir=report_root))
    fallbacks: list[str] = []
    lock = threading.Lock()
    device_records: list[dict] = []
    temporary_output: Path | None = None

    def encode_segment(index: int, gpu: int | None) -> Path:
        clip = plan["clips"][index]
        destination = stage / f"segment_{index:04d}.mp4"
        if destination.resolve() in paths or destination.resolve() == music_path:
            raise RenderError("Render work directory collides with an input")
        focus_x, focus_y = clip.get("focus_x", .5), clip.get("focus_y", .5)
        filters = (
            f"scale={plan['width']}:{plan['height']}:force_original_aspect_ratio=increase:"
            "force_divisible_by=2,"
            f"crop={plan['width']}:{plan['height']}:(iw-ow)*{focus_x:.6f}:(ih-oh)*{focus_y:.6f},"
            f"fps=fps={plan['fps']}:round=near,"
            f"trim=duration={clip['duration']:.8f},setpts=PTS-STARTPTS,setsar=1,format=yuv420p"
        )
        base = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-threads", "2",
                "-filter_threads", "1", "-ss", f"{clip['start']:.8f}", "-i", str(paths[index]),
                "-an", "-vf", filters, "-r", str(plan["fps"]), "-fps_mode", "cfr", "-t", f"{clip['duration']:.8f}"]
        used_gpu = gpu
        try:
            _run(base + _codec(gpu) + ["-movflags", "+faststart", str(destination)],
                 log_file=stage / f"segment_{index:04d}.command.json")
        except RenderError as error:
            if gpu is None:
                raise
            with lock:
                fallbacks.append(f"Segment {index} GPU {gpu} failed; retried on CPU: {error}")
            used_gpu = None
            _run(base + _codec(None) + ["-movflags", "+faststart", str(destination)],
                 log_file=stage / f"segment_{index:04d}.cpu-retry.json")
        actual = _duration(probe_media(destination), "video")
        if actual + frame_tolerance < clip["duration"]:
            raise RenderError(f"Segment {index} ended early ({actual:.3f}s): "
                              "source has insufficient moving frames")
        with lock:
            device_records.append({"clip": index, "gpu": used_gpu,
                                   "encoder": "h264_nvenc" if used_gpu is not None else "libx264"})
        return destination

    def worker(gpu: int | None, indices: list[int]) -> list[tuple[int, Path]]:
        return [(i, encode_segment(i, gpu)) for i in indices]

    try:
        workers: list[int | None] = usable or [None]
        jobs = [(gpu, list(range(slot, len(paths), len(workers))))
                for slot, gpu in enumerate(workers)]
        segments: dict[int, Path] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(workers)) as pool:
            futures = [pool.submit(worker, gpu, indices) for gpu, indices in jobs if indices]
            for future in concurrent.futures.as_completed(futures):
                segments.update(future.result())
        graph = build_filter_graph(plan)
        graph_path = stage / "timeline.ffgraph"
        graph_path.write_text(graph, encoding="utf-8")
        base = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-filter_complex_threads", "1"]
        for i in range(len(paths)):
            base += ["-threads", "2", "-i", str(segments[i])]
        base += ["-threads", "2", "-ss", f"{plan['music'].get('start', 0):.8f}", "-i", str(music_path),
                 "-filter_complex_script", str(graph_path), "-map", "[vout]", "-map", "[aout]", "-r", str(plan["fps"]), "-fps_mode", "cfr",
                 "-t", f"{plan['duration']:.8f}"]
        final_gpu = usable[0] if usable else None
        temporary_fd, temporary_name = tempfile.mkstemp(prefix=output.stem + ".rendering-",
                                                        suffix=".mp4", dir=output.parent)
        os.close(temporary_fd)
        temporary_output = Path(temporary_name)
        if temporary_output in paths or temporary_output == music_path:
            raise RenderError("Temporary output collides with input media")
        suffix = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart",
                  str(temporary_output)]
        try:
            _run(base + _codec(final_gpu) + suffix, log_file=stage / "assemble-command.json")
        except RenderError as error:
            if final_gpu is None:
                raise
            fallbacks.append(f"Final GPU {final_gpu} encode failed; retried on CPU: {error}")
            final_gpu = None
            _run(base + _codec(None) + suffix, log_file=stage / "assemble-cpu-retry.json")
        result_metadata = probe_media(temporary_output)
        actual_duration = _duration(result_metadata, "video")
        if abs(actual_duration - plan["duration"]) > frame_tolerance + .001:
            raise RenderError(f"Output video duration {actual_duration:.3f}s does not match "
                              f"timeline {plan['duration']:.3f}s")
        os.replace(temporary_output, output)
        report = {
            "output": str(output), "duration": actual_duration,
            "work_dir": str(stage) if work_dir is not None else None,
            "expected_duration": plan["duration"], "fps": plan["fps"],
            "width": plan["width"], "height": plan["height"],
            "encoder": "h264_nvenc" if final_gpu is not None else "libx264",
            "final_gpu": final_gpu, "gpu_probe": gpu_report,
            "segment_devices": sorted(device_records, key=lambda record: record["clip"]),
            "fallbacks": fallbacks, "moving_transitions": True,
            "effect_backend": "FFmpeg procedural CPU filters; optional NVENC encoding",
            "gpu_encode_verified": any(r["gpu"] is not None for r in device_records),
        }
        if report_root is not None:
            serialized_report = json.dumps(report, ensure_ascii=False, indent=2)
            (stage / "render-report.json").write_text(serialized_report, encoding="utf-8")
            (report_root / "render-report.json").write_text(serialized_report, encoding="utf-8")
        return report
    finally:
        if temporary_output is not None and temporary_output.exists():
            temporary_output.unlink()
        if owned_temp is not None:
            owned_temp.cleanup()
