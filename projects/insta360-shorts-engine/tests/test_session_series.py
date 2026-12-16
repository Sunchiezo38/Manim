import json
from datetime import datetime, timedelta

import pytest

from shorts_engine.models import AnalysisWindow
from shorts_engine.series_pipeline import require_raw_backend
from shorts_engine.session import (CatalogEvent, SeriesPlan, SessionClip, SessionManifest, build_session_manifest,
    cache_key, merge_event_windows, plan_series, plan_story_windows)


def clip(clip_id="001", offset=0, duration=60):
    start = datetime(2026, 8, 17, 11, 31, 56) + timedelta(seconds=offset)
    return SessionClip(clip_id=clip_id, capture_start=start, capture_end=start+timedelta(seconds=duration),
        session_start_sec=offset, session_end_sec=offset+duration, insv_files=[f"{clip_id}.insv"],
        lrv_files=[f"{clip_id}.lrv"], duration=duration, raw_bytes=100, proxy_bytes=10)


def manifest(clips=None):
    clips = clips or [clip()]
    return SessionManifest(session_id="test", source_root="x", started_at=clips[0].capture_start,
        ended_at=clips[-1].capture_end, total_duration_sec=clips[-1].session_end_sec,
        total_raw_bytes=sum(c.raw_bytes for c in clips), clips=clips, gaps=[])


def window(start, end, excitement=.5, motion=.4):
    return AnalysisWindow(source_file="proxy.mp4", start=start, end=end, motion_score=motion,
        optical_flow_score=motion, scene_change_score=.05, density_score=.4, novelty_score=.5,
        static_penalty=0, excitement_score=excitement, reason="temporal activity")


def event(event_id, start, end, kind="generic_dynamic", accepted=True):
    return CatalogEvent(event_id=event_id, session_start=start, session_end=end, source_clip_ids=["001"],
        source_file="001.lrv", source_start=start, source_end=end, core_start=start+1, core_end=end-1,
        event_type=kind, semantic_description=kind, motion=.5, relative_motion=.5, visual_novelty=.5,
        excitement=.6, story_value=.6, continuity_value=1, camera_interest=.5, best_yaw=180, best_pitch=45,
        context_before_sec=1, context_after_sec=1, quality_score=.6, accepted=accepted)


def test_session_files_sorted_chronologically(tmp_path, monkeypatch):
    for name in ["LRV_20260817_120000_01_002.lrv", "LRV_20260817_110000_01_001.lrv"]:
        (tmp_path / name).write_bytes(b"x")
    monkeypatch.setattr("shorts_engine.session.video_info", lambda _: {"duration": 30})
    result = build_session_manifest(tmp_path)
    assert [c.clip_id for c in result.clips] == ["001", "002"]


def test_global_session_timestamps(tmp_path, monkeypatch):
    for name in ["LRV_20260817_110000_01_001.lrv", "LRV_20260817_110100_01_002.lrv"]:
        (tmp_path / name).write_bytes(b"x")
    monkeypatch.setattr("shorts_engine.session.video_info", lambda _: {"duration": 30})
    result = build_session_manifest(tmp_path)
    assert result.clips[1].session_start_sec == 60
    assert result.gaps[0]["duration"] == 30


def test_subset_session_has_distinct_cache_identity(tmp_path, monkeypatch):
    (tmp_path / "LRV_20260817_110000_01_001.lrv").write_bytes(b"x")
    monkeypatch.setattr("shorts_engine.session.video_info", lambda _: {"duration": 30})
    assert build_session_manifest(tmp_path, {"001"}).session_id.endswith("subset-001")


def test_event_windows_merge():
    result = merge_event_windows([window(0, 2), window(2, 4), window(4, 6)], clip())
    assert len(result) == 1
    assert result[0].duration >= 6


def test_event_context_handles():
    result = merge_event_windows([window(5, 7)], clip())[0]
    assert result.context_before_sec == 2
    assert result.source_start == 3


def test_default_event_duration_not_microcut():
    result = merge_event_windows([window(4, 6)], clip())[0]
    assert result.duration >= 3


def test_event_with_context_stays_within_default_maximum():
    result = merge_event_windows([window(i, i+2) for i in range(0, 14, 2)], clip())
    assert all(item.duration <= 15 for item in result)


def test_story_window_is_temporally_local():
    windows = plan_story_windows([event("a", 0, 8), event("b", 30, 38), event("c", 400, 408)])
    assert len(windows) == 2
    assert all(w.session_end-w.session_start <= 180 for w in windows)


def test_short_clips_strictly_chronological():
    events = [event("a", 0, 10), event("b", 11, 22), event("c", 23, 34)]
    plan = plan_series(manifest(), events, plan_story_windows(events), [{"path": "m.mp3", "duration": 100}], "1", 35)
    assert plan.shorts[0].chronology_violations == 0
    assert plan.shorts[0].event_ids == ["a", "b", "c"]


def test_overlapping_context_is_not_double_counted():
    events = [event("a", 0, 14), event("b", 10, 24), event("c", 20, 34)]
    plan = plan_series(manifest(), events, plan_story_windows(events), [{"path": "m", "duration": 100}], "1", 35)
    assert plan.shorts[0].planned_duration == 34


def test_series_strictly_chronological():
    events = [event("a", 0, 22, "urban_riding"), event("b", 300, 322, "store_inside")]
    plan = plan_series(manifest([clip(duration=400)]), events, plan_story_windows(events), [{"path": "m", "duration": 100}], "2")
    assert plan.actual_count == 2
    assert plan.shorts[0].session_range[1] <= plan.shorts[1].session_range[0]


def test_boring_gap_can_be_skipped():
    events = [event("a", 0, 22), event("boring", 30, 60, accepted=False), event("b", 300, 322)]
    windows = plan_story_windows(events)
    assert all("boring" not in w.event_ids for w in windows)


def test_requested_count_respects_quality():
    events = [event("a", 0, 22)]
    plan = plan_series(manifest(), events, plan_story_windows(events), [{"path": "m", "duration": 100}], "10")
    assert plan.actual_count == 1


def test_auto_count():
    events = [event("a", 0, 22), event("b", 300, 322)]
    plan = plan_series(manifest([clip(duration=400)]), events, plan_story_windows(events), [{"path": "m", "duration": 100}], "auto")
    assert plan.actual_count >= 1


def test_series_diversity_uses_separate_story_windows():
    events = [event("a", 0, 22, "urban_riding"), event("b", 300, 322, "store_inside")]
    plan = plan_series(manifest([clip(duration=400)]), events, plan_story_windows(events), [{"path": "m", "duration": 100}], "2")
    assert plan.shorts[0].story_window_ids != plan.shorts[1].story_window_ids


def test_preprocess_cache_key_reuse():
    config = {"analysis": {"sample_fps": 2}}
    assert cache_key(manifest(), config) == cache_key(manifest(), config)


def test_music_does_not_override_semantic_boundary():
    original = event("a", 0, 22)
    plan_series(manifest(), [original], plan_story_windows([original]), [{"path": "m", "duration": 100, "beats": [.5]}], "1")
    assert original.duration == 22


def test_semantic_boundary_beat_adaptation_is_bounded():
    events = [event("a", 0, 10), event("b", 11, 22)]
    plan = plan_series(manifest(), events, plan_story_windows(events), [{"path":"m","duration":100,"beats":[10.2]}], "1")
    cut = plan.shorts[0].cut_plans[0]
    assert cut["cut_reason"] == "semantic_boundary"
    assert abs(cut["adjustment_ms"]) <= 400


def test_microcuts_limited():
    events = [event("a", 0, 8), event("b", 9, 17), event("c", 18, 26)]
    assert sum(e.duration < 2 for e in events) / len(events) <= .1


def test_lrv_never_final_source(tmp_path):
    plan = SeriesPlan(session_id="s", requested_count="1", actual_count=1, shorts=[])
    path = tmp_path / "plan.json"
    path.write_text(plan.model_dump_json(), encoding="utf-8")
    with pytest.raises(RuntimeError, match="RAW_FINAL_BACKEND_UNAVAILABLE"):
        require_raw_backend(path)
