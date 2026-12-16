"""Numerical/IO checks; synthetic human-rating fixtures exist only in tests."""

import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
import wave

import numpy as np

from karton_phonk.preferences import FEATURE_NAMES, features_for_transition, predict_score, train_preferences
from karton_phonk.style import analyze_style, train_style


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.folder = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def rows(self):
        rows = []
        for group_index in range(3):
            for variation in range(4):
                source = 0.1 + group_index * 0.3 + variation * 0.025
                beat = 0.2 + variation * 0.15
                rows.append({"group": f"independent-video-{group_index}", "features": features_for_transition("slideleft", source, 0.7, beat), "rating": 0.1 + 0.7 * source + 0.1 * beat})
        return rows

    def write_rows(self, rows):
        path = self.folder / "ratings.jsonl"
        path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
        return path

    def test_real_ridge_fit_group_holdout_and_normalization(self):
        rows = self.rows()
        model = train_preferences(self.write_rows(rows), self.folder / "taste.json")
        self.assertEqual(model["training_rows"], 12)
        self.assertLess(model["evaluation"]["mae"], model["evaluation"]["mean_rating_baseline_mae"])
        for fold in model["evaluation"]["folds"]:
            training = np.asarray([row["features"] for row in rows if row["group"] != fold["heldout_group"]])
            np.testing.assert_allclose(fold["training_feature_mean"], training.mean(axis=0))
            self.assertEqual(fold["heldout_rows"], 4)
            self.assertEqual(fold["training_rows"], 8)
        low = predict_score(model, features_for_transition("slideleft", 0.1, 0.7, 0.2))
        high = predict_score(model, features_for_transition("slideleft", 0.9, 0.7, 0.2))
        self.assertGreater(high, low)
        self.assertGreaterEqual(low, 0)
        self.assertLessEqual(high, 1)
        # Constant feature columns are normalized safely, never divided by zero.
        self.assertTrue(all(np.isfinite(model["scale"])))
        self.assertTrue(all(scale > 0 for scale in model["scale"]))

    def test_too_few_or_related_ratings_do_not_train(self):
        for rows in (self.rows()[:10], [{**row, "group": "same-source"} for row in self.rows()]):
            with self.assertRaises(ValueError):
                train_preferences(self.write_rows(rows), self.folder / "taste.json")
            self.assertFalse((self.folder / "taste.json").exists())

    def test_invalid_ranges_nan_and_unsupported_model_rejected(self):
        for value in (float("nan"), float("inf"), -0.1, 1.1, True):
            with self.assertRaises(ValueError):
                features_for_transition("cut", value, 0.5, 0.2)
        with self.assertRaises(ValueError):
            predict_score({}, [0] * len(FEATURE_NAMES))
        rows = self.rows()
        rows[4]["features"][0] = float("nan")
        with self.assertRaises(ValueError):
            train_preferences(self.write_rows(rows), self.folder / "taste.json")

    def test_equal_ratings_do_not_invent_preferences(self):
        rows = [{**row, "rating": 0.5} for row in self.rows()]
        with self.assertRaises(ValueError):
            train_preferences(self.write_rows(rows), self.folder / "taste.json")


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is required for audio integration")
class StyleTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.folder = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def create_music(self, name="test music.wav", silent=False):
        sr = 16000
        t = np.arange(sr * 15) / sr
        # Three deliberately different activity regions; no licensed track needed.
        amplitude = np.select([t < 5, t < 10], [0.03, 0.2], default=0.65)
        frequency = np.select([t < 5, t < 10], [90, 220], default=800)
        pulse = 0.8 + 0.2 * np.sin(2 * np.pi * 2.5 * t)
        samples = amplitude * pulse * np.sin(2 * np.pi * frequency * t)
        if silent:
            samples *= 0
        path = self.folder / name
        with wave.open(str(path), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(sr)
            stream.writeframes((samples * 32767).astype("<i2").tobytes())
        return path

    def test_audio_training_and_inference_are_finite_reproducible(self):
        music = self.create_music()
        first = train_style([music], self.folder / "style.json")
        second = train_style([music], self.folder / "style2.json")
        self.assertEqual(first, second)
        self.assertEqual(first["training_sources"][0]["filename"], music.name)
        self.assertEqual(first["training_sources"][0]["sha256"], hashlib.sha256(music.read_bytes()).hexdigest())
        self.assertNotIn(str(self.folder), json.dumps(first))
        self.assertEqual(sum(first["counts"]), first["train_windows"])
        sections = analyze_style(music, first)
        self.assertEqual({section["state"] for section in sections}, {"calm", "build", "drop"})
        self.assertEqual(sections[0]["time"], 0)
        self.assertTrue(all(0 <= row["energy"] <= 1 and 0 <= row["confidence"] <= 1 for row in sections))
        broken = {**first, "scale": [0] * 5}
        with self.assertRaises(ValueError):
            analyze_style(music, broken)

    def test_identical_sources_deduplicated_and_silence_rejected(self):
        music = self.create_music()
        model = train_style([music, music], self.folder / "style.json")
        self.assertEqual(len(model["training_sources"]), 1)
        silent = self.create_music("silence.wav", silent=True)
        with self.assertRaises(ValueError):
            train_style([silent], self.folder / "not-trained.json")
        self.assertFalse((self.folder / "not-trained.json").exists())


if __name__ == "__main__":
    unittest.main()
