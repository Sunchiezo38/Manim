"""Offline regression checks for the packaged matte and its example."""
from pathlib import Path
import unittest

import numpy as np
from PIL import Image

from matting import matte, weights

ROOT = Path(__file__).parent


class MatteTests(unittest.TestCase):
    def test_weights_are_finite(self):
        for matrix, bias in weights():
            self.assertTrue(np.isfinite(matrix).all() and np.isfinite(bias).all())

    def test_demo_alpha(self):
        with Image.open(ROOT / "examples/basket-screen.jpg") as photo:
            result = matte(photo)
        with Image.open(ROOT / "examples/basket-cut.png") as expected:
            self.assertEqual(expected.size, result.size)
            self.assertEqual(result.mode, "RGBA")
            actual = np.asarray(result.getchannel("A"), dtype=float)
            reference = np.asarray(expected.getchannel("A"), dtype=float)
        self.assertLess(float(np.abs(reference - actual).mean()), 1)
        self.assertGreater(float((actual > 245).mean()), 0.02)
        self.assertGreater(float((actual < 10).mean()), 0.5)


if __name__ == "__main__":
    unittest.main()
