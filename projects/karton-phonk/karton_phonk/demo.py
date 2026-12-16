"""Reproducible demo: synthetic moving footage and a synthetic rhythm track."""
from __future__ import annotations

from pathlib import Path
import subprocess
import time

from .media import prepare_media, heuristic_analysis, save_json


def create_demo(work: Path, output: Path, width: int = 360, height: int = 640) -> dict:
    from .music import analyze_music
    from .planner import make_plan
    from .render import render_plan
    if width % 2 or height % 2 or min(width, height) < 64:
        raise ValueError("Demo dimensions must be even and at least 64")
    root = Path(__file__).resolve().parent.parent
    work = Path(work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    music_path = work / "demo-beat.wav"
    # Local synthetic pulse train at 120 BPM. No media downloads required.
    import wave
    import numpy as np
    sample_rate = 44100
    t = np.arange(sample_rate * 36) / sample_rate
    phase = t % .5
    beat = .75 * np.exp(-14*phase) * np.sin(2*np.pi*80*phase)
    click = .10 * np.exp(-80*(t % .25)) * np.sin(2*np.pi*1800*t)
    with wave.open(str(music_path), 'wb') as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(sample_rate)
        audio.writeframes(((beat+click)*28000).astype('<i2').tobytes())
    sources = work / "sources"
    sources.mkdir(parents=True, exist_ok=True)
    for i in range(4):
        path = sources / f"moving_source_{i+1}.mp4"
        # Synthetic test patterns, visibly marked; no claim these are Ray-Ban shots.
        filters = f"testsrc2=size={width}x{height}:rate=30:duration=18,hue=h={i * 77}"
        if Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf").is_file():
            filters += (",drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf:"
                        f"text='SYNTHETIC SOURCE {i+1}':fontcolor=white:fontsize={max(14,width//18)}:"
                        "x=(w-tw)/2:y=h*0.1:box=1:boxcolor=black@0.75:boxborderw=8")
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", filters,
                        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-threads", "2", str(path)], check=True, timeout=180)
    manifest = prepare_media([sources], work, sample_step=1.0, max_frames=24)
    analysis = heuristic_analysis(manifest)
    # All footage is synthetic, so semantics would add no evidence here.
    # Use the full known synthetic source range to give the planner generous handles.
    for moment in analysis["moments"]:
        asset = next(a for a in manifest["assets"] if a["id"] == moment["asset_id"])
        moment["start"], moment["end"] = 0.0, asset["duration"]
        moment["label"] = f"Synthetic moving source {asset['id']}"
    save_json(work / "analysis.json", analysis)
    music = analyze_music(music_path)
    style_path = root / "models" / "phonk_activity.json"
    if style_path.is_file():
        from .style import analyze_style
        from .media import read_json
        music["style_sections"] = analyze_style(music_path, read_json(style_path))
    save_json(work / "music.json", music)
    plan = make_plan(manifest, analysis, music, duration=24, width=width, height=height, fps=30)
    plan["analysis_mode"] = "heuristic-preview"
    plan["demo_note"] = "Synthetic moving video + synthetic beat; no Codex semantic or GPU execution claimed"
    save_json(work / "plan.json", plan)
    started = time.monotonic()
    report = render_plan(plan, output, work_dir=work / "render", cpu=True)
    report["elapsed_render_seconds"] = round(time.monotonic() - started, 2)
    report["demo_note"] = plan["demo_note"]
    save_json(work / "render_report.json", report)
    print(f"Demo saved: {Path(output).resolve()}, {report['duration']}s, {len(plan['clips'])} shots, {plan['psychedelic_count']} psychedelic transitions", flush=True)
    return report
