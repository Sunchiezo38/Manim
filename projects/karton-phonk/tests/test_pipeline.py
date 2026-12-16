"""Cross-module checks that do not require a model login or GPU."""
import json
from pathlib import Path
import tempfile
import unittest

from karton_phonk.cli import _slice_music
from karton_phonk.media import discover, heuristic_analysis
from karton_phonk.planner import make_plan
from karton_phonk.render import validate_plan


class PipelineTests(unittest.TestCase):
    def test_planner_contract_matches_renderer(self):
        assets = [{"id": f"v{i}", "path": f"source{i}.mp4", "duration": 30, "samples": []} for i in range(4)]
        analysis = {"mode": "test", "moments": [{"asset_id": a["id"], "start": 0, "end": 30, "score": 0.8, "energy": 0.65, "focus_x": .5, "focus_y": .5, "label": "known"} for a in assets]}
        music = {"path": "music.ogg", "duration": 100, "beats": [i * .4 for i in range(250)], "confidence": .8, "bpm": 150, "energy": [{"time": 0, "value": .6}]}
        plan = make_plan({"assets": assets}, analysis, music)
        validate_plan(plan)
        self.assertEqual(plan["duration"], 24)
        self.assertLessEqual(plan["psychedelic_count"], 3)
        self.assertTrue(all(c["start"] + c["duration"] <= 30 for c in plan["clips"]))

    def test_music_offset_preserves_source_position_and_shifts_evidence(self):
        music = {"path": "song", "duration": 30, "beats": [1, 3, 5, 7, 9, 11], "onsets": [2, 6, 10], "energy": [{"time": 2, "value": .1}, {"time": 8, "value": .8}]}
        result = _slice_music(music, 5, 10)
        self.assertEqual(result["source_start"], 5)
        self.assertEqual(result["beats"], [0, 2, 4, 6])
        self.assertEqual(result["energy"], [{"time": 3., "value": .8}])
        with self.assertRaises(ValueError):
            _slice_music(music, 25, 10)

    def test_heuristic_always_labels_its_limit(self):
        result = heuristic_analysis({"assets": [{"id": "a", "duration": 10, "samples": [{"time": 1, "motion": .6}]}]})
        self.assertEqual(result["mode"], "heuristic-preview")
        self.assertIn("no semantic", result["moments"][0]["reason"])

    def test_discovery_deduplicates_and_rejects_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                discover([root])
            video = root / "Тестовый ролик.MP4"
            video.write_bytes(b"test")
            self.assertEqual(discover([root, video]), [video])


if __name__ == "__main__":
    unittest.main()
