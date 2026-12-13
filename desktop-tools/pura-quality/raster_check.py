#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Screen decoded video for repeated half-rasters with collapsed chroma channels."""
import argparse
import json
import subprocess
from pathlib import Path

import numpy as np

from pura_quality import tracks


def pair(a, b):
    a, b = a.ravel().astype(float), b.ravel().astype(float)
    mae = abs(a - b).mean()
    a -= a.mean()
    b -= b.mean()
    sigma = np.sqrt((a * a).mean() * (b * b).mean())
    return (float((a * b).mean() / sigma) if sigma > 0 else 0., float(mae), float(np.sqrt(sigma)))


def examine(y, u, v):
    # Thresholds in 10-bit code units after spatial averaging. Never auto-pass a flat field.
    h = pair(*np.hsplit(y, 2))
    t = pair(*np.vsplit(y, 2))
    c = pair(u, v)
    split = max(h, t, key=lambda p: p[0])
    repeated = split[2] > 24 and split[0] > .995 and split[1] < 8
    collapsed = c[2] > 3 and c[0] > .98 and c[1] < 5
    return [*h, *t, *c, repeated, collapsed, repeated and collapsed, np.std(y) > 24]


def analyze(path):
    path = path.resolve(strict=True)
    video, _ = tracks(path)
    size = 480 * 270
    nbytes = size * 3
    args = ["ffmpeg", "-v", "error", "-xerror", "-nostdin", "-noautorotate", "-threads", "4",
            "-i", str(path), "-map", f"0:{video['index']}", "-filter_threads", "3",
            "-vf", "scale=480:270:flags=area", "-pix_fmt", "yuv420p10le",
            "-fps_mode", "passthrough", "-enc_time_base", "demux", "-f", "rawvideo", "pipe:1"]
    results = []
    with subprocess.Popen(args, stdout=subprocess.PIPE) as proc:
        try:
            while block := proc.stdout.read(nbytes):
                if len(block) != nbytes:
                    raise ValueError("Partial frame")
                codes = np.frombuffer(block, dtype="<u2")
                u, v = np.split(codes[size:], 2)
                results.append(examine(codes[:size].reshape(270, 480), u, v))
        except BaseException:
            proc.kill()
            raise
        if proc.wait() or not results:
            raise ValueError("Incomplete decode")
    values = np.array(results)
    repeated, collapsed, both, textured = [int(x) for x in values[:, 9:].sum(axis=0)]
    n = len(values)
    verdict = ("REJECT" if both >= max(3, .5 * n) else
               "REVIEW" if repeated or collapsed or textured < .5 * n or n < 3 else "NO_SIGNATURE")
    metrics = {}
    for i, name in enumerate(("left_right", "top_bottom", "cb_cr")):
        metrics[name] = {}
        for j, key in enumerate(("correlation", "mean_abs_diff", "geometric_sd")):
            col = values[:, 3*i + j]
            metrics[name][key] = dict(min=float(col.min()), median=float(np.median(col)), max=float(col.max()))
    return dict(file=path.name, codec=video["codec_name"], format=video["pix_fmt"],
                transfer=video.get("color_transfer"), width=video["width"], height=video["height"],
                frames=n, verdict=verdict, repeated_halves=repeated, collapsed_chroma=collapsed,
                combined_signature=both, textured=textured, metrics=metrics)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clips", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    reports = []
    for path in args.clips:
        report = analyze(path)
        reports.append(report)
        print(report["file"], report["verdict"], report["combined_signature"], "/", report["frames"], flush=True)
    with args.out.open("x", encoding="utf-8") as f:
        json.dump({"schema": "pura.raster.v1", "results": reports}, f, indent=2, allow_nan=False)
