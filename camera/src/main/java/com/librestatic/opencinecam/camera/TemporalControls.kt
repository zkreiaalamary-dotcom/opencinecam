/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 OpenCineCam contributors */

package com.librestatic.opencinecam.camera

import kotlin.math.abs
import kotlin.math.log2

/** Zero is a real infinity reading. Missing or malformed readback must never command infinity. */
internal fun reportedFocusPosition(value: Float?, maximum: Float?): Float? =
    value?.takeIf { it.isFinite() && it >= 0f && (maximum == null || it <= maximum) }

/**
 * Retain the two phase minima measured on the Pura 80 Pro (Wave D, milestone 2).
 * Only completed requests from the current phase advance it. An old preview callback
 * may arrive after the new target request has been submitted.
 */
internal class DirectIrisWarmup(private val startMs: Long) {
    enum class Step { WAIT, SET_TARGET, ARM, TIMEOUT }

    private var phaseStartMs = startMs
    private var target = false
    private var finished = false
    private var completed = 0

    fun observe(nowMs: Long, targetRequest: Boolean, success: Boolean): Step {
        if (finished) return Step.WAIT
        if (nowMs < startMs || nowMs - startMs >= TIMEOUT_MS) {
            finished = true
            return Step.TIMEOUT
        }
        if (targetRequest != target || !success) return Step.WAIT
        completed++
        val elapsed = nowMs - phaseStartMs
        if (!target && completed >= 7 && elapsed >= 230L) {
            phaseStartMs = nowMs
            target = true
            completed = 0
            return Step.SET_TARGET
        }
        if (target && completed >= 6 && elapsed >= 180L) {
            finished = true
            return Step.ARM
        }
        return Step.WAIT
    }

    fun cancel() {
        finished = true
    }

    companion object {
        const val TIMEOUT_MS = 3_000L
    }
}

/** Metadata proxies, not calibrated light levels. A common WB gain change cancels in the ratios. */
internal fun channelStops(channel: Float?, greenEven: Float?, greenOdd: Float?): Double {
    if (channel == null || greenEven == null || greenOdd == null ||
        channel <= 0f || greenEven <= 0f || greenOdd <= 0f) return Double.NaN
    return log2(2.0 * channel / (greenEven.toDouble() + greenOdd))
}

internal fun exposureStops(timeNs: Long?, iso: Int?, boost: Int?, aperture: Float?): Double {
    if (timeNs == null || timeNs <= 0L || iso == null || iso <= 0) return Double.NaN
    val gain = boost?.takeIf { it > 0 } ?: 100
    val f = aperture?.takeIf { it.isFinite() && it > 0f }?.toDouble() ?: 1.0
    return log2(timeNs.toDouble() * iso * gain / (f * f))
}

/**
 * Short pre-roll for an operator-requested WB lock. One CONVERGED result can be in the middle
 * of a lamp or lens transition. Wait for several matching results on a single lens and bound
 * *extra* settling time for deliberately moving scenes. A missing optional measurement never
 * invents a reading or blocks a device. The downstream gate still requires HAL confirmation.
 */
internal class RecordingBalanceWindow {
    private var startedAtMs = 0L
    private var firstNs = 0L
    private var previousNs = 0L
    private var samples = 0
    private var lens: String? = null
    private var red = Double.NaN
    private var blue = Double.NaN
    private var exposure = Double.NaN

    fun begin(nowMs: Long) {
        startedAtMs = nowMs
        samples = 0
    }

    fun ready(
        nowMs: Long,
        timestampNs: Long?,
        lensId: String?,
        matches: Boolean,
        redStops: Double,
        blueStops: Double,
        exposureStops: Double,
    ): Boolean {
        if (!matches || timestampNs == null || timestampNs <= 0L || nowMs < startedAtMs) {
            samples = 0
            return false
        }
        if (samples > 0 && timestampNs <= previousNs) return false
        val checkMotion = nowMs - startedAtMs < EXTRA_SETTLE_LIMIT_MS
        if (samples == 0 || lensId != lens || timestampNs - previousNs > FRAME_GAP_NS ||
            (checkMotion && (moved(red, redStops, WHITE_BAND) || moved(blue, blueStops, WHITE_BAND) ||
                moved(exposure, exposureStops, EXPOSURE_BAND)))) {
            lens = lensId
            firstNs = timestampNs
            samples = 0
            red = redStops
            blue = blueStops
            exposure = exposureStops
        }
        previousNs = timestampNs
        samples++
        return samples >= 3 && timestampNs - firstNs >= MIN_SPAN_NS
    }

    private fun moved(from: Double, to: Double, limit: Double) =
        from.isFinite() && to.isFinite() && abs(to - from) > limit

    private companion object {
        // Heuristics, not claims of sensor accuracy. Approximately 2% gain and 1/8 stop motion.
        const val WHITE_BAND = 0.03
        const val EXPOSURE_BAND = 0.125
        const val MIN_SPAN_NS = 50_000_000L
        const val EXTRA_SETTLE_LIMIT_MS = 650L
        const val FRAME_GAP_NS = 250_000_000L
    }
}

/**
 * Hysteresis on alternating excursions rejects small quantization jitter and monotonic scene
 * changes. These are warnings about the *reported controls*; they do not prove image flicker.
 * A missing sample, clock reset, long gap or different lens breaks a run. No images are retained.
 */
internal class TemporalControlAudit {
    private val exposure = Reversals(0.20)
    private val red = Reversals(0.06)
    private val blue = Reversals(0.06)
    private val focus = Reversals(0.30)
    private var previousNs = 0L
    private var lens: String? = null
    private var sent = 0

    fun reset() {
        previousNs = 0L
        sent = 0
        clearSignals()
    }

    private fun clearSignals() {
        exposure.clear()
        red.clear()
        blue.clear()
        focus.clear()
    }

    /** Returns only newly detected kinds, at most one warning of each kind per take. */
    fun observe(
        timestampNs: Long?,
        lensId: String?,
        exposureStops: Double,
        redStops: Double,
        blueStops: Double,
        focusPosition: Double,
    ): Int {
        if (timestampNs == null || timestampNs <= 0L) {
            clearSignals()
            return 0
        }
        if (lens != lensId || timestampNs <= previousNs || timestampNs - previousNs > 250_000_000L) clearSignals()
        lens = lensId
        previousNs = timestampNs
        var flags = 0
        if (exposure.update(timestampNs, exposureStops)) flags = flags or EXPOSURE
        if (red.update(timestampNs, redStops) or blue.update(timestampNs, blueStops)) flags = flags or COLOR
        if (focus.update(timestampNs, focusPosition)) flags = flags or FOCUS
        val fresh = flags and sent.inv()
        sent = sent or flags
        return fresh
    }

    private class Reversals(private val threshold: Double) {
        private var extreme = Double.NaN
        private var direction = 0
        private var newest = 0L
        private var second = 0L
        private var third = 0L

        fun clear() {
            extreme = Double.NaN
            direction = 0
            newest = 0L
            second = 0L
            third = 0L
        }

        fun update(timestampNs: Long, value: Double): Boolean {
            if (!value.isFinite()) {
                clear()
                return false
            }
            if (!extreme.isFinite()) {
                extreme = value
                return false
            }
            val delta = value - extreme
            if (direction * delta > 0.0) {
                extreme = value
                return false
            }
            if (abs(delta) < threshold) return false
            direction = if (delta > 0.0) 1 else -1
            extreme = value
            // Four large alternating legs (three reversals) within the rolling time horizon.
            val repeated = third > 0L && timestampNs - third <= 1_500_000_000L
            third = second
            second = newest
            newest = timestampNs
            return repeated
        }
    }

    companion object {
        const val EXPOSURE = 1
        const val COLOR = 2
        const val FOCUS = 4
    }
}
