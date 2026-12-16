import math
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

from karton_phonk.music import analyze_music


def write_track(path, seconds=12, bpm=120, offset=0.2, silent=False):
    rate = 22050
    samples = np.zeros(int(seconds * rate), dtype=np.float32)
    if not silent:
        rng = np.random.default_rng(7)
        length = int(0.075 * rate)
        t = np.arange(length) / rate
        pulse = (0.7 * np.sin(2 * np.pi * 90 * t) + 0.3 * rng.normal(size=length)) * np.exp(-t * 55)
        for position in np.arange(offset, seconds - 0.1, 60 / bpm):
            start = int(position * rate)
            samples[start:start + length] += pulse[:len(samples[start:start + length])]
    with wave.open(str(path), 'wb') as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(rate)
        stream.writeframes(np.clip(samples * 25000, -32768, 32767).astype('<i2').tobytes())


class MusicTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'музыка test.wav'

    def test_detects_actual_attacks_and_tempo(self):
        write_track(self.path)
        result = analyze_music(self.path)
        self.assertAlmostEqual(result['bpm'], 120, delta=1)
        self.assertGreater(len(result['onsets']), 20)
        self.assertGreater(len(result['beats']), 20)
        for timestamp in result['beats'][2:-2]:
            self.assertLess(abs(((timestamp - 0.2 + 0.25) % 0.5) - 0.25), 0.03)
        self.assertEqual(result['bpm_source'], 'estimated')
        self.assertGreater(result['confidence'], 0.35)
        self.assertTrue(result['tempo_candidates'])
        self.assertTrue(any('half or double' in text for text in result['warnings']))

    def test_manual_tempo_phase_is_preserved(self):
        write_track(self.path)
        result = analyze_music(self.path, bpm=60, beat_offset=0.35)
        self.assertEqual(result['bpm'], 60)
        self.assertEqual(result['bpm_source'], 'manual')
        self.assertEqual(result['beats'][:3], [0.35, 1.35, 2.35])

    def test_rejects_silence(self):
        write_track(self.path, silent=True)
        with self.assertRaisesRegex(ValueError, 'silent'):
            analyze_music(self.path)

    def test_rejects_invalid_overrides(self):
        write_track(self.path)
        for value in (0, 301, float('nan'), float('inf')):
            with self.assertRaises(ValueError):
                analyze_music(self.path, bpm=value)
        for value in (-1, 1000, float('nan')):
            with self.assertRaises(ValueError):
                analyze_music(self.path, beat_offset=value)

    def test_distinct_tempo(self):
        write_track(self.path, seconds=16, bpm=150, offset=0.13)
        result = analyze_music(self.path)
        self.assertAlmostEqual(result['bpm'], 150, delta=1.5)
        for timestamp in result['beats'][2:-2]:
            self.assertLess(abs(((timestamp - 0.13 + 0.2) % 0.4) - 0.2), 0.03)


if __name__ == '__main__':
    unittest.main()
