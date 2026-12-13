# SPDX-License-Identifier: Apache-2.0
"""Deterministic unit and end-to-end tests. Fixture values are synthetic."""
from pathlib import Path
import subprocess as sp
import tempfile
import unittest

import numpy as np

import fit_lens as lens
import pura_detail as detail


def flat(y=400, u=512, v=512):
    return tuple(np.full((s, s), val, dtype="<i2") for s, val in ((128, y), (64, u), (64, v)))


class Detail(unittest.TestCase):
    def test_no_feedback_and_reduced_chroma_error_in_static_noise(self):
        rng = np.random.default_rng(20261213)
        frames = [tuple(p + np.rint(rng.normal(0, sigma, p.shape)).astype("<i2")
                        for p, sigma in zip(flat(), (2, 3, 3))) for _ in range(3)]
        before = tuple(p.copy() for p in frames[1])
        out = detail.filter_frame(*frames)
        np.testing.assert_array_equal(out[0], before[0])
        for current, saved in zip(frames[1], before):
            np.testing.assert_array_equal(current, saved)
        for k in (1, 2):
            self.assertLess(np.mean((out[k]-512)**2), np.mean((before[k]-512)**2) * 0.65)
            self.assertLessEqual(abs(out[k]-before[k]).max(), 4)
        self.assertLess(detail.filter_frame(*frames, sigma_y=2)[0].std(), before[0].std())

    def test_disocclusion_isoluminant_motion_and_cuts(self):
        for after in (flat(600), flat(u=640), flat(v=580), flat(404), flat(v=520)):
            current = flat(u=508, v=515)
            out = detail.filter_frame(flat(), current, after, sigma_y=2)
            for a, b in zip(out, current):
                np.testing.assert_array_equal(a, b)

    def test_motion_safety_border_and_fine_luma_texture(self):
        current = flat()
        current[1][::2] -= 4
        current[1][1::2] += 4
        after = flat()
        after[0][24, 22] = 440
        current[0][:, 64::2] = 550
        u = detail.filter_frame(flat(), current, after)[1]
        np.testing.assert_array_equal(u[11:14, 10:13], current[1][11:14, 10:13])
        np.testing.assert_array_equal(u[:, 32:], current[1][:, 32:])
        self.assertGreater(u[4, 5], 508)

    def test_guard_clipped_highlights_and_pedestal(self):
        for first, middle in ((flat(y=946), flat(944, 507)),
                              (flat(62), flat(64, 517)), (flat(u=64), flat(402, 61, 506))):
            for a, b in zip(detail.filter_frame(first, middle, first, sigma_y=3), middle):
                np.testing.assert_array_equal(a, b)

    def test_plane_integrity_and_reversed_gradient(self):
        with self.assertRaises(ValueError):
            detail.planes(b"x", 2, 2)
        with self.assertRaises(ValueError):
            detail.planes(b"\xff" * 12, 2, 2)
        for val in (502, 522):
            current = flat()
            current[1][10, 10] = val
            with_zero = detail.filter_frame(flat(), current, flat(), sigma_c=0)
            np.testing.assert_array_equal(with_zero[1], current[1])
            adjusted = detail.filter_frame(flat(), current, flat())[1]
            self.assertLess(np.abs(adjusted-512).max(), abs(val-512))


class Calibration(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(123)
        self.ref = rng.uniform(0.04, 0.72, (24, 3))
        self.ref[0] = 0.18
        self.split = np.arange(24) < 16
        self.cast = np.array([[1.09, 0.01, 0.01], [0, 1, 0.03], [0.02, 0, 0.92]])
        self.code = lens.hlg((self.ref @ self.cast) * lens.inv_hlg(0.4) / 0.18)

    def test_signed_hlg(self):
        z = np.array([-0.8, 0, 0.05, 0.5, 0.7, 1.1])
        np.testing.assert_allclose(lens.hlg(lens.inv_hlg(z)), z, atol=1e-8)

    def test_holdout_robustness_and_matrix_direction(self):
        self.code[1] += 0.09
        profile = lens.fit(self.code, self.ref, self.split)
        est = (lens.inv_hlg(self.code) * 0.18 / lens.inv_hlg(profile["greyHlg"])
               @ np.array(profile["to2020"]).T)
        np.testing.assert_allclose(est[0], self.ref[0], atol=1e-10)
        np.testing.assert_allclose(est[~self.split], self.ref[~self.split], atol=0.004)

    def test_degenerate_clipped_and_unvalidated_rejected(self):
        for code in (np.zeros_like(self.code), np.full_like(self.code, 0.4)):
            with self.assertRaises(ValueError):
                lens.fit(code, self.ref, self.split)
        with self.assertRaises(ValueError):
            lens.fit(self.code, self.ref, np.ones(len(self.ref), dtype=bool))
        wrong = self.code.copy()
        wrong[~self.split] = lens.hlg(self.ref[~self.split] * lens.inv_hlg(0.4) / 0.18)
        with self.assertRaises(ValueError):
            lens.fit(wrong, self.ref, self.split)

    def test_sampling(self):
        np.testing.assert_allclose(lens.patch_rgb(flat(502), (0, 0, 24, 24)), 0.5)
        for box in [(0, 0, 17, 18), (120, 0, 18, 18), (0, 0, 8, 8)]:
            with self.assertRaises(ValueError):
                lens.patch_rgb(flat(), box)
        with self.assertRaises(ValueError):
            lens.patch_rgb(flat(940), (0, 0, 24, 24))


class Video(unittest.TestCase):
    def test_lossless_vfr_and_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            source = base / "test clip.mp4"
            pts = [123, 4155, 7250, 9876, 12884, 20000, 23000]
            (base / "input.map").write_text("".join(f"{i} {t} 1/90000\n" for i, t in enumerate(pts)),
                                            encoding="ascii", newline="\n")
            data = b"".join(p.tobytes() for i in range(len(pts)) for p in flat(502, 512 + i % 2 * 4))
            sp.run(["ffmpeg", "-v", "error", "-n", "-copyts", "-display_rotation", "-90",
                    "-noautorotate", "-f", "rawvideo", "-pix_fmt", "yuv420p10le",
                    "-video_size", "128x128", "-framerate", "30", "-i", "pipe:0",
                    "-f", "lavfi", "-i", "sine=sample_rate=48000:duration=0.3", "-c:a", "aac",
                    "-vf", "fsync=f=input.map,setparams=range=tv:color_primaries=bt2020:"
                    "color_trc=arib-std-b67:colorspace=bt2020nc",
                    "-fps_mode", "passthrough", "-enc_time_base", "filter", "-c:v", "libx265",
                    "-x265-params", "lossless=1:bframes=0:log-level=error:pools=2:colorprim=9:"
                    "transfer=18:colormatrix=9:range=limited:chromaloc=0", "-bsf:v",
                    "setts=duration=3000", "-video_track_timescale", "90000", "-movie_timescale",
                    "90000", "-avoid_negative_ts", "disabled", str(source)], input=data, check=True, cwd=base)
            outdir = base / "new clip"
            original = source.read_bytes()
            result = detail.run(source, outdir)
            self.assertEqual(result["rotation"], 270)
            self.assertEqual(result["temporal_candidates"], 3)
            self.assertGreater(result["first_audio_packets_verified"], 1)
            self.assertEqual(detail.inspect(outdir / "detail.mp4")["pts"], pts)
            decoded = sp.check_output(detail.decode(outdir / "detail.mp4"))
            for i in (0, 4, 5, 6):
                frame = slice(i * 128*128*3, (i+1) * 128*128*3)
                self.assertEqual(data[frame], decoded[frame])
            self.assertNotEqual(data, decoded)
            reading = lens.sample_video(source, [dict(x=32, y=32, w=32, h=32)], 1, 4)
            self.assertLess(np.abs(reading - 0.5).max(), 0.01)
            with self.assertRaises(FileExistsError):
                detail.run(source, outdir)
            self.assertEqual(original, source.read_bytes())


if __name__ == "__main__":
    unittest.main()
