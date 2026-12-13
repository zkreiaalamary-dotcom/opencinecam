# SPDX-License-Identifier: Apache-2.0
"""Measure editing-copy error against direct HLG conversion on three centre crops."""
import argparse
from array import array
import json
import math
from pathlib import Path
import subprocess
import sys

from pura_color import GREY, encode, hlg_decode
from pura_edit import streams, validate, timestamps


def crop(path, index, width, height, levels, chroma):
    # Keep the 4:2:0 sampling phase. Compare both decodes in float RGB.
    filters = (f"trim=start_frame={index}:end_frame={index+1},"
               f"zscale=matrixin=bt2020nc:rangein={levels}:chromalin={chroma}:filter=bilinear:"
               "matrix=gbr:range=full,format=gbrpf32le,"
               f"crop={width}:{height}:floor((iw-{width})/4)*2:floor((ih-{height})/4)*2")
    command = ["ffmpeg", "-nostdin", "-v", "error", "-noautorotate", "-i", str(path),
               "-vf", filters, "-frames:v", "1", "-f", "rawvideo", "-"]
    data = array("f", subprocess.check_output(command))
    if sys.byteorder != "little":
        data.byteswap()
    if len(data) != width*height*3:
        raise ValueError("Incomplete decode")
    return data


def measure(master, edit, chroma=None):
    video, _ = streams(master)
    location = validate(video, chroma)
    levels = "limited" if video["color_range"] == "tv" else "full"
    output, _ = streams(edit)
    if (output.get("codec_tag_string") != "ap4x" or output.get("color_range") != "tv" or
            output.get("color_space") != "bt2020nc" or output.get("color_transfer", "unknown") != "unknown" or
            any(output[key] != video[key] for key in ("width", "height"))):
        raise ValueError("Unexpected copy format or geometry")
    pts = timestamps(master)
    if pts != timestamps(edit) or video["time_base"] != output["time_base"]:
        raise ValueError("Frame alignment unverified")
    width, height = min(512, video["width"]), min(256, video["height"])
    frames = sorted({0, len(pts)//2, len(pts)-1})
    error = array("d")
    gain = .18 / hlg_decode(GREY)
    for i in frames:
        x = crop(master, i, width, height, levels, location)
        y = crop(edit, i, width, height, "limited", "left")
        error.extend(abs(encode(gain*hlg_decode(a)) - b) for a, b in zip(x, y))
    n = len(error)
    return {"indices": frames, "centreCrop": [width, height], "channelSamples": n,
            "metric": "absolute normalized Astra LOG channel error, editing copy vs analytical conversion",
            "mean": sum(error)/n, "rms": math.sqrt(sum(v*v for v in error)/n),
            "p99": sorted(error)[math.ceil(.99*n)-1], "maximum": max(error)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("edit", type=Path)
    parser.add_argument("--chroma")
    args = parser.parse_args()
    print(json.dumps(measure(args.source.resolve(), args.edit.resolve(), args.chroma), indent=2))
