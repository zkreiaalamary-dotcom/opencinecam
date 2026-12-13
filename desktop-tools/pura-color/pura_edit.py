# SPDX-License-Identifier: Apache-2.0
"""Create a verified, VFR-preserving ProRes 4444 XQ editing copy from direct HLG."""
import argparse
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from pura_color import TRANSFER, GREY, encode, hlg_decode


def probe(path, *options):
    command = ["ffprobe", "-v", "error", *options, "-of", "json", str(path)]
    return json.loads(subprocess.check_output(command))


def streams(path):
    info = probe(path, "-show_streams")["streams"]
    videos = [item for item in info if item["codec_type"] == "video"]
    if len(videos) != 1:
        raise ValueError("Select a master with exactly one video track")
    return videos[0], [item for item in info if item["codec_type"] == "audio"]


def validate(video, chroma=None):
    required = dict(pix_fmt="yuv420p10le", color_transfer="arib-std-b67",
                    color_space="bt2020nc", color_primaries="bt2020")
    for key, value in required.items():
        if video.get(key) != value:
            raise ValueError(f"Expected {key}={value}, found {video.get(key)}")
    if video.get("field_order", "unknown") not in ("unknown", "progressive"):
        raise ValueError("Interlaced input")
    if video.get("color_range") not in ("tv", "pc"):
        raise ValueError("Missing signal range")
    siting = chroma or video.get("chroma_location")
    if siting not in ("center", "left", "topleft", "top", "bottomleft", "bottom"):
        raise ValueError("Missing 4:2:0 chroma location. Specify --chroma if measured.")
    return siting


def shaper(path):
    # FFmpeg's lut1d cannot reliably offset DOMAIN_MIN. Rebase the extended
    # interval to [0,1] in float first. All 10-bit 2020 NCL combinations fit.
    steps = 32768
    gain = .18 / hlg_decode(GREY)
    with path.open("x", encoding="ascii", newline="\n") as file:
        file.write(f"LUT_1D_SIZE {steps+1}\n")
        for i in range(steps+1):
            code = encode(gain * hlg_decode(4*i/steps - 1.5))
            file.write(f"{code:.11f} {code:.11f} {code:.11f}\n")


def rgb_filter(signal_range, chroma):
    levels = "limited" if signal_range == "tv" else "full"
    affine = ":".join(f"{ch}='({ch}(X,Y)+1.5)*0.25'" for ch in "rgb")
    return (f"zscale=matrixin=bt2020nc:rangein={levels}:chromalin={chroma}:filter=bilinear:"
            "matrix=gbr:range=full,format=gbrpf32le,"
            f"geq={affine}:i=nearest,format=gbrpf32le,"
            "lut1d=file=astra.cube:interp=linear,format=gbrpf32le")


def timestamps(path):
    packets = probe(path, "-select_streams", "v:0", "-show_packets",
                    "-show_entries", "packet=pts,duration")["packets"]
    stamps = sorted(int(p["pts"]) for p in packets)
    if not stamps or len(stamps) != len(set(stamps)):
        raise ValueError("Missing or repeated presentation timestamp")
    return stamps


def audio_digest(path, track):
    packets = probe(path, "-select_streams", f"a:{track}", "-show_packets",
                    "-show_entries", "packet=data_hash", "-show_data_hash", "sha256")["packets"]
    digest = hashlib.sha256()
    for packet in packets:
        digest.update(packet["data_hash"].encode("ascii"))
    return digest.hexdigest()


def rotation(stream):
    return next((item["rotation"] for item in stream.get("side_data_list", []) if "rotation" in item), 0)


def verify(source, output, original, audio, pts):
    new, tracks = streams(output)
    if (new["codec_name"] != "prores" or new["codec_tag_string"] != "ap4x" or
            new.get("color_space") != "bt2020nc" or new.get("color_primaries") != "bt2020" or
            new.get("color_transfer", "unknown") != "unknown" or new.get("color_range") != "tv"):
        raise ValueError("Unexpected ProRes output tags")
    good_geometry = (rotation(original) == rotation(new) and all(
        original[key] == new[key] for key in ("width", "height")) and
        original.get("sample_aspect_ratio", "1:1") == new.get("sample_aspect_ratio", "1:1"))
    if not good_geometry:
        raise ValueError("Display geometry changed")
    out_pts = timestamps(output)
    if len(pts) != len(out_pts):
        raise ValueError("Frame count changed")
    tb_in, tb_out = Fraction(original["time_base"]), Fraction(new["time_base"])
    delta = max(abs(p*tb_in - q*tb_out) for p, q in zip(pts, out_pts))
    if delta > tb_out:
        raise ValueError(f"Frame timestamps changed by {float(delta):.9f} s")
    duration_delta = abs(original["duration_ts"]*tb_in - new["duration_ts"]*tb_out)
    if duration_delta > tb_out:
        raise ValueError("Video duration changed")
    if len(audio) != len(tracks):
        raise ValueError("Audio track count changed")
    checks = []
    for idx, (a, b) in enumerate(zip(audio, tracks)):
        if any(a[key] != b[key] for key in ("sample_rate", "channels", "codec_name")):
            raise ValueError("Audio format changed")
        digest = audio_digest(source, idx)
        if digest != audio_digest(output, idx):
            raise ValueError("Encoded audio packet content changed")
        offsets = [abs(a[key]*Fraction(a["time_base"]) - b[key]*Fraction(b["time_base"]))
                   for key in ("start_pts", "duration_ts")]
        if max(offsets) > max(tb_out, Fraction(1, int(a["sample_rate"]))):
            raise ValueError("Audio alignment changed")
        checks.append({"track": idx, "packetHashDigest": digest,
                       "startErrorSeconds": float(offsets[0]), "durationErrorSeconds": float(offsets[1])})
    return {"frames": len(pts), "maxPtsErrorSeconds": float(delta),
            "durationErrorSeconds": float(duration_delta), "rotation": rotation(new),
            "audio": checks, "decodedPixelFormat": new["pix_fmt"]}


def screen(source):
    """Run the shared raster check before creating any editing copy or folder."""
    quality = Path(__file__).resolve().parents[1] / "pura-quality"
    if not (quality / "raster_check.py").is_file():
        raise ValueError("Missing required ../pura-quality/raster_check.py. Keep the tool folders together.")
    sys.path.insert(0, str(quality))
    try:
        from raster_check import analyze
    except ImportError as exc:
        raise ValueError("Raster screening requires the sibling pura-quality tools and NumPy") from exc
    finally:
        sys.path.pop(0)
    report = analyze(source)
    verdict = report["verdict"]
    if verdict == "REJECT":
        raise ValueError(f"REJECT {source.name}: repeated image halves and collapsed chroma in "
                         f"{report['combined_signature']}/{report['frames']} frames. "
                         "Do not grade this source. Choose another camera master.")
    if verdict == "REVIEW":
        print(f"REVIEW {source.name}: inspect geometry and chroma before grading. "
              f"Repeated halves {report['repeated_halves']}, collapsed chroma {report['collapsed_chroma']}, "
              f"textured frames {report['textured']} of {report['frames']}.", file=sys.stderr)
    elif verdict != "NO_SIGNATURE":
        raise ValueError(f"Unknown raster check verdict {verdict}")
    return report


def convert(source, folder, chroma=None):
    source = Path(source).resolve(strict=True)
    folder = Path(folder).resolve()
    video, audio = streams(source)
    location = validate(video, chroma)
    if folder.exists():
        raise FileExistsError(f"Choose a new editing directory. {folder} exists.")
    raster = screen(source)
    pts = timestamps(source)
    if raster["frames"] != len(pts):
        raise ValueError("Raster check and packet frame counts disagree")
    timebase = Fraction(video["time_base"])
    last_duration = int(video["duration_ts"]) - (pts[-1] - pts[0])
    if last_duration <= 0:
        raise ValueError("Ambiguous last frame duration")
    folder.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=folder) as work:
        shaper(Path(work) / "astra.cube")
        temp = Path(work) / "edit.mov"
        graph = (rgb_filter(video["color_range"], location) +
                 ",zscale=matrixin=gbr:rangein=full:matrix=bt2020nc:range=limited:dither=ordered,"
                 "format=yuv444p10le,setparams=range=tv:color_primaries=bt2020:"
                 "color_trc=unknown:colorspace=bt2020nc")
        scale = str(timebase.denominator)
        args = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-n",
                "-copyts", "-noautorotate", "-i", str(source), "-map", "0:v:0", "-map", "0:a?",
                "-vf", graph, "-fps_mode:v", "passthrough", "-enc_time_base:v", "demux",
                "-c:v", "prores_ks", "-profile:v", "4444xq", "-pix_fmt", "yuv444p10le",
                "-color_range", "tv", "-colorspace", "bt2020nc", "-color_primaries", "bt2020",
                "-color_trc", "unknown", "-c:a", "copy", "-avoid_negative_ts", "disabled",
                "-video_track_timescale", scale, "-movie_timescale", scale, "-movflags", "+write_colr",
                "-bsf:v", f"setts=duration={last_duration}",
                "-metadata:s:v:0", "handler_name=PURA Astra LOG R1 BT.2020", str(temp)]
        subprocess.run(args, cwd=work, check=True)
        results = verify(source, temp, video, audio, pts)
        manifest = {"transfer": TRANSFER, "gamut": "BT.2020 D65", "greyHlg": GREY,
                    "interpretation": "HLG BT.2020 based on stream tags, not sensor calibration",
                    "source": source.name, "inputRange": video["color_range"], "chroma": location,
                    "rasterCheck": raster,
                    "sourceTimeBase": str(timebase), "sourcePts": pts,
                    "processing": "Float32 RGB signed LUT, bilinear chroma, ProRes 4444 XQ 10-bit input",
                    "outputLevels": "video", "verification": results}
        temp.rename(folder / "PURA-AstraLog.mov")
        (folder / "PURA-AstraLog.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path, help="New directory")
    parser.add_argument("--chroma", help="Override siting only when measured")
    args = parser.parse_args()
    print("Assuming tagged HLG BT.2020. Verify source provenance and retain the original master.")
    try:
        print(json.dumps(convert(args.source, args.output, args.chroma), indent=2))
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")
