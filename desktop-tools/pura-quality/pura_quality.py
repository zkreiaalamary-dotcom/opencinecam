#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Offline capture audit. Preserve the coded Y'CbCr planes and the presentation clock."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

import numpy as np


def number(obj, key):
    try:
        v = float(obj[key])
        return v if math.isfinite(v) else None
    except (KeyError, TypeError, ValueError):
        return None


def tracks(path):
    fields = ("index,codec_type,codec_name,profile,width,height,pix_fmt,bits_per_raw_sample,"
              "color_range,color_transfer,color_primaries,color_space,chroma_location,"
              "time_base,avg_frame_rate,r_frame_rate,start_time,duration,nb_frames,bit_rate,"
              "has_b_frames,sample_rate,channels")
    result = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries",
        f"stream={fields}:stream_side_data=rotation:stream_disposition=attached_pic",
        "-of", "json", str(path)])
    streams = json.loads(result)["streams"]
    video = next((s for s in streams if s["codec_type"] == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if not video:
        raise ValueError("No video track")
    return video, next((s for s in streams if s["codec_type"] == "audio"), None)


def skew(video, audio):
    """Container presentation spans, including edit-list offsets. Positive = audio later."""
    if audio is None:
        return None
    vs, aus = number(video, "start_time"), number(audio, "start_time")
    vd, aud = number(video, "duration"), number(audio, "duration")
    start = None if None in (vs, aus) else (aus - vs) * 1000
    delta = None if None in (vd, aud) else (aud - vd) * 1000
    return {"audio_minus_video_start_ms": start, "span_difference_ms": delta,
            "audio_minus_video_end_ms": None if None in (start, delta) else start + delta}


def timing(pts, fps):
    if not math.isfinite(fps) or fps <= 0:
        raise ValueError("Positive intended capture rate required")
    dt = np.diff(np.asarray(pts, dtype=np.float64)) * 1e3
    if not dt.size:
        return {"samples": len(pts), "target_fps": fps}
    period = 1000 / fps
    slow = dt > 1.5 * period
    return {
        "samples": len(pts), "target_fps": fps,
        "observed_fps": None if dt.sum() <= 0 else float(1e3 / dt.mean()),
        "non_increasing": int((dt <= 0).sum()), "shorter_than_half_period": int((dt < period / 2).sum()),
        "gaps_over_1_5_periods": int(slow.sum()),
        "first_gap_indices_zero_based": (np.flatnonzero(slow)[:12] + 1).tolist(),
        "approx_missing_slots": int((np.floor(dt[slow] / period + .5) - 1).sum()),
        "median_ms": float(np.median(dt)), "max_ms": float(dt.max()),
        "jitter_sd_ms": float(dt.std()), "p95_abs_error_ms": float(np.percentile(abs(dt - period), 95)),
    }


def packet_times(path, video):
    # B frames arrive in decode order. Use presentation order for this inexpensive pass.
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", str(video["index"]),
        "-show_packets", "-show_entries", "packet=pts,size,flags", "-of", "json", str(path)])
    packets = json.loads(out)["packets"]
    if not packets or any("pts" not in p for p in packets):
        raise ValueError("No packet PTS or missing values")
    packets.sort(key=lambda p: int(p["pts"]))
    tb = float(Fraction(video["time_base"]))
    pts = np.array([int(p["pts"]) for p in packets], dtype=np.float64) * tb
    keys = [i for i, p in enumerate(packets) if "K" in p.get("flags", "")]
    return pts, {"count": len(packets), "key_packets": len(keys),
                 "median_key_distance_packets": None if len(keys) < 2 else float(np.median(np.diff(keys))),
                 "payload_bytes": sum(int(p["size"]) for p in packets)}


def format_info(video):
    m = re.fullmatch(r"yuvj?(420|422|444)p(?:(9|10|12|14|16)le)?", video.get("pix_fmt", ""))
    if not m:
        raise ValueError("Requires planar YUV. Refusing an implicit depth or color conversion.")
    sx, sy = {"420": (2, 2), "422": (2, 1), "444": (1, 1)}[m[1]]
    bits = int(m[2] or 8)
    return bits, sx, sy, np.dtype("u1" if bits == 8 else "<u2")


def region(video, selected):
    w, h = video["width"], video["height"]
    if selected is None:
        rw, rh = min(w, 320) // 2 * 2, min(h, 240) // 2 * 2
        return ((w - rw) // 4 * 2, (h - rh) // 4 * 2, rw, rh)
    x, y, rw, rh = selected
    if any(i < 0 or i % 2 for i in selected) or min(rw, rh) < 2 or x + rw > w or y + rh > h:
        raise ValueError("ROI must fit the coded frame and use even coordinates and sizes")
    return tuple(selected)


def summary(values):
    v = np.asarray(values)
    return {"mean": float(v.mean()), "sd": float(v.std()), "span": float(np.ptp(v)),
            "max_step": float(abs(np.diff(v)).max()) if len(v) > 1 else None}


def measure_roi(stream, video, roi, flat):
    bits, sx, sy, dtype = format_info(video)
    count = roi[2] * roi[3]
    chroma = count // sx // sy
    nbytes = (count + 2 * chroma) * dtype.itemsize
    histogram = np.zeros(2 ** bits, dtype=np.int64)
    rows, residuals = [], []
    prev = None
    while frame := stream.read(nbytes):
        if len(frame) != nbytes:
            raise ValueError("Partial decoded frame")
        raw = np.frombuffer(frame, dtype=dtype)
        y = raw[:count]
        cb, cr = raw[count:count + chroma], raw[count + chroma:]
        histogram += np.bincount(y, minlength=len(histogram))
        rows.append([float(a.mean()) for a in (y, cb, cr)])
        if prev is not None:
            # Remove patch-wide offset. Visible motion and interframe compression still contribute.
            residuals.append(float(np.var(y.astype(np.float64) - prev) / 2))
        prev = y
    if not rows:
        raise ValueError("No decoded frames")
    means = np.asarray(rows)
    limits = {"tv": (16 << (bits - 8), 235 << (bits - 8)), "pc": (0, 2 ** bits - 1)}
    rails = limits.get(video.get("color_range"))
    total = int(histogram.sum())
    sigma = math.sqrt(float(np.mean(residuals))) if residuals else None
    stats = {
        "coded_xywh": roi, "bits_per_component": bits,
        "means_native_code": {name: summary(chan) for name, chan in zip(("Y", "Cb", "Cr"), means.T)},
        "chroma_centroid_max_step_codes": (
            float(np.linalg.norm(np.diff(means[:, 1:], axis=0), axis=1).max()) if len(rows) > 1 else None),
        "temporal_difference_rms_y_codes": sigma,
        "y_p01_p50_p99_codes": np.searchsorted(histogram.cumsum(), total * np.array([.01, .5, .99])).tolist(),
        "y_codes_present": int(np.count_nonzero(histogram)),
        "y_rail_fractions": None,
        "operator_asserted_uniform_static_patch": flat, "encoded_patch_snr_db": None,
    }
    if rails:
        black, white = rails
        stats["y_rail_fractions"] = {
            "black_code": black, "white_code": white,
            "at_or_below_black": float(histogram[:black + 1].sum() / total),
            "at_or_above_white": float(histogram[white:].sum() / total),
        }
        signal = float(means[:, 0].mean() - black)
        if flat and sigma and signal > 0:
            stats["encoded_patch_snr_db"] = 20 * math.log10(signal / sigma)
    return stats, means


def decode(path, video, roi, flat):
    """One decoder, split into untouched full-frame hashes and one native-depth patch."""
    x, y, w, h = roi
    common = ["-map", f"0:{video['index']}", "-c:v", "rawvideo", "-threads:v", "1",
              "-pix_fmt", "+" + video["pix_fmt"], "-fps_mode", "passthrough", "-enc_time_base", "demux"]
    with tempfile.TemporaryDirectory() as tmp:
        hashes = Path(tmp) / "frames.txt"
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-xerror", "-copyts", "-noautorotate",
               "-threads", "4", "-i", str(path),
               *common, "-f", "framehash", "-hash", "md5", str(hashes),
               *common, "-vf", f"crop={w}:{h}:{x}:{y}:exact=1", "-f", "rawvideo", "pipe:1"]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
            try:
                stats, rows = measure_roi(proc.stdout, video, roi, flat)
            except BaseException:
                proc.kill()
                raise
            if proc.wait():
                raise RuntimeError("FFmpeg failed during decode")
        tb, pts, md5 = None, [], []
        for line in hashes.read_text(encoding="ascii").splitlines():
            if line.startswith("#tb "):
                tb = float(Fraction(line.split(":")[1].strip()))
            elif line and not line.startswith("#"):
                fields = line.split(",")
                pts.append(int(fields[2]) * tb)
                md5.append(fields[5].strip())
    if len(pts) != len(rows):
        raise ValueError("Hash / ROI count mismatch")
    duplicates = [i for i in range(1, len(md5)) if md5[i] == md5[i - 1]]
    stats_hash = {"distinct_decoded_frames": len(set(md5)), "adjacent_equal": len(duplicates),
                  "first_adjacent_equal_indices_zero_based": duplicates[:12]}
    return stats, stats_hash, rows, np.asarray(pts), md5


def analyze(path, fps, roi=None, flat=False, packets_only=False):
    path = path.resolve(strict=True)
    video, audio = tracks(path)
    pts, packets = packet_times(path, video)
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    data = {
        "schema": "pura.quality.v1", "file": path.name, "sha256": digest,
        "video": video, "audio": audio, "track_offsets_ms": skew(video, audio),
        "packets": packets, "packet_timing": timing(pts, fps),
        "decoded_timing": None, "roi": None, "full_frame_hash": None,
        "effective_sensor_precision": "unknown", "warnings": [],
    }
    if packets_only:
        return data, pts, None, None
    stats, hashes, rows, times, md5 = decode(path, video, region(video, roi), flat)
    if len(times) != len(pts) or not np.allclose(times, pts, rtol=0, atol=1e-6):
        data["warnings"].append("Decoded frame PTS differ from packet PTS. Review edit lists and decoder output.")
    data.update(roi=stats, full_frame_hash=hashes, decoded_timing=timing(times, fps))
    return data, times, rows, md5


def save_metrics(target, data, pts, rows, md5):
    with target.with_suffix(".csv").open("x", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["index", "pts_s", "interval_ms", "mean_y", "mean_cb", "mean_cr", "decoded_md5"])
        for i, t in enumerate(pts):
            writer.writerow([i, f"{t:.9f}", f"{(t - pts[i-1])*1e3:.6f}" if i else "",
                             *(rows[i] if rows is not None else [""] * 3), md5[i] if md5 else ""])
    with target.with_suffix(".json").open("x", encoding="utf-8") as output:
        json.dump(data, output, indent=2, ensure_ascii=False, allow_nan=False)
        output.write("\n")


def y_patch(path, video, roi, middle):
    x, y, w, h = roi
    coded = subprocess.check_output([
        "ffmpeg", "-v", "error", "-xerror", "-nostdin", "-noautorotate",
        "-threads", "4", "-i", str(path), "-map", f"0:{video['index']}",
        "-vf", f"select=eq(n\\,{middle}),crop={w}:{h}:{x}:{y}:exact=1",
        "-frames:v", "1", "-pix_fmt", "+" + video["pix_fmt"],
        "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"])
    _, _, _, dtype = format_info(video)
    return np.frombuffer(coded, dtype=dtype, count=w * h).astype(float).reshape(h, w)


def strip(path, data, pts, rows):
    """Code-space, range-normalised grayscale crop. No EOTF, display transform or auto-rotation."""
    from PIL import Image, ImageDraw, ImageFont

    video = data["video"]
    roi = data["roi"]
    x, y, w, h = roi["coded_xywh"]
    middle = len(pts) // 2
    yy = y_patch(path, video, roi['coded_xywh'], middle)
    bits = roi['bits_per_component']
    rails = roi["y_rail_fractions"]
    black, white = (rails["black_code"], rails["white_code"]) if rails else (0, 2**bits - 1)
    gray = np.clip(np.rint((yy - black) * 255 / (white - black)), 0, 255).astype("uint8")
    patch = Image.fromarray(gray)
    panel = Image.new("RGB", (1200, 351), "#121e29")
    d = ImageDraw.Draw(panel)
    f = ImageFont.load_default
    light, muted, blue, gold = "#f3f6f9", "#a1b5c4", "#69dbcd", "#ffbe68"
    d.text((25, 20), data["file"][:78], fill=light, font=f(21))
    timing_data = data["decoded_timing"]
    dx, dy = 25, 67
    patch.thumbnail((320, 240))
    panel.paste(patch, (dx + (320 - patch.width) // 2, dy + (240 - patch.height) // 2))
    scale = "1:1" if patch.size == (w, h) else "fit"
    label = f"Y'  /  {scale}  /  codes {black}-{white}  /  frame {middle}"
    d.text((dx, 316), label, fill=muted, font=f(15))
    fps = timing_data["target_fps"]
    count, distinct = len(pts), data["full_frame_hash"]["distinct_decoded_frames"]
    d.text((378, 62), f"{video['width']} x {video['height']}   /   {video['codec_name'].upper()} "
           f"{video.get('profile','')}   /   {video.get('color_transfer','transfer unknown')}   /   "
           f"{video.get('color_range','range unknown')}   /   {distinct} distinct of {count} frames", fill=light, font=f(18))
    if count < 2:
        return panel
    def plot(top, series, reference, limit, color, title):
        left, right = 379, 1168
        d.text((left, top), title, fill=color, font=f(16))
        mid = top + 57
        d.line((left, mid, right, mid), fill="#47647a")
        d.line([(left + i * (right - left) / max(1, len(series) - 1), mid - 30 * (v - reference) / limit)
                for i, v in enumerate(series)], fill=color, width=2)
    intervals = np.diff(pts) * 1000
    period = 1000 / fps
    mean_y = rows[:, 0]
    sd = roi["means_native_code"]["Y"]["sd"]
    peak = max(1.0, max(abs(intervals - period)))
    plot(99, intervals, period, peak, blue,
         f"Frame interval   /   reference {period:.2f} ms +/- {peak:.2f}   /   "
         f"p95 absolute error {timing_data['p95_abs_error_ms']:.3f} ms")
    peak_y = max(1.0, max(abs(mean_y - mean_y.mean())))
    plot(203, mean_y, mean_y.mean(), peak_y, gold,
         f"Patch Y' mean   /   reference {mean_y.mean():.2f} +/- {peak_y:.2f} codes   /   SD {sd:.3f} codes")
    d.text((378, 316), f"Frame order   /   {pts[-1]-pts[0]:.3f} s between first and last PTS   /   "
           f"{timing_data['gaps_over_1_5_periods']} gaps > 1.5 periods", fill=muted, font=f(15))
    return panel


def compare(panels, filename):
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new("RGB", (1200, len(panels) * 360 + 121), "#08141e")
    d = ImageDraw.Draw(image)
    d.text((25, 17), "PURA CINEMA    /    Capture audit", font=ImageFont.load_default(25), fill="#f8fbfc")
    d.text((25, 56), "Encoded luma only. Each trace has its own scale. Scene changes affect all patch results.",
           font=ImageFont.load_default(17), fill="#adc3d5")
    for i, panel in enumerate(panels):
        image.paste(panel, (0, 90 + 360 * i))
    d.text((25, image.height - 26), "Decoded equality and timestamp gaps cannot establish sensor precision or physical frame loss.",
           font=ImageFont.load_default(15), fill="#adc3d5")
    image.save(filename)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clips", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True, help="New directory")
    parser.add_argument("--fps", type=Fraction, nargs="+", required=True,
                        help="Intended rate, one for all or one per clip, e.g. 30000/1001")
    parser.add_argument("--roi", type=int, nargs=4, metavar=("X", "Y", "W", "H"))
    parser.add_argument("--flat", action="store_true", help="I supplied a uniform, stationary, stable-lit patch")
    parser.add_argument("--packets-only", action="store_true", help="Skip decoding and all pixel measurements")
    parser.add_argument("--sheet", action="store_true", help="Include a comparison PNG containing cropped scene pixels")
    args = parser.parse_args()
    if len(args.fps) not in (1, len(args.clips)) or any(rate <= 0 for rate in args.fps):
        parser.error("Use one positive fps target or one positive rate per clip")
    if args.flat and not args.roi:
        parser.error("--flat requires an explicit --roi")
    if args.packets_only and (args.roi or args.flat or args.sheet):
        parser.error("--packets-only cannot be combined with pixel measurements or --sheet")
    args.out.mkdir(parents=True, exist_ok=False)
    panels = []
    for i, path in enumerate(args.clips):
        rate = args.fps[0 if len(args.fps) == 1 else i]
        data, pts, rows, md5 = analyze(path, float(rate), args.roi, args.flat, args.packets_only)
        save_metrics(args.out / f"clip-{i + 1:02}", data, pts, rows, md5)
        if args.sheet:
            panels.append(strip(path, data, pts, rows))
        print(path.name, data["decoded_timing"] or data["packet_timing"], flush=True)
    if panels:
        compare(panels, args.out / "comparison.png")


if __name__ == "__main__":
    main()
