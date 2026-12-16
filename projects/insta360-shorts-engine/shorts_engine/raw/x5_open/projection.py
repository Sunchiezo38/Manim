"""MEI/equirectangular math adapted from insv-stitch (MIT)."""
from __future__ import annotations

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

from .calibration import MEILensCalibration


def mei_project(rays: np.ndarray, lens: MEILensCalibration) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    norm = np.maximum(np.linalg.norm(rays, axis=-1), 1e-10)
    x, y, z = (rays[..., i]/norm for i in range(3))
    denom = z+lens.xi; valid = denom > 1e-6
    xn = np.zeros_like(x); yn = np.zeros_like(y)
    np.divide(x, denom, out=xn, where=valid)
    np.divide(y, denom, out=yn, where=valid)
    r2 = xn*xn+yn*yn; r4 = r2*r2
    d = np.pad(lens.distortion, (0, max(0, 13-len(lens.distortion))))
    radial = 1+d[0]*r2+d[1]*r4+d[2]*r2*r4+d[3]*r4*r4
    xd = xn*radial+2*d[5]*xn*yn+d[6]*(r2+2*xn*xn)+d[7]*r2+d[8]*r4
    yd = yn*radial+d[5]*(r2+2*yn*yn)+2*d[6]*xn*yn+d[9]*r2+d[10]*r4
    return lens.fx*xd+lens.cx, lens.fy*yd+lens.cy, valid


def equirectangular_map(lens: MEILensCalibration, width: int, height: int | None = None,
                        stabilization: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    height = height or width//2
    u, v = np.meshgrid(np.arange(width), np.arange(height))
    lon = u/width*2*np.pi-np.pi; lat = np.pi/2-v/height*np.pi
    rays = np.stack([np.cos(lat)*np.sin(lon), -np.sin(lat), np.cos(lat)*np.cos(lon)], axis=-1)
    if stabilization is not None: rays = rays@stabilization.T
    extrinsic = Rotation.from_euler("YXZ", [lens.yaw, lens.pitch, lens.roll], degrees=True).as_matrix()
    rays = rays@extrinsic
    sx, sy, valid = mei_project(rays, lens)
    valid &= (sx >= 0)&(sy >= 0)&(sx < lens.width-1)&(sy < lens.height-1)
    return np.where(valid, sx, 0).astype(np.float32), np.where(valid, sy, 0).astype(np.float32), valid


def remap(frame: np.ndarray, maps) -> np.ndarray:
    mx, my, valid = maps
    output = cv2.remap(frame, mx, my, cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_CONSTANT)
    output[~valid] = 0
    return output
