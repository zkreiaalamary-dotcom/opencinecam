# SPDX-License-Identifier: Apache-2.0
"""Digital luma challenge for an identity path. Never measures a camera or an optical chart."""
import argparse
import json
import subprocess
from pathlib import Path

import numpy as np

W, H, TILE, ROWS, PAIRS = 1920, 1080, 48, 22, 20
TOP = (H - ROWS * TILE) // 2
PIX = W * H
TAGS = ["-color_range", "tv", "-colorspace", "bt2020nc", "-color_trc", "arib-std-b67", "-color_primaries", "bt2020"]


def pattern():
    """Return 440 spatial trials, with random orientations and shuffled test strengths."""
    rng = np.random.Generator(np.random.PCG64(461013))
    base = 4 * rng.integers(18, 229, size=(ROWS, PAIRS))
    steps = np.tile([0, 1, 1, 8], ROWS * PAIRS // 4)
    rng.shuffle(steps)
    steps = steps.reshape(ROWS, PAIRS)
    sign = rng.choice([-1, 1], size=steps.shape)
    return base, steps, sign


def spatial_signs(steps, signs):
    # Shuffle the order independently per matched sample. Equal patch means can no longer solve the test.
    rng = np.random.Generator(np.random.PCG64(14899))
    random_sign = rng.choice([-1, 1], size=(ROWS, PAIRS, 24, 24))
    return np.where((steps == 1)[:, :, None, None], random_sign, signs[:, :, None, None])


def luma(control, spatial=False):
    base, steps, sign = pattern()
    levels = np.stack((base + steps * (sign < 0), base + steps * (sign > 0)), axis=-1).reshape(ROWS, PAIRS * 2)
    plane = np.full((H, W), 512, dtype="<u2")
    plane[TOP:TOP + ROWS * TILE] = levels.repeat(TILE, axis=0).repeat(TILE, axis=1)
    if spatial:
        orientation = spatial_signs(steps, sign)
        patches = plane[TOP:TOP + ROWS * TILE].reshape(ROWS, TILE, PAIRS, 2, TILE)
        centers = patches[:, 12:36, :, :, 12:36].transpose(0, 2, 3, 1, 4)
        for side, add in enumerate((orientation < 0, orientation > 0)):
            centers[:, :, side] = base[:, :, None, None] + steps[:, :, None, None] * add
    if control == "truncate":
        plane &= 1020
    elif control == "dither":
        # Unbiased spatial dithering can preserve the patch mean while losing individual samples.
        rng = np.random.Generator(np.random.PCG64(1021))
        plane[:] = (plane & 1020) + 4 * (rng.integers(4, size=plane.shape) < plane % 4)
    elif control != "native":
        raise ValueError("unknown control")
    return plane


def make(path, control, spatial=False):
    if path.suffix.lower() != ".mkv":
        raise ValueError("Use a new .mkv file for the lossless control")
    command = ["ffmpeg", "-v", "error", "-nostdin", "-n", "-f", "rawvideo", "-pix_fmt", "yuv420p10le",
               "-s", f"{W}x{H}", "-r", "30", "-i", "pipe:0", "-an", "-c:v", "ffv1", *TAGS, str(path.resolve())]
    frame = luma(control, spatial).tobytes() + np.full(PIX // 2, 512, dtype="<u2").tobytes()
    subprocess.run(command, input=frame * 6, check=True, timeout=45)


def measure(plane, spatial=False):
    """Aggregate within-pair differences over the central 24 × 24 samples of each patch."""
    base, steps, signs = pattern()
    both = plane[TOP:TOP + ROWS * TILE].reshape(ROWS, TILE, PAIRS, 2, TILE)
    centers = both[:, 12:36, :, :, 12:36].transpose(0, 2, 3, 1, 4).astype(np.float32)
    orientation = spatial_signs(steps, signs) if spatial else signs[:, :, None, None]
    low = np.where(orientation > 0, centers[:, :, 0], centers[:, :, 1])
    high = np.where(orientation > 0, centers[:, :, 1], centers[:, :, 0])
    means = (high - low).mean(axis=(2, 3))
    fine = means[steps == 1]
    # The 220 pairs, not their 576 pixels, are the descriptive dispersion units.
    mean, se = float(fine.mean()), float(fine.std(ddof=1) / np.sqrt(fine.size))
    null_mae = float(np.abs(means[steps == 0]).mean())
    coarse_mae = float(np.abs(means[steps == 8] - 8).mean())
    low_error = float(np.abs(low.mean(axis=(2, 3)) - base).mean())
    correct = (low == base[:, :, None, None]) & (high == base[:, :, None, None] + 1)
    exact = float(correct[steps == 1].mean())
    if null_mae > .3 or coarse_mae > .6 or low_error > .6:
        result = "registration_or_control_failed"
    elif .75 <= mean <= 1.25 and mean - 1.96 * se > .65:
        result = "one_code_resolved_in_fixture" if exact >= .80 else "mean_response_only"
    elif abs(mean) + 1.96 * se < .25:
        result = "one_code_lost"
    else:
        result = "inconclusive"
    return dict(result=result, fine_mean=mean, spatial_se=se, fine_exact_pair_fraction=exact,
                null_mae=null_mae, coarse_mae=coarse_mae, baseline_mae=low_error,
                occupied_codes=int(np.count_nonzero(np.bincount(plane.ravel()))))


def score(path, spatial=False):
    probe = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", str(path.resolve())]
    streams = json.loads(subprocess.check_output(probe, timeout=15))["streams"]
    if not streams or (streams[0]["width"], streams[0]["height"], streams[0]["pix_fmt"]) != (W, H, "yuv420p10le"):
        raise ValueError("Expected the unchanged 1920 × 1080 10-bit 4:2:0 challenge raster")
    command = ["ffmpeg", "-v", "error", "-nostdin", "-noautorotate", "-i", str(path.resolve()),
               "-map", "0:v:0", "-frames:v", "6", "-fps_mode", "passthrough", "-an", "-pix_fmt", "yuv420p10le",
               "-f", "rawvideo", "pipe:1"]
    raw = subprocess.check_output(command, timeout=45)
    if len(raw) != 6 * PIX * 3:
        raise ValueError("Fewer than six decoded frames")
    pictures = np.frombuffer(raw, dtype="<u2").reshape(6, H * 3 // 2, W)
    return {"scope": "Digital paired luma samples only. Never sensor precision or chroma accuracy.",
            "layout": "random_per_sample" if spatial else "uniform_patch",
            "frames": [measure(picture[:H], spatial) for picture in pictures]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(required=True, dest="action")
    generate = actions.add_parser("make")
    generate.add_argument("path", type=Path)
    generate.add_argument("--control", choices=("native", "truncate", "dither"), default="native")
    inspect = actions.add_parser("score")
    inspect.add_argument("path", type=Path)
    for action in (generate, inspect):
        action.add_argument("--spatial", action="store_true", help="Randomize order per sample instead of per patch")
    args = parser.parse_args()
    try:
        if args.action == "make":
            make(args.path, args.control, args.spatial)
        else:
            print(json.dumps(score(args.path, args.spatial), indent=2))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
