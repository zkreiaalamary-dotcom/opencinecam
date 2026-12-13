# SPDX-License-Identifier: Apache-2.0
import array
from contextlib import redirect_stderr
import io
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from check_edit import measure
import pura_color as pc
import pura_edit as edit


class ColorTest(unittest.TestCase):
    def test_transfer(self):
        for linear, code in ((0., .095), (.18, .4), (16., .92)):
            self.assertAlmostEqual(pc.encode(linear), code, places=8)
        for v in (-1., -.01, 0., .001, .0079, .008, .1, 1., 16., 37.):
            self.assertAlmostEqual(pc.decode(pc.encode(v)), v, places=10)
        self.assertLess(pc.di(-.0001), 0)
        self.assertLess(pc.cct(-.01), 0)
        self.assertAlmostEqual(pc.hlg_decode(.5), 1/12)
        self.assertAlmostEqual(pc.hlg_decode(1.), 1., places=6)

    def test_neutral(self):
        for target, value in (("DWG_Intermediate", .336043272), ("ACEScct", .4135884),
                              ("AstraLog_BT2020", .4)):
            grey = pc.transform("HLG", target)((.38,)*3)
            for v in grey:
                self.assertAlmostEqual(v, value, places=6)
        self.assertAlmostEqual(pc.TO_AP1[0][0], .97489498)
        self.assertAlmostEqual(pc.TO_DWG[1][2], .18124588)

    def test_roundtrip(self):
        fwd = pc.transform("HLG", "AstraLog_BT2020")
        rev = pc.transform("AstraLog", "HLG_BT2020")
        for v in range(1024):
            rgb = ((v-64)/876, v/1023, 1.1-v/700)
            for a, b in zip(rgb, rev(fwd(rgb))):
                self.assertAlmostEqual(a, b, places=9)

    def test_lens_profile_precedes_log(self):
        correction = ((1., .05, -.02), (0., 1.02, .01), (.02, 0., .96))
        rgb = (.132, .731, .377)
        direct = pc.transform("HLG", "ACEScct", .33, correction)(rgb)
        intermediate = pc.transform("HLG", "AstraLog_BT2020", .33, correction)(rgb)
        self.assertTrue(all(math.isclose(a, b, abs_tol=1e-9) for a, b in zip(
            direct, pc.transform("AstraLog", "ACEScct", .33, correction)(intermediate))))

    def test_cube_and_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "kit"
            pc.build(root, 5)
            manifest = json.loads((root / "manifest.json").read_text())
            self.assertEqual(len(manifest["sha256"]), 16)
            for path in root.rglob("*.cube"):
                lines = path.read_text().splitlines()[4:]
                self.assertEqual(len(lines), 5**3)
                if "VIEW" in path.name:
                    self.assertTrue(all(0 <= float(v) <= 1 for row in lines for v in row.split()))
                if "HLG_to_ACEScct" in path.name:
                    red = pc.transform("HLG", "ACEScct")((1, 0, 0))
                    for actual, expected in zip(lines[4].split(), red):
                        self.assertAlmostEqual(float(actual), expected)
            with self.assertRaises(FileExistsError):
                pc.build(root, 5)

    def test_source_gate(self):
        good = dict(color_range="tv", color_transfer="arib-std-b67", color_primaries="bt2020",
                    color_space="bt2020nc", pix_fmt="yuv420p10le", chroma_location="left")
        for key in good:
            with self.assertRaises(ValueError):
                edit.validate({**good, key: "unknown"})
        with self.assertRaises(ValueError):
            edit.validate({**good, "pix_fmt": "yuv420p"})

    @unittest.skipUnless(shutil.which("cl") or shutil.which("c++"), "no host C++ compiler on PATH")
    def test_dctl_math(self):
        # Compile only the mathematical body on the host. Resolve GPU compilation remains separate.
        cpp = """#include <cmath>
#include <cstdio>
#define __DEVICE__
#define _fabs fabsf
#define _logf logf
#define _log2f log2f
#define _expf expf
#define _powf powf
#define _sqrtf sqrtf
#define _fminf fminf
#define _fmaxf fmaxf
struct float3 { float x, y, z; };
float3 make_float3(float r,float g,float b) { return {r,g,b}; }
"""
        calls, expected = [], []
        for i, (source, dest) in enumerate(pc.routes()):
            cpp += f"namespace d{i} {{\n" + pc.dctl(source, dest) + "}\n"
            fn = pc.transform(source, dest)
            for rgb in ((.38,)*3, (.1, .45, .23), (.003, 1., .72), (-.014, .56, 1.085)):
                if source == "AstraLog":
                    rgb = pc.transform("HLG", "AstraLog_BT2020")(rgb)
                args = ",".join(f"{x:.12f}f" for x in rgb)
                calls.append(f"p = d{i}::transform(1,1,0,0,{args}); "
                             'printf("%.9g %.9g %.9g\\n",p.x,p.y,p.z);')
                expected.extend(fn(rgb))
        cpp += "int main() { float3 p;\n" + "\n".join(calls) + "\n}\n"
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "check.cpp").write_text(cpp)
            compiler = ["cl", "/nologo", "/EHsc", "check.cpp"] if shutil.which("cl") else [
                "c++", "-std=c++11", "check.cpp", "-o", "check.exe"]
            subprocess.run(compiler, check=True, cwd=tmp)
            actual = list(map(float, subprocess.check_output([str(Path(tmp, "check.exe"))]).split()))
        self.assertEqual(len(expected), len(actual))
        self.assertLess(max(abs(a-b) for a, b in zip(actual, expected)), 5e-6)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class MediaTest(unittest.TestCase):
    @unittest.skipUnless(sys.byteorder == "little", "fixture uses native little-endian words")
    def test_ramp(self):
        raw = array.array("H", range(1024))*32 + array.array("H", [512])*(1024*16)
        with tempfile.TemporaryDirectory() as tmp:
            edit.shaper(Path(tmp) / "astra.cube")
            for levels, black, span in (("tv", 64, 876), ("pc", 0, 1023)):
                command = ["ffmpeg", "-v", "error", "-f", "rawvideo", "-pixel_format", "yuv420p10le",
                           "-video_size", "1024x32", "-i", "-", "-vf", edit.rgb_filter(levels, "left"),
                           "-f", "rawvideo", "-"]
                data = subprocess.check_output(command, input=raw.tobytes(), cwd=tmp)
                actual = array.array("f", data)
                expected = [pc.encode(.18*pc.hlg_decode((i-black)/span)/pc.hlg_decode(.38))
                            for i in range(1024)]
                self.assertEqual(len(actual), 1024*32*3)
                self.assertEqual(len(set(actual[:1024])), 1024)
                self.assertLess(max(abs(v-expected[i%1024]) for i, v in enumerate(actual)), 3e-7)

    def test_vfr(self):
        fixture = Path(__file__).resolve().parents[2] / "app/src/androidTest/assets/e16-precise-hlg10.mp4"
        if not fixture.exists():
            self.skipTest("Repository fixture unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/"edit"
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                check = edit.convert(fixture, out)
            self.assertIn("REVIEW", stderr.getvalue())
            review = json.loads((out/"PURA-AstraLog.json").read_text())["rasterCheck"]
            self.assertEqual(review["verdict"], "REVIEW")
            self.assertEqual(review["repeated_halves"], 4)
            self.assertEqual(review["collapsed_chroma"], 0)
            self.assertEqual(check["frames"], 4)
            self.assertEqual(check["maxPtsErrorSeconds"], 0)
            self.assertEqual(check["durationErrorSeconds"], 0)
            self.assertLess(measure(fixture, out/"PURA-AstraLog.mov")["mean"], .005)
            with self.assertRaises(FileExistsError):
                edit.convert(fixture, out)

    def test_corrupted_raster_rejected_before_writing(self):
        import numpy as np
        rng = np.random.default_rng(47)
        half = rng.integers(130, 820, size=(270, 240), dtype="<u2")
        uv = rng.integers(410, 600, size=(135, 240), dtype="<u2").tobytes()
        frame = np.hstack((half, half)).tobytes() + uv + uv
        with tempfile.TemporaryDirectory() as tmp:
            broken, out = Path(tmp)/"packed.mp4", Path(tmp)/"edit"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pixel_format", "yuv420p10le",
                            "-video_size", "480x270", "-i", "-", "-vf", "setparams=range=tv:"
                            "color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc",
                            "-c:v", "libx265", "-x265-params", "log-level=error:pools=2:lossless=1:"
                            "transfer=18:colormatrix=9:colorprim=9", str(broken)], input=frame*4, check=True)
            with self.assertRaisesRegex(ValueError, "REJECT.*4/4"):
                edit.convert(broken, out, "left")
            self.assertFalse(out.exists())

    def test_audio_and_rotation(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample, rot = Path(tmp)/"sample.mp4", Path(tmp)/"rot.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "testsrc2=size=160x120:duration=1:rate=30000/1001", "-f", "lavfi", "-i",
                            "sine=d=1", "-vf", "format=yuv420p10le,setparams=range=tv:"
                            "color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc",
                            "-c:v", "libx265", "-x265-params", "log-level=error:pools=2:"
                            "transfer=18:colormatrix=9:colorprim=9", "-c:a", "aac", str(sample)], check=True)
            subprocess.run(["ffmpeg", "-v", "error", "-display_rotation", "90", "-i", str(sample),
                            "-c", "copy", str(rot)], check=True)
            check = edit.convert(rot, Path(tmp) / "edit")
            self.assertEqual(check["rotation"], 90)
            self.assertEqual(check["frames"], 30)
            self.assertEqual(check["audio"][0]["startErrorSeconds"], 0)


if __name__ == "__main__":
    unittest.main()
