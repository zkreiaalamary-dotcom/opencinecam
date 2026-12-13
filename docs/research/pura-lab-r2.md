# PURA CINEMA Lab R2

## اختبار التصوير المباشر

افتح نسخة المختبر، ثم إعدادات الكاميرا وإمكاناتها ومختبر الأبحاث. اختر الكاميرا الرئيسية أولًا واضغط **اختبار HLG المباشر بدقة 4K**. يظهر هذا الزر عند عدم وجود تجربة معلّقة. الاستئناف يعود إلى التجربة المحفوظة، وزر التجارب العام يشغّل البحث الشامل السابق.

ثبّت الهاتف. استخدم هدفًا غير متماثل فيه ملمس دقيق وبقع رمادية وتدرج ساطع ومؤشر يتحرك باستمرار في جزء صغير من الصورة. ثبّت الإضاءة وموقع الهدف. يسجّل المختبر مقاطع صامتة في مساحة التطبيق الخاصة، ويطلب تثبيت التعريض والتركيز وتوازن الأبيض حسب دعم العدسة. تحقّق من القياسات المسجلة قبل نسبة أي فرق إلى معدل البت.

يبدأ الاختبار بمقاطع ست ثوانٍ، ويمدّد الإعدادات المجتازة إلى 30 ثانية. خيار التحمل يضيف خمس دقائق لكل معدل إطارات اجتاز اختبار الثلاثين ثانية. قد تستهلك الدقائق الإضافية نحو 9 غيغابايت عند المعدلين معًا، قبل احتساب تقلبات معدل البت. يلزم احتياطي إضافي للتصدير. اضغط إيقاف لحفظ التقدم، ثم صدّر حزمة الأدلة عند الانتهاء. لا يغيّر المختبر وضع الطاقة أو إعدادات التطبيقات الأخرى.

## Scope

The dedicated button in the Lab APK (`com.librestatic.opencinecam.puralab`) schedules direct CUVA only. A new campaign records its identity in `run.json`. The existing Start or resume button restores that selection after a pause. An unrelated saved session must be completed before the dedicated button is offered. The earlier multi-stage suite remains a separate choice.

This is a silent, foreground, device-specific investigation. It uses the production HLG recorder with a drained viewfinder sink. Its results cannot qualify audio sync or predict UI rendering overhead. Confirm those separately with an actual Master recording. The lab does not change the production settings, power profile or system configuration and does not import historical success as a current pass.

### What runs

Only regular Camera2 3840 × 2160 CUVA profiles with an available hardware HEVC Main10 encoder are eligible. The selected camera remains fixed. No RAW, unknown vendor controls or synthetic qualification are scheduled in this mode. Both rates start with a short control. The planner then isolates the requested VBR target, followed by duration. Each comparison logs its parent, rationale, planned codec target and actual payload rate. Values in the table show Mbps before the encoder cap.

| Capture | 6 s control | 6 s Master | Timing fallback | Endurance |
| --- | ---: | ---: | ---: | --- |
| 4K30 | 40 | 80 | 24 | 30 s, then optional 300 s |
| 4K60 | 80 | 160 | 48 | 30 s, then optional 300 s |

- Skip a higher or lower arm when both would clamp to the same encoder target. VBR output depends on scene complexity.
- A control with a timing miss may trigger the lower arm. A profile, route or decoding ambiguity is left for review. If the Master misses timing in the 30-second window, the planner can fall back to the previously screened control.
- Five minutes require a 30-second pass at the same requested rate. The session uses the existing thermal, battery, evidence budget and storage guards. Space estimates include three seconds of startup, 25% overhead and 8 MB of metadata per attempt. The original 5 GiB device reserve remains in place. An interrupted case can resume from its start. Completed cases keep their keys in the journal.
- Existing button **Stop experiments** and leaving the screen request a stop. Inspect stop reasons before resuming. Exporting uses the existing document picker and verified ZIP workflow.

### Interpreting a result

A direct observation requires the recording engine to report `DIRECT_SURFACE_0x324`. A preview GPU input does not identify the recorder. The file must declare HEVC Main10, limited range, BT.2020 HLG. The SPS inspection independently checks 3840 × 2160, profile 2, 10 bits in both planes, 4:2:0, primaries 9, transfer 18 and non-constant luminance matrix 9. An absent or ambiguous field can therefore send an otherwise usable clip to review.

The recorder and MP4 sample counts must agree. Presentation timestamps are sorted before computing gaps. Screening thresholds are a duration shortfall of at most 0.5 s, mean rate within 0.5%, no repeated timestamp, no interval over 1.5 frame periods and P99 at most 1.15 periods. These are engineering gates. The short platform decode checks sampled picture changes and geometry only. It cannot exclude duplicates elsewhere or establish sensor precision. For long runs, the first 2,048 callback pairs are retained per observer stream with a truncation flag. The MP4 timing audit uses up to 30,000 timestamps and refuses truncated sequences.

Use a stable scene, fixed distance, bright gradient, dark neutral patch, fine fabric and continuously moving marker. Keep corners asymmetric. Try each lens independently. Warmup and supported hold requests are repeated per clip, so repeatability still depends on the measured metadata.

### Offline audit

Python 3.11+ and the standard library are sufficient. Run from the repository root.

```sh
python tools/pura-r2/audit_campaign.py export.zip
python tools/pura-r2/audit_campaign.py PuraSession-20261213-203000
python tools/pura-r2/test_audit_campaign.py -v
python tools/pura-r2/audit_campaign.py --wave-d docs/research/evidence/wave-d-m2
```

Replace the example folder with the actual USB collection from the field tool. Folder mode checks clip hashes against the lab journal and reports `archive_manifest_checked=false`. For large takes use the verified in-app ZIP export. Missing or partially copied clips cannot pass.

The ZIP reader does not extract files. It checks inventory consistency and the SHA-256 of the campaign records and clips it reads. It recomputes cadence from the exported timestamp list, checks the SPS fields recorded by Android and identifies suspect pairs. A successful integrity check establishes internal consistency only. Use FFprobe and full picture decoding on the actual MP4s as an independent check, for example with [PURA Quality](pura-quality-r2.md).

The pair screen compares short takes on the same camera and frame rate. It flags missing observations, power, revision or codec changes, absent AE/AWB lock confirmation, and differences in sparse Camera2 samples every 60 frames. Heuristic limits across the entire pair are 0.08 stops for ISO and exposure time separately, 0.03 log2 units for f-number, 0.025 log2 units for each red/green and blue/green ratio and 0.03 diopters for focus. These tolerances help reject confounded comparisons. Matching readings do not establish equal illumination, exact optical calibration or accurate color. The tool deliberately returns no automatic picture-quality winner.

### Validation boundary

Seven standalone JVM tests cover the planner and file gates. Seven Python checks cover archive consistency, timing, direct provenance, mismatched controls and the historical report join. The historical comparison matched all nine Wave D M2 direct records to their corresponding MP4 analysis summaries. Their recorded durations were 2.40–4.92 seconds. The join reads archival JSON only. It provides no R2 device, long-take, source-bit-depth or image-quality result.


## A controlled one-code luma challenge

The paired-pattern test targets a digital identity path that accepts known input and preserves raster size, registration, range and transfer. A photographed display or natural camera clip is outside its scope. Use NumPy, FFmpeg and FFprobe. Create new destination files for each run. The synthetic example in [precision_example.json](../../tools/pura-r2/precision_example.json) includes settings and hashes for reproducibility.

```sh
python tools/pura-r2/precision_probe.py make native.mkv
python tools/pura-r2/precision_probe.py make truncate.mkv --control truncate
python tools/pura-r2/precision_probe.py make dither.mkv --control dither
ffmpeg -n -i truncate.mkv -an -c:v libx265 -x265-params pools=2:frame-threads=2:log-level=error -pix_fmt yuv420p10le -preset fast -crf 16 -tag:v hvc1 truncate.mp4
python tools/pura-r2/precision_probe.py score truncate.mp4
python tools/pura-r2/precision_probe.py make spatial_native.mkv --spatial
python tools/pura-r2/precision_probe.py score spatial_native.mkv --spatial
python -m unittest discover -s tools/pura-r2 -v
```

Use the same layout flag for generating and scoring. Repeat the encode and score steps for all controls with and without `--spatial`. The tool uses six 1920 × 1080 10-bit frames with 440 oriented pairs. A quarter are identical controls, a quarter differ by eight codes, and half differ by one code within a single coarse quantization bin. A second layout randomizes the orientation of the one-code difference independently per matched sample. The statistic is the signed difference in the expected direction. Standard error here describes dispersion across the 220 fine pairs within a frame. Frames are repeats, so they are not independent trials.

| First encoded frame, host x265 CRF 16 | Distinct Y codes | Mean signed response to a one-code step | Fraction of exact pairs |
| --- | ---: | ---: | ---: |
| Native uniform tiles | 827 | 0.9942 | 98.97% |
| Intentionally truncated to 8 bits, then stored as Main10 | 824 | −0.0001 | 0.02% |
| Dithered to 8 bits before encoding | 832 | 0.9971 | 95.27% |
| Native, randomized per sample | 831 | 0.0009 | 46.41% |

Code occupancy missed the deliberate truncation. The codec also recovered much of a dithered tile mean while erasing the randomized fine pattern from a native input. A pass means that a particular known stimulus survived the chosen digital path. A failure can reflect lossy compression alone. Neither result identifies physical sensor depth, establishes the precision of a phone route, nor tests chroma reconstruction. Five additional host tests cover the matched-pair controls and guard conditions.
