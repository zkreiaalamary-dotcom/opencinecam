# PURA CINEMA R2 • field engineering build

Based on integration/unified-r1 at dacbfcafb66771903b1823eaae922627c7174d91. The five named research heads were ancestors of this revision. Review historical research in [the handoff](unified-r1-handoff.md). This branch carries source and aggregate observations only. Private camera files, signing keys and device logs stay off GitHub.

## Build and capture

Use the Android SDK/NDK versions in the Gradle files, JDK 17 and the existing Python build dependencies. From a Windows checkout run each command separately.

~~~powershell
.\gradlew.bat "-Ppura.field=true" :app:assembleRelease
.\gradlew.bat "-Popencinecam.researchLab=true" :app:assembleDebug
~~~

The opt-in field release uses arm64, the local development signing key, no R8 shrinking and a non-debuggable application. It is not a store release. The camera and Lab use separate package IDs ending in .pura and .puralab. Preserve your key for upgrades. Keep the test Lab's debugging access in mind. No bootloader or system changes are required.

Select PURA MASTER in the capture mode sheet on an eligible CUVA camera. Prefer 4K30 for texture and 60p for motion. Selecting a rate changes persistent camera settings. It selects HLG and a native raster, disables lens correction, squeeze, smooth lens switches, vendor Smooth Color and off-speed recording, sets an 80 Mb/s reference and requests AWB hold when supported. Manual exposure, focus and audio remain user decisions. Switching to normal HLG releases the strict route requirement. Reapply preferred settings separately.

The profile gate checks size, cadence and CUVA capability. A second check refuses the wrong active graph, fallback processing, or an unavailable direct encoder route. Direct session, warm-up and repeating requests now check whether the vendor value 1 was written and can be read back from the request builder. This cannot confirm the HAL obeyed it. A later offline check looks for both repeated half-rasters and collapsed chroma before grading. The Lab also screens sampled frame geometry on the phone.

For USB testing, keep the files from tools/pura-r2 with PURA-CINEMA-R2.apk and PURA-CINEMA-Lab-R2.apk and adjacent bare SHA-256 text files ending in .apk.sha256. Install-PURA.cmd checks local integrity and installs both packages on one authorized USB LMR-LX9, then launches the camera. Pura-Field.cmd installs the Lab, grants only its camera permission, and collects the new app-owned run after you start it on screen. Use --resume to retrieve missing files for the latest copied run. Requires Python 3.11+ and adb. Do not use untrusted APKs or checksum lists.

## Engineering changes and constraints

- Direct Camera2 to HEVC surface avoids the GLES bridge. The older companion-buffer probe saw vendor format 0x324. This is not a public P010 layout contract or proof of end-to-end precision. Public [HardwareBuffer](https://developer.android.com/reference/android/hardware/HardwareBuffer) and [HDR capture](https://developer.android.com/media/camera/camera2/hdr-video-capture) documentation give the standard API context. Earlier EGL10 trials emitted no usable packets. FP16 processing after an 8-bit link cannot restore the lost steps. The GPU bridge stays labeled at 8 bits. No live 10-bit LOG, raw video, open-gate or Vulkan encode path has been qualified.
- Bounded convergence before automatic WB hold, lock/focus state checks and a two-phase mechanical-iris control path. Watch the actual camera results. The waveform now includes RGB parade. The scopes sample preview imagery. Arabic capture and Lab localization is partial.
- HEVC SPS depth and chroma inspection, timing checks, phone-storage and USB recording repair using the recovery index. On deliberately truncated copies, 30/30 and 337/337 completed frames matched the original decoded hashes after rebuilding. The last partial frame was excluded. This was a host simulation without phone power loss.
- See [Lab and timing gates](pura-lab-r2.md), [quality metrics](pura-quality-r2.md), [color pipeline](pura-color-r2.md), and [optional chroma processing and lens fitting](pura-detail-r2.md). The original HLG master remains authoritative. A measured lens/illuminant matrix requires a chart.

## Physical run on 2026-12-13

LMR-LX9, Android API 31, rear camera 0. The six silent Lab recordings used the shared production direct graph before the final stricter CUVA request guard and revised help text. These measurements describe the capture build, not an unattended release qualification. Capture Lab APK SHA-256 was 0e3a83b98fc4b74dab5477bd509776616ec9c46054aad2079353c7550d700c66.

| Attempt | Target fps | Codec target Mb/s | Actual Mb/s | Seconds | Decoded unique | Observed fps | ISO |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | 30 | 40 | 39.75 | 6.069 | 182 | 29.990 | 449 |
| 2 | 60 | 80 | 47.44 | 6.108 | 366 | 59.920 | 454 |
| 3 | 30 | 80 | 52.27 | 6.069 | 182 | 29.990 | 454 |
| 4 | 60 | 100 | 54.54 | 6.074 | 364 | 59.920 | 453 |
| 5 | 30 | 80 | 55.08 | 30.076 | 902 | 29.990 | 452 |
| 6 | 60 | 100 | 51.60 | 30.171 | 1808 | 59.920 | 452 |

All 3,804 frames were decoded. Each file had distinct within-file hashes, no repeated PTS, no interval over 1.5 frame periods, and no combined repeated-half/chroma signature. Each was 3840×2160 HEVC Main10, 4:2:0 limited BT.2020 NCL HLG. The codec capped scaled 160 Mb/s requests at 100. The 63 sparse in-take control samples reported f/2, 10 ms and AE/AWB locked. Power saving was reported on for trials 1–3 and off for 4–6. No settings were changed by the tool. Battery temperature rose from 29 to 34 °C over 178.5 s including reconfiguration. Thermal status reached LIGHT.

Two wood patches at coded x,y,w,h of (2672,896,384,672) and (2800,1632,480,336) were sampled at about 10 Hz, 61 frames per short take. RMS of horizontal and vertical one-pixel luma differences was 24.86/35.88, 9.37/12.71, 25.57/37.63 and 9.63/12.85 in capture order. Texture looked softer at 60p. Sharpening, noise, focus, camera movement and scene variation can affect this metric. This is neither MTF nor a codec-only comparison. The initial luma mean declined by 4.32–5.29 codes within 100 ms. Leave a short lead-in. Preserve excursions above 940 before grading. The third take converted to a ProRes 4444 XQ Astra Log editing copy, with zero timestamp error over 182 frames.

Older stock Huawei, Wave C and Wave D files were reviewed separately. Wave D direct HLG also had regular cadence in short clips. There was no matched comparison against untouched upstream or a signed Unified R1 recording, no new audio test, no sustained multi-minute validation, and no proof of effective sensor depth, absolute dynamic range, lens matching or color accuracy. The Lab stays isolated from daily capture. Never infer quality from the file label alone.
