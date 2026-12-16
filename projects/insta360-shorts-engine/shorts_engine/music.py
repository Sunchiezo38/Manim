from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np


def analyze_music(path: str | Path) -> dict:
    rate = 22050
    result = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(rate),
                             "-f", "f32le", "-"], check=True, capture_output=True)
    audio = np.frombuffer(result.stdout, dtype=np.float32)
    hop = 512
    energy = np.array([np.sqrt(np.mean(audio[i:i+hop] ** 2)) for i in range(0, len(audio)-hop, hop)])
    onset = np.maximum(0, np.diff(energy, prepend=energy[0]))
    min_gap = round(.28 * rate / hop)
    threshold = float(np.percentile(onset, 75)) if len(onset) else 0
    peaks: list[int] = []
    for i in range(1, len(onset)-1):
        if onset[i] >= threshold and onset[i] >= onset[i-1] and onset[i] >= onset[i+1] and (not peaks or i-peaks[-1] >= min_gap):
            peaks.append(i)
    peak_times = [p * hop / rate for p in peaks]
    intervals = np.diff(peak_times)
    median = float(np.median(intervals)) if len(intervals) else .5
    median = min(1.0, max(.3, median))
    tempo = 60.0 / median
    duration = len(audio) / rate
    first = peak_times[0] if peak_times else 0.0
    beats = list(np.arange(first, duration + median, median))
    return {"tempo": tempo, "beats": [round(float(x), 4) for x in beats],
            "strong_beats": [round(float(x), 4) for x in beats[::4]],
            "onsets": [round(x, 4) for x in peak_times], "duration": duration,
            "sections": [{"start": 0.0, "end": duration, "label": "main"}],
            "energy_curve": [round(float(x), 5) for x in energy[::max(1, len(energy)//100)]]}


def nearest_beat(time: float, beats: list[float]) -> tuple[float, float]:
    beat = min(beats, key=lambda value: abs(value-time)) if beats else time
    return beat, abs(beat-time) * 1000

