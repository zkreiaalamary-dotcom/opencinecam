# SPDX-License-Identifier: Apache-2.0
import unittest

import numpy as np

from raster_check import examine


class Raster(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(312)
        self.y = rng.normal(400, 90, (270, 240))
        self.u = rng.normal(500, 28, (135, 240))
        self.v = self.u + rng.normal(0, .7, self.u.shape)

    def test_malformed_both_orientations(self):
        for packed in (np.hstack([self.y, self.y + 1]), np.vstack([self.y, self.y - 1])):
            self.assertTrue(examine(packed, self.u, self.v)[11])

    def test_mirror_and_flat_are_not_positive(self):
        self.assertFalse(examine(np.hstack([self.y, self.y[:, ::-1]]), self.u, self.v)[11])
        self.assertFalse(examine(self.y, self.u, self.u)[11])
        self.assertFalse(examine(self.y * 0, self.u * 0, self.v * 0)[11])

    def test_duplicate_without_chroma_failure_requires_review(self):
        result = examine(np.hstack([self.y, self.y]), self.u, 1024 - self.v)
        self.assertTrue(result[9])
        self.assertFalse(result[11])
