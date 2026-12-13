# SPDX-License-Identifier: Apache-2.0
import io
import math
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np

import pura_quality as q


class Metrics(unittest.TestCase):
    def test_pacing_marks_gaps_and_equal_pts(self):
        gaps = q.timing([100, 100.04, 100.04, 100.12, 100.24], 25)
        self.assertEqual(1, gaps["non_increasing"])
        self.assertEqual([3, 4], gaps["first_gap_indices_zero_based"])
        self.assertEqual(3, gaps["approx_missing_slots"])
        self.assertAlmostEqual(120, gaps["max_ms"])
        self.assertNotIn("observed_fps", q.timing([5], 30))
        with self.assertRaises(ValueError):
            q.timing([0, 1], math.nan)

    def test_track_offsets_missing_and_delayed(self):
        v = dict(duration="4", start_time="0.1")
        self.assertIsNone(q.skew(v, None))
        self.assertIsNone(q.skew({}, v)["audio_minus_video_start_ms"])
        result = q.skew(v, dict(duration="4.04", start_time="1000.1"))
        self.assertEqual(1_000_000, result["audio_minus_video_start_ms"])
        self.assertAlmostEqual(40, result["span_difference_ms"])
        self.assertAlmostEqual(1_000_040, result["audio_minus_video_end_ms"])

    def test_roi_validation_and_native_samples(self):
        video = dict(width=8, height=6, pix_fmt="yuv420p10le", color_range="tv")
        with self.assertRaises(ValueError):
            q.region(video, [1, 0, 2, 2])
        with self.assertRaises(ValueError):
            q.region(video, [2, 2, 8, 2])
        with self.assertRaises(ValueError):
            q.format_info({"pix_fmt": "rgb24"})
        data = np.array([[64, 65, 940, 941, 512, 513], [66, 63, 938, 943, 515, 517]], "<u2").tobytes()
        def patch(raw=data, flat=False):
            return q.measure_roi(io.BytesIO(raw), video, (0, 0, 2, 2), flat)[0]
        result = patch()
        self.assertEqual(8, result["y_codes_present"])
        self.assertEqual(.25, result["y_rail_fractions"]["at_or_below_black"])
        self.assertEqual(.375, result["y_rail_fractions"]["at_or_above_white"])
        self.assertEqual(5, result["chroma_centroid_max_step_codes"])
        self.assertAlmostEqual(math.sqrt(2), result["temporal_difference_rms_y_codes"])
        self.assertIsNone(result["encoded_patch_snr_db"])
        self.assertGreater(patch(flat=True)["encoded_patch_snr_db"], 0)
        with self.assertRaises(ValueError):
            patch(raw=data[:-1])
        del video["color_range"]
        self.assertIsNone(patch(flat=True)["encoded_patch_snr_db"])
        self.assertIsNone(patch()["y_rail_fractions"])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Needs FFmpeg")
    def test_lossless_10bit_duplicate_and_outside_patch_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test clip.mkv"
            frames = np.full((4, 64 * 48 * 3 // 2), 512, dtype="<u2")
            frames[2:, 0] = 513
            frames[3, 24 * 64 + 32] = 514
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p10le",
                "-s", "64x48", "-r", "25", "-i", "pipe:0", "-c:v", "ffv1", "-level", "3",
                "-color_primaries", "bt2020", "-colorspace", "bt2020nc", "-color_range", "tv", "-color_trc", "arib-std-b67", str(path)],
                check=True, input=frames.tobytes())
            d, pts, rows, hashes = q.analyze(path, 25, (16, 16, 32, 16))
            self.assertEqual([], d["warnings"])
            self.assertEqual(3, d["full_frame_hash"]["distinct_decoded_frames"])
            self.assertEqual([1], d["full_frame_hash"]["first_adjacent_equal_indices_zero_based"])
            self.assertEqual(2, d["roi"]["y_codes_present"])
            self.assertEqual(10, d["roi"]["bits_per_component"])
            self.assertEqual("unknown", d["effective_sensor_precision"])
            self.assertEqual("ffv1", d["video"]["codec_name"])
            self.assertAlmostEqual(25, d["decoded_timing"]["observed_fps"])
            self.assertIsNone(q.analyze(path, 25, packets_only=True)[0]["decoded_timing"])
            stem = Path(tmp) / "test"
            q.save_metrics(stem, d, pts, rows, hashes)
            with self.assertRaises(FileExistsError):
                q.save_metrics(stem, d, pts, rows, hashes)
            q.compare([q.strip(path, d, pts, rows)], stem.with_suffix(".png"))
            self.assertTrue(stem.with_suffix(".png").is_file())


    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Needs FFmpeg")
    def test_android_hlg_fixture(self):
        path = Path(__file__).resolve().parents[2] / "app/src/androidTest/assets/e16-precise-hlg10.mp4"
        if not path.exists():
            self.skipTest("Optional OpenCineCam repository fixture")
        d, _, _, _ = q.analyze(path, 30)
        self.assertEqual("arib-std-b67", d["video"]["color_transfer"])
        self.assertEqual("bt2020nc", d["video"]["color_space"])
        self.assertEqual("Main 10", d["video"]["profile"])
        self.assertEqual(940, d["roi"]["y_rail_fractions"]["white_code"])
        self.assertEqual("unknown", d["effective_sensor_precision"])


if __name__ == "__main__":
    unittest.main()
