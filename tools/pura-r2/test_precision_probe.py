# SPDX-License-Identifier: Apache-2.0
import unittest
import numpy as np
from precision_probe import luma, measure


class MatchedPairsTest(unittest.TestCase):
    def test_native_survives_both_layouts(self):
        for spatial in (False, True):
            row = measure(luma("native", spatial), spatial)
            self.assertEqual(row["result"], "one_code_resolved_in_fixture")
            self.assertEqual(row["fine_mean"], 1.)
            self.assertEqual(row["fine_exact_pair_fraction"], 1.)

    def test_truncated_does_not_pass(self):
        for spatial in (False, True):
            row = measure(luma("truncate", spatial), spatial)
            self.assertEqual(row["result"], "one_code_lost")
            self.assertEqual(row["fine_mean"], 0.)

    def test_dither_preserves_means_without_recovering_exact_samples(self):
        for spatial in (False, True):
            row = measure(luma("dither", spatial), spatial)
            self.assertEqual(row["result"], "mean_response_only")
            self.assertLess(abs(row["fine_mean"] - 1), .025)
            self.assertEqual(row["fine_exact_pair_fraction"], 0.)

    def test_registration_or_range_error_stops_the_gate(self):
        for damaged in [luma("native") + 3, np.flip(luma("native"), axis=1)]:
            self.assertEqual(measure(damaged)["result"], "registration_or_control_failed")

    def test_decoded_occupancy_cannot_override_lost_pairs(self):
        mock = luma("truncate")
        mock[0, :1024] = np.arange(1024)
        result = measure(mock)
        self.assertEqual(result["occupied_codes"], 1024)
        self.assertEqual(result["result"], "one_code_lost")


if __name__ == "__main__":
    unittest.main()
