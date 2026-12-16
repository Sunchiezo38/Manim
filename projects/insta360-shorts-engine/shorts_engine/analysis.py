from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np

from .media import video_info
from .models import AnalysisWindow, Candidate, Event


VIEW_YAWS = (0, -45, -90, -135, 180, 135, 90, 45)


def _norm(values: list[float]) -> list[float]:
    if not values:
        return []
    lo, hi = min(values), max(values)
    if math.isclose(lo, hi):
        return [0.5 if hi > 0 else 0.0 for _ in values]
    return [(value - lo) / (hi - lo) for value in values]


def _perspective_regions(gray: np.ndarray, is_360: bool) -> list[tuple[float, np.ndarray]]:
    if not is_360:
        return [(0.0, gray)]
    width = gray.shape[1]
    half = max(1, width // 8)
    rolled = np.concatenate([gray, gray], axis=1)
    return [(yaw, rolled[:, index * half:index * half + width // 4]) for index, yaw in enumerate(VIEW_YAWS)]


def analyze_video(path: Path, config: dict) -> list[AnalysisWindow]:
    info = video_info(path)
    cap = cv2.VideoCapture(str(path))
    sample_fps = float(config["analysis"]["sample_fps"])
    step = max(1, round(info["fps"] / sample_fps))
    width = int(config["analysis"]["proxy_width"])
    samples: list[dict] = []
    previous: np.ndarray | None = None
    frame_no = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if frame_no % step:
            frame_no += 1
            continue
        resized = cv2.resize(frame, (width, max(2, round(width * frame.shape[0] / frame.shape[1]))))
        gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)
        change = float(np.mean(cv2.absdiff(gray, previous))) / 255.0 if previous is not None else 0.0
        flow_score = 0.0
        if previous is not None:
            flow = cv2.calcOpticalFlowFarneback(previous, gray, None, .5, 2, 12, 2, 5, 1.1, 0)
            flow_score = min(1.0, float(np.mean(np.linalg.norm(flow, axis=2))) / 8.0)
        views = _perspective_regions(gray, info["is_equirectangular"])
        view_scores = [(yaw, float(np.std(view)) / 80.0 + cv2.Laplacian(view, cv2.CV_32F).var() / 4000.0) for yaw, view in views]
        yaw, density = max(view_scores, key=lambda item: item[1])
        samples.append({"time": frame_no / info["fps"], "change": change, "flow": flow_score,
                        "density": min(1.0, density), "yaw": yaw})
        previous = gray
        frame_no += 1
    cap.release()
    window_sec = float(config["analysis"]["window_sec"])
    grouped: list[dict] = []
    count = max(1, round(sample_fps * window_sec))
    for index in range(0, len(samples), count):
        group = samples[index:index + count]
        if not group:
            continue
        grouped.append({
            "start": group[0]["time"], "end": min(info["duration"], group[-1]["time"] + 1 / sample_fps),
            "motion": float(np.mean([x["flow"] for x in group])),
            "change": float(np.mean([x["change"] for x in group])),
            "density": float(np.mean([x["density"] for x in group])),
            "yaw": max(group, key=lambda x: x["density"] + x["flow"])["yaw"],
        })
    novelty = _norm([g["change"] + g["density"] for g in grouped])
    windows: list[AnalysisWindow] = []
    for g, novel in zip(grouped, novelty):
        excitement = max(0.0, min(1.0, .45 * g["motion"] + .25 * g["change"] + .2 * g["density"] + .1 * novel))
        static = max(0.0, 1.0 - g["motion"] * 4.0)
        windows.append(AnalysisWindow(source_file=str(path), start=g["start"], end=g["end"],
            motion_score=g["motion"], optical_flow_score=g["motion"], scene_change_score=g["change"],
            density_score=g["density"], novelty_score=novel, static_penalty=static,
            excitement_score=excitement, dominant_view_yaw=g["yaw"],
            reason=f"motion={g['motion']:.2f}, scene_change={g['change']:.2f}, density={g['density']:.2f}, novelty={novel:.2f}"))
    return windows


def classify(window: AnalysisWindow) -> Event:
    if window.motion_score < .03:
        kind = "static"
    elif window.density_score > .6 and window.motion_score > .15:
        kind = "traffic_dense"
    elif window.scene_change_score > .18:
        kind = "turn"
    elif window.motion_score > .25:
        kind = "rapid_relative_motion"
    elif window.motion_score < .07:
        kind = "boring_drive"
    else:
        kind = "generic_dynamic"
    confidence = min(.95, .55 + abs(window.excitement_score - .35))
    return Event(start=window.start, end=window.end, type=kind, confidence=confidence,
                 excitement=window.excitement_score, reason=window.reason,
                 dominant_view_yaw=window.dominant_view_yaw)


def make_candidates(windows: list[AnalysisWindow], config: dict) -> tuple[list[Candidate], list[Candidate]]:
    ranked: list[Candidate] = []
    for window in windows:
        event = classify(window)
        ranked.append(Candidate(source_file=window.source_file, start=window.start, end=window.end,
            duration=window.end-window.start, event_type=event.type, event_confidence=event.confidence,
            excitement_score=window.excitement_score, motion_score=window.motion_score,
            relative_motion_score=window.optical_flow_score, novelty_score=window.novelty_score,
            semantic_tags=["urban_riding"] if event.type not in {"static", "boring_drive"} else [],
            suggested_yaw=event.dominant_view_yaw, suggested_pitch=event.dominant_view_pitch,
            selection_reason=f"{event.type}: {event.reason}"))
    ranked.sort(key=lambda c: (-c.excitement_score, c.source_file, c.start))
    threshold = min(.12, float(np.median([c.excitement_score for c in ranked])) if ranked else 0)
    accepted = [c for c in ranked if c.excitement_score >= threshold and c.event_type != "static"]
    rejected = [c for c in ranked if c not in accepted]
    if not accepted and ranked:
        accepted, rejected = ranked[:1], ranked[1:]
    return accepted, rejected

