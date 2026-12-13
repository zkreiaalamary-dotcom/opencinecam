#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Opt-in three-frame denoiser for direct BT.2020 HLG. Python 3.10+, numpy, FFmpeg."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import statistics
import subprocess as sp
from fractions import Fraction

import numpy as np


TAGS = dict(pix_fmt="yuv420p10le", color_range="tv", color_space="bt2020nc",
            color_primaries="bt2020", color_transfer="arib-std-b67")
SITING = ["left", "center", "topleft", "top", "bottomleft", "bottom"]


def planes(data, height, width):
    if width % 2 or height % 2 or len(data) != width * height * 3:
        raise ValueError("Expected a complete even-sized YUV420P10LE frame")
    # Legal 10-bit codes fit in signed 16 bits. Signed subtraction is deliberate.
    words = np.frombuffer(data, dtype="<i2")
    pixels = height * width
    if words.min() < 0 or words.max() > 1023:
        raise ValueError("Invalid 10-bit samples")
    return (words[:pixels].reshape(height, width),
            *words[pixels:].reshape(2, height // 2, width // 2))


def taper(delta, low, high):
    """Compact support. Beyond high there is exactly zero mixing."""
    out = np.subtract(high, delta, dtype=np.float32)
    out *= 1.0 / (high - low)
    return np.clip(out, 0, 1, out=out)


def dilate_rejection(conf):
    # One chroma-sample safety border around moving/occluded regions.
    out = conf.copy()
    np.minimum(out[1:], conf[:-1], out=out[1:])
    np.minimum(out[:-1], conf[1:], out=out[:-1])
    result = out.copy()
    np.minimum(result[:, 1:], out[:, :-1], out=result[:, 1:])
    np.minimum(result[:, :-1], out[:, 1:], out=result[:, :-1])
    return result


def differences(a, b, c):
    return np.maximum(np.abs(a - b), np.abs(c - b))


def chroma_site_luma(y):
    return (y[::2, ::2], y[1::2, ::2], y[::2, 1::2], y[1::2, 1::2])


def block_means(plane, block):
    h, w = plane.shape
    if h % block or w % block:
        plane = np.pad(plane, ((0, -h % block), (0, -w % block)), mode="edge")
    return plane.reshape(plane.shape[0] // block, block, -1, block).mean((1, 3), dtype=np.float32)


def coherent_change(prev, current, after):
    # A small but coherent exposure or colour shift should not be treated like random noise.
    for k, block in enumerate((8, 4, 4)):
        shift = differences(*(block_means(frame[k], block) for frame in (prev, current, after)))
        if k == 0:
            confidence = taper(shift, 1.5, 4.0)
        else:
            confidence *= taper(shift, 2.5, 5.0)
    h, w = current[1].shape
    return confidence.repeat(4, axis=0).repeat(4, axis=1)[:h, :w]


def spatial_residual(u, v, mean_y, sigma):
    """Joint bilateral chroma correction in native coordinates. No wrap-around."""
    du, dv = (np.zeros_like(u, dtype=np.float32) for _ in range(2))
    weight = np.ones_like(du)
    for a, b in ((np.s_[:-1, :], np.s_[1:, :]), (np.s_[:, :-1], np.s_[:, 1:])):
        cu, cv = u[a] - u[b], v[a] - v[b]
        w = taper(np.maximum(abs(cu), abs(cv)), sigma, 3.0 * sigma)
        w *= taper(abs(mean_y[a] - mean_y[b]), 3, 14)
        for plane, diff in ((du, cu), (dv, cv)):
            adjustment = w * diff
            plane[a] -= adjustment
            plane[b] += adjustment
        weight[a] += w
        weight[b] += w
    return du / weight, dv / weight


def filter_frame(prev, current, after, sigma_c=5.0, sigma_y=0.0, spatial=0.25):
    """Independent symmetric decisions on ORIGINAL samples, never previous outputs."""
    y, u, v = current
    ys = chroma_site_luma(y)
    low, high = np.minimum.reduce(ys), np.maximum.reduce(ys)
    # Preserve superwhites, clipped chroma, crushed blacks and textured boundaries.
    confidence = taper(high - low, 7, 30)
    confidence *= (low > 64) & (high < 940) & (u > 64) & (u < 960) & (v > 64) & (v < 960)
    # Reject moving isoluminant colours as well as motion visible only in luma.
    dy = np.maximum.reduce([differences(a, b, c) for a, b, c in
                            zip(chroma_site_luma(prev[0]), ys, chroma_site_luma(after[0]))])
    dc = np.maximum(differences(prev[1], u, after[1]), differences(prev[2], v, after[2]))
    confidence *= taper(dy, 7, 18)
    confidence *= taper(dc, max(3, sigma_c * 1.5), max(8, sigma_c * 3.5))
    confidence *= coherent_change(prev, current, after)
    confidence = dilate_rejection(confidence)

    def repair(a, b, c, mask, sigma, limit, residual=0.0, mix=0.0):
        # Convex mixture with the centre as anchor. Bound the amount changed.
        correction = (a + c - 2 * b) * np.float32((1.0 - mix) / 4)
        correction += mix * residual
        correction *= mask
        bound = min(limit, 0.8 * sigma)
        return b + np.rint(np.clip(correction, -bound, bound)).astype("<i2")

    yout = y
    if sigma_y > 0:
        yout = y.copy()
        for row in range(2):
            for col in range(2):
                sub = np.s_[row::2, col::2]
                yout[sub] = repair(prev[0][sub], y[sub], after[0][sub], confidence, sigma_y, 2)
    if sigma_c == 0:
        return yout, u, v
    au, av = (0.0, 0.0)
    if spatial:
        mean_y = sum(ys) * np.float32(0.25)
        au, av = spatial_residual(u, v, mean_y, sigma_c)
    return (yout, repair(prev[1], u, after[1], confidence, sigma_c, 5, au, spatial),
            repair(prev[2], v, after[2], confidence, sigma_c, 5, av, spatial))


def probe(path, *flags):
    cmd = ["ffprobe", "-v", "error", "-of", "json", *flags, str(path)]
    return json.loads(sp.check_output(cmd))


def inspect(path, siting=None):
    streams = probe(path, "-show_streams")["streams"]
    video = next(s for s in streams if s["codec_type"] == "video")
    for key, expected in TAGS.items():
        if video.get(key) != expected:
            raise ValueError(f"Require {key}={expected}, got {video.get(key)}")
    chroma = video.get("chroma_location")
    if siting and chroma in SITING and chroma != siting:
        raise ValueError("Siting override contradicts the file")
    chroma = siting or chroma
    if chroma not in SITING:
        raise ValueError("Unknown chroma location. Supply --chroma only if independently known")
    width, height = video["width"], video["height"]
    if (width % 2 or height % 2 or video.get("field_order", "unknown") not in ("progressive", "unknown")
            or video.get("sample_aspect_ratio", "1:1") != "1:1"):
        raise ValueError("Require progressive even dimensions and square pixels")
    rotation = next((d["rotation"] for d in video.get("side_data_list", []) if "rotation" in d), 0)
    if rotation % 90 != 0:
        raise ValueError("Only right-angle display rotations are supported")
    timebase = Fraction(video["time_base"])
    packets = probe(path, "-select_streams", "v:0", "-show_packets",
                    "-show_entries", "packet=pts,duration")["packets"]
    packets.sort(key=lambda x: int(x["pts"]))
    pts = [int(p["pts"]) * timebase.numerator for p in packets]
    if not pts or pts[0] < 0 or any(b <= a for a, b in zip(pts, pts[1:])):
        raise ValueError("Non-monotonic, negative, or missing video timestamps")
    last = int(packets[-1].get("duration", 0)) * timebase.numerator
    if last < 1:
        raise ValueError("Final frame duration unavailable")
    audio = []
    if any(s["codec_type"] == "audio" for s in streams):
        # Verify packet timestamps and exact encoded payloads, including AAC priming.
        atb = Fraction(next(s["time_base"] for s in streams if s["codec_type"] == "audio"))
        audio = [(Fraction(int(p["pts"])) * atb, p["data_hash"]) for p in
                 probe(path, "-select_streams", "a:0", "-show_packets", "-show_data_hash", "sha256",
                       "-show_entries", "packet=pts,data_hash")["packets"]]
    return dict(width=width, height=height, rotation=rotation % 360, chroma=chroma,
                scale=timebase.denominator, last=last, pts=pts, audio=audio)


def decode(path):
    return ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-noautorotate", "-i", str(path),
            "-map", "0:v:0", "-fps_mode", "passthrough", "-enc_time_base", "demux", "-pix_fmt", "yuv420p10le",
            "-c:v", "rawvideo", "-threads:v", "1", "-f", "rawvideo", "pipe:1"]


def encode(path, info):
    # fsync applies a bijection from raw frame index to original presentation PTS.
    # The final packet duration is explicit as fsync's default is a single tick.
    s = str(info["scale"])
    location = SITING.index(info["chroma"])
    return ["ffmpeg", "-v", "error", "-nostdin", "-n", "-xerror", "-copyts",
            "-display_rotation", str(info["rotation"]), "-noautorotate",
            "-f", "rawvideo", "-pix_fmt", "yuv420p10le", "-video_size",
            f"{info['width']}x{info['height']}", "-framerate",
            str(Fraction(info["scale"] * len(info["pts"]),
                         info["pts"][-1] - info["pts"][0] + info["last"])),
            "-i", "pipe:0", "-i", str(path), "-map", "0:v:0", "-map", "1:a:0?",
            "-map_metadata", "-1", "-map_chapters", "-1", "-c:a", "copy",
            "-vf", "fsync=f=timing.map,setparams=range=tv:color_primaries=bt2020:"
            "color_trc=arib-std-b67:colorspace=bt2020nc",
            "-fps_mode", "passthrough", "-enc_time_base", "filter", "-c:v", "libx265",
            "-preset", "ultrafast", "-x265-params",
            "lossless=1:bframes=0:log-level=error:pools=3:frame-threads=2:colorprim=9:"
            f"transfer=18:colormatrix=9:range=limited:chromaloc={location}",
            "-bsf:v", f"setts=duration={info['last']}", "-tag:v", "hvc1",
            "-color_range", "tv", "-colorspace", "bt2020nc", "-color_primaries", "bt2020",
            "-color_trc", "arib-std-b67", "-chroma_sample_location", info["chroma"],
            "-video_track_timescale", s, "-movie_timescale", s, "-avoid_negative_ts", "disabled",
            "-movflags", "+write_colr", "detail.partial.mp4"]


def transfer(reader, writer, info, folder, options):
    pts, height, width = info["pts"], info["height"], info["width"]
    expected = hashlib.sha256()
    cadence = statistics.median(b - a for a, b in zip(pts, pts[1:])) if len(pts) > 1 else info["last"]

    def read():
        return planes(reader.read(width * height * 3), height, width)

    previous, current = None, read()
    filtered = 0
    changed, peak, total = [[0] * 3 for _ in range(3)]
    for i, tick in enumerate(pts):
        upcoming = read() if i + 1 < len(pts) else None
        out = current
        if (previous is not None and upcoming is not None and
                all(0.6 * cadence <= t <= 1.5 * cadence for t in (tick - pts[i-1], pts[i+1] - tick))):
            out = filter_frame(previous, current, upcoming, **options)
            filtered += 1
        for k, plane in enumerate(out):
            if plane is not current[k]:
                difference = np.abs(plane - current[k])
                changed[k] += int(np.count_nonzero(difference))
                peak[k] = max(peak[k], int(difference.max()))
                total[k] += int(difference.sum())
            data = memoryview(plane).cast("B")
            writer.write(data)
            expected.update(data)
        previous, current = current, upcoming
        if i % 30 == 0:
            if shutil.disk_usage(folder).free < 256 * 1024 ** 2:
                raise OSError("Insufficient space for a lossless output")
            print(f"Frame {i+1} / {len(pts)}", flush=True)
    if reader.read(1):
        raise ValueError("More decoded frames than expected")
    changes = {name: dict(changed=changed[k], max_abs=peak[k],
                          mean_abs=total[k] / (len(pts) * previous[k].size))
               for k, name in enumerate(("Y", "Cb", "Cr"))}
    return expected.hexdigest(), filtered, changes


def run(path, folder, chroma=None, sigma_c=5.0, sigma_y=0.0, spatial=0.25):
    if not (0 <= sigma_c <= 8 and 0 <= sigma_y <= 4 and 0 <= spatial <= 0.5):
        raise ValueError("Expected sigma_c 0..8, sigma_y 0..4 and spatial 0..0.5")
    options = dict(sigma_c=sigma_c, sigma_y=sigma_y, spatial=spatial)
    path, folder = Path(path).resolve(strict=True), Path(folder).resolve()
    info = inspect(path, chroma)
    folder.mkdir()
    partial = folder / "detail.partial.mp4"
    with (folder / "timing.map").open("x", encoding="ascii", newline="\n") as f:
        for i, pts in enumerate(info["pts"]):
            f.write(f"{i} {pts} 1/{info['scale']}\n")
    with sp.Popen(decode(path), stdout=sp.PIPE) as reader:
        try:
            with sp.Popen(encode(path, info), cwd=folder, stdin=sp.PIPE) as writer:
                try:
                    digest, count, changes = transfer(reader.stdout, writer.stdin, info, folder, options)
                    writer.stdin.close()
                    if reader.wait() or writer.wait():
                        raise RuntimeError("Decoder or encoder failed")
                except BaseException:
                    writer.kill()
                    raise
        except BaseException:
            reader.kill()
            raise
    result = inspect(partial)
    for field in info:
        if result[field] != info[field]:
            raise ValueError(f"Output differs from source in {field}")
    # Independent decode verifies exact filtered code values, order and count.
    with sp.Popen(decode(partial), stdout=sp.PIPE) as verifier:
        check = hashlib.sha256()
        while chunk := verifier.stdout.read(1024 * 1024):
            check.update(chunk)
        if verifier.wait() or check.hexdigest() != digest:
            raise ValueError("Decoded sample hash mismatch")
    report = dict(algorithm="pura.detail.1", source=path.name, frame_count=len(info["pts"]),
                  temporal_candidates=count, options=options, decoded_yuv_sha256=digest,
                  first_audio_packets_verified=len(info["audio"]), tags=TAGS, sampleChanges=changes,
                  **{k: v for k, v in info.items() if k not in ("audio", "pts")})
    partial.rename(folder / "detail.mp4")
    (folder / "verified.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("folder", type=Path, help="New output directory")
    parser.add_argument("--chroma", choices=SITING, help="Only if known and missing from file tags")
    parser.add_argument("--sigma-c", type=float, default=5, help="0..8 10-bit code units. Zero disables chroma")
    parser.add_argument("--sigma-y", type=float, default=0, help="0..4 code units. Default copies luma")
    parser.add_argument("--spatial", type=float, default=0.25, help="0..0.5 chroma-only spatial mixing")
    print(json.dumps(run(**vars(parser.parse_args())), indent=2))
