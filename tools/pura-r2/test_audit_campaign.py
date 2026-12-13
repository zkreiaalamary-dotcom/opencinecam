# SPDX-License-Identifier: Apache-2.0
"""Synthetic journal checks. Fixture bytes intentionally contain no video."""
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from audit_campaign import FolderEvidence, audit, audit_zip, cadence, wave_d


def example(corrupt=False, wrong_surface=False, focus=1.2, missed_lock=False):
    root = "mock/"
    data = {root + "run.json": {"campaign": "pura-cuva-v1"}}
    pts = [i * 1_000_000 // 30 for i in range(180)]
    sps = {"profileIdc": 2, "chromaFormatIdc": 1, "bitDepthLuma": 10, "bitDepthChroma": 10,
           "displayWidth": 3840, "displayHeight": 2160, "colourPrimaries": 9, "matrixCoeffs": 9,
           "transferCharacteristics": 18, "fullRange": False}
    for index in range(2):
        folder = root + f"{index:03}-attempt/"
        stub = f"fixture {index}".encode()
        data[folder + "clip.mp4"] = stub
        data[folder + "000-requested.json"] = {
            "case": {"path": "HLG", "width": 3840, "height": 2160, "camera": "0", "fps": 30},
            "powerProfile": {"profileTag": "test"}, "apkSourceRevision": "fixture",
        }
        data[folder + "001-camera.json"] = {"windowSeconds": 6, "plannedBps": (40 + index * 20) * 10**6}
        for n in (2, 3, 4):
            data[folder + f"{n:03}-camera.json"] = {
                "kind": "camera_request_result", "duringTake": True, "aeLocked": True,
                "awbLocked": not missed_lock, "iso": 400, "exposureNs": 16666000, "fNumber": 2.0,
                "focusDiopters": focus if index else 1.2, "awbGains": [1.9, 1., 1., 1.45],
            }
        data[folder + "005-stopped.json"] = {
            "sourceSurface": "GL" if wrong_surface else "DIRECT_SURFACE_0x324",
            "encodedFrames": len(pts), "codecName": "dummy",
        }
        data[folder + "006-file.json"] = {
            "mime": "video/hevc", "samplePtsUsInExtractorOrder": pts, "totalVideoSamples": len(pts),
            "sps": sps, "fileSignalCheck": "PASS", "colorRange": 2, "samplePtsTruncated": False,
            "sourceProvenance": "DIRECT_CUVA_HLG", "meanVideoPayloadBps": 20000000,
        }
        data[folder + "007-file.json"] = {"clipSha256": hashlib.sha256(stub).hexdigest(),
                                          "decoder": {"contentUniqueness": "DYNAMIC_CONFIRMED"}}
        data[folder + "result.json"] = {"verdict": "OBSERVED", "clipBytes": len(stub)}
    stream = io.BytesIO()
    manifest = []
    with zipfile.ZipFile(stream, "w") as z:
        for name, obj in data.items():
            raw = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
            manifest.append({"path": name, "sizeBytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})
            z.writestr(name, b"wrong" if corrupt and name.endswith("mp4") else raw)
        z.writestr("export-manifest.json", json.dumps({"entries": manifest, "entryCount": len(manifest)}))
    stream.seek(0)
    return stream


class CampaignTest(unittest.TestCase):
    def test_complete_archive(self):
        session = audit_zip(example())["sessions"][0]
        self.assertTrue(all(clip["passed"] for clip in session["clips"]))
        self.assertEqual(session["bitrate_pairs"][0]["confounds"], [])

    def test_wrong_surface_flagged_despite_successful_manifest(self):
        session = audit_zip(example(wrong_surface=True))["sessions"][0]
        self.assertIn("direct", session["clips"][0]["flags"])
        self.assertIn("screening_failed", session["bitrate_pairs"][0]["confounds"])

    def test_uncontrolled_comparison(self):
        session = audit_zip(example(focus=1.6, missed_lock=True))["sessions"][0]
        flags = session["bitrate_pairs"][0]["confounds"]
        self.assertIn("variation_focus_d", flags)
        self.assertIn("awbLocked", flags)

    def test_field_folder_marks_missing_archive_and_checks_clip_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with zipfile.ZipFile(example()) as archive:
                for name in archive.namelist():
                    if name.startswith("mock/"):
                        target = root / name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(archive.read(name))
            result = audit(FolderEvidence(root))
            self.assertFalse(result["archive_manifest_checked"])
            self.assertTrue(result["sessions"][0]["clips"][0]["passed"])
            (root / "mock/000-attempt/clip.mp4").write_bytes(b"fixture X")
            changed = audit(FolderEvidence(root / "mock"))
            self.assertIn("clip_identity", changed["sessions"][0]["clips"][0]["flags"])

    def test_corrupted_export_fails(self):
        with self.assertRaises(ValueError):
            audit_zip(example(corrupt=True))

    def test_timing_independent_of_packet_order(self):
        frames = [i * 1_000_000 // 60 for i in range(360)]
        self.assertTrue(cadence(frames[::-1], 60, 6)["passed"])
        self.assertFalse(cadence(frames + [0], 60, 6)["passed"])
        self.assertFalse(cadence(frames[1:50] + frames[51:], 60, 6)["passed"])
        self.assertFalse(cadence(frames, 60, 30)["passed"])

    def test_wave_d_historical_metadata(self):
        folder = Path(__file__).resolve().parents[2] / "docs/research/evidence/wave-d-m2"
        if not folder.is_dir():
            self.skipTest("Archival reports absent in standalone distribution")
        rows = wave_d(folder)["historical_only"]
        self.assertEqual(len(rows), 9)
        self.assertTrue(all(row["records_agree"] and row["duration_s"] < 5 for row in rows))


if __name__ == "__main__":
    unittest.main()
