"""X5 calibration parsing; adapted from insv-stitch under the MIT License."""
from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np


@dataclass
class MEILensCalibration:
    xi: float
    fx: float
    fy: float
    cx: float
    cy: float
    yaw: float
    pitch: float
    roll: float
    translation: np.ndarray
    distortion: np.ndarray
    width: int = 3840
    height: int = 3840


@dataclass
class ImuCameraCalibration:
    rotation: np.ndarray | None = None
    method: str = "unavailable"
    confidence: float = 0.0
    camera_fingerprint: str = "unknown"
    camera_specific: bool = False

    def production_ready(self) -> bool:
        return self.camera_specific and self.rotation is not None and self.confidence >= .7


def discover_pb(insv: str | Path) -> Path | None:
    source = Path(insv)
    candidate = source.parent.parent.parent / "MISC" / "Camera01" / f"{source.name}.pb"
    return candidate if candidate.is_file() else None


def _numbers_from_pb(data: bytes) -> list[float]:
    text = data.decode("latin-1")
    for encoded in re.findall(r"[A-Za-z0-9+/=]{100,}", text):
        try:
            decoded = base64.b64decode(encoded).decode("latin-1")
        except Exception:
            continue
        for match in re.finditer(r"2_[\d]+\.[\d]+_", decoded):
            values = []
            for token in decoded[match.start():].split("_"):
                try: values.append(float(token))
                except ValueError: break
            if len(values) >= 55:
                return values
    raise ValueError("No extended two-lens X5 calibration payload found")


def parse_pb_calibration(path: str | Path) -> tuple[list[MEILensCalibration], str]:
    data = Path(path).read_bytes()
    values = _numbers_from_pb(data)
    lenses = []
    for index in range(2):
        start = 1 + index*27
        row = values[start:start+27]
        coeffs = np.asarray(row[11:24], dtype=np.float64)
        lenses.append(MEILensCalibration(row[0], row[1], row[2], row[3], row[4], row[5], row[6], row[7],
                                         np.asarray(row[8:11], dtype=np.float64), coeffs,
                                         int(row[24]) if row[24] else 3840, int(row[25]) if row[25] else 3840))
    return lenses, hashlib.sha256(data).hexdigest()

