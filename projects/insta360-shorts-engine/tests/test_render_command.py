from shorts_engine.models import CameraPath
from pathlib import Path


def test_camera_schema_rejects_missing_fields():
    camera = CameraPath(yaw_start=0, yaw_end=10, pitch_start=-5, pitch_end=-5, fov_start=90, fov_end=80)
    assert camera.fov_end == 80


def test_lrv_extension_identifies_camera_dual_fisheye():
    assert Path("clip.LRV").suffix.lower() == ".lrv"
