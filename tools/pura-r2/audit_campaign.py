# SPDX-License-Identifier: Apache-2.0
"""Read an exported PURA Direct Lab ZIP or PuraSession folder. No extraction or camera access."""
import argparse
import hashlib
import itertools
import json
import math
import re
import statistics
import zipfile
from pathlib import Path

CAMPAIGNS = {"pura-cuva-v1", "pura-cuva-soak-v1"}
DIRECT = "DIRECT_SURFACE_0x324"


def cadence(pts, fps, window):
    """Recompute in presentation order, allowing encoder reordering."""
    if fps not in {30, 60} or window not in {6, 30, 300}:
        raise ValueError("Unexpected timebase or measurement window")
    if not 2 <= len(pts) <= 30000 or not all(type(v) is int and v >= 0 for v in pts):
        raise ValueError("Invalid or missing PTS")
    ordered = sorted(pts)
    gaps = sorted(b - a for a, b in zip(ordered, ordered[1:]))
    span = ordered[-1] - ordered[0]
    observed = len(gaps) * 1e6 / span if span else 0
    p99 = gaps[math.ceil(.99 * len(gaps)) - 1]
    misses = sum(gap * fps > 1500000 for gap in gaps)
    passed = (span >= window * 1000000 - 500000 and abs(observed - fps) <= fps * .005
              and gaps[0] > 0 and not misses and p99 * fps <= 1150000)
    return dict(samples=len(pts), span_s=span / 1e6, mean_fps=round(observed, 5),
                duplicate_pts=gaps.count(0), gaps_over_1_5_periods=misses,
                p99_us=p99, max_us=gaps[-1], passed=passed)


def controls(samples):
    """Sampled Camera2 results. Same-scene repeatability checks, not color accuracy."""
    def ratio(gains, channel):
        return gains[channel] * 2 / (gains[1] + gains[2])
    result = {"sample_count": len(samples)}
    for key, getter in {
        "iso": lambda s: s["iso"],
        "exposure_ns": lambda s: s["exposureNs"],
        "f_number": lambda s: s["fNumber"],
        "focus_d": lambda s: s["focusDiopters"],
        "red_green": lambda s: ratio(s["awbGains"], 0),
        "blue_green": lambda s: ratio(s["awbGains"], 3),
    }.items():
        try:
            vals = [getter(s) for s in samples]
            if len(vals) < 2 or not all(math.isfinite(x) and (x >= 0 if key == "focus_d" else x > 0) for x in vals):
                continue
        except (KeyError, TypeError, IndexError, ZeroDivisionError):
            continue
        result[key] = {"median": statistics.median(vals), "min": min(vals), "max": max(vals)}
    for key in ("aeLocked", "awbLocked"):
        result[key] = bool(samples) and all(sample.get(key) is True for sample in samples)
    return result


def pair(a, b):
    """Conservative screens to isolate rate as the intended variable."""
    issues = []
    if not a["passed"] or not b["passed"]:
        issues.append("screening_failed")
    for key in ("revision", "power", "codec", "fps", "camera"):
        if not a.get(key) or a[key] != b.get(key):
            issues.append(key)
    if a.get("target_bps") == b.get("target_bps"):
        issues.append("same_encoder_target")
    for key in ("aeLocked", "awbLocked"):
        if not all(row["control_samples"][key] for row in (a, b)):
            issues.append(key)
    # Include both within-clip drift and the differences between two clips.
    for key, limit in {"iso": .08, "exposure_ns": .08, "f_number": .03, "focus_d": .03,
                       "red_green": .025, "blue_green": .025}.items():
        values = [row["control_samples"].get(key) for row in (a, b)]
        if None in values:
            issues.append("missing_" + key)
            continue
        lo, hi = min(x["min"] for x in values), max(x["max"] for x in values)
        delta = hi - lo if key == "focus_d" else math.log2(hi / lo)
        if delta > limit:
            issues.append("variation_" + key)
    return {"clips": [a["clip"], b["clip"]], "confounds": issues,
            "next": "repeat under matched conditions" if issues else "compare decoded pictures and judge texture and motion"}


class Evidence:
    """Read only requested files. A manifest detects inconsistencies, not forgery."""
    def __init__(self, archive):
        self.archive = archive
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError("Duplicate ZIP entries")
        manifest = self.read_json("export-manifest.json", verify=False)
        self.files = {entry["path"]: entry for entry in manifest["entries"]}
        if len(self.files) != len(manifest["entries"]) or len(self.files) != manifest["entryCount"]:
            raise ValueError("Manifest entry count mismatch")
        if set(names) - {"export-manifest.json"} != set(self.files):
            raise ValueError("Unlisted or missing archive entry")

    def verify(self, name, digest):
        record = self.files[name]
        if self.archive.getinfo(name).file_size != record["sizeBytes"] or digest != record["sha256"]:
            raise ValueError("Inconsistent export for " + name)

    def read_json(self, name, verify=True):
        if self.archive.getinfo(name).file_size > 16_000_000:
            raise ValueError("Oversized JSON file")
        data = self.archive.read(name)
        if verify:
            self.verify(name, hashlib.sha256(data).hexdigest())
        return json.loads(data)

    def clip_digest(self, name):
        with self.archive.open(name) as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        self.verify(name, digest)
        return digest


class FolderEvidence:
    """Read a USB field collection without claiming the ZIP manifest was available."""
    def __init__(self, root):
        self.files = {}
        self.paths = {}
        sessions = [root] if (root / "run.json").is_file() else [p.parent for p in root.glob("*/run.json")]
        for session in sessions:
            if session.is_symlink() or not session.is_dir():
                continue
            for folder in [session] + list(session.glob("[0-9]*-*")):
                if not folder.is_dir() or folder.is_symlink():
                    continue
                for path in folder.iterdir():
                    if path.suffix not in {".mp4", ".json"} or not path.is_file() or path.is_symlink():
                        continue
                    if not path.resolve().is_relative_to(root.resolve()):
                        continue
                    key = path.relative_to(session.parent).as_posix()
                    self.paths[key] = path
                    self.files[key] = {"sizeBytes": path.stat().st_size}

    def read_json(self, name):
        if self.files[name]["sizeBytes"] > 16_000_000:
            raise ValueError("Oversized JSON file")
        return json.loads(self.paths[name].read_bytes())

    def clip_digest(self, name):
        with self.paths[name].open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()


def audit_attempt(evidence, folder):
    request = evidence.read_json(folder + "000-requested.json")
    case = request["case"]
    events = [evidence.read_json(path) for path in sorted(evidence.files)
              if path.startswith(folder) and re.fullmatch(r"\d+-\w+\.json", path[len(folder):])]
    result = evidence.read_json(folder + "result.json") if folder + "result.json" in evidence.files else {}
    clip = folder + "clip.mp4"
    row = {"clip": clip, "camera": case["camera"], "fps": case["fps"],
           "revision": request.get("apkSourceRevision"), "power": request.get("powerProfile", {}).get("profileTag"),
           "device_verdict": result.get("verdict", "INCOMPLETE"), "reason": result.get("reason"),
           "passed": False, "flags": []}
    if clip not in evidence.files:
        row["flags"].append("missing_clip")
        return row
    digest = evidence.clip_digest(clip)
    row["sha256"] = digest
    captures = [ev for ev in events if ev.get("kind") == "camera_request_result" and ev.get("duringTake")]
    row["control_samples"] = controls(captures)
    def one(key):
        values = [ev for ev in events if key in ev]
        if len(values) != 1:
            raise ValueError("Missing or ambiguous event " + key)
        return values[0]
    try:
        direct, decoded, plan = one("sourceSurface"), one("clipSha256"), one("plannedBps")
        file = one("samplePtsUsInExtractorOrder")
        row.update(window=plan["windowSeconds"], target_bps=plan["plannedBps"],
                   payload_bps=file["meanVideoPayloadBps"], codec=direct["codecName"])
        timing = cadence(file["samplePtsUsInExtractorOrder"], row["fps"], row["window"])
        row["cadence"] = timing
        expected = {"profileIdc": 2, "chromaFormatIdc": 1, "bitDepthLuma": 10, "bitDepthChroma": 10,
                    "displayWidth": 3840, "displayHeight": 2160, "colourPrimaries": 9,
                    "matrixCoeffs": 9, "transferCharacteristics": 18, "fullRange": False}
        checks = {
            "clip_identity": digest == decoded["clipSha256"] and result.get("clipBytes") == evidence.files[clip]["sizeBytes"],
            "direct": direct["sourceSurface"] == DIRECT and file["sourceProvenance"] == "DIRECT_CUVA_HLG",
            "requested": case["path"] == "HLG" and case["width"] == 3840 and case["height"] == 2160,
            "sps": all((file.get("sps") or {}).get(k) == v for k, v in expected.items()),
            "container": file["mime"] == "video/hevc" and file["fileSignalCheck"] == "PASS" and file["colorRange"] == 2,
            "frame_count": not file["samplePtsTruncated"] and direct["encodedFrames"] == file["totalVideoSamples"] == timing["samples"],
            "timing": timing["passed"],
            "sampled_change": decoded["decoder"]["contentUniqueness"] == "DYNAMIC_CONFIRMED",
            "observed": row["device_verdict"] == "OBSERVED",
        }
        row["flags"].extend(k for k, passed in checks.items() if not passed)
        row["passed"] = not row["flags"]
    except (KeyError, TypeError, ValueError) as err:
        row["flags"].append("incomplete_evidence: " + str(err))
    return row


def audit_zip(path):
    with zipfile.ZipFile(path) as archive:
        return audit(Evidence(archive))


def audit(evidence):
    sessions = []
    for header in sorted(name for name in evidence.files if name.endswith("/run.json")):
        campaign = evidence.read_json(header).get("campaign")
        if campaign not in CAMPAIGNS:
            continue
        root = header.removesuffix("run.json")
        folders = sorted(name.removesuffix("000-requested.json") for name in evidence.files
                         if name.startswith(root) and name.endswith("/000-requested.json"))
        rows = [audit_attempt(evidence, folder) for folder in folders]
        short = [row for row in rows if row.get("window") == 6 and row.get("control_samples")]
        pairs = [pair(a, b) for a, b in itertools.combinations(short, 2)
                 if a["fps"] == b["fps"] and a["camera"] == b["camera"] and a["target_bps"] != b["target_bps"]]
        sessions.append({"session": root, "campaign": campaign, "clips": rows, "bitrate_pairs": pairs})
    if not sessions:
        raise ValueError("No PURA direct campaign in the supplied collection")
    return {"sessions": sessions, "archive_manifest_checked": isinstance(evidence, Evidence),
            "scope": "Clip hashes, PTS and sparse control metadata only. "
            "Source precision, scene matching and full-frame quality require separate measurements."}


def wave_d(folder):
    """Cross-check historical summaries. Never promote a short historical sample to a new tested configuration."""
    arms = json.loads((folder / "m2_test02_direct_hlg_matrix.json").read_text(encoding="utf8"))["arms"]
    files = json.loads((folder / "mp4_m2_analysis.json").read_text(encoding="utf8"))["clips"]
    index = {entry["file"]: entry for entry in files}
    rows = []
    for arm in arms:
        clip = index[arm["file"]]
        video, pts = clip["video"], clip["pts_cadence"]
        agreement = (
            arm["sourceSurface"] == DIRECT and arm["recordingStoppedSuccess"] and not arm["failures"]
            and arm["fileBytes"] == clip["container"]["size_bytes"]
            and arm["encodedFrames"] == pts["packet_count"] == video["nb_frames"]
            and arm["targetFps"] == pts["nominal_fps"]
            and video["profile"] == "Main 10" and video["color_transfer"] == "arib-std-b67"
            and video["color_space"] == "bt2020nc" and video["pix_fmt"] == "yuv420p10le"
        )
        rows.append({"file": arm["file"], "records_agree": agreement, "fps": pts["real_fps"],
                     "duration_s": video["duration_s"], "reported_gaps": pts["dropped_frames"],
                     "last_iso": arm["lastIso"], "last_exposure_ns": arm["lastExposureNs"]})
    return {"historical_only": rows, "scope": "Cross-check of existing Wave D JSON. No video bytes remeasured or long take qualified."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--wave-d", action="store_true", help="Read historical Wave D M2 JSON directory")
    args = parser.parse_args()
    try:
        if args.wave_d:
            output = wave_d(args.input)
        elif args.input.is_dir():
            output = audit(FolderEvidence(args.input))
        else:
            output = audit_zip(args.input)
    except (ValueError, KeyError, TypeError, OSError, zipfile.BadZipFile) as err:
        parser.error(str(err))
    print(json.dumps(output, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
