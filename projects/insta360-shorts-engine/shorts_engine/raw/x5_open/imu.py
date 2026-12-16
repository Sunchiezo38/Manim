from __future__ import annotations

import numpy as np

from .calibration import ImuCameraCalibration


def sync_imu(samples: list[dict], video_start_ms: float = 0) -> list[dict]:
    if not samples: return []
    ordered = sorted(samples, key=lambda sample: sample["timestamp_ms"])
    origin = ordered[0]["timestamp_ms"]
    return [{**sample, "video_time_sec": (sample["timestamp_ms"]-origin+video_start_ms)/1000} for sample in ordered]


def calibrate_gravity(accelerations: np.ndarray, camera_fingerprint: str) -> ImuCameraCalibration:
    """Conservative gravity-only calibration: does not invent yaw/extrinsics."""
    if len(accelerations) < 20:
        return ImuCameraCalibration(camera_fingerprint=camera_fingerprint)
    magnitudes = np.linalg.norm(accelerations, axis=1)
    stable = accelerations[np.abs(magnitudes-np.median(magnitudes)) < .08*np.median(magnitudes)]
    if len(stable) < 20:
        return ImuCameraCalibration(method="gravity_alignment_insufficient", camera_fingerprint=camera_fingerprint)
    gravity = np.mean(stable, axis=0); gravity /= np.linalg.norm(gravity)
    target = np.array([0., 1., 0.]); cross = np.cross(gravity, target); dot = float(np.dot(gravity, target))
    skew = np.array([[0,-cross[2],cross[1]],[cross[2],0,-cross[0]],[-cross[1],cross[0],0]])
    rotation = np.eye(3)+skew+skew@skew/(1+dot) if dot > -0.999 else None
    return ImuCameraCalibration(rotation, "gravity_alignment_no_yaw", .55, camera_fingerprint, True)

