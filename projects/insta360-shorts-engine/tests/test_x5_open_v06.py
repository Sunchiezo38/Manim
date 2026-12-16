from __future__ import annotations

import base64
from pathlib import Path

import numpy as np
import pytest

from shorts_engine.raw.x5_open.backend import OpenSourceX5RawBackend
from shorts_engine.raw.x5_open.blend import blend_frames
from shorts_engine.raw.x5_open.calibration import ImuCameraCalibration, MEILensCalibration, discover_pb, parse_pb_calibration
from shorts_engine.raw.x5_open.imu import sync_imu
from shorts_engine.raw.x5_open.projection import equirectangular_map, mei_project
from shorts_engine.raw.x5_open.rolling_shutter import interpolate_gyro_rotation
from shorts_engine.raw_backend import validate_production_manifest


def _lens(**overrides):
    values = dict(xi=1.0, fx=50.0, fy=50.0, cx=50.0, cy=50.0, yaw=0.0,
                  pitch=0.0, roll=0.0, translation=np.zeros(3), distortion=np.zeros(13),
                  width=100, height=100)
    values.update(overrides)
    return MEILensCalibration(**values)


def test_x5_pb_sidecar_discovery(tmp_path: Path):
    raw = tmp_path / "DCIM" / "Camera01" / "VID.insv"
    pb = tmp_path / "MISC" / "Camera01" / "VID.insv.pb"
    raw.parent.mkdir(parents=True); raw.touch()
    pb.parent.mkdir(parents=True); pb.touch()
    assert discover_pb(raw) == pb


def test_calibration_parse(tmp_path: Path):
    # Header plus two 27-value lens records, matching the reviewed X5 payload shape.
    row = [1.0, 100, 101, 50, 51, 0, 0, 0, 0, 0, 0] + [0] * 13 + [100, 100, 0]
    payload = "_".join(map(str, [2] + row + row)) + "_"
    pb = tmp_path / "sample.pb"
    pb.write_bytes(b"field:" + base64.b64encode(payload.encode()))
    lenses, fingerprint = parse_pb_calibration(pb)
    assert len(lenses) == 2 and lenses[0].xi == 1
    assert lenses[0].distortion.shape == (13,) and len(fingerprint) == 64


def test_imu_timestamp_sync():
    result = sync_imu([{"timestamp_ms": 1200}, {"timestamp_ms": 1000}], video_start_ms=500)
    assert [sample["video_time_sec"] for sample in result] == [.5, .7]


def test_imu_calibration_not_foreign_default():
    calibration = ImuCameraCalibration(np.eye(3), "foreign_reference", .99, "another-camera", False)
    assert not calibration.production_ready()


def test_rolling_shutter_interpolation():
    result = interpolate_gyro_rotation(np.array([0., 1., 2.]), np.ones((3, 3)), np.array([.5, 1.5]))
    assert np.allclose(result, [[.5, .5, .5], [1.5, 1.5, 1.5]])


def test_mei_projection():
    x, y, valid = mei_project(np.array([[[0., 0., 1.]]]), _lens())
    assert valid.item() and x.item() == pytest.approx(50) and y.item() == pytest.approx(50)


def test_equirectangular_mapping():
    mx, my, valid = equirectangular_map(_lens(), 64, 32)
    assert mx.shape == my.shape == valid.shape == (32, 64)
    assert valid.any() and np.isfinite(mx).all()


def test_seam_temporal_stability():
    valid_a = np.zeros((10, 20), bool); valid_a[:, :14] = True
    valid_b = np.zeros((10, 20), bool); valid_b[:, 6:] = True
    a = np.full((10, 20, 3), 40, np.uint8); b = np.full_like(a, 200)
    first = blend_frames(a, b, valid_a, valid_b)
    second = blend_frames(a, b, valid_a, valid_b)
    assert np.array_equal(first, second) and not np.any(first == 0)


def test_raw_range_export_is_quality_gated(tmp_path: Path):
    with pytest.raises(RuntimeError, match="not production-enabled"):
        OpenSourceX5RawBackend().export_master_range("clip.insv", tmp_path / "master.mp4", 0, 1)


def test_open_raw_backend_manifest():
    validate_production_manifest({"raw_backend": "open_source_x5_raw", "raw_backend_validated": True,
                                  "source_files": ["clip.insv"]})
    with pytest.raises(ValueError):
        validate_production_manifest({"raw_backend": "open_source_x5_raw", "raw_backend_validated": False,
                                      "source_files": ["clip.insv"]})
    with pytest.raises(ValueError):
        validate_production_manifest({"raw_backend": "open_source_x5_raw", "raw_backend_validated": True,
                                      "source_files": ["clip.lrv"]})
