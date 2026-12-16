"""Print a timeline without requiring any recordings."""
from shorts_engine.config import load_config
from shorts_engine.models import Candidate
from shorts_engine.planning import build_plan, validate_beats


def example():
    shots = [
        Candidate(source_file="example.mp4", start=i*3, end=i*3+2.2, duration=2.2,
                  event_type=kind, event_confidence=.8, excitement_score=.96-i*.05,
                  motion_score=.5, relative_motion_score=.5, novelty_score=.7,
                  selection_reason="synthetic", suggested_yaw=yaw)
        for i, (kind, yaw) in enumerate([("turn", 170), ("street", -170), ("park", -140)])
    ]
    beats = {"duration": 6, "beats": [i / 2 for i in range(13)]}
    return build_plan(shots, "example.wav", beats, load_config())


if __name__ == "__main__":
    plan = example()
    for clip in plan.clips:
        print(f"{clip.timeline_start:.1f}–{clip.timeline_end:.1f} s  {clip.event_type}")
    print(validate_beats(plan, tolerance_ms=100))
