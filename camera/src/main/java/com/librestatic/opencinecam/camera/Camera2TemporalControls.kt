/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 OpenCineCam contributors */

package com.librestatic.opencinecam.camera

import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CaptureFailure
import android.hardware.camera2.CaptureRequest
import android.hardware.camera2.CaptureResult
import android.hardware.camera2.TotalCaptureResult
import android.os.Build
import android.os.SystemClock

/** Preview only until both iris phases complete. A silent HAL must not strand the recorder. */
internal fun Camera2PreviewEngine.settleDirectIris(
    configured: CameraCaptureSession,
    builder: CaptureRequest.Builder,
    current: () -> Boolean,
    arm: () -> Unit,
    failed: (Throwable) -> Unit,
) {
    val gate = DirectIrisWarmup(SystemClock.elapsedRealtime())
    fun timeout() = failed(IllegalStateException("Camera did not deliver the required iris settling frames."))
    val watchdog = Runnable {
        cameraExecutor.execute {
            if (current() && gate.observe(SystemClock.elapsedRealtime(), false, false) == DirectIrisWarmup.Step.TIMEOUT) {
                timeout()
            }
        }
    }
    fun submit(target: Boolean) {
        val callback = object : CameraCaptureSession.CaptureCallback() {
            private fun advance(success: Boolean) {
                if (!current()) return
                try {
                    when (gate.observe(SystemClock.elapsedRealtime(), target, success)) {
                        DirectIrisWarmup.Step.WAIT -> Unit
                        DirectIrisWarmup.Step.SET_TARGET -> {
                            applyManualControls(builder, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_VIDEO)
                            submit(true)
                        }
                        DirectIrisWarmup.Step.ARM -> {
                            imageHandler.removeCallbacks(watchdog)
                            arm()
                        }
                        DirectIrisWarmup.Step.TIMEOUT -> {
                            imageHandler.removeCallbacks(watchdog)
                            timeout()
                        }
                    }
                } catch (failure: Throwable) {
                    imageHandler.removeCallbacks(watchdog)
                    gate.cancel()
                    failed(failure)
                }
            }

            override fun onCaptureCompleted(session: CameraCaptureSession, request: CaptureRequest, result: TotalCaptureResult) {
                advance(true)
            }

            override fun onCaptureFailed(session: CameraCaptureSession, request: CaptureRequest, failure: CaptureFailure) {
                advance(false)
            }
        }
        configured.setSingleRepeatingRequest(builder.build(), cameraExecutor, callback)
    }
    submit(false)
    if (!imageHandler.postDelayed(watchdog, DirectIrisWarmup.TIMEOUT_MS)) {
        gate.cancel()
        timeout()
    }
}

private fun TotalCaptureResult.exposureProxy(): Double = exposureStops(
    get(CaptureResult.SENSOR_EXPOSURE_TIME),
    get(CaptureResult.SENSOR_SENSITIVITY),
    get(CaptureResult.CONTROL_POST_RAW_SENSITIVITY_BOOST),
    get(CaptureResult.LENS_APERTURE),
)

/** Apply only during pre-roll. Confirming the lock itself stays on the original timestamp gate. */
internal fun Camera2PreviewEngine.recordingBalanceReady(
    nowMs: Long,
    result: TotalCaptureResult,
    matching: Boolean,
): Boolean {
    val lens = activeDescriptor?.lensLock?.physicalId ?: if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
        result.get(CaptureResult.LOGICAL_MULTI_CAMERA_ACTIVE_PHYSICAL_ID)
    } else null
    val gains = result.get(CaptureResult.COLOR_CORRECTION_GAINS)
    return recordingBalanceWindow.ready(
        nowMs, result.get(CaptureResult.SENSOR_TIMESTAMP), lens, matching,
        channelStops(gains?.red, gains?.greenEven, gains?.greenOdd),
        channelStops(gains?.blue, gains?.greenEven, gains?.greenOdd),
        result.exposureProxy(),
    )
}

/** Sensor-result only. Never modify live exposure, AF or WB to chase a metadata warning. */
internal fun Camera2PreviewEngine.observeTemporalControls(
    request: CaptureRequest,
    result: TotalCaptureResult,
    timestampNs: Long?,
    focusDistance: Float?,
) {
    if (!recording || timelapseTake || isHighSpeedSession()) {
        if (temporalAuditActive) {
            temporalAudit.reset()
            temporalAuditActive = false
        }
        return
    }
    temporalAuditActive = true
    runCatching {
        val gains = result.get(CaptureResult.COLOR_CORRECTION_GAINS)
        val continuous = request.get(CaptureRequest.CONTROL_AF_MODE) == CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_VIDEO
        val events = temporalAudit.observe(
            timestampNs, lastActiveLensReport?.second,
            if (request.get(CaptureRequest.CONTROL_AE_MODE) == CaptureRequest.CONTROL_AE_MODE_ON) {
                result.exposureProxy()
            } else Double.NaN,
            channelStops(gains?.red, gains?.greenEven, gains?.greenOdd),
            channelStops(gains?.blue, gains?.greenEven, gains?.greenOdd),
            if (continuous) focusDistance?.toDouble() ?: Double.NaN else Double.NaN,
        )
        if (events and TemporalControlAudit.EXPOSURE != 0) {
            listener?.onAuditWarning("Repeated reversals in automatic exposure metadata. Check for brightness pulses.")
        }
        if (events and TemporalControlAudit.COLOR != 0) {
            listener?.onAuditWarning("Repeated reversals in white balance gains. Check for colour shifts.")
        }
        if (events and TemporalControlAudit.FOCUS != 0) {
            listener?.onAuditWarning("Repeated reversals in continuous focus distance. Check for focus hunting.")
        }
    }.onFailure {
        // Malformed optional metadata cannot interrupt a take or bridge unrelated samples.
        temporalAudit.observe(null, null, Double.NaN, Double.NaN, Double.NaN, Double.NaN)
    }
}
