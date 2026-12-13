# PURA CINEMA R2 capture audit

Run from `desktop-tools/pura-quality` with Python 3.11 or newer, NumPy and FFmpeg with ffprobe on PATH. Pillow 10.1 or newer renders the optional sheet and is used in the integration test. The tested combination was Python 3.12, NumPy 2.3.5, Pillow 13 and FFmpeg 9.0.2 on Windows.

```powershell
python -m unittest -v
python pura_quality.py baseline.mp4 r2.mp4 --fps 30 --sheet --out compare-30
python pura_quality.py take30.mp4 take60.mp4 --fps 30 60 --out audit
python pura_quality.py long.mp4 --fps 60000/1001 --packets-only --out quick
python pura_quality.py flat.mp4 --fps 30 --roi 1760 960 320 240 --flat --out fixed-patch
```

Use a fresh output directory. Supply the intended presentation rate, one value for all clips or one per input in order. For slow motion, conform or speed changes, a constant rate comparison may be inappropriate. A failed batch may already have written reports for the completed clips. Only the optional PNG contains pictures. Check the cropped image and filenames before sharing.

## What the reports measure

- JSON records the source SHA-256, track metadata, packet timing and decoded metrics. CSV contains frame number, presentation timestamp, preceding interval, three patch means and a complete decoded YUV frame checksum. All indices are zero-based. The input stays untouched.
- The default decoder uses presentation timestamps with the input time base, disabled rotation and no synthetic frame rate conversion. The full-frame MD5 detects exact repeated decoded content including chroma. A still scene can repeat legitimately, and encoder noise can make repeated camera samples differ. A separate packet pass sorts presentation timestamps to accommodate B frames. Packet-only output skips decoding and all pixel claims.
- The measured rate is (N−1)/(last PTS−first PTS). A gap exceeds 1.5 nominal periods. Estimated missing slots round each such interval to periods and subtract one. A slower but regular cadence can have no gaps. Compare rate, maximum interval and p95 absolute timing error together. Neither packet nor decoded PTS proves physical sensor cadence.
- Audio minus video offsets use stream start and duration, including container edits. Positive means audio is later. Encoder delay, preroll and muxer padding can affect the result. Verify actual sync from a visible and audible clap at each end of a long take.
- The default region covers a centered 320 by 240 patch or the available smaller area. Use even x, y, width and height in the coded image, before rotation. Native planar YUV is required. The tool refuses implicit RGB or precision conversion. The preview sheet shows the middle frame's grayscale patch scaled from declared luma range, or from full numeric range if unknown. It applies no viewing transform. Trace scales adjust for each panel.
- All Y′, Cb and Cr values use native code units. Compare stability only for the same lighting, scene, framing, transfer, range and sample depth. The chroma statistic is the largest Euclidean step of the patch mean in the Cb/Cr plane. These shifts can also come from scene movement. Rail fractions count values at or beyond nominal luma endpoints, not sensor saturation. Unknown range leaves them blank. Color tags, code counts and frame hashes cannot certify effective input precision.
- The temporal residual is the square root of the mean of spatial variances of successive Y′ differences divided by two. The operation removes an overall brightness shift from each pair. It assumes independent frame noise and is affected by movement, temporal filtering and lossy compression. Only use `--flat` on an explicitly selected, static, evenly lit neutral patch. It enables the encoded-domain ratio 20 log10((mean Y′ − black code)/residual), when defined. This is unsuitable for inferring read noise, optical dynamic range or color accuracy.

## Slanted-edge chart

```powershell
python edge_mtf.py chart.mp4 --frame 50 --roi 1760 960 320 240 --response measured.csv
```

Use a stable, neutral, moderate-contrast slanted-edge target nearly vertical in coded coordinates. Select a patch at least 64 by 64 around the edge, slanted 2–10 degrees, with uniform plateaux and no clipping. Measure the inverse response under the same ISO, mode, light and lens. The headerless CSV columns are native luma code and relative linear exposure, both strictly increasing with at least three points. The code range must enclose the entire crop. Do not substitute a viewing LUT for measured response.

The calculation estimates a straight line from individual row midpoints, bins original samples along the fitted normal at four samples per pixel, differences the averaged edge, applies a Hamming window and corrects the centered difference response. It returns the first 50% crossing up to 0.5 cycles/pixel. Null means the crossing was unavailable in that interval. The overshoot and undershoot fractions depend on the selected plateaux. Read multiple frames from the same chart placement, with identical exposure and focus, before comparing routes. This experimental metric includes optics, ISP processing, target and compression. It carries no ISO conformance claim. The test compares Gaussian-blurred edges of both polarities to the analytic response.

For background see [slanted-edge SFR](https://www.imatest.com/imaging/sharpness/) and [derivative correction](https://www.imatest.com/2015/04/lsf-correction-factor-for-slanted-edge-mtf-measurements/).

## Historical baseline only

These are independent decodes of prior LMR-LX9 project files. They predate Unified R1 and R2. None tests either release. Every listed clip is coded at 3840 by 2160. The crops and conditions differ. The columns describe file behavior and support no quality ranking.

| Prior capture | Signaling | Distinct / decoded | Measured fps | Max interval, ms |
| --- | --- | ---: | ---: | ---: |
| Nov 15, probe 6A | HEVC Main 10 HLG | 32 / 32 | 29.990 | 33.344 |
| Nov 15, probe 6B | HEVC Main 10 HLG | 31 / 31 | 29.989 | 33.700 |
| Nov 15, W2 Main10 | HEVC Main 10 HLG | 338 / 338 | 59.920 | 16.689 |
| Nov 22, Pura Cinema Direct 1.3, 91.04 s | HEVC Main SDR | 5386 / 5386 | 59.160 | 17.011 |
| Nov 24, OpenCineCam lab 006 | H.264 High SDR | 123 / 123 | 30.027 | 38.322 |
| Nov 24, OpenCineCam lab 012 | H.264 High SDR | 125 / 125 | 29.990 | 36.667 |
| Nov 24, OpenCineCam lab 005 | H.264 High SDR | 103 / 103 | 25.000 | 43.333 |
| Nov 24, OpenCineCam lab 009 | H.264 High SDR | 99 / 99 | 24.036 | 45.000 |

No listed clip had a timestamp gap above 1.5 requested periods. The longest HLG clip was 5.64 seconds. Only the 91-second SDR clip had audio. Its audio track started 106 ms before video and ended 52.522 ms after it. The lab requested HEVC for case 012 and reported a mismatch, confirmed by the H.264 file. Case 007 failed during geometry preparation and produced zero bytes, so it was excluded. The archive offered no measured target response or stationary neutral reference for these clips. No MTF50, sensor SNR, absolute dynamic range, Delta E or effective bit depth is assigned to them.
