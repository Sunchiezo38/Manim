from __future__ import annotations

import numpy as np


def interpolate_gyro_rotation(timestamps: np.ndarray, gyros_rad_sec: np.ndarray, query_times: np.ndarray) -> np.ndarray:
    """Integrate gyro and linearly interpolate rotation vectors for scanlines."""
    if len(timestamps) != len(gyros_rad_sec) or len(timestamps) < 2:
        raise ValueError("At least two synchronized gyro samples are required")
    dt = np.diff(timestamps, prepend=timestamps[0])
    integrated = np.cumsum(gyros_rad_sec*dt[:, None], axis=0)
    return np.column_stack([np.interp(query_times, timestamps, integrated[:, axis]) for axis in range(3)])

