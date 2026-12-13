#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exploratory SFR from a measured-response, neutral slanted edge in one decoded frame."""
import argparse
import json
import math
from pathlib import Path

import numpy as np

from pura_quality import region, tracks, y_patch


def linearize(codes, curve):
    """Columns of the measured inverse response are coded luma and relative linear light."""
    if (curve.ndim != 2 or curve.shape[1] != 2 or len(curve) < 3 or not np.isfinite(curve).all()
            or (np.diff(curve, axis=0) <= 0).any() or curve[0, 1] < 0):
        raise ValueError("Supply increasing measured Y' codes and relative exposures")
    if codes.min() <= curve[0, 0] or codes.max() >= curve[-1, 0]:
        raise ValueError("Edge ROI touches or exceeds measured response limits")
    return np.interp(codes, curve[:, 0], curve[:, 1])


def mtf50(pixels):
    if pixels.ndim != 2 or min(pixels.shape) < 64 or not np.isfinite(pixels).all():
        raise ValueError("Use at least 64 x 64 finite linear samples")
    height, width = pixels.shape
    ends = np.stack([pixels[:, :8], pixels[:, -8:]])
    dark, bright = ends.mean(axis=(1, 2))
    if abs(bright - dark) <= 0.1 * max(abs(bright), abs(dark)):
        raise ValueError("Insufficient edge contrast")
    if ends.std(axis=(1, 2)).max() > abs(bright - dark) * .08:
        raise ValueError("Insufficiently uniform edge plateaux")
    edge = (pixels - dark) / (bright - dark)
    # Smooth only for estimating the edge positions. Original samples populate the ESF.
    smooth = np.mean(np.lib.stride_tricks.sliding_window_view(edge, 5, axis=1), axis=-1)
    crosses = (smooth[:, :-1] < .5) & (smooth[:, 1:] >= .5)
    if np.any(crosses.sum(axis=1) != 1):
        raise ValueError("Expected a single near-vertical edge")
    rows = np.arange(height)
    index = crosses.argmax(axis=1)
    low = smooth[rows, index]
    x = index + 2 + (.5 - low) / (smooth[rows, index + 1] - low)
    slope, offset = np.polyfit(rows, x, 1)
    angle = math.degrees(math.atan(slope))
    residual = x - (slope * rows + offset)
    if not 2 <= abs(angle) <= 10 or np.std(residual) > .25:
        raise ValueError("Use a straight edge tilted 2 to 10 degrees from vertical")
    distance = (np.arange(width) - offset - slope * rows[:, None]) / math.hypot(1, slope)
    oversample = 4
    half = 16 * oversample
    bin_id = np.floor(oversample * distance).astype(int) + half
    inside = (bin_id >= 0) & (bin_id < 2 * half)
    counts = np.bincount(bin_id[inside], minlength=2 * half)
    if counts.min() < 4:
        raise ValueError("Center the edge and include more rows or change its tilt")
    esf = np.bincount(bin_id[inside], edge[inside]) / counts
    spread = (esf[2:] - esf[:-2]) * np.hamming(len(esf) - 2)
    nfft = 4096
    freq = np.fft.rfftfreq(nfft, d=1 / oversample)
    use = freq <= .5
    # Compensate the centered two-sample numerical derivative only up to native Nyquist.
    magnitude = np.abs(np.fft.rfft(spread, nfft))[use] / np.sinc(2 * freq[use] / oversample)
    if magnitude[0] < .1:
        raise ValueError("Invalid zero-frequency gain")
    sfr = magnitude / magnitude[0]
    crossed = np.flatnonzero(sfr <= .5)
    result = None
    if len(crossed):
        i = crossed[0]
        result = float(freq[i - 1] + (.5 - sfr[i - 1]) * (freq[i] - freq[i - 1]) / (sfr[i] - sfr[i - 1]))
    return {"mtf50_cycles_per_pixel": result, "sfr_at_nyquist": float(sfr[-1]),
            "edge_degrees_from_vertical": angle, "line_fit_rms_px": float(np.std(residual)),
            "overshoot_fraction": max(float(esf.max() - 1), 0),
            "undershoot_fraction": max(float(-esf.min()), 0)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("clip", type=Path)
    p.add_argument("--roi", nargs=4, type=int, required=True)
    p.add_argument("--response", type=Path, required=True, help="CSV with no header, measured Y code,relative exposure")
    p.add_argument("--frame", type=int, required=True, help="Zero-based index in decoded presentation order")
    args = p.parse_args()
    if args.frame < 0:
        p.error("Frame index must be nonnegative")
    path = args.clip.resolve(strict=True)
    video, _ = tracks(path)
    roi = region(video, args.roi)
    coded = y_patch(path, video, roi, args.frame)
    response = np.loadtxt(args.response, delimiter=",")
    result = mtf50(linearize(coded, response))
    print(json.dumps({"schema": "pura.slanted_edge.v1", "file": path.name, "frame": args.frame,
                      "coded_xywh": roi, "response": args.response.name, **result}, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
