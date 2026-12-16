"""Optional pretrained Beat This! adapter. It is never enabled silently."""
from __future__ import annotations

from pathlib import Path
import numpy as np


def apply_learned_beats(music: dict, device: str = "cpu", checkpoint: str = "small0") -> dict:
    try:
        from beat_this.inference import File2Beats
    except ImportError as exc:
        raise RuntimeError("Optional Beat This! is not installed. Follow docs/RESEARCH.md. Use --beat-backend dsp for the built-in analyzer.") from exc
    tracker = File2Beats(checkpoint_path=checkpoint, device=device, dbn=False)
    beats, downbeats = tracker(str(Path(music["path"]).resolve()))
    beats = np.asarray(beats, dtype=float).reshape(-1)
    downbeats = np.asarray(downbeats, dtype=float).reshape(-1)
    if len(beats) < 4 or not np.isfinite(beats).all() or (np.diff(beats) <= 0).any():
        raise ValueError("Beat This! returned insufficient/nonfinite/nonmonotonic beats")
    beats = beats[(beats >= 0) & (beats < music["duration"])]
    if len(beats) < 4:
        raise ValueError("Beat This! returned fewer than four in-range beats")
    return {**music, "beats": beats.tolist(), "downbeats": downbeats[(downbeats >= 0) & (downbeats < music["duration"])].tolist(),
            "bpm": float(60 / np.median(np.diff(beats))), "bpm_source": "pretrained-beat-this",
            "confidence": None, "beat_model": {"project": "CPJKU/beat_this", "checkpoint": checkpoint, "device": device,
                "note": "Pretrained beat/downbeat tracker; no calibrated confidence and no learned edit taste."}}
