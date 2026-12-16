import copy
import math
import unittest

from karton_phonk.planner import make_plan


def fixtures(duration=60, energy=0.7, source_length=90):
    manifest = {"assets": [
        {"id": "a", "path": "source а.mp4", "duration": source_length,
         "width": 1920, "height": 1080, "fps": 30, "samples": []},
        {"id": "b", "path": "source b.mp4", "duration": source_length,
         "width": 1920, "height": 1080, "fps": 30, "samples": []},
    ]}
    analysis = {"mode": "codex", "moments": [
        {"asset_id": key, "start": 0, "end": source_length,
         "score": 0.9, "energy": 0.75, "label": f"Action {key}",
         "reason": "Observed action", "focus_x": 0.4, "focus_y": 0.5}
        for key in ("a", "b")
    ]}
    music = {"path": "beat.wav", "duration": duration, "bpm": 120,
             "beats": [i * 0.5 for i in range(int(duration*2))],
             "onsets": [i * 0.5 for i in range(int(duration*2))],
             "energy": [{"time": 0, "value": energy}], "confidence": 0.8}
    return manifest, analysis, music


class PlannerTests(unittest.TestCase):
    def assert_valid_timeline(self, plan, manifest):
        fps = plan["fps"]
        assets = {item["id"]: item for item in manifest["assets"]}
        clips = plan["clips"]
        transitions = plan["transitions"]
        self.assertEqual(len(transitions), len(clips)-1)
        self.assertEqual(clips[0]["timeline_start"], 0)
        self.assertAlmostEqual(clips[-1]["timeline_start"]+clips[-1]["duration"], plan["duration"])
        seen = {key: [] for key in assets}
        for index, clip in enumerate(clips):
            self.assertGreater(clip["duration"], 0)
            self.assertGreaterEqual(clip["start"], 0)
            self.assertLessEqual(clip["start"]+clip["duration"], assets[clip["asset_id"]]["duration"]+1e-7)
            for start, end in seen[clip["asset_id"]]:
                overlap = min(end, clip["start"]+clip["duration"]) - max(start, clip["start"])
                self.assertLessEqual(overlap, 1e-7, "same moving source range reused")
            seen[clip["asset_id"]].append((clip["start"], clip["start"]+clip["duration"]))
            incoming = transitions[index-1]["duration"] if index else 0
            outgoing = transitions[index]["duration"] if index < len(transitions) else 0
            self.assertLessEqual(incoming+outgoing, clip["duration"]+1e-7)
            self.assertAlmostEqual(clip["timeline_start"]*fps, round(clip["timeline_start"]*fps))
        for index, transition in enumerate(transitions):
            self.assertAlmostEqual(transition["at"], clips[index+1]["timeline_start"])
            self.assertAlmostEqual(clips[index]["timeline_start"]+clips[index]["duration"]-transition["duration"],
                                   clips[index+1]["timeline_start"])
            self.assertAlmostEqual(transition["at"]+transition["duration"]/2,
                                   transition["beat_time"])
        effect_names = [item["name"] for item in transitions if item["name"] != "cut"]
        self.assertEqual(len(effect_names), len(set(effect_names)))

    def test_beat_centred_distinct_moving_overlaps(self):
        manifest, analysis, music = fixtures()
        plan = make_plan(manifest, analysis, music, duration=24)
        self.assert_valid_timeline(plan, manifest)
        self.assertEqual(plan["selection_mode"], "codex")
        self.assertEqual(plan["psychedelic_count"], 3)
        for transition in plan["transitions"]:
            self.assertLessEqual(min(abs(transition["beat_time"]-beat) for beat in music["beats"]), 1/30)
            if transition["psychedelic"]:
                self.assertAlmostEqual(transition["duration"], 2)
        self.assertTrue(all(a["asset_id"] != b["asset_id"] for a, b in zip(plan["clips"], plan["clips"][1:])))

    def test_short_source_handles_reduce_overlaps_without_freezing(self):
        manifest, analysis, music = fixtures(duration=8, energy=0.3, source_length=2)
        plan = make_plan(manifest, analysis, music, duration=4)
        self.assert_valid_timeline(plan, manifest)
        self.assertTrue(any("shortened" in warning for warning in plan["warnings"]))
        self.assertEqual(plan["duration"], 4)
        self.assertEqual(plan["transitions"][0]["name"], "cut")

    def test_overlapping_moments_do_not_double_count_footage(self):
        manifest, analysis, music = fixtures(duration=20, source_length=3)
        # Two overlapping annotations are the same three seconds of source.
        analysis["moments"].extend(copy.deepcopy(analysis["moments"]))
        with self.assertRaisesRegex(ValueError, "Not enough non-repeated"):
            make_plan(manifest, analysis, music, duration=12)

    def test_catalogue_exhaustion_uses_cuts_and_rebuilds_timing(self):
        manifest, analysis, music = fixtures(duration=60, energy=0.95, source_length=90)
        plan = make_plan(manifest, analysis, music, duration=45)
        self.assert_valid_timeline(plan, manifest)
        self.assertTrue(any("exhausted" in warning for warning in plan["warnings"]))
        self.assertGreater(sum(t["name"] == "cut" for t in plan["transitions"]), 0)

    def test_invalid_inputs_and_music_duration_are_rejected(self):
        manifest, analysis, music = fixtures()
        for invalid in (math.nan, math.inf, -1):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                make_plan(manifest, analysis, music, duration=invalid)
        analysis["moments"][0]["end"] = 91
        with self.assertRaisesRegex(ValueError, "outside source"):
            make_plan(manifest, analysis, music)
        manifest, analysis, music = fixtures(duration=3)
        with self.assertRaisesRegex(ValueError, "music is shorter"):
            make_plan(manifest, analysis, music, duration=24)

    def test_quantised_output_and_reproducible_selection(self):
        manifest, analysis, music = fixtures()
        first = make_plan(manifest, analysis, music, duration=23.999, fps=30, seed=18)
        second = make_plan(manifest, analysis, music, duration=23.999, fps=30, seed=18)
        self.assertEqual(first, second)
        self.assertEqual(first["duration"], 24)
        self.assert_valid_timeline(first, manifest)

    def test_uncalibrated_learned_beats_and_activity_sections(self):
        manifest, analysis, music = fixtures()
        music["confidence"] = None
        music["style_sections"] = [{"time": 0, "state": "drop", "energy": 1.0}]
        plan = make_plan(manifest, analysis, music)
        self.assertIsNone(plan["beat_sync"]["confidence"])
        self.assertTrue(plan["audio_activity_model_used"])
        self.assertTrue(any("calibrated" in warning for warning in plan["warnings"]))
        self.assert_valid_timeline(plan, manifest)


if __name__ == "__main__":
    unittest.main()
