from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

from .media import prepare_media, refine_media, heuristic_analysis, probe, read_json, save_json


def _common_inputs(p: argparse.ArgumentParser):
    p.add_argument("--videos", nargs="+", type=Path, required=True)
    p.add_argument("--work", type=Path, default=Path("work"))
    p.add_argument("--sample-step", type=float, default=1.0)
    p.add_argument("--max-frames", type=int, default=180)


def _edit_options(p: argparse.ArgumentParser):
    p.add_argument("--music", type=Path, required=True)
    p.add_argument("--music-start", type=float, default=0)
    p.add_argument("--duration", type=float, default=24)
    p.add_argument("--width", type=int, default=1080)
    p.add_argument("--height", type=int, default=1920)
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--psychedelic-seconds", type=float, default=2.0)
    p.add_argument("--bpm", type=float)
    p.add_argument("--beat-offset", type=float)
    p.add_argument("--beat-backend", choices=["dsp", "beat-this"], default="dsp")
    p.add_argument("--beat-device", default="cpu")
    p.add_argument("--style-model", type=Path)
    p.add_argument("--preference-model", type=Path)
    p.add_argument("--seed", type=int, default=7)


def _render_options(p: argparse.ArgumentParser):
    p.add_argument("--output", type=Path, default=Path("output/reel.mp4"))
    p.add_argument("--cpu", action="store_true")
    p.add_argument("--gpus", default="0,1", help="Independent NVENC GPU indices; actual devices are probed first")


def _slice_music(music: dict, start: float, duration: float) -> dict:
    import math
    if not math.isfinite(start) or start < 0 or not math.isfinite(duration) or duration <= 0 or start + duration > music["duration"] + 0.001:
        raise ValueError("Music start/duration out of range")
    data = {**music, "duration": music["duration"] - start, "source_start": start}
    for key in ("beats", "onsets", "downbeats"):
        if key in music:
            data[key] = [float(t - start) for t in music[key] if start <= t < start + duration + 5]
    for key in ("energy", "style_sections"):
        if key in music:
            data[key] = [{**s, "time": float(s["time"] - start)} for s in music[key] if start <= s["time"] < start + duration + 5]
    return data


def build_plan(args, manifest: dict, analysis: dict) -> dict:
    from .music import analyze_music
    from .planner import make_plan
    music = analyze_music(args.music, bpm=args.bpm, beat_offset=args.beat_offset)
    if args.beat_backend == "beat-this":
        if args.bpm is not None or args.beat_offset is not None:
            raise ValueError("Use manual BPM/offset with --beat-backend dsp")
        from .learned_beats import apply_learned_beats
        music = apply_learned_beats(music, args.beat_device)
    if args.style_model:
        from .style import analyze_style
        music["style_sections"] = analyze_style(args.music, read_json(args.style_model))
    save_json(args.work / "music.json", music)
    sliced = _slice_music(music, args.music_start, args.duration)
    preference = read_json(args.preference_model) if args.preference_model else None
    plan = make_plan(manifest, analysis, sliced, duration=args.duration, width=args.width, height=args.height,
                     fps=args.fps, psychedelic_seconds=args.psychedelic_seconds, seed=args.seed, preference_model=preference)
    plan["music"]["start"] = args.music_start
    plan["analysis_mode"] = analysis.get("mode", "imported")
    plan["source_fingerprints"] = {asset["id"]: asset.get("sha256") for asset in manifest["assets"]}
    plan.setdefault("warnings", []).extend(analysis.get("warnings", []))
    if plan["analysis_mode"] == "heuristic-preview":
        plan.setdefault("warnings", []).append("Preview uses motion heuristics, not semantic Codex analysis.")
    if "style_sections" in sliced:
        plan["style_sections"] = sliced["style_sections"]
    save_json(args.work / "plan.json", plan)
    print(f"Plan: {len(plan['clips'])} clips, {len(plan['transitions'])} transitions; {plan['duration']:.3f}s")
    for warning in plan.get("warnings", []):
        print(f"NOTE: {warning}")
    return plan


def do_render(args, plan):
    from .render import render_plan
    gpu_ids = [int(i.strip()) for i in args.gpus.split(",") if i.strip()]
    report = render_plan(plan, args.output, work_dir=args.work / "render", gpu_ids=gpu_ids, cpu=args.cpu)
    save_json(args.work / "render_report.json", report)
    print(f"Saved: {args.output.resolve()}")
    return report


def doctor() -> dict:
    report = {"python": sys.version.split()[0], "tools": {name: shutil.which(name) for name in ("ffmpeg", "ffprobe", "codex", "nvidia-smi")}}
    if report["tools"]["nvidia-smi"]:
        r = subprocess.run(["nvidia-smi", "--query-gpu=index,name,memory.total", "--format=csv,noheader"], capture_output=True, text=True, timeout=20)
        report["gpus"] = r.stdout.strip().splitlines()
    else:
        report["gpus"] = []
    report["note"] = "Codex CLI is a local client to a remote model. GPU memory is separate; FFmpeg procedural filters use CPU and segment encoding may use both NVENC devices."
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="karton-phonk", description="Karton companion: sampled-frame Codex analysis, beat edits and moving transitions. No direct model API.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor")
    prepare = commands.add_parser("prepare", help="Sample sources and prepare manual Codex review")
    _common_inputs(prepare)
    analyze = commands.add_parser("analyze", help="Automatic analysis through your signed-in local Codex CLI")
    _common_inputs(analyze)
    analyze.add_argument("--model", default="gpt-6-astra")
    analyze.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    analyze.add_argument("--refine", action="store_true", help="Spend another Codex pass on dense candidate frame sequences")
    plan = commands.add_parser("plan")
    plan.add_argument("--work", type=Path, default=Path("work"))
    plan.add_argument("--analysis", type=Path)
    plan.add_argument("--review-sidecar", type=Path, help="Source binding metadata generated by prepare for a manual JSON review")
    plan.add_argument("--allow-heuristic-preview", action="store_true", help="Explicitly allow a previously saved motion-only preview")
    _edit_options(plan)
    render = commands.add_parser("render")
    render.add_argument("--plan", type=Path, required=True)
    render.add_argument("--work", type=Path, default=Path("work"))
    _render_options(render)
    run = commands.add_parser("run", help="Full pipeline; semantic Codex review by default")
    _common_inputs(run)
    _edit_options(run)
    _render_options(run)
    run.add_argument("--model", default="gpt-6-astra")
    run.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    run.add_argument("--refine", action="store_true")
    run.add_argument("--analysis", type=Path, help="Reuse a validated review JSON instead of a new model run")
    run.add_argument("--review-sidecar", type=Path)
    run.add_argument("--heuristic-preview", action="store_true", help="Explicit motion-only demo; never treated as AI semantic review")
    train = commands.add_parser("train-style", help="Fit acoustic activity clusters, not edit taste")
    train.add_argument("--tracks", nargs="+", type=Path, required=True)
    train.add_argument("--output", type=Path, default=Path("models/phonk-style.json"))
    preferences = commands.add_parser("train-preferences", help="Train from real human ratings only")
    preferences.add_argument("--ratings", type=Path, required=True)
    preferences.add_argument("--output", type=Path, default=Path("models/preferences.json"))
    demo = commands.add_parser("demo", help="Create moving synthetic sources with a locally generated beat")
    demo.add_argument("--work", type=Path, default=Path("demo/work"))
    demo.add_argument("--output", type=Path, default=Path("demo/karton-phonk-demo.mp4"))
    demo.add_argument("--width", type=int, default=360)
    demo.add_argument("--height", type=int, default=640)
    args = parser.parse_args(argv)
    try:
        if args.command == "doctor":
            print(json.dumps(doctor(), ensure_ascii=False, indent=2))
        elif args.command == "train-style":
            from .style import train_style
            print(json.dumps(train_style(args.tracks, args.output), ensure_ascii=False, indent=2))
        elif args.command == "train-preferences":
            from .preferences import train_preferences
            print(json.dumps(train_preferences(args.ratings, args.output), ensure_ascii=False, indent=2))
        elif args.command == "demo":
            from .demo import create_demo
            create_demo(args.work, args.output, args.width, args.height)
        elif args.command in ("prepare", "analyze", "run"):
            from .codex_bridge import prepare_review, run_review, load_review
            manifest = prepare_media(args.videos, args.work, args.sample_step, args.max_frames)
            if args.command == "prepare":
                result = prepare_review(manifest, args.work / "review")
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            if args.command == "run" and args.analysis:
                analysis = load_review(read_json(args.analysis), manifest, sidecar=read_json(args.review_sidecar) if args.review_sidecar else None, allow_heuristic=args.heuristic_preview)
            elif args.command == "run" and args.heuristic_preview:
                analysis = heuristic_analysis(manifest)
            else:
                analysis = run_review(manifest, args.work / "review", model=args.model, effort=args.effort)
                if args.refine and analysis["moments"]:
                    refined = refine_media(manifest, analysis, args.work)
                    analysis = run_review(refined, args.work / "refined_review", model=args.model, effort=args.effort)
            save_json(args.work / "analysis.json", analysis)
            if args.command == "run":
                do_render(args, build_plan(args, manifest, analysis))
        elif args.command == "plan":
            from .codex_bridge import load_review
            manifest = read_json(args.work / "manifest.json")
            analysis = load_review(read_json(args.analysis or args.work / "analysis.json"), manifest, sidecar=read_json(args.review_sidecar) if args.review_sidecar else None, allow_heuristic=args.allow_heuristic_preview)
            build_plan(args, manifest, analysis)
        elif args.command == "render":
            do_render(args, read_json(args.plan))
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0
