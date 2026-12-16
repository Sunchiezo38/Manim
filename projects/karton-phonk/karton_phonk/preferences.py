"""Supervised transition preferences from actual human-rated examples.

Input JSONL, one human judgement per row::

    {"group":"video-or-track-id", "features":[0.2,0.8,0.9,0.4,0.6,0,0,1], "rating":0.8}

Groups identify the *entire source video or music track*. Related versions must
share a group, so held-out examples cannot leak through minor edit variants.
The feature order is FEATURE_NAMES below. No default/fabricated taste weights
are shipped; train_preferences requires at least 12 rows and 3 groups.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np


FEATURE_NAMES = ["source_energy", "target_energy", "beat_energy", "source_motion", "target_motion", "is_psychedelic", "is_flash", "is_directional"]


def _unit(value: float, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be numeric, not boolean")
    value = float(value)
    if not np.isfinite(value) or value < 0 or value > 1:
        raise ValueError(f"{name} must be finite and between 0 and 1")
    return value


def features_for_transition(name: str, source_energy: float, target_energy: float, beat_energy: float, source_motion: float = 0, target_motion: float = 0) -> list[float]:
    if not isinstance(name, str) or not name:
        raise ValueError("Transition name must be nonempty text")
    values = [_unit(value, field) for field, value in zip(FEATURE_NAMES[:5], [source_energy, target_energy, beat_energy, source_motion, target_motion])]
    lower = name.lower()
    return values + [float(lower.startswith("psychedelic_")), float(lower in {"fadeblack", "fadewhite", "flash", "flashblack", "flashwhite"}), float(any(direction in lower for direction in ("left", "right", "up", "down")))]


def _feature_vector(features: list[float]) -> np.ndarray:
    if not isinstance(features, (list, tuple)) or len(features) != len(FEATURE_NAMES):
        raise ValueError(f"Expected {len(FEATURE_NAMES)} transition features")
    return np.asarray([_unit(value, name) for value, name in zip(features, FEATURE_NAMES)], dtype=float)


def _fit(x: np.ndarray, y: np.ndarray, alpha: float = 1.0) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    mean, scale = x.mean(axis=0), x.std(axis=0)
    scale[scale < 1e-8] = 1.0
    standardized = (x - mean) / scale
    intercept = float(y.mean())
    weights = np.linalg.solve(standardized.T @ standardized + alpha * np.eye(len(FEATURE_NAMES)), standardized.T @ (y - intercept))
    return mean, scale, weights, intercept


def train_preferences(ratings_path: Path, output: Path) -> dict:
    """Fit ridge regression and evaluate with leave-one-source-group-out MAE."""
    rows = []
    for line_number, line in enumerate(Path(ratings_path).read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(row.get("group"), str) or not row["group"].strip():
                raise ValueError("Each judgement needs a nonempty source group")
            features = _feature_vector(row.get("features"))
            rating = _unit(row.get("rating"), "rating")
            rows.append((row["group"], features, rating))
        except (ValueError, TypeError, KeyError) as error:
            raise ValueError(f"Invalid ratings row {line_number}: {error}") from error
    groups = sorted({row[0] for row in rows})
    if len(rows) < 12 or len(groups) < 3:
        raise ValueError("Need at least 12 actual human ratings across at least 3 independent source groups; no taste model was trained")
    x = np.stack([row[1] for row in rows])
    y = np.asarray([row[2] for row in rows])
    labels = np.asarray([row[0] for row in rows])
    if np.max(y) - np.min(y) < 0.05:
        raise ValueError("Ratings have insufficient variation to learn taste")
    errors, baseline_errors, folds = [], [], []
    for group in groups:
        heldout = labels == group
        training = ~heldout
        # Normalization is fitted independently on TRAINING rows for each fold.
        mean, scale, weights, intercept = _fit(x[training], y[training])
        prediction = np.clip((x[heldout] - mean) / scale @ weights + intercept, 0, 1)
        error = np.abs(prediction - y[heldout])
        baseline_error = np.abs(intercept - y[heldout])
        errors.extend(error.tolist())
        baseline_errors.extend(baseline_error.tolist())
        folds.append({"heldout_group": group, "heldout_rows": int(np.sum(heldout)), "training_rows": int(np.sum(training)), "mae": float(error.mean()), "training_feature_mean": mean.tolist()})
    mean, scale, weights, intercept = _fit(x, y)
    model = {
        "version": 1,
        "kind": "transition_preference_ridge",
        "feature_names": FEATURE_NAMES,
        "mean": mean.tolist(),
        "scale": scale.tolist(),
        "weights": weights.tolist(),
        "intercept": intercept,
        "alpha": 1.0,
        "training_rows": len(rows),
        "training_groups": groups,
        "evaluation": {"method": "leave_one_source_group_out", "mae": float(np.mean(errors)), "mean_rating_baseline_mae": float(np.mean(baseline_errors)), "folds": folds},
        "limitations": "Learns only the supplied human ratings. Group holdout needs truly independent video/track identities. A small sample may generalize poorly; compare held-out MAE with the mean-rating baseline.",
    }
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(model, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    return model


def predict_score(model: dict, features: list[float]) -> float:
    if model.get("kind") != "transition_preference_ridge" or model.get("feature_names") != FEATURE_NAMES:
        raise ValueError("Unsupported preference model")
    arrays = [np.asarray(model.get(key), dtype=float) for key in ("mean", "scale", "weights")]
    if any(array.shape != (len(FEATURE_NAMES),) for array in arrays):
        raise ValueError("Invalid preference model dimensions")
    mean, scale, weights = arrays
    intercept = float(model.get("intercept", float("nan")))
    if not all(np.all(np.isfinite(array)) for array in arrays) or not np.isfinite(intercept) or np.any(scale <= 0):
        raise ValueError("Preference model needs finite weights and positive scales")
    value = float((_feature_vector(features) - mean) / scale @ weights + intercept)
    return float(np.clip(value, 0, 1))
