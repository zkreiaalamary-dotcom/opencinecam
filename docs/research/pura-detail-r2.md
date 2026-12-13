# PURA CINEMA R2 · Desktop detail and lens characterization

احتفظ بتسجيل HLG الأصلي. استخدم المعالجة الاختيارية قبل تحويل الألوان إلى LOG. تحافظ الإعدادات الافتراضية على جميع عينات الإضاءة وتعدّل قناتي اللون فقط في المناطق التي تبدو ساكنة. راجع الشعر والحركة والإضاءة الضعيفة في اللقطات الفعلية. يلزم تصوير لوحة معايرة حقيقية قبل إنشاء ملف تصحيح للعدسة.

## Direct HLG workflow

Use Python 3.10+, NumPy, FFmpeg and ffprobe with libx265 and the [fsync filter](https://ffmpeg.org/ffmpeg-filters.html#fsync) on PATH. Tested on Windows with FFmpeg 9.0.2. From the repository root run

```sh
python desktop-tools/pura-detail/pura_detail.py master.mp4 new-export
python desktop-tools/pura-detail/test_detail.py -v
```

Work from the original camera-to-encoder master. Confirm its recording path from the take metadata. The program checks input tags and sample format. These cannot establish effective precision upstream of the encoder. It accepts even, square-pixel, progressive 4:2:0 10-bit limited-range BT.2020 non-constant luminance HLG with a known chroma location. If the location tag is absent, supply e.g. `--chroma left` only after verifying the siting independently. Use right-angle rotational metadata only. Mirrored and arbitrary display transforms are outside the workflow.

The destination directory must be new. Budget space for a lossless intermediate. This run expanded a 6 MB source to 109 MB. Only use `detail.mp4` when `verified.json` exists. The intermediate can be passed to the [R2 color tools](../../desktop-tools/pura-color/) or the Astra converter. Some hardware decoders cannot play lossless HEVC in real time. Keep the source for editing, metadata and comparison. No phone setting changes are involved.

- Default `--sigma-y 0` copies the entire original luma plane. A nonzero value up to 4 enables bounded temporal correction of at most two 10-bit codes. Compare it on skin, fine type and moving texture before use.
- `--sigma-c 5` controls chroma confidence and correction in 10-bit code units, up to 8. Zero bypasses chroma processing. `--spatial 0.25` blends in the chroma-only four-neighbour joint bilateral residual. Set it to zero for temporal filtering only. The maximum allowed setting is 0.5.
- The sigma parameters are user-selected thresholds, independent of sensor read-noise claims. Set both to zero for a transport-only check.

## How the detail pass works

Processing stays on the original Y, Cb and Cr grids. Each output is computed from three unfiltered frames. Temporal filtering uses weights 1/4, 1/2 and 1/4 before confidence gating. On each 2×2 luma block, rejection depends on the largest change between the centre and either temporal neighbour in any channel, the local luma range and legal-range boundaries. A second check measures coherent luma and chroma shifts over 8×8 luma regions. A one-chroma-sample rejection border protects moving edges. The spatial branch uses both chroma differences and local luma contrast. Corrections are limited and rounded once to original precision. There is no feedback, resampling, sharpening or synthesized texture.

The first and last frames and frames next to a cadence gap outside 0.6–1.5 times the median interval are bypassed. The transfer uses the original per-frame presentation timestamps and last duration. The timing map contains one line per original frame. The first audio track is copied. Extra tracks, embedded vendor side data and ancillary metadata remain in the source. Before declaring success, the program checks packet timestamps, tag values, rotation, audio packet hashes and a SHA-256 of every decoded filtered plane against the pixels delivered to the encoder.

Very subtle motion can still mix and strong noise can cause filtering to disengage. Review the result at normal speed and frame by frame. There is no optical-flow interpolation, reconstruction of clipped samples or promise of recovered detail. This offline process trades time and storage for verifiability.

## Archived clip check

The archived camera probe `E_10BIT_6B_DirectCam4K30_Main10_Cuva1.mp4` (SHA-256 `aa3ac6d8b2227375216055e8039b880e2a7bb90f527fb3013b1a3c299da48417`) was reprocessed with the default settings. It contains 31 frames at 3840×2160 with a 1/90000 time base, duration 1.033689 s, no audio. All 31 timestamps and the final duration matched. An independent decode of the input and filtered output gave these sample statistics.

| Plane | Changed samples / total | Maximum absolute change | Mean absolute adjacent-frame difference, source | Same measure, filtered |
|---|---:|---:|---:|---:|
| Y | 0 / 257,126,400 | 0 | 3.11483 | 3.11483 |
| Cb | 1,408,840 / 64,281,600 | 2 | 0.82711 | 0.78890 |
| Cr | 1,503,396 / 64,281,600 | 3 | 0.80850 | 0.77090 |

Values are in native 10-bit codes. The last two columns average absolute per-position differences over all 30 transitions, including motion. This check demonstrates preservation of luma and a small reduction in temporal chroma variation on this material. It cannot establish SNR, color accuracy, subjective preference, ghost-free motion or an improvement to the capture pipeline. The filtered YUV SHA-256 was `1759b8cd2923b25dbd39741283e795d36bce23456daa7dbc4999ceb119dc2ad3`. The verified HEVC file was 109,004,348 bytes. A separate synthetic variable-rate, rotated clip exercised audio packet and timing preservation.

## Fit one lens, light and capture setup

Use a stationary, evenly illuminated measured chart with a separate 18% gray patch. Lock the lens, exposure, aperture, white balance, focus, and ISP mode. Record a direct HLG chart clip using the unfiltered path. Characterize each physical lens separately. Derive the target values from appropriate reference measurements in relative **scene-linear BT.2020 D65**, with gray equal to (0.18, 0.18, 0.18). For a relative match to another camera, use the same scene-linear reference patches from that camera throughout and label the result relative. Never substitute display-encoded swatches.

Create a UTF-8 CSV with the following header and one row per patch. Define the split before fitting. Use at least twelve distinct `fit` patches including gray, and six distinct `test` patches. Include independent colors in both sets, especially skin-like tones and neutrals. Use nonoverlapping uniform interiors in the unrotated encoded raster, in even pixel coordinates, each at least 16×16.

```csv
id,split,x,y,w,h,ref_r,ref_g,ref_b
```

```sh
python desktop-tools/pura-detail/fit_lens.py chart.csv lens.json --video chart.mp4 --first 30 --count 9 --setup "Record lens, light, ISO, shutter, aperture, WB, firmware, ISP"
python desktop-tools/pura-color/pura_color.py lens-transforms --profile lens.json --size 33
```

For external measurements replace the rectangle fields with `hlg_r,hlg_g,hlg_b` containing normalized nonlinear HLG RGB. Omit `--video`, `--first` and `--count`. The supplied readings must already be converted from YCbCr using the correct matrix and legal range.

The video sampler takes medians of each plane inside each patch, checks uniformity and time variation, and reconstructs HLG RGB using the limited-range BT.2020 matrix. It operates on uniform fields so the sample boxes must stay well away from patch edges. The fit decodes the HLG OETF, scales by the measured gray luminance, and solves a robust regularized linear 3×3 transform using a gray equality constraint. It rejects clipped, poorly conditioned or unstable inputs. Held-out linear RGB RMSE must decrease and the 95th percentile absolute channel error must not increase relative to identity at the same gray normalization. The output includes the validation scores, chart checksum, source measurements and the `to2020` and `greyHlg` fields consumed by Astra and R2. Apply the correction once.

A held-out patch split from a single take only supports that setup. Repeat on an independent take before trusting a profile. Use a separate test of illuminants and ISO settings to establish transferability. The reported errors are in relative linear RGB. A ΔE measurement would require an appropriate reference and comparison space. No real chart profile is supplied. Tests use synthetic data to verify fit direction, gray, outlier handling, fallback and signed transfer behavior.
