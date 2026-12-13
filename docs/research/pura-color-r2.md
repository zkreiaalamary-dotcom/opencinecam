# PURA CINEMA R2 | Resolve color kit

## دليل سريع

احتفظ بملف HLG الأصلي. افحص التسجيل قبل التلوين، خصوصًا إذا ظهر المشهد مكررًا أو بدت الألوان غير طبيعية. يتطلب محوّل المونتاج NumPy ومجلد pura-quality المجاور. يفحص كل الإطارات، ويوقف التحويل عند REJECT قبل إنشاء أي مجلد. إذا ظهر REVIEW تحقّق بصريًا من الملف الأصلي. لا تعتمد على أي تحويل لوني لإصلاح تكرار الصورة أو انهيار قناتي اللون.

في مشروع DaVinci YRGB يدوي، تأكد أولًا من أن الفيديو المباشر مصوّر فعلًا بنظام HLG وBT.2020، وأن فك الترميز يستخدم المصفوفة ومجال الإشارة المناسبين. اختر Video للمجال المحدود وFull للمجال الكامل. ظهور شعار HDR أو Main10 وحده لا يؤكد استجابة المستشعر.

- للتلوين على الملف الأصلي اختر `PURA_HLG_to_DWG_Intermediate.dctl` في أول عقدة، ثم لوّن في DaVinci Wide Gamut / Intermediate، وأضف تحويل العرض المطلوب في النهاية. عطّل تحويل الإدخال التلقائي حتى لا تعالج HLG مرتين.
- للعرض السريع اختر ملف `PURA_HLG_to_Rec709_G24_VIEW` وحده. يتضمن تخفيفًا للإضاءات وتكييفًا للتشبع، فلا تستخدمه قبل التحويل التقني.
- لنسخة المونتاج شغّل `pura_edit.py` ثم استخدم `PURA_AstraLog_to_DWG_Intermediate.dctl` على ملف MOV مع مستويات Video. ملف المونتاج مضغوط ويستهلك مساحة كبيرة. احتفظ بالأصل لإخراج النسخة النهائية.
- ملفات `.cube` بديل تقريبي إذا تعذّر استخدام DCTL. لا تجمع بين تحويلين يؤديان الوظيفة نفسها. المعايرة الخاصة بكل عدسة تحتاج لوحة مرجعية وتصويرًا مضبوطًا.

## Reproduce

Run in `desktop-tools/pura-color` with Python 3.10 or newer. Kit generation only needs the standard library. Keep the sibling directory `desktop-tools/pura-quality` and install NumPy for the mandatory preflight. Video commands require FFmpeg and ffprobe on PATH, tested with FFmpeg 9.0.2, libzimg, lut1d and prores_ks. Tests also use libx265 and an optional host C++ compiler. Choose a new output directory for every run.

```sh
python pura_color.py ResolveKit --size 33
python ../pura-quality/raster_check.py master.mp4 --out raster.json
python pura_edit.py master.mp4 Edit
python check_edit.py master.mp4 Edit/PURA-AstraLog.mov
python -m unittest -v test_pura_color
```

Use the analytical DCTL directly on the HLG master where possible. Place the desired files in Resolve's LUT folder, refresh the list and confirm the correct data levels and BT.2020 non-constant-luminance YCbCr decode before applying a transform. The DCTL receives RGB. A decoder that clipped excursions or converted to SDR upstream cannot be repaired by a grading node. The transforms assume no automatic input conversion. Check output with a chart and a rendered round trip before grading a production job.

|Input|Technical destination|Next step|
|---|---|---|
|Direct BT.2020 HLG|Astra LOG R1, BT.2020 D65|Use one of the AstraLog transforms when leaving that encoding|
|Direct HLG or Astra LOG R1|DaVinci Wide Gamut / Intermediate|Grade in DWG/DI and use the chosen output transform|
|Direct HLG or Astra LOG R1|ACEScct AP1|Use an ACEScct-aware grade and output transform. This is a node transform, not a registered camera IDT|
|Astra LOG R1|BT.2020 HLG|Check levels and set HLG output tags. With a lens profile this returns corrected RGB|
|Either source|Rec.709 gamma 2.4 VIEW|Optional SDR preview, with a shoulder above linear 0.5 and radial gamut fitting|

The manifest hashes all eight DCTL files and matching red-fastest 3D cubes. Cubes are sampled over [0,1] and can lose signed inputs and excursions. Choose size 65 for a finer grid if the host supports it. DCTL is preferable for analytical accuracy. View files stay separate from technical transforms.

## Rationale and limits

The signed [Astra LOG R1](astra-log-r1-handoff.md) transfer already matches OCLog3's positive branch for linear inputs from 0 through 16. Retain its ID and inverse for interchange. No measured sensor evidence justifies a new curve. The BT.2100 inverse HLG OETF is extended by odd reflection and positive continuation beyond 1. The default reference maps HLG 0.38 to linear 0.18, Astra 0.400, DI 0.336043 and ACEScct 0.413588. This convention assumes no display OOTF. It is not a measured neutral exposure for this phone. RGB signals remain signed through transfer and matrix operations. AP1 uses Bradford adaptation to the ACES white. DWG uses the published v1.1 XYZ matrix. The display preview applies a separate rendering choice.

For a measured lens and illuminant, supply the JSON from [fit_lens.py](../../desktop-tools/pura-detail/fit_lens.py) to `python pura_color.py LensKit --profile lens.json`. Use the kit only with the matching lens, illuminant, exposure and ISP configuration. The HLG transforms apply the measured neutral gain followed by the linear row-major `to2020` matrix. Astra transforms expect the result to be corrected already. The MOV conversion uses the stock profile. Use the matched HLG DCTL on the master for calibration, or the existing [float EXR converter](../../tools/astra_hlg_to_log.mjs) with `--calibration lens.json`. No measured lens profile ships by default.

The edit tool accepts one 4:2:0 10-bit video track tagged BT.2020 NCL, BT.2020 primaries and HLG, with declared range and known chroma siting. Override siting only with independent evidence, e.g. `--chroma left`. Unknown field order is treated as progressive for phone footage. Verify provenance separately. Tags cannot prove source transfer, ISP behavior or effective sensor precision. Do not use this tool on live OCLog2 or plain SDR.

The MOV converter runs [raster_check.py](../../desktop-tools/pura-quality/raster_check.py) on every frame before creating a directory. REJECT stops conversion when repeated image halves coincide with collapsed Cb/Cr. REVIEW prints a warning for ambiguous sources including short or uniform shots. NO_SIGNATURE only excludes this particular signature. Successful conversions include the full rasterCheck report in their JSON sidecar. The separate command above lets you screen a master before using a DCTL or LUT directly. Repeating it manually is optional for the MOV route. Do not grade a rejected clip.

The edit path expands declared range and reconstructs bilinear chroma in float RGB. It maps the interval [-1.5, 2.5] into the unit domain of a 32,769-point per-channel shaper, retaining RGB excursions before encoding. It then projects to BT.2020 NCL and dithers to the 10-bit 4:4:4 input of FFmpeg's ProRes 4444 XQ encoder. This is a lossy editing copy. A decoded 12-bit pixel format confers no extra source precision. Chroma upsampling cannot recover missing 4:2:0 detail. Use the original for archiving. The short 4K sample generated roughly 100 MB per second in this format, with substantial scene variation.

The converter copies audio packets and checks their ordered hashes, track formats, start and duration. It checks every video packet PTS in presentation order, duration, geometry, rotation and color tags before publishing a MOV and JSON. Non-audio data tracks, motion information and custom sidecars remain with the master. The MOV transfer is explicitly unspecified because Astra has no standard H.273 code. Apply the matching input transform manually.

## Host checks on 13 December 2026

Eleven tests passed, including all eight generated DCTL math bodies compiled as host C++ against the Python reference, matrix order, signed inverse, identity and range refusal, a VFR fixture with a REVIEW warning and saved report, a corrupt HLG raster that must be rejected before creating the destination, and a 90° synthetic clip with AAC. The AAC packet hashes, track start and duration matched. Direct GPU execution inside Resolve remains unverified. A synthetic 10-bit neutral ramp produced 1,024 distinct float outputs before ProRes, with maximum normalized absolute errors below 0.00000016 in both limited and full range. That test covers the converter only.

Two older 3840×2160 HEVC clips, without audio, were decoded under their HLG tags solely to test conversion. Both initially retained their timestamps. Decoded image analysis then exposed repeated image halves and collapsed Cb/Cr in all 32 frames of E_10BIT_6A Std. The updated converter rejected 6A with exit code 1 and created no output. Its earlier conversion metrics have been withdrawn. The archive's W2 samples with the same failure are unsuitable for grading. E_10BIT_6B Cuva1 showed this signature in 0 of 31 frames. CUVA colorimetry remains assumed. The surviving row covers a 512×256 crop after full RGB reconstruction at the first, middle and final frames. The metric is absolute normalized Astra channel error between the decoded editing copy and the double-precision analytical transform of the decoded master, with 1,179,648 channel samples per clip.

|Archive label|Frames|Largest PTS or duration error|Mean error|P99 error|Peak error|
|---|---:|---:|---:|---:|---:|
|E_10BIT_6B Cuva1|31|0 s|0.000574|0.002101|0.007140|

These are conversion checks. No reference chart, verified sensor response, absolute dynamic range, Delta E, long-run thermal stability or image-quality gain can be inferred from them.

## Technical sources

- [ITU-R BT.2100-3, Table 5](https://www.itu.int/dms_pubrec/itu-r/rec/bt/R-REC-BT.2100-3-202502-I%21%21PDF-E.pdf)
- [Blackmagic Design, DaVinci Wide Gamut Intermediate, v1.1](https://documents.blackmagicdesign.com/InformationNotes/DaVinci_Resolve_17_Wide_Gamut_Intermediate.pdf)
- [Academy ACEScg primaries](https://docs.acescentral.com/encodings/acescg/) and [ACEScct transfer](https://docs.acescentral.com/encodings/acescct/)
