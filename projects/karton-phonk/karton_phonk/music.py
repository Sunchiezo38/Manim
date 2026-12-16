"""Local audio analysis: spectral-flux onsets, tempo hypotheses and beat timing.

No model or online service is used here. Estimated meters have half/double-tempo
ambiguity; callers can supply BPM and the first beat timestamp explicitly.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path

import numpy as np
from scipy.ndimage import gaussian_filter1d, median_filter
from scipy.signal import fftconvolve, find_peaks

SAMPLE_RATE = 22050
HOP = 220
FRAME = 1024
MAX_ANALYSIS_SECONDS = 600


def _finite(value: float, name: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be a finite number")
    return result


def _decode(path: Path) -> tuple[np.ndarray, float]:
    if not path.is_file():
        raise FileNotFoundError(f"Music file not found: {path}")
    for executable in ("ffmpeg", "ffprobe"):
        if not shutil.which(executable):
            raise RuntimeError(f"{executable} is required on PATH")
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
         "stream=index,duration:format=duration", "-of", "json", str(path)],
        capture_output=True, check=False, text=True, encoding="utf-8", errors="replace",
    )
    if probe.returncode:
        raise ValueError(f"Cannot inspect music: {probe.stderr[-1200:]}")
    try:
        metadata = json.loads(probe.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError("ffprobe returned invalid music metadata") from exc
    if not metadata.get("streams"):
        raise ValueError("The music file has no audio stream")
    duration = metadata.get("format", {}).get("duration")
    if duration is None:
        duration = metadata["streams"][0].get("duration")
    try:
        duration = float(duration)
    except (TypeError, ValueError):
        duration = 0.0
    if not math.isfinite(duration) or duration < 0:
        duration = 0.0
    decoded = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-threads", "1", "-i", str(path),
         "-map", "0:a:0", "-t", str(MAX_ANALYSIS_SECONDS), "-ac", "1", "-ar",
         str(SAMPLE_RATE), "-f", "f32le", "pipe:1"],
        capture_output=True, check=False,
    )
    if decoded.returncode:
        raise ValueError(f"Cannot decode music: {decoded.stderr.decode('utf-8', 'replace')[-1200:]}")
    samples = np.frombuffer(decoded.stdout, dtype="<f4")
    if len(samples) < SAMPLE_RATE * 2:
        raise ValueError("Music must contain at least two seconds of audio")
    if not np.isfinite(samples).all():
        raise ValueError("Music decoder produced non-finite samples")
    if float(np.sqrt(np.mean(samples.astype(np.float64) ** 2))) < 1e-6:
        raise ValueError("Music is silent; beat analysis needs audible audio")
    return samples, duration or len(samples) / SAMPLE_RATE


def _novelty(samples: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute spectral flux in small batches instead of retaining an STFT."""
    frames = np.lib.stride_tricks.sliding_window_view(samples, FRAME)[::HOP]
    window = np.hanning(FRAME).astype(np.float32)
    flux = np.zeros(len(frames), dtype=np.float64)
    rms = np.empty(len(frames), dtype=np.float64)
    previous = None
    for start in range(0, len(frames), 512):
        block = frames[start:start + 512]
        rms[start:start + len(block)] = np.sqrt(np.mean(block ** 2, axis=1))
        # Square-root compression keeps quiet cowbell/percussion attacks visible.
        spectrum = np.sqrt(np.abs(np.fft.rfft(block * window, axis=1)))
        spectrum[:, :2] = 0  # Ignore near-DC changes.
        before = spectrum[0] if previous is None else previous
        differences = np.diff(spectrum, axis=0, prepend=before[None, :])
        flux[start:start + len(block)] = np.maximum(differences, 0).sum(axis=1)
        previous = spectrum[-1]
    times = (np.arange(len(frames)) * HOP + FRAME / 2) / SAMPLE_RATE
    # Remove a local floor while retaining the actual attack times.
    baseline = median_filter(flux, size=31, mode="nearest")
    novelty = np.maximum(flux - baseline, 0)
    scale = float(np.percentile(novelty, 99))
    if scale > 1e-12:
        novelty /= scale
    return times, novelty, rms


def _onsets(times: np.ndarray, novelty: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    peak_max = float(novelty.max(initial=0))
    if peak_max < 1e-8:
        return np.array([], dtype=float), np.array([], dtype=float)
    threshold = max(0.08, float(np.percentile(novelty, 80)) * 0.5)
    peaks, _ = find_peaks(
        novelty, distance=max(1, int(0.085 * SAMPLE_RATE / HOP)),
        height=threshold, prominence=max(0.03, peak_max * 0.025),
    )
    return times[peaks], novelty[peaks]


def _tempo(novelty: np.ndarray) -> tuple[float, float, list[dict]]:
    envelope = gaussian_filter1d(novelty, 0.7)
    envelope = envelope - envelope.mean()
    autocorrelation = fftconvolve(envelope, envelope[::-1], mode="full")[len(envelope) - 1:]
    if autocorrelation[0] <= 1e-10:
        raise ValueError("No clear musical attacks detected; supply --bpm and --beat-offset")
    autocorrelation /= autocorrelation[0]
    frame_rate = SAMPLE_RATE / HOP
    minimum = max(2, int(frame_rate * 60 / 200))
    maximum = min(len(autocorrelation) - 2, int(frame_rate * 60 / 60))
    if maximum <= minimum:
        raise ValueError("Music is too short to estimate tempo; supply --bpm")
    indices, _ = find_peaks(autocorrelation[minimum:maximum + 1])
    indices = indices + minimum
    if not len(indices):
        indices = np.array([minimum + np.argmax(autocorrelation[minimum:maximum + 1])])
    candidates = []
    for index in indices:
        y0, y1, y2 = autocorrelation[index - 1:index + 2]
        denominator = y0 - 2 * y1 + y2
        correction = 0.5 * (y0 - y2) / denominator if abs(denominator) > 1e-12 else 0
        correction = float(np.clip(correction, -0.5, 0.5))
        candidate_bpm = 60 * frame_rate / (index + correction)
        # Weak editorial prior resolves otherwise equivalent metrical multiples.
        prior = math.exp(-0.5 * (math.log(candidate_bpm / 125) / 0.65) ** 2)
        strength = max(0.0, float(y1))
        score = strength * (0.85 + 0.15 * prior)
        candidates.append((score, candidate_bpm, strength))
    candidates.sort(reverse=True)
    score, estimate, strength = candidates[0]
    second = candidates[1][0] if len(candidates) > 1 else 0
    separation = max(0, (score - second) / max(score, 1e-9))
    confidence = float(np.clip(strength * (0.55 + 0.45 * separation), 0, 1))
    return estimate, confidence, [
        {"bpm": round(candidate[1], 3), "strength": round(candidate[2], 4)}
        for candidate in candidates[:5]
    ]


def _phase(onsets: np.ndarray, weights: np.ndarray, period: float) -> float:
    if not len(onsets):
        return 0.0
    bins = max(32, int(round(period / 0.005)))
    residues = np.mod(onsets, period)
    hist = np.bincount(np.minimum((residues / period * bins).astype(int), bins - 1),
                       weights=weights, minlength=bins)
    smooth = gaussian_filter1d(hist, max(1, 0.02 / period * bins), mode="wrap")
    initial = (int(smooth.argmax()) + 0.5) * period / bins
    deviations = (residues - initial + period / 2) % period - period / 2
    near = np.abs(deviations) < min(0.07, period * 0.2)
    if near.any():
        initial += float(np.average(deviations[near], weights=weights[near]))
    return initial % period


def analyze_music(path: Path, bpm: float | None = None,
                  beat_offset: float | None = None) -> dict:
    """Return detected onsets and an onset-anchored beat grid for a music file.

    ``beat_offset`` is the timestamp of the first desired beat, in seconds. When
    specified it is kept exact; otherwise grid beats are snapped to nearby real
    attacks. The maximum decoded analysis window is ten minutes; the full media
    duration is retained and ``analyzed_duration`` states beat coverage.
    """
    path = Path(path).expanduser().resolve()
    if bpm is not None:
        bpm = _finite(bpm, "BPM")
        if not 40 <= bpm <= 300:
            raise ValueError("BPM must be between 40 and 300")
    if beat_offset is not None:
        beat_offset = _finite(beat_offset, "Beat offset")
        if beat_offset < 0:
            raise ValueError("Beat offset cannot be negative")
    samples, duration = _decode(path)
    analyzed_duration = len(samples) / SAMPLE_RATE
    if beat_offset is not None and beat_offset >= analyzed_duration:
        raise ValueError("Beat offset must be inside the analyzed music window")
    times, novelty, rms = _novelty(samples)
    onset_times, strengths = _onsets(times, novelty)
    warnings = []
    candidates = []
    if bpm is None:
        if len(onset_times) < 4:
            raise ValueError("Too few musical attacks to estimate BPM; supply --bpm and --beat-offset")
        selected_bpm, confidence, candidates = _tempo(novelty)
        source = "estimated"
    else:
        selected_bpm = bpm
        confidence = 0.35 if len(onset_times) < 4 else 0.85
        source = "manual"
    period = 60 / selected_bpm
    phase = beat_offset if beat_offset is not None else _phase(onset_times, strengths, period)
    predicted = np.arange(phase, analyzed_duration - 1e-8, period)
    beats = []
    matches = 0
    tolerance = min(0.065, period * 0.12)
    for timestamp in predicted:
        beat = float(timestamp)
        if beat_offset is None and len(onset_times):
            index = int(np.searchsorted(onset_times, timestamp))
            options = onset_times[max(0, index - 1):min(len(onset_times), index + 1)]
            if len(options):
                nearest = float(options[np.argmin(np.abs(options - timestamp))])
                if abs(nearest - timestamp) <= tolerance:
                    beat = nearest
                    matches += 1
        if not beats or beat - beats[-1] > period * 0.5:
            beats.append(round(beat, 6))
    coverage = matches / max(1, len(predicted)) if beat_offset is None else None
    if source == "estimated":
        confidence *= 0.55 + 0.45 * float(coverage)
        warnings.append("Estimated BPM can be half or double the intended musical pulse; verify the beat preview.")
    if confidence < 0.45:
        warnings.append("Low beat confidence: set BPM and first-beat offset after listening.")
    if duration > analyzed_duration + 0.1:
        warnings.append("Beat analysis covers only the first 600 seconds of this track.")
    # Half-second RMS blocks are sufficient for the edit energy curve.
    energy = []
    maximum_rms = max(float(np.percentile(rms, 95)), 1e-8)
    for block in np.arange(0, analyzed_duration, 0.5):
        left = int(np.searchsorted(times, block))
        right = int(np.searchsorted(times, block + 0.5))
        value = float(np.mean(rms[left:right])) if right > left else 0
        energy.append({"time": round(float(block), 3), "value": round(min(1.0, value / maximum_rms), 6)})
    return {
        "path": str(path), "duration": round(duration, 6),
        "analyzed_duration": round(analyzed_duration, 6), "sample_rate": SAMPLE_RATE,
        "bpm": round(float(selected_bpm), 3), "beats": beats,
        "onsets": [round(float(value), 6) for value in onset_times],
        "energy": energy, "confidence": round(float(confidence), 4),
        "bpm_source": source, "beat_offset": round(float(phase), 6),
        "onset_beat_coverage": None if coverage is None else round(float(coverage), 4),
        "tempo_candidates": candidates, "warnings": warnings,
    }
