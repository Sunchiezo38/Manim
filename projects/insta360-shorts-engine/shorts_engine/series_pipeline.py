from __future__ import annotations

import json
from pathlib import Path
from statistics import mean, median

from .analysis import analyze_video
from .config import load_config
from .reporting import write_json
from .session import (CatalogEvent, SeriesPlan, SessionManifest, build_session_manifest, cache_key,
                      index_music, merge_event_windows, plan_series, plan_story_windows, proxy_for)


def _write_event_review(session_dir: Path, events: list[CatalogEvent]) -> None:
    rows = []
    for event in events:
        state = "accepted" if event.accepted else f"rejected: {event.reject_reason}"
        rows.append(f"<tr><td>{event.event_id}</td><td>{event.session_start:.1f}–{event.session_end:.1f}</td>"
                    f"<td>{event.duration:.1f}s</td><td>{event.event_type}</td><td>{event.semantic_description}</td>"
                    f"<td>{event.quality_score:.3f}</td><td>{state}</td><td>yaw {event.best_yaw:.0f}, pitch {event.best_pitch:.0f}</td></tr>")
    html = """<!doctype html><meta charset='utf-8'><title>Event catalog</title>
<style>body{font:14px system-ui;margin:30px}table{border-collapse:collapse}td,th{padding:7px;border:1px solid #bbb}.accepted{color:green}</style>
<h1>Chronological event catalog</h1><table><tr><th>ID</th><th>Session time</th><th>Duration</th><th>Type</th><th>Description</th><th>Score</th><th>State</th><th>View</th></tr>""" + "".join(rows) + "</table>"
    (session_dir / "event_review.html").write_text(html, encoding="utf-8")


def preprocess(source: str, output: str, groups: set[str] | None = None, index_only: bool = False) -> tuple[Path, bool]:
    config = load_config()
    manifest = build_session_manifest(source, groups)
    session_dir = Path(output).resolve() / "sessions" / manifest.session_id
    session_dir.mkdir(parents=True, exist_ok=True)
    key = cache_key(manifest, config)
    cache_file = session_dir / "cache_manifest.json"
    catalog_file = session_dir / "event_catalog.json"
    if cache_file.exists() and catalog_file.exists():
        old = json.loads(cache_file.read_text(encoding="utf-8"))
        if old.get("cache_key") == key and old.get("complete"):
            return session_dir, True
    write_json(session_dir / "session_manifest.json", manifest)
    write_json(session_dir / "media_index.json", {"clips": [c.model_dump(mode="json") for c in manifest.clips]})
    if index_only:
        write_json(cache_file, {"cache_key": key, "complete": False, "stages": ["manifest", "media_index"],
                                "next_stage": "proxy_analysis"})
        return session_dir, False
    proxy_index, scene_index, events = [], [], []
    cache_dir = session_dir / ".cache" / "proxy"
    for clip in manifest.clips:
        proxy = proxy_for(clip, cache_dir)
        proxy_index.append({"clip_id": clip.clip_id, "proxy": str(proxy), "source_lrv": clip.lrv_files,
                            "final_source_allowed": False})
        windows = analyze_video(proxy, config)
        for window in windows:
            window.source_file = clip.lrv_files[0]
        scene_index.extend({"clip_id": clip.clip_id, **window.model_dump()} for window in windows)
        events.extend(merge_event_windows(windows, clip))
    events.sort(key=lambda event: event.session_start)
    from .vision import event_similarity
    for previous, current in zip(events, events[1:]):
        current.duplicate_similarity = event_similarity(previous.model_dump(), current.model_dump())
    windows = plan_story_windows(events)
    write_json(session_dir / "proxy_index.json", proxy_index)
    write_json(session_dir / "scene_index.json", scene_index)
    write_json(session_dir / "motion_features.json", scene_index)
    write_json(session_dir / "detections.json", {"backend": "none", "detections": []})
    write_json(session_dir / "tracks.json", {"backend": "none", "tracks": []})
    write_json(session_dir / "semantic_events.json", {"backend": "heuristics", "events": []})
    write_json(catalog_file, [event.model_dump(mode="json") | {"duration": event.duration} for event in events])
    write_json(session_dir / "story_windows.json", [window.model_dump(mode="json") for window in windows])
    accepted = [event for event in events if event.accepted]
    durations = [event.duration for event in accepted]
    metrics = {"source_duration": sum(clip.duration for clip in manifest.clips),
               "session_span_duration": manifest.total_duration_sec, "interesting_duration": sum(durations),
               "event_count": len(events), "accepted_events": len(accepted), "rejected_events": len(events)-len(accepted),
               "boring_intervals": sum(not event.accepted for event in events),
               "mean_event_duration": mean(durations) if durations else 0, "median_event_duration": median(durations) if durations else 0,
               "min_event_duration": min(durations, default=0), "max_event_duration": max(durations, default=0),
               "microcut_percent": 100*sum(d < 2 for d in durations)/len(durations) if durations else 0}
    metrics["duplicate_rate"] = (sum(event.duplicate_similarity >= .94 for event in accepted)/len(accepted)) if accepted else 0
    write_json(session_dir / "quality_metrics.json", metrics)
    _write_event_review(session_dir, events)
    write_json(cache_file, {"cache_key": key, "complete": True, "stages": ["manifest", "proxy", "scene", "events"]})
    return session_dir, False


def load_session(work: str | Path, session: str) -> tuple[Path, SessionManifest, list[CatalogEvent]]:
    sessions = Path(work).resolve() / "sessions"
    if session == "latest":
        choices = sorted((p for p in sessions.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
        if not choices:
            raise FileNotFoundError("No preprocessed sessions")
        session_dir = choices[0]
    else:
        session_dir = sessions / session
    manifest = SessionManifest.model_validate_json((session_dir / "session_manifest.json").read_text(encoding="utf-8"))
    raw = json.loads((session_dir / "event_catalog.json").read_text(encoding="utf-8"))
    events = [CatalogEvent.model_validate({k: v for k, v in item.items() if k != "duration"}) for item in raw]
    return session_dir, manifest, events


def create_series(work: str, session: str, music: str, count: str, target: float) -> Path:
    session_dir, manifest, events = load_session(work, session)
    windows = plan_story_windows(events)
    tracks = index_music(music, session_dir / "music_library.json")
    plan = plan_series(manifest, events, windows, tracks, count, target)
    destination = session_dir / "series_plan.json"
    write_json(destination, plan)
    write_series_report(session_dir, plan)
    return destination


def write_series_report(session_dir: Path, plan: SeriesPlan) -> None:
    cards = "".join(f"<section><h2>Short {s.short_id}</h2><p>Session {s.session_range[0]:.1f}–{s.session_range[1]:.1f}; "
                    f"{len(s.event_ids)} events; {s.planned_duration:.1f}s; music {Path(s.music).name}; violations {s.chronology_violations}</p></section>"
                    for s in plan.shorts)
    strip = " ".join(f"|--S{s.short_id} {s.session_range[0]:.0f}–{s.session_range[1]:.0f}--|" for s in plan.shorts)
    html = f"<!doctype html><meta charset='utf-8'><title>Shorts series</title><style>body{{font:15px system-ui;margin:30px}}</style><h1>Series plan</h1><pre>SESSION {strip}</pre>{cards}"
    (session_dir / "series_report.html").write_text(html, encoding="utf-8")


def require_raw_backend(plan_path: str | Path) -> None:
    plan = SeriesPlan.model_validate_json(Path(plan_path).read_text(encoding="utf-8"))
    if plan.actual_count == 0:
        raise RuntimeError("Series plan contains no quality-approved shorts")
    raise RuntimeError("RAW_FINAL_BACKEND_UNAVAILABLE: series is planned, but LRV is analysis-only. Install/configure the official callable Insta360 Media SDK backend before production rendering.")
