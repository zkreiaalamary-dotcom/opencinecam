#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Robust, gray-constrained HLG lens characterization for a single shooting setup."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import subprocess as sp

import numpy as np

from pura_detail import decode, inspect, planes


A = 0.17883277
B = 1 - 4 * A
C = 0.5 - A * np.log(4 * A)
Y_WEIGHTS = np.array([0.2627, 0.6780, 0.0593])


def inv_hlg(code):
    x = np.abs(code)
    return np.sign(code) * np.where(x <= 0.5, x * x / 3, (np.exp((x - C) / A) + B) / 12)


def hlg(light):
    x = np.abs(light)
    return np.sign(light) * np.where(x <= 1/12, np.sqrt(3 * x),
                                     A * np.log(np.maximum(12 * x - B, 1e-9)) + C)


def patch_rgb(frame, rectangle):
    """Median of a uniform patch's interior in the coded orientation, before rotation."""
    x, y, w, h = rectangle
    if (min(x, y) < 0 or min(w, h) < 16 or any(v % 2 for v in rectangle)
            or x + w > frame[0].shape[1] or y + h > frame[0].shape[0]):
        raise ValueError(f"Invalid patch {rectangle}. Require even coordinates and at least 16x16")
    samples = [p[y//s:(y+h)//s, x//s:(x+w)//s] for p, s in zip(frame, (1, 2, 2))]
    for p, low, high in zip(samples, (64, 64, 64), (940, 960, 960)):
        if np.mean((p <= low) | (p >= high)) > 0.001 or np.ptp(np.percentile(p, [5, 95])) > 30:
            raise ValueError(f"Patch {rectangle} is clipped or not sufficiently uniform")
    luma, cb, cr = [np.median(s) for s in samples]
    luma = (luma - 64) / 876
    u, v = (cb - 512) / 896, (cr - 512) / 896
    kr, kg, kb = Y_WEIGHTS
    red, blue = 2 * (1 - kr) * v, 2 * (1 - kb) * u
    return np.array([luma + red, luma - (kr * red + kb * blue) / kg, luma + blue])


def sample_video(path, rows, first, count):
    if first < 0 or count < 3:
        raise ValueError("Select at least three frames")
    meta = inspect(path)
    width, height = meta["width"], meta["height"]
    boxes = [tuple(int(row[k]) for k in ("x", "y", "w", "h")) for row in rows]
    for i, (x, y, w, h) in enumerate(boxes):
        for a, b, c, d in boxes[:i]:
            if x < a+c and a < x+w and y < b+d and b < y+h:
                raise ValueError("Use nonoverlapping chart regions")
    cmd = decode(path)
    cmd[-1:-1] = ["-vf", f"trim=start_frame={first}:end_frame={first+count}", "-frames:v", str(count)]
    readings = []
    with sp.Popen(cmd, stdout=sp.PIPE) as reader:
        try:
            for _ in range(count):
                frame = planes(reader.stdout.read(width * height * 3), height, width)
                readings.append([patch_rgb(frame, b) for b in boxes])
            if reader.stdout.read(1) or reader.wait():
                raise ValueError("Unexpected FFmpeg output")
        except BaseException:
            reader.kill()
            raise
    if np.max(np.ptp(readings, axis=0)) > 0.012:
        raise ValueError("Temporal instability in measured chart. Check lighting, WB and framing")
    return np.median(readings, axis=0)


def fit(source, target, train):
    if (source.shape != target.shape or source.shape != (len(train), 3)
            or not np.all((source > 0.01) & (source < 0.99))
            or not np.all((target >= 0) & (target <= 4))):
        raise ValueError("Use finite unclipped normalized HLG and relative linear BT.2020 triples")
    if train.sum() < 12 or (~train).sum() < 6:
        raise ValueError("Use at least 12 fit patches and six preselected holdout patches")
    gray = train & np.all(np.isclose(target, 0.18, atol=0.0001), axis=1)
    if not gray.any():
        raise ValueError("Measure an 18 percent neutral fit patch for the gray constraint")
    decoded = inv_hlg(source)
    level = np.median(decoded[gray], axis=0) @ Y_WEIGHTS
    grey_hlg = float(hlg(level))
    if not 0.05 < grey_hlg < 0.9:
        raise ValueError("Implausible gray exposure")
    linear = decoded * (0.18 / level)
    gx = np.median(linear[gray], axis=0)
    x, y = linear[train], target[train]
    if max(np.linalg.cond(x), np.linalg.cond(linear[~train])) > 50:
        raise ValueError("Insufficient independent patch colours")
    # Huber reweighting of each RGB triple. A KKT constraint pins neutral gray.
    weights = np.ones(len(y))
    ridge = 1e-4 * np.sum(x*x)
    for _ in range(12):
        xtw = x.T * weights
        matrix = np.block([[xtw @ x + ridge * np.eye(3), gx[:, None]],
                           [gx[None, :], np.zeros((1, 1))]])
        rhs = np.vstack([xtw @ y + ridge * np.eye(3), [0.18] * 3])
        coef = np.linalg.solve(matrix, rhs)[:3]
        err = np.linalg.norm(x @ coef - y, axis=1)
        cutoff = max(0.002, 1.5 * np.median(err))
        weights = cutoff / np.maximum(cutoff, err)
    singular = np.linalg.svd(coef, compute_uv=False)
    if np.linalg.det(coef) <= 0 or singular.min() < 1/3 or singular.max() > 3:
        raise ValueError("Rejected unstable color matrix")

    def score(pred):
        residual = pred[~train] - target[~train]
        return dict(rgb_rmse=float(np.sqrt(np.mean(residual**2))),
                    abs_p95=float(np.percentile(abs(residual), 95)))

    before, after = score(linear), score(linear @ coef)
    if after["rgb_rmse"] >= before["rgb_rmse"] or after["abs_p95"] > before["abs_p95"]:
        raise ValueError(f"No supported holdout improvement. Identity {before}, candidate {after}")
    return dict(to2020=coef.T.tolist(), greyHlg=grey_hlg, fitPatches=int(train.sum()),
                validationPatches=int((~train).sum()), validationIdentity=before, validationFit=after)


def build(chart, setup, video=None, first=0, count=9):
    raw = Path(chart).read_bytes()
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    ids = [r["id"].strip() for r in rows]
    if len(set(ids)) != len(rows) or "" in ids or any(r["split"] not in ("fit", "test") for r in rows):
        raise ValueError("Use distinct patch IDs with split fit or test")

    def columns(group):
        return np.array([[float(r[f"{group}_{c}"]) for c in "rgb"] for r in rows])

    source = columns("hlg") if video is None else sample_video(video, rows, first, count)
    if len(set(map(tuple, source))) != len(rows):
        raise ValueError("Duplicate patch readings. Check chart placement and dynamic range")
    result = fit(source, columns("ref"), np.array([r["split"] == "fit" for r in rows]))
    result.update(setup=setup, chartSHA256=hashlib.sha256(raw).hexdigest(),
                  sampledHLG=dict(zip(ids, source.tolist())), domain="scene-linear BT.2020 D65")
    if video:
        result.update(video=Path(video).name, firstFrame=first, frames=count)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("chart", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--setup", required=True, help="Lens, illuminant, ISO, aperture, WB, firmware and ISP mode")
    parser.add_argument("--video", type=Path, help="Use measured chart boxes on the direct HLG video")
    parser.add_argument("--first", type=int, default=0, help="First decoded frame, zero based")
    parser.add_argument("--count", type=int, default=9)
    args = parser.parse_args()
    profile = build(args.chart, args.setup, args.video, args.first, args.count)
    with args.output.open("x", encoding="utf8") as output:
        json.dump(profile, output, indent=2, allow_nan=False)
    print(profile["validationIdentity"], "->", profile["validationFit"])
