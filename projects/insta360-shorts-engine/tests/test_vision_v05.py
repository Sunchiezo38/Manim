import json

import pytest

from shorts_engine.raw_backend import discover_sdk, inspect_x5_container, raw_range_cache_path, validate_production_manifest
from shorts_engine.vision import (Detection, HeuristicObjectDetector, SphericalCentroidTracker, angular_distance,
                                  context_event_label, dedupe_spherical, event_similarity)


def test_sdk_missing_truthful_status(tmp_path, monkeypatch):
    monkeypatch.delenv("INSTA360_SDK_PATH", raising=False)
    result = discover_sdk(str(tmp_path / "missing"))
    assert result["SDK_FOUND"] is False


def test_x5_one_insv_multitrack_probe(monkeypatch, tmp_path):
    payload = {"streams":[{"index":0,"codec_type":"video","codec_name":"hevc","width":2880,"height":2880},
                          {"index":1,"codec_type":"video","codec_name":"hevc","width":2880,"height":2880},
                          {"index":2,"codec_type":"audio","codec_name":"aac"}], "format":{}}
    class Result: stdout = json.dumps(payload)
    monkeypatch.setattr("shorts_engine.raw_backend.subprocess.run", lambda *a, **k: Result())
    result = inspect_x5_container(tmp_path / "x.insv")
    assert result["single_insv_multitrack"] is True and result["video_track_count"] == 2


def test_sdk_discovery_requires_headers_and_libraries(tmp_path, monkeypatch):
    root = tmp_path / "sdk"; (root / "include").mkdir(parents=True); (root / "lib").mkdir()
    (root / "include" / "sdk.h").write_text("", encoding="utf-8")
    (root / "lib" / "sdk.lib").write_bytes(b"")
    monkeypatch.setenv("INSTA360_SDK_PATH", str(root))
    assert discover_sdk()["SDK_FOUND"] is True


def test_spherical_detection_dedupe_crosses_yaw_seam():
    values = [Detection("car", .9, (0,0,1,1), spherical_yaw=179), Detection("car", .8, (0,0,1,1), spherical_yaw=-179)]
    assert len(dedupe_spherical(values)) == 1


def test_yaw_seam_tracking_keeps_identity():
    tracker = SphericalCentroidTracker()
    a = tracker.update([Detection("car", .9, (0,0,1,1), timestamp=0, spherical_yaw=179)])[0]
    b = tracker.update([Detection("car", .9, (0,0,1,1), timestamp=1, spherical_yaw=-179)])[0]
    assert a.track_id == b.track_id and angular_distance(179, -179) == 2


def test_indoor_shake_not_traffic():
    assert context_event_label(raw_flow=.9, ego_motion=.8, residual_motion=.2, vehicle_count=8,
                               road_confidence=.2, indoor_confidence=.9) != "traffic_dense"


def test_vehicle_evidence_required_for_traffic_event():
    assert context_event_label(raw_flow=.6, ego_motion=.2, residual_motion=.4, vehicle_count=0,
                               road_confidence=.9, indoor_confidence=0) != "traffic_dense"


def test_event_similarity_detects_duplicate_and_difference():
    a = {"event_type":"traffic_dense","environment":"road","motion":.5,"objects":["car"]}
    assert event_similarity(a, a) == 1
    assert event_similarity(a, {"event_type":"store_inside","environment":"indoor","motion":0,"objects":["person"]}) < .5


def test_series_duplicate_suppression():
    from shorts_engine.session import plan_series, plan_story_windows
    from tests.test_session_series import event, manifest
    events = [event("a",0,22,"urban_riding"), event("b",300,322,"urban_riding")]
    plan = plan_series(manifest(), events, plan_story_windows(events), [{"path":"m","duration":100}], "2")
    assert plan.actual_count == 1


def test_cuda_detector_fallback_is_explicit():
    detector = HeuristicObjectDetector()
    assert detector.trained is False and detector.name == "heuristic_fallback"


def test_raw_range_cache_is_deterministic(tmp_path):
    assert raw_range_cache_path(tmp_path, "001", 1, 4, {"flowstate":True}) == raw_range_cache_path(tmp_path, "001", 1, 4, {"flowstate":True})


def test_render_manifest_proves_raw_source():
    validate_production_manifest({"official_raw_backend":True, "source_files":["clip.insv"]})
    with pytest.raises(ValueError):
        validate_production_manifest({"official_raw_backend":True, "source_files":["clip.lrv"]})
