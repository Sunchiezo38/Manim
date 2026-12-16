"""Beat-centred edit decisions, without inventing semantic video understanding.

This module consumes the moments selected by Codex (or explicitly labelled demo
moments).  It never manufactures an event description from a motion score.
Times on the output timeline are quantised to whole frames.  A transition is an
overlap of two *moving* source intervals, centred on an observed musical beat.
"""
from __future__ import annotations

import math
import random
from pathlib import Path
from typing import Any


ORDINARY_TRANSITIONS = (
    "slideleft", "slideright", "slideup", "slidedown", "smoothleft",
    "smoothright", "circleopen", "circleclose", "radial", "distance",
    "wipeleft", "wiperight", "dissolve", "pixelize", "fadeblack", "fadewhite",
)
PSYCHEDELIC_TRANSITIONS = (
    "psychedelic_wave", "psychedelic_prism", "psychedelic_tunnel",
)


def _number(value: Any, label: str, low: float | None = None,
            high: float | None = None) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a finite number")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a finite number") from exc
    if not math.isfinite(result):
        raise ValueError(f"{label} must be finite")
    if low is not None and result < low:
        raise ValueError(f"{label} must be >= {low}")
    if high is not None and result > high:
        raise ValueError(f"{label} must be <= {high}")
    return result


def _energy(music: dict, time: float) -> float:
    values = music.get("energy", [])
    if values:
        entry = min(values, key=lambda item: abs(float(item["time"]) - time))
        level = min(1.0, max(0.0, float(entry["value"])))
    else:
        level = 0.65
    # An optional model trained on acoustic features contributes to pacing.
    # Its activity label is not a claim that the model understands musical taste.
    sections = music.get("style_sections", [])
    if sections:
        section = min(sections, key=lambda item: abs(float(item["time"]) - time))
        activity = min(1.0, max(0.0, float(section["energy"])))
        level = 0.75*level + 0.25*activity
    return level


def _subtract_intervals(start: float, end: float,
                        occupied: list[tuple[float, float]]) -> list[tuple[float, float]]:
    free = [(start, end)]
    for used_start, used_end in sorted(occupied):
        remaining = []
        for left, right in free:
            if used_end <= left or used_start >= right:
                remaining.append((left, right))
            else:
                if used_start > left:
                    remaining.append((left, used_start))
                if used_end < right:
                    remaining.append((used_end, right))
        free = remaining
    return free


def _motion(asset: dict, time: float) -> float:
    samples = asset.get("samples", [])
    if not samples:
        return 0.5
    sample = min(samples, key=lambda item: abs(float(item["time"]) - time))
    return min(1.0, max(0.0, float(sample.get("motion", 0.5))))


def _validated_moments(manifest: dict, analysis: dict) -> tuple[dict, list[dict]]:
    assets = {}
    for raw in manifest.get("assets", []):
        key = str(raw["id"])
        if key in assets:
            raise ValueError(f"Duplicate asset id: {key}")
        duration = _number(raw["duration"], f"asset {key} duration", 0.001)
        if not raw.get("path"):
            raise ValueError(f"asset {key} has no path")
        assets[key] = {**raw, "id": key, "duration": duration}
    if not assets:
        raise ValueError("No video assets; prepare the source videos first")
    moments = []
    for index, raw in enumerate(analysis.get("moments", [])):
        key = str(raw.get("asset_id", ""))
        if key not in assets:
            raise ValueError(f"moment {index} refers to unknown asset {key}")
        start = _number(raw.get("start"), f"moment {index} start", 0)
        end = _number(raw.get("end"), f"moment {index} end", 0)
        if end <= start or end > assets[key]["duration"] + 1e-6:
            raise ValueError(f"moment {index} falls outside source duration")
        moments.append({
            **raw, "asset_id": key, "start": start, "end": end,
            "score": _number(raw.get("score", 0.5), f"moment {index} score", 0, 1),
            "energy": _number(raw.get("energy", 0.5), f"moment {index} energy", 0, 1),
            "focus_x": _number(raw.get("focus_x", 0.5), f"moment {index} focus_x", 0, 1),
            "focus_y": _number(raw.get("focus_y", 0.5), f"moment {index} focus_y", 0, 1),
            "label": str(raw.get("label", "Selected moment")),
        })
    if not moments:
        raise ValueError("No selected moments; run Codex analysis or import a moment plan")
    return assets, moments


def _beat_boundaries(music: dict, duration_frames: int, fps: int,
                     longest_moment: float) -> tuple[list[int], list[int]]:
    beat_times = [_number(beat, "beat time", 0) for beat in music.get("beats", [])]
    beat_frames = sorted({round(beat*fps) for beat in beat_times
                          if beat <= duration_frames / fps})
    if len(beat_frames) < 2:
        raise ValueError("Too few detected beats; supply BPM and beat offset, then reanalyse")
    positive_gaps = [b-a for a, b in zip(beat_frames, beat_frames[1:]) if b > a]
    period = sorted(positive_gaps)[len(positive_gaps)//2]
    # Smaller source windows need shorter phrases, still selected on real beats.
    max_gap = max(1, math.floor(min(4.5, longest_moment) * fps))
    min_gap = min(round(0.85 * fps), max(1, max_gap // 2))
    boundaries = [0]
    while True:
        current = boundaries[-1]
        if duration_frames - current <= max_gap:
            # Do not end with a tiny leftover if a useful cut remains possible.
            desired_stride = 4 if _energy(music, current / fps) >= 0.45 else 8
            if duration_frames - current <= desired_stride * period + min_gap:
                break
        level = _energy(music, current / fps)
        stride = 2 if level > 0.85 else (4 if level >= 0.45 else 8)
        target = current + min(max_gap, max(min_gap, stride * period))
        candidates = [frame for frame in beat_frames
                      if current + min_gap <= frame <= current + max_gap
                      and frame <= duration_frames - min_gap]
        if not candidates:
            break
        chosen = min(candidates, key=lambda frame: (abs(frame-target), frame))
        boundaries.append(chosen)
    boundaries.append(duration_frames)
    if max(b-a for a, b in zip(boundaries, boundaries[1:])) > max_gap + 1:
        raise ValueError("Selected source moments are too short for the detected beat grid")
    return boundaries, beat_frames


def _psychedelic_indices(boundaries: list[int]) -> set[int]:
    count = len(boundaries) - 2
    if count <= 0:
        return set()
    # At most three accents: first phrase, middle, and the last phrase change.
    targets = [boundaries[1], boundaries[-1] / 2, boundaries[-2]]
    result = set()
    for target in targets:
        index = min(range(count), key=lambda i: abs(boundaries[i+1]-target))
        result.add(index)
    return result


def _select_intervals(assets: dict, moments: list[dict], boundaries: list[int],
                      overlaps: list[int], fps: int, music: dict,
                      seed: int) -> list[dict] | None:
    rng = random.Random(seed)
    occupied: dict[str, list[tuple[float, float]]] = {key: [] for key in assets}
    source_use = {key: 0 for key in assets}
    selected = []
    for index, (left, right) in enumerate(zip(boundaries, boundaries[1:])):
        incoming = overlaps[index-1] if index else 0
        outgoing = overlaps[index] if index < len(overlaps) else 0
        start_frame = left - incoming // 2
        end_frame = right + outgoing // 2
        required = (end_frame - start_frame) / fps
        target_energy = _energy(music, (left + right) / (2*fps))
        previous = selected[-1]["asset_id"] if selected else None
        candidates = []
        for moment in moments:
            asset = assets[moment["asset_id"]]
            for free_start, free_end in _subtract_intervals(
                    moment["start"], moment["end"], occupied[asset["id"]]):
                source_start = math.ceil((free_start-1e-8) * fps) / fps
                if source_start + required > free_end + 1e-7:
                    continue
                motion = _motion(asset, source_start + required/2)
                score = (0.60 * moment["score"]
                         + 0.25 * (1-abs(moment["energy"]-target_energy))
                         + 0.08 * motion
                         + 0.07 / (1+source_use[asset["id"]])
                         - (0.40 if previous == asset["id"] else 0)
                         + rng.random()*0.015)
                candidates.append((score, source_start, moment, motion))
        if not candidates:
            return None
        _, source_start, moment, motion = max(candidates, key=lambda row: row[0])
        asset = assets[moment["asset_id"]]
        occupied[asset["id"]].append((source_start, source_start+required))
        source_use[asset["id"]] += 1
        selected.append({
            "asset_id": asset["id"], "path": str(asset["path"]),
            "start": source_start, "duration": required,
            "timeline_start": start_frame/fps,
            "focus_x": moment["focus_x"], "focus_y": moment["focus_y"],
            "label": moment["label"], "reason": str(moment.get("reason", "")),
            "moment_score": moment["score"], "energy": moment["energy"],
            "motion": motion, "selected_range": [moment["start"], moment["end"]],
        })
    return selected


def _choose_effect(candidates: list[str], source: dict, target: dict,
                   beat_energy: float, rng: random.Random,
                   preference_model: dict | None) -> str:
    preference = None
    if preference_model is not None:
        from .preferences import features_for_transition, predict_score
        preference = (features_for_transition, predict_score)
    scored = []
    for name in candidates:
        directional = name in {"slideleft", "slideright", "slideup", "slidedown",
                               "smoothleft", "smoothright", "wipeleft", "wiperight"}
        sharp = name in {"pixelize", "distance", "circleopen", "radial", "fadewhite"}
        base = 0.4 + (0.25 * source["motion"] if directional else 0)
        base += (0.25*beat_energy if sharp else 0.15*(1-beat_energy))
        if name == "fadeblack":
            base += 0.15*(1-beat_energy)
        if preference is not None:
            feature_fn, predict_fn = preference
            features = feature_fn(name, source["energy"], target["energy"],
                                  beat_energy, source["motion"], target["motion"])
            base += 0.30 * float(predict_fn(preference_model, features))
        scored.append((base + rng.random()*0.1, name))
    return max(scored)[1]


def make_plan(manifest: dict, analysis: dict, music: dict, duration: float = 24,
              width: int = 1080, height: int = 1920, fps: int = 30,
              psychedelic_seconds: float = 2.0, seed: int = 7,
              preference_model: dict | None = None) -> dict:
    """Create an executable, frame-accurate timeline from selected moments.

    Source intervals never repeat, including when Codex returned overlapping
    moments.  If selected material cannot accommodate overlapping transitions,
    overlaps shrink explicitly; insufficient source footage raises an error.
    Neutral hard cuts may repeat after the finite effect catalogue is exhausted.
    """
    if isinstance(fps, bool) or not isinstance(fps, int) or not 1 <= fps <= 120:
        raise ValueError("fps must be an integer between 1 and 120")
    for label, value in (("width", width), ("height", height)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 16 or value % 2:
            raise ValueError(f"{label} must be an even integer >= 16")
    requested_duration = _number(duration, "duration", 0.5, 600)
    psychedelic_seconds = _number(psychedelic_seconds, "psychedelic_seconds", 0, 5)
    duration_frames = round(requested_duration*fps)
    exact_duration = duration_frames/fps
    song_duration = _number(music.get("duration"), "music duration", 0.001)
    if exact_duration > song_duration + 1e-6:
        raise ValueError("The music is shorter than the requested output; choose a longer track")
    if not music.get("path"):
        raise ValueError("Music path is missing")
    for entry in music.get("energy", []):
        _number(entry.get("time"), "energy time", 0)
        _number(entry.get("value"), "energy value", 0, 1)
    for entry in music.get("style_sections", []):
        _number(entry.get("time"), "style section time", 0)
        _number(entry.get("energy"), "style section energy", 0, 1)
    assets, moments = _validated_moments(manifest, analysis)
    longest = max(moment["end"]-moment["start"] for moment in moments)
    boundaries, beat_frames = _beat_boundaries(music, duration_frames, fps, longest)
    psy_indices = _psychedelic_indices(boundaries) if psychedelic_seconds else set()
    original_overlaps = []
    for index in range(len(boundaries)-2):
        left_length = boundaries[index+1]-boundaries[index]
        right_length = boundaries[index+2]-boundaries[index+1]
        beat_time = boundaries[index+1]/fps
        seconds = (psychedelic_seconds if index in psy_indices else
                   0.12 + 0.16*_energy(music, beat_time))
        # An even number of frames keeps both overlap edges on whole frames.
        frames = min(round(seconds*fps), left_length, right_length)
        frames = max(0, frames - frames % 2)
        original_overlaps.append(frames)
    warnings = []
    raw_confidence = music.get("confidence", 0)
    confidence = (None if raw_confidence is None else
                  _number(raw_confidence, "music confidence", 0, 1))
    if confidence is None:
        warnings.append("The beat backend does not provide calibrated confidence; review the grid.")
    elif confidence < 0.45:
        warnings.append("Low beat confidence: review the grid or supply --bpm and --beat-offset.")
    clips = None
    overlaps = original_overlaps
    used_scale = 1.0
    for scale in (1.0, 0.75, 0.5, 0.25, 0.0):
        scaled = [max(0, (round(frames*scale)//2)*2) for frames in original_overlaps]
        clips = _select_intervals(assets, moments, boundaries, scaled, fps, music, seed)
        if clips is not None:
            overlaps, used_scale = scaled, scale
            break
    if clips is None:
        raise ValueError("Not enough non-repeated selected footage for this duration. "
                         "Select more moments or shorten the clip; frames will not be frozen.")
    if used_scale < 1:
        warnings.append("Transition overlaps shortened to fit the selected moving source intervals.")
    if len(assets) == 1 and len(clips) > 1:
        warnings.append("Only one source video: adjacent shots use different, non-repeated source ranges.")
    rng = random.Random(seed)
    ordinary_unused = list(ORDINARY_TRANSITIONS)
    psychedelic_unused = list(PSYCHEDELIC_TRANSITIONS)
    transitions = []
    exhausted = False
    for index, frames in enumerate(overlaps):
        is_psychedelic = index in psy_indices and frames >= max(2, round(0.4*fps))
        if not frames:
            name = "cut"
        elif is_psychedelic:
            name = _choose_effect(psychedelic_unused, clips[index], clips[index+1],
                                  _energy(music, boundaries[index+1]/fps), rng,
                                  preference_model)
            psychedelic_unused.remove(name)
        elif ordinary_unused:
            name = _choose_effect(ordinary_unused, clips[index], clips[index+1],
                                  _energy(music, boundaries[index+1]/fps), rng,
                                  preference_model)
            ordinary_unused.remove(name)
        else:
            # Keep exact timeline lengths, but use a unique effect only once.
            # This is a zero-overlap cut; rebuild durations below.
            name, frames, exhausted = "cut", 0, True
            overlaps[index] = 0
        transitions.append({
            "boundary_index": index, "name": name, "duration": frames/fps,
            "at": (boundaries[index+1]-frames//2)/fps,
            "beat_time": boundaries[index+1]/fps,
            "psychedelic": bool(is_psychedelic and frames),
        })
    if exhausted:
        warnings.append("Distinct effect catalogue exhausted; remaining boundaries use neutral hard cuts.")
        # Smaller intervals remain within the already reserved source ranges.
        for index, clip in enumerate(clips):
            incoming = overlaps[index-1] if index else 0
            outgoing = overlaps[index] if index < len(overlaps) else 0
            clip["timeline_start"] = (boundaries[index]-incoming//2)/fps
            clip["duration"] = (boundaries[index+1]-boundaries[index]+incoming//2+outgoing//2)/fps
    psy_count = sum(item["psychedelic"] for item in transitions)
    if psychedelic_seconds and psy_count < min(3, len(transitions)):
        warnings.append("Fewer psychedelic accents fit the available phrase lengths and source handles.")
    max_beat_error = max((min(abs(round(item["beat_time"]*fps)-beat) for beat in beat_frames)/fps
                          for item in transitions), default=0)
    return {
        "version": 1, "width": width, "height": height, "fps": fps,
        "duration": exact_duration,
        "music": {"path": str(Path(music["path"])), "start": 0, "gain_db": -3},
        "clips": clips, "transitions": transitions, "warnings": warnings,
        "selection_mode": str(analysis.get("mode", "imported_moments")),
        "beat_sync": {"bpm": music.get("bpm"), "confidence": confidence,
                      "max_quantization_error_seconds": 0.5/fps,
                      "max_grid_error_seconds": max_beat_error},
        "psychedelic_count": psy_count,
        "preference_model_used": preference_model is not None,
        "audio_activity_model_used": bool(music.get("style_sections")),
        "seed": seed,
    }
