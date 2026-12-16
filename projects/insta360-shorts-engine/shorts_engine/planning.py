from __future__ import annotations

from .models import CameraPath, Candidate, EditClip, EditPlan
from .music import nearest_beat


ROLES = ("HOOK", "CONTEXT", "BUILD", "ACTION", "PEAK", "END")


def overlaps(a: Candidate, b: Candidate, ratio: float = .65) -> bool:
    if a.source_file != b.source_file:
        return False
    intersection = max(0.0, min(a.end, b.end) - max(a.start, b.start))
    return intersection / max(.001, min(a.duration, b.duration)) >= ratio


def rank_candidates(candidates: list[Candidate], diversity_weight: float = .6) -> list[Candidate]:
    selected: list[Candidate] = []
    remaining = sorted(candidates, key=lambda x: (-x.excitement_score, x.source_file, x.start))
    while remaining:
        best = max(remaining, key=lambda c: (c.excitement_score + diversity_weight *
            (0 if any(s.event_type == c.event_type for s in selected[-2:]) else .15), -c.start))
        selected.append(best)
        remaining = [c for c in remaining if c is not best and not overlaps(c, best)]
    return selected


def smooth_angles(values: list[float], alpha: float, max_delta: float) -> list[float]:
    if not values:
        return []
    output = [values[0]]
    for value in values[1:]:
        delta = ((value - output[-1] + 180) % 360) - 180
        output.append(output[-1] + max(-max_delta, min(max_delta, delta * (1-alpha))))
    return output


def build_plan(candidates: list[Candidate], music_path: str, music: dict, config: dict) -> EditPlan:
    ranked = rank_candidates(candidates, config["selection"]["diversity_weight"])
    target = min(float(config["target_duration_sec"]), float(music["duration"]))
    chosen: list[Candidate] = []
    total = 0.0
    index = 0
    while ranked and total < target - .05:
        candidate = ranked[index % len(ranked)]
        available = min(candidate.duration, float(config["selection"]["max_clip_sec"]), target-total)
        minimum = float(config["selection"]["min_clip_sec"])
        usable_beats = [beat for beat in music["beats"] if total + minimum <= beat <= total + available]
        if usable_beats:
            available = usable_beats[-1] - total
        if available >= minimum:
            chosen.append(candidate.model_copy(update={"end": candidate.start+available, "duration": available}))
            total += available
        index += 1
        if index >= len(ranked) * 3:
            break
    yaws = smooth_angles([c.suggested_yaw for c in chosen], config["camera"]["camera_smoothing"],
                         config["camera"]["max_yaw_speed_deg_sec"] * 2)
    clips: list[EditClip] = []
    timeline = 0.0
    for index, (candidate, yaw) in enumerate(zip(chosen, yaws)):
        beat, error = nearest_beat(timeline, music["beats"])
        role = ROLES[min(len(ROLES)-1, int(index * len(ROLES) / max(1, len(chosen))))]
        clips.append(EditClip(source=candidate.source_file, source_start=candidate.start, source_end=candidate.end,
            timeline_start=timeline, timeline_end=timeline+candidate.duration, event_type=candidate.event_type,
            score=candidate.excitement_score, reason=candidate.selection_reason, story_role=role,
            beat_time=beat, beat_error_ms=error,
            camera=CameraPath(yaw_start=yaw, yaw_end=yaw, pitch_start=candidate.suggested_pitch,
                pitch_end=candidate.suggested_pitch, fov_start=candidate.suggested_fov, fov_end=candidate.suggested_fov)))
        timeline += candidate.duration
    return EditPlan(duration=timeline, music=music_path, clips=clips, seed=int(config["seed"]))


def validate_beats(plan: EditPlan, tolerance_ms: float) -> dict:
    errors = [clip.beat_error_ms for clip in plan.clips[1:] if clip.beat_error_ms is not None]
    within = sum(error <= tolerance_ms for error in errors)
    return {"total_cuts": len(errors), "cuts_within_tolerance": within,
            "percentage_within_tolerance": (100 * within / len(errors)) if errors else 100.0,
            "mean_beat_error_ms": sum(errors)/len(errors) if errors else 0.0,
            "max_beat_error_ms": max(errors, default=0.0), "tolerance_ms": tolerance_ms}
