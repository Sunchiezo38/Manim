from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean
from typing import Any

from pydantic import BaseModel, Field

from .analysis import analyze_video, classify
from .config import load_config
from .media import probe, video_info
from .music import analyze_music
from .reporting import write_json


CLIP_PATTERN = re.compile(r"_(\d{8})_(\d{6})_\d{2}_(\d{3})\.(insv|lrv|insp)$", re.I)


class SessionClip(BaseModel):
    clip_id: str
    capture_start: datetime
    capture_end: datetime
    session_start_sec: float
    session_end_sec: float
    insv_files: list[str] = Field(default_factory=list)
    lrv_files: list[str] = Field(default_factory=list)
    associated_files: list[str] = Field(default_factory=list)
    duration: float
    raw_bytes: int
    proxy_bytes: int


class SessionManifest(BaseModel):
    session_id: str
    camera: str = "Insta360 X5"
    source_root: str
    started_at: datetime
    ended_at: datetime
    total_duration_sec: float
    total_raw_bytes: int
    clips: list[SessionClip]
    gaps: list[dict[str, Any]]


class CatalogEvent(BaseModel):
    event_id: str
    session_start: float
    session_end: float
    source_clip_ids: list[str]
    source_file: str
    source_start: float
    source_end: float
    core_start: float
    core_end: float
    event_type: str
    semantic_description: str
    objects: list[str] = Field(default_factory=list)
    tracked_objects: list[str] = Field(default_factory=list)
    road_context: str = "unknown"
    environment: str = "unknown"
    motion: float
    relative_motion: float
    visual_novelty: float
    excitement: float
    story_value: float
    continuity_value: float
    camera_interest: float
    best_yaw: float
    best_pitch: float
    best_fov: float = 90
    best_projection: str = "dfisheye"
    context_before_sec: float
    context_after_sec: float
    quality_score: float
    duplicate_similarity: float = 0.0
    accepted: bool
    reject_reason: str | None = None

    @property
    def duration(self) -> float:
        return self.source_end - self.source_start


class StoryWindow(BaseModel):
    window_id: str
    session_start: float
    session_end: float
    event_ids: list[str]
    title: str
    score: float


class SeriesShort(BaseModel):
    short_id: str
    session_range: tuple[float, float]
    story_window_ids: list[str]
    event_ids: list[str]
    target_duration: float
    planned_duration: float
    music: str
    music_offset: float
    reason: str
    cut_plans: list[dict] = Field(default_factory=list)
    chronology_violations: int = 0


class SeriesPlan(BaseModel):
    session_id: str
    requested_count: str
    actual_count: int
    strict_chronology: bool = True
    shorts: list[SeriesShort]


def _capture(path: Path) -> tuple[datetime, str] | None:
    match = CLIP_PATTERN.search(path.name)
    if not match:
        return None
    return datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M%S"), match.group(3)


def build_session_manifest(source: str | Path, groups: set[str] | None = None) -> SessionManifest:
    root = Path(source).resolve()
    files = sorted(p for p in root.iterdir() if p.is_file() and _capture(p))
    grouped: dict[str, list[Path]] = {}
    captures: dict[str, datetime] = {}
    for path in files:
        capture, clip_id = _capture(path)  # type: ignore[misc]
        if groups and clip_id not in groups:
            continue
        grouped.setdefault(clip_id, []).append(path)
        captures[clip_id] = min(captures.get(clip_id, capture), capture)
    if not grouped:
        raise FileNotFoundError(f"No X5 clip groups in {root}")
    start = min(captures.values())
    clips: list[SessionClip] = []
    for clip_id in sorted(grouped, key=lambda item: (captures[item], item)):
        members = grouped[clip_id]
        lrv = next((p for p in members if p.suffix.lower() == ".lrv"), None)
        insv = [p for p in members if p.suffix.lower() == ".insv"]
        duration = video_info(lrv)["duration"] if lrv else video_info(insv[0])["duration"]
        offset = (captures[clip_id] - start).total_seconds()
        clips.append(SessionClip(clip_id=clip_id, capture_start=captures[clip_id],
            capture_end=captures[clip_id] + timedelta(seconds=duration), session_start_sec=offset,
            session_end_sec=offset+duration, insv_files=[str(p) for p in insv],
            lrv_files=[str(p) for p in members if p.suffix.lower() == ".lrv"],
            associated_files=[str(p) for p in members if p.suffix.lower() not in {".insv", ".lrv"}],
            duration=duration, raw_bytes=sum(p.stat().st_size for p in insv),
            proxy_bytes=sum(p.stat().st_size for p in members if p.suffix.lower() == ".lrv")))
    gaps = []
    for previous, current in zip(clips, clips[1:]):
        gap = current.session_start_sec - previous.session_end_sec
        if gap > .5:
            gaps.append({"after_clip": previous.clip_id, "before_clip": current.clip_id,
                         "session_start": previous.session_end_sec, "session_end": current.session_start_sec,
                         "duration": gap})
    end = max(c.capture_end for c in clips)
    subset = f"-subset-{'-'.join(sorted(groups))}" if groups else ""
    session_id = f"x5-{start:%Y%m%d-%H%M%S}{subset}"
    return SessionManifest(session_id=session_id, source_root=str(root), started_at=start, ended_at=end,
        total_duration_sec=(end-start).total_seconds(), total_raw_bytes=sum(c.raw_bytes for c in clips),
        clips=clips, gaps=gaps)


def proxy_for(clip: SessionClip, cache_dir: Path) -> Path:
    if not clip.lrv_files:
        raise RuntimeError(f"Clip {clip.clip_id} has no LRV analysis proxy")
    source = Path(clip.lrv_files[0])
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / f"{clip.clip_id}_320p_2fps.mp4"
    valid = target.exists() and subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", str(target)],
                                                capture_output=True).returncode == 0
    if not valid:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(source), "-map", "0:v:0", "-vf", "fps=2,scale=320:-2",
                        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "29", str(target)], check=True)
    return target


def merge_event_windows(windows, clip: SessionClip, *, max_duration: float = 11.0) -> list[CatalogEvent]:
    if not windows:
        return []
    groups: list[list] = []
    for window in windows:
        kind = classify(window).type
        boring = kind in {"static", "boring_drive"}
        if groups:
            previous_kind = classify(groups[-1][-1]).type
            same_class = (previous_kind in {"static", "boring_drive"}) == boring
            span = window.end - groups[-1][0].start
            semantic_boundary = (abs(window.excitement_score-groups[-1][-1].excitement_score) > .18 or
                                 window.scene_change_score > .16) and span >= 5.0
            if same_class and not semantic_boundary and window.start-groups[-1][-1].end <= .6 and span <= max_duration:
                groups[-1].append(window)
                continue
        groups.append([window])
    events = []
    for index, group in enumerate(groups):
        scores = [w.excitement_score for w in group]
        strongest = max(group, key=lambda w: w.excitement_score)
        kind = classify(strongest).type
        before = min(2.0, group[0].start)
        after = min(2.0, clip.duration-group[-1].end)
        source_start = max(0.0, group[0].start-before)
        source_end = min(clip.duration, group[-1].end+after)
        excitement = mean(scores)
        boring = kind in {"static", "boring_drive"}
        accepted = not boring and excitement >= .13 and source_end-source_start >= 3.0
        events.append(CatalogEvent(event_id=f"{clip.clip_id}-e{index+1:04d}",
            session_start=clip.session_start_sec+source_start, session_end=clip.session_start_sec+source_end,
            source_clip_ids=[clip.clip_id], source_file=clip.lrv_files[0] if clip.lrv_files else clip.insv_files[0],
            source_start=source_start, source_end=source_end, core_start=strongest.start, core_end=strongest.end,
            event_type=kind, semantic_description=f"Visual {kind.replace('_', ' ')}; {strongest.reason}",
            environment="unknown", motion=mean(w.motion_score for w in group),
            relative_motion=mean(w.optical_flow_score for w in group), visual_novelty=mean(w.novelty_score for w in group),
            excitement=excitement, story_value=excitement*(0.5+0.5*strongest.novelty_score),
            continuity_value=1.0, camera_interest=strongest.density_score, best_yaw=180, best_pitch=45,
            context_before_sec=before, context_after_sec=after, quality_score=excitement,
            accepted=accepted, reject_reason=None if accepted else ("boring" if boring else "below quality/duration gate")))
    return events


def plan_story_windows(events: list[CatalogEvent], max_span: float = 180.0, max_gap: float = 90.0) -> list[StoryWindow]:
    accepted = sorted((e for e in events if e.accepted), key=lambda e: e.session_start)
    groups: list[list[CatalogEvent]] = []
    for event in accepted:
        if groups and event.session_start-groups[-1][-1].session_end <= max_gap and event.session_end-groups[-1][0].session_start <= max_span:
            groups[-1].append(event)
        else:
            groups.append([event])
    return [StoryWindow(window_id=f"w{index+1:03d}", session_start=group[0].session_start,
        session_end=group[-1].session_end, event_ids=[e.event_id for e in group],
        title=f"Chronological chapter {index+1}: {group[0].event_type} to {group[-1].event_type}",
        score=mean(e.story_value for e in group)) for index, group in enumerate(groups)]


def index_music(root: str | Path, destination: Path) -> list[dict]:
    files = sorted(p for p in Path(root).iterdir() if p.suffix.lower() in {".mp3", ".wav"})
    tracks = []
    for path in files:
        data = analyze_music(path)
        tracks.append({"path": str(path.resolve()), **data})
    write_json(destination, {"tracks": tracks})
    return tracks


def plan_series(manifest: SessionManifest, events: list[CatalogEvent], windows: list[StoryWindow], tracks: list[dict],
                count: str = "auto", target_duration: float = 35.0, min_duration: float = 20.0) -> SeriesPlan:
    event_map = {event.event_id: event for event in events}
    from .vision import event_similarity
    eligible = [window for window in windows if sum(event_map[e].duration for e in window.event_ids) >= min_duration]
    diverse, previous = [], None
    for window in eligible:
        representative = event_map[window.event_ids[0]]
        if previous is None or event_similarity(previous.model_dump(), representative.model_dump()) < .94:
            diverse.append(window); previous = representative
    eligible = diverse
    auto_count = max(1, round(sum(event_map[e].duration for window in eligible for e in window.event_ids) / target_duration)) if eligible else 0
    requested = auto_count if count == "auto" else int(count)
    limit = min(requested, len(eligible))
    shorts: list[SeriesShort] = []
    for index, window in enumerate(eligible[:limit]):
        selected, duration = [], 0.0
        for event_id in window.event_ids:
            event = event_map[event_id]
            incremental = event.duration if not selected else max(0.0, event.session_end-max(event.session_start, selected[-1].session_end))
            if duration + incremental > target_duration+10 and duration >= min_duration:
                break
            selected.append(event)
            duration += incremental
        if duration < min_duration:
            continue
        track = tracks[index % len(tracks)] if tracks else {"path": "", "duration": target_duration}
        offset_room = max(0.0, float(track.get("duration", 0))-duration)
        offset = (index * target_duration) % offset_room if offset_room else 0.0
        violations = sum(b.session_start < a.session_start for a, b in zip(selected, selected[1:]))
        cut_plans, timeline = [], 0.0
        beats = [float(beat)-offset for beat in track.get("beats", []) if offset <= float(beat) <= offset+duration+1]
        previous_end = None
        for left, right in zip(selected, selected[1:]):
            timeline += left.duration if previous_end is None else max(0.0, left.session_end-max(left.session_start, previous_end))
            previous_end = left.session_end
            nearest = min(beats, key=lambda beat: abs(beat-timeline), default=timeline)
            adjustment = (nearest-timeline)*1000
            speed = max(.90, min(1.12, timeline/nearest if nearest > 0 else 1.0))
            cut_plans.append({"event_before": left.event_id, "event_after": right.event_id,
                              "cut_reason": "semantic_boundary", "target_beat": nearest+offset,
                              "adjustment_ms": adjustment if abs(adjustment) <= 400 else 0.0,
                              "speed_factor": speed if abs(adjustment) <= 400 else 1.0,
                              "intentional_offbeat": abs(adjustment) > 400})
        shorts.append(SeriesShort(short_id=f"{len(shorts)+1:03d}",
            session_range=(selected[0].session_start, selected[-1].session_end), story_window_ids=[window.window_id],
            event_ids=[e.event_id for e in selected], target_duration=target_duration, planned_duration=duration,
            music=track["path"], music_offset=offset, reason=window.title, cut_plans=cut_plans,
            chronology_violations=violations))
    return SeriesPlan(session_id=manifest.session_id, requested_count=count, actual_count=len(shorts), shorts=shorts)


def cache_key(manifest: SessionManifest, config: dict) -> str:
    payload = {"pipeline_schema": "session-events-v0.5.0",
               "clips": [(c.clip_id, c.raw_bytes, c.proxy_bytes, c.duration) for c in manifest.clips], "analysis": config["analysis"]}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
