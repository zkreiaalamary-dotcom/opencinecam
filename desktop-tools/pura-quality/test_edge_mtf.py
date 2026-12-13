# SPDX-License-Identifier: Apache-2.0
import math
import unittest

import numpy as np

from edge_mtf import linearize, mtf50


class Edge(unittest.TestCase):
    def test_gaussian_spread(self):
        row, col = np.indices((144, 120))
        slope = math.tan(math.radians(5))
        d = (col - 60 - (row - 72) * slope) / math.hypot(1, slope)
        for sigma in (.65, 1, 1.8):
            theoretical = math.sqrt(math.log(2)) / (math.sqrt(2) * math.pi * sigma)
            pixels = .4 + .25 * np.vectorize(math.erf)(d / (math.sqrt(2) * sigma))
            result = mtf50(pixels)
            self.assertAlmostEqual(result["edge_degrees_from_vertical"], 5, delta=.02)
            self.assertAlmostEqual(result["mtf50_cycles_per_pixel"], theoretical, delta=.009)
            self.assertAlmostEqual(mtf50(1 - pixels)["mtf50_cycles_per_pixel"], theoretical, delta=.009)

    def test_invalid_target(self):
        with self.assertRaises(ValueError):
            mtf50(np.zeros((100, 100)))
        with self.assertRaises(ValueError):
            mtf50((np.indices((100, 100))[1] > 50).astype(float))

    def test_response_requires_valid_support(self):
        curve = np.array([[64, 0], [512, .25], [940, 1.]])
        self.assertAlmostEqual(.625, linearize(np.array([726]), curve)[0])
        with self.assertRaises(ValueError):
            linearize(np.array([64]), curve)
        with self.assertRaises(ValueError):
            linearize(np.array([520]), curve[::-1])
