from __future__ import annotations

import cv2
import numpy as np


def coverage_weights(valid_a: np.ndarray, valid_b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    da = cv2.distanceTransform(valid_a.astype(np.uint8), cv2.DIST_L2, 5)
    db = cv2.distanceTransform(valid_b.astype(np.uint8), cv2.DIST_L2, 5)
    total = np.maximum(da+db, 1e-6)
    wa = np.where(valid_a, da/total, 0).astype(np.float32)
    wb = np.where(valid_b, db/total, 0).astype(np.float32)
    only_a = valid_a&~valid_b; only_b = valid_b&~valid_a
    wa[only_a]=1; wb[only_b]=1
    return wa, wb


def blend_frames(a: np.ndarray, b: np.ndarray, valid_a: np.ndarray, valid_b: np.ndarray) -> np.ndarray:
    wa, wb = coverage_weights(valid_a, valid_b)
    return np.clip(a.astype(np.float32)*wa[...,None]+b.astype(np.float32)*wb[...,None], 0, 255).astype(np.uint8)

