from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import cv2

from .analysis import analyze_video, classify, make_candidates
from .config import load_config
from .media import discover_videos
from .music import analyze_music
from .planning import build_plan, validate_beats
from .render import render
from .reporting import write_json, write_report
from .series_pipeline import create_series, load_session, preprocess, require_raw_backend
from .raw_backend import discover_sdk


def doctor(raw: bool = False) -> int:
    cuda = bool(cv2.cuda.getCudaEnabledDeviceCount()) if hasattr(cv2, "cuda") else False
    checks = {
        "python": {"ok": sys.version_info >= (3, 11), "detail": platform.python_version()},
        "ffmpeg": {"ok": shutil.which("ffmpeg") is not None, "detail": shutil.which("ffmpeg")},
        "ffprobe": {"ok": shutil.which("ffprobe") is not None, "detail": shutil.which("ffprobe")},
        "opencv": {"ok": True, "detail": cv2.__version__},
        "gpu_cuda": {"ok": cuda, "detail": f"devices={cv2.cuda.getCudaEnabledDeviceCount() if hasattr(cv2, 'cuda') else 0}"},
        "insta360_sdk": {"ok": bool(os.getenv("INSTA360_SDK_PATH")), "detail": os.getenv("INSTA360_SDK_PATH", "not configured; stitched MP4 works")},
        "semantic_backend": {"ok": True, "detail": "heuristics"},
        "write_permissions": {"ok": os.access(Path.cwd(), os.W_OK), "detail": str(Path.cwd())},
    }
    print(json.dumps(checks, indent=2))
    if raw:
        print(json.dumps(discover_sdk(), indent=2))
    required = ("python", "ffmpeg", "ffprobe", "opencv", "write_permissions")
    return 0 if all(checks[key]["ok"] for key in required) else 1


def _job_dir(output: str | Path) -> Path:
    root = Path(output).resolve()
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate = root / stamp
    suffix = 1
    while candidate.exists():
        candidate = root / f"{stamp}-{suffix}"
        suffix += 1
    candidate.mkdir()
    return candidate


def analyze(input_value: str, output: str, config_path: str | None = None) -> Path:
    config = load_config(config_path)
    job_dir = _job_dir(output)
    windows = []
    for video in discover_videos(input_value):
        windows.extend(analyze_video(video, config))
    candidates, rejected = make_candidates(windows, config)
    write_json(job_dir / "analysis.json", [x.model_dump() for x in windows])
    write_json(job_dir / "events.json", [classify(x).model_dump() for x in windows])
    write_json(job_dir / "candidates.json", [x.model_dump() for x in candidates])
    write_json(job_dir / "rejected_candidates.json", [x.model_dump() for x in rejected])
    write_json(job_dir / "config_used.json", config)
    print(job_dir)
    return job_dir


def build(input_value: str, music_path: str, output: str, config_path: str | None = None) -> Path:
    config = load_config(config_path)
    job_dir = _job_dir(output)
    windows = []
    for video in discover_videos(input_value):
        windows.extend(analyze_video(video, config))
    candidates, rejected = make_candidates(windows, config)
    if not candidates:
        raise RuntimeError("Analysis produced no renderable candidates")
    music = analyze_music(Path(music_path).resolve())
    plan = build_plan(candidates, str(Path(music_path).resolve()), music, config)
    if not plan.clips:
        raise RuntimeError("Story planner produced an empty edit plan")
    beats = validate_beats(plan, config["music"]["max_cut_beat_error_ms"])
    write_json(job_dir / "analysis.json", [x.model_dump() for x in windows])
    write_json(job_dir / "events.json", [classify(x).model_dump() for x in windows])
    write_json(job_dir / "candidates.json", [x.model_dump() for x in candidates])
    write_json(job_dir / "rejected_candidates.json", [x.model_dump() for x in rejected])
    write_json(job_dir / "music_analysis.json", music)
    write_json(job_dir / "edit_plan.json", plan)
    write_json(job_dir / "beat_validation.json", beats)
    write_json(job_dir / "config_used.json", config)
    manifest = render(plan, job_dir, config)
    fallbacks = ["heuristic semantics (no VLM)", "OpenCV motion/density analysis (no object detector)"]
    if any(item["backend"] == "flat_center_crop" for item in manifest["clips"]):
        fallbacks.append("flat center crop for non-equirectangular input")
    write_json(job_dir / "render_manifest.json", manifest)
    write_report(job_dir, plan, beats, manifest, fallbacks)
    print(job_dir)
    return job_dir


def inspect_job(value: str) -> int:
    path = Path(value).resolve()
    for name in ("render_manifest.json", "beat_validation.json", "edit_plan.json"):
        file = path / name
        print(f"\n{name}:\n{file.read_text(encoding='utf-8') if file.exists() else 'MISSING'}")
    return 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="shorts-engine")
    commands = root.add_subparsers(dest="command", required=True)
    doctor_parser = commands.add_parser("doctor")
    doctor_parser.add_argument("--raw", action="store_true")
    for name in ("analyze", "build"):
        command = commands.add_parser(name)
        command.add_argument("--input", required=True)
        command.add_argument("--output", required=True)
        command.add_argument("--config")
        if name == "build":
            command.add_argument("--music", required=True)
    command = commands.add_parser("inspect")
    command.add_argument("job")
    command = commands.add_parser("preprocess")
    command.add_argument("--input", required=True)
    command.add_argument("--output", default="work")
    command.add_argument("--groups", help=argparse.SUPPRESS)
    command.add_argument("--index-only", action="store_true", help="Create the cheap full-session PASS 1 index only")
    command = commands.add_parser("events")
    command.add_argument("--session", default="latest")
    command.add_argument("--work", default="work")
    command = commands.add_parser("plan-series")
    command.add_argument("--session", default="latest")
    command.add_argument("--work", default="work")
    command.add_argument("--music", required=True)
    command.add_argument("--count", default="auto")
    command.add_argument("--target-duration", type=float, default=35)
    command = commands.add_parser("render-series")
    command.add_argument("--session", default="latest")
    command.add_argument("--work", default="work")
    command.add_argument("--plan", required=True)
    command = commands.add_parser("auto")
    command.add_argument("--input", required=True)
    command.add_argument("--output", default="work")
    command.add_argument("--music", required=True)
    command.add_argument("--count", default="auto")
    command.add_argument("--target-duration", type=float, default=35)
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "doctor":
            return doctor(args.raw)
        if args.command == "analyze":
            analyze(args.input, args.output, args.config)
            return 0
        if args.command == "build":
            build(args.input, args.music, args.output, args.config)
            return 0
        if args.command == "preprocess":
            session_dir, reused = preprocess(args.input, args.output, set(args.groups.split(",")) if args.groups else None, args.index_only)
            print(json.dumps({"session": str(session_dir), "cache_reused": reused}, indent=2))
            return 0
        if args.command == "events":
            session_dir, _, events = load_session(args.work, args.session)
            print(json.dumps({"session": str(session_dir), "events": len(events),
                              "accepted": sum(event.accepted for event in events),
                              "catalog": str(session_dir / "event_catalog.json")}, indent=2))
            return 0
        if args.command == "plan-series":
            print(create_series(args.work, args.session, args.music, args.count, args.target_duration))
            return 0
        if args.command == "render-series":
            require_raw_backend(args.plan)
            return 0
        if args.command == "auto":
            session_dir, reused = preprocess(args.input, args.output)
            plan_path = create_series(args.output, session_dir.name, args.music, args.count, args.target_duration)
            print(json.dumps({"session": str(session_dir), "cache_reused": reused, "plan": str(plan_path)}, indent=2))
            require_raw_backend(plan_path)
            return 0
        return inspect_job(args.job)
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
