"""Learn an activity profile from licensed music, not human editing taste.

The three state names are ordered k-means activity clusters. In particular a
``drop`` is a high-activity *candidate*, not a verified musical downbeat/drop.
No music is generated and no video judgement is learned by this module.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess

import numpy as np


FEATURE_NAMES = ["log_rms", "bass_power_ratio", "positive_spectral_flux", "spectral_centroid", "crest_factor"]
STATE_NAMES = ["calm", "build", "drop"]
SAMPLE_RATE = 16000
WINDOW_SECONDS = 2.0
HOP_SECONDS = 1.0


def _decode_audio(path: Path) -> np.ndarray:
    path = Path(path).resolve()
    if not path.is_file():
        raise ValueError(f"Music file does not exist: {path}")
    # A bounded decode prevents unexpectedly long inputs consuming all RAM.
    info = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "format=duration:stream=codec_type", "-of", "json", str(path)],
        capture_output=True, text=True, check=True, timeout=60,
    )
    metadata = json.loads(info.stdout)
    if not metadata.get("streams"):
        raise ValueError(f"No audio stream: {path.name}")
    duration = float(metadata.get("format", {}).get("duration", 0))
    if not np.isfinite(duration) or duration <= 0 or duration > 3600:
        raise ValueError("Training/audio analysis supports finite music tracks up to one hour")
    process = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "pipe:1"],
        capture_output=True, check=True, timeout=600,
    )
    audio = np.frombuffer(process.stdout, dtype="<f4").astype(np.float64)
    if len(audio) < SAMPLE_RATE // 4 or not np.all(np.isfinite(audio)):
        raise ValueError("Audio must contain at least 0.25 seconds of finite samples")
    return audio


def _features(audio: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return window start times, features and per-track activity in [0, 1]."""
    window = int(WINDOW_SECONDS * SAMPLE_RATE)
    hop = int(HOP_SECONDS * SAMPLE_RATE)
    starts = list(range(0, max(1, len(audio) - window + 1), hop))
    if starts[-1] + window < len(audio) and len(audio) >= window:
        starts.append(len(audio) - window)
    nfft, spectral_hop = 2048, 512
    freqs = np.fft.rfftfreq(nfft, 1 / SAMPLE_RATE)
    bass = (freqs >= 35) & (freqs <= 200)
    hann = np.hanning(nfft)
    values, rms_values = [], []
    for start in starts:
        samples = audio[start : start + window]
        rms = float(np.sqrt(np.mean(samples * samples)))
        padded = np.pad(samples, (0, max(0, nfft - len(samples))))
        frames = np.lib.stride_tricks.sliding_window_view(padded, nfft)[::spectral_hop]
        power = np.abs(np.fft.rfft(frames * hann, axis=1)) ** 2
        total = power.sum(axis=1) + 1e-12
        normalized = power / total[:, None]
        bass_ratio = float(np.mean(power[:, bass].sum(axis=1) / total))
        centroid = float(np.mean((normalized * freqs).sum(axis=1) / (SAMPLE_RATE / 2)))
        flux = float(np.mean(np.maximum(np.diff(np.sqrt(normalized), axis=0), 0).sum(axis=1))) if len(power) > 1 else 0.0
        crest = float(np.max(np.abs(samples)) / (rms + 1e-9))
        values.append([np.log10(rms + 1e-8), bass_ratio, flux, centroid, min(crest, 50.0)])
        rms_values.append(rms)
    x = np.asarray(values, dtype=np.float64)
    rms_array = np.asarray(rms_values)
    lo, hi = np.quantile(rms_array, [0.05, 0.95])
    energy = np.clip((rms_array - lo) / max(hi - lo, 1e-9), 0, 1)
    return np.asarray(starts) / SAMPLE_RATE, x, energy


def _fit_kmeans(x: np.ndarray, seed: int) -> tuple[np.ndarray, np.ndarray]:
    if len(x) < 3 or len(np.unique(x.round(8), axis=0)) < 3:
        raise ValueError("Need at least three distinct music windows to learn activity clusters")
    rng = np.random.default_rng(seed)
    centers = [x[rng.integers(len(x))].copy()]
    # K-means++ seeding followed by deterministic Lloyd iterations.
    for _ in range(2):
        distances = np.min(np.sum((x[:, None, :] - np.asarray(centers)[None, :, :]) ** 2, axis=2), axis=1)
        probabilities = distances / distances.sum()
        centers.append(x[rng.choice(len(x), p=probabilities)].copy())
    centers_array = np.asarray(centers)
    for _ in range(80):
        assignments = np.argmin(np.sum((x[:, None, :] - centers_array[None, :, :]) ** 2, axis=2), axis=1)
        updated = centers_array.copy()
        for i in range(3):
            members = x[assignments == i]
            if len(members):
                updated[i] = members.mean(axis=0)
            else:
                errors = np.min(np.sum((x[:, None, :] - centers_array[None, :, :]) ** 2, axis=2), axis=1)
                updated[i] = x[np.argmax(errors)]
        if np.max(np.abs(updated - centers_array)) < 1e-6:
            centers_array = updated
            break
        centers_array = updated
    assignments = np.argmin(np.sum((x[:, None, :] - centers_array[None, :, :]) ** 2, axis=2), axis=1)
    return centers_array, assignments


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def train_style(track_paths: list[Path], output: Path, seed: int = 7) -> dict:
    """Fit and save a real, small unsupervised activity model on music files.

    Every source gets at most 240 evenly spaced windows, reducing domination by
    long tracks. Licences must be checked separately; this function records hashes.
    """
    if not track_paths:
        raise ValueError("Provide licensed training tracks")
    chunks, sources = [], []
    seen = set()
    for source in track_paths:
        source = Path(source)
        digest = _sha256(source)
        if digest in seen:
            continue
        seen.add(digest)
        audio = _decode_audio(source)
        _, features, _ = _features(audio)
        indices = np.unique(np.linspace(0, len(features) - 1, min(240, len(features))).astype(int))
        chunks.append(features[indices])
        sources.append({"filename": source.name, "sha256": digest, "duration": round(len(audio) / SAMPLE_RATE, 4), "windows": len(indices)})
    x = np.concatenate(chunks)
    mean = x.mean(axis=0)
    scale = x.std(axis=0)
    scale[scale < 1e-8] = 1.0
    standardized = (x - mean) / scale
    centers, assignments = _fit_kmeans(standardized, seed)
    # RMS ordering gives human-readable activity aliases without inventing labels.
    order = np.argsort(centers[:, 0])
    centers = centers[order]
    counts = [int(np.sum(assignments == i)) for i in order]
    residual = float(np.mean(np.min(np.sum((standardized[:, None, :] - centers[None, :, :]) ** 2, axis=2), axis=1)))
    model = {
        "version": 1,
        "kind": "phonk_activity_kmeans",
        "feature_names": FEATURE_NAMES,
        "sample_rate": SAMPLE_RATE,
        "window_seconds": WINDOW_SECONDS,
        "hop_seconds": HOP_SECONDS,
        "mean": mean.tolist(),
        "scale": scale.tolist(),
        "centers": centers.tolist(),
        "states": STATE_NAMES,
        "counts": counts,
        "train_windows": len(x),
        "seed": int(seed),
        "training_inertia_per_window": residual,
        "training_sources": sources,
        "limitations": "Unsupervised activity clusters ordered by RMS. State 'drop' is only a high-activity candidate. No human taste, visual quality, true musical drops or genre recognition was trained. Training inertia is not a held-out accuracy score.",
    }
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(model, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    return model


def _validate_model(model: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if model.get("kind") != "phonk_activity_kmeans" or model.get("feature_names") != FEATURE_NAMES:
        raise ValueError("Unsupported style model")
    mean, scale, centers = (np.asarray(model.get(name), dtype=float) for name in ("mean", "scale", "centers"))
    if mean.shape != (5,) or scale.shape != (5,) or centers.shape != (3, 5):
        raise ValueError("Invalid style model dimensions")
    if not all(np.all(np.isfinite(a)) for a in (mean, scale, centers)) or np.any(scale <= 0):
        raise ValueError("Style model must contain finite weights and positive scales")
    if model.get("states") != STATE_NAMES or model.get("sample_rate") != SAMPLE_RATE:
        raise ValueError("Unsupported style model states or sample rate")
    return mean, scale, centers


def analyze_style(path: Path, model: dict) -> list[dict]:
    """Assign learned activity clusters to a new track's one-second grid."""
    mean, scale, centers = _validate_model(model)
    times, features, energy = _features(_decode_audio(Path(path)))
    standardized = (features - mean) / scale
    distances = np.sum((standardized[:, None, :] - centers[None, :, :]) ** 2, axis=2)
    assignments = np.argmin(distances, axis=1)
    sorted_distances = np.sort(distances, axis=1)
    # Relative nearest-centre margin: heuristic confidence, not calibrated probability.
    margins = 1 - np.sqrt(sorted_distances[:, 0] / (sorted_distances[:, 1] + 1e-12))
    return [{"time": round(float(t), 6), "state": STATE_NAMES[int(index)], "energy": round(float(activity), 6), "confidence": round(float(np.clip(margin, 0, 1)), 6)} for t, index, activity, margin in zip(times, assignments, energy, margins)]
