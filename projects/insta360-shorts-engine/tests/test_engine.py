from pathlib import Path

from shorts_engine.config import load_config
from shorts_engine.models import Candidate, CameraPath, EditClip, EditPlan
from shorts_engine.planning import build_plan, overlaps, rank_candidates, smooth_angles, validate_beats
from shorts_engine.reporting import write_json
from shorts_engine.media import discover_videos


def candidate(start=0, end=2, kind="turn", score=.8):
    return Candidate(source_file="source.mp4", start=start, end=end, duration=end-start,
        event_type=kind, event_confidence=.8, excitement_score=score, motion_score=.5,
        relative_motion_score=.5, novelty_score=.5, selection_reason="test")


def test_config_defaults_and_override(tmp_path):
    override = tmp_path / "override.yaml"
    override.write_text("target_duration_sec: 12\ncamera:\n  forward_yaw: 30\n", encoding="utf-8")
    config = load_config(override)
    assert config["target_duration_sec"] == 12
    assert config["camera"]["forward_yaw"] == 30
    assert config["render"]["crf"] == 18


def test_segment_overlap():
    assert overlaps(candidate(0, 2), candidate(.5, 2.1))
    assert not overlaps(candidate(0, 1), candidate(2, 3))


def test_ranking_is_deterministic_and_diverse():
    values = [candidate(0, 1, "turn", .9), candidate(2, 3, "turn", .8), candidate(4, 5, "traffic_dense", .78)]
    first = rank_candidates(values)
    assert first == rank_candidates(values)
    assert first[0].excitement_score == .9
    assert first[1].event_type == "traffic_dense"


def test_camera_smoothing_limits_and_avoids_flip():
    output = smooth_angles([170, -170, 90], alpha=.5, max_delta=30)
    assert len(output) == 3
    assert all(abs(b-a) <= 30 for a, b in zip(output, output[1:]))


def test_beat_validation_and_serialization(tmp_path):
    camera = CameraPath(yaw_start=0, yaw_end=0, pitch_start=-5, pitch_end=-5, fov_start=90, fov_end=90)
    clips = [EditClip(source="a.mp4", source_start=i, source_end=i+1, timeline_start=i,
        timeline_end=i+1, event_type="turn", score=.8, reason="motion", story_role="ACTION",
        beat_time=i, beat_error_ms=error, camera=camera) for i, error in enumerate([0, 50, 150])]
    plan = EditPlan(duration=3, music="m.wav", clips=clips, seed=42)
    result = validate_beats(plan, 100)
    assert result["total_cuts"] == 2
    assert result["cuts_within_tolerance"] == 1
    destination = tmp_path / "plan.json"
    write_json(destination, plan)
    assert '"story_role": "ACTION"' in destination.read_text(encoding="utf-8")


def test_story_boundaries_snap_to_beats():
    config = load_config()
    plan = build_plan([candidate(i*2, i*2+2, score=.9-i*.01) for i in range(4)], "m.wav",
                      {"duration": 8, "beats": [i*.5 for i in range(17)]}, config)
    assert plan.clips
    assert all(clip.beat_error_ms == 0 for clip in plan.clips[1:])


def test_camera_generated_lrv_is_supported(tmp_path):
    source = tmp_path / "clip.lrv"
    source.touch()
    assert discover_videos(tmp_path) == [source.resolve()]
