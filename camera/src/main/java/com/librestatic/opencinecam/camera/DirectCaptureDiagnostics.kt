/* SPDX-License-Identifier: Apache-2.0 */
package com.librestatic.opencinecam.camera

import java.nio.ByteBuffer
import kotlin.math.sqrt

/**
 * Output timestamps in codec dequeue order, before rebasing or clamping. Equal PTS are not
 * necessarily repeated pictures, and reordered pictures can produce backwards PTS. The SPS
 * describes the bitstream, never how many distinct signal levels survived the ISP.
 */
data class DirectCaptureReport(
    val codedLumaBits: Int?,
    val codedChromaBits: Int?,
    val videoBytes: Long,
    val keyFrames: Long,
    val ptsIntervals: Long,
    val equalPts: Long,
    val backwardsPts: Long,
    val shortIntervals: Long,
    val longIntervals: Long,
    val rmsPeriodErrorUs: Double?,
)

/** One allocation per take, no per-frame history or I/O. */
internal class DirectCaptureDiagnostics(fps: Int) {
    private val periodUs = 1_000_000.0 / fps.also { require(it > 0) }
    private var depths: Pair<Int, Int>? = null
    private var videoBytes = 0L
    private var keyFrames = 0L
    private var previous = 0L
    private var frames = 0L
    private var equal = 0L
    private var backwards = 0L
    private var short = 0L
    private var long = 0L
    private var sumSquaredError = 0.0

    fun readConfig(csd: ByteArray) {
        depths = runCatching { HevcVuiTransfer.codedDepths(csd) }.getOrNull()
    }

    fun onPicture(ptsUs: Long, size: Int, key: Boolean) {
        videoBytes += size
        if (key) keyFrames++
        if (frames > 0) {
            val delta = ptsUs.toDouble() - previous.toDouble()
            val error = delta - periodUs
            sumSquaredError += error * error
            when {
                delta == 0.0 -> equal++
                delta < 0.0 -> backwards++
                delta < periodUs * 0.5 -> short++
                delta > periodUs * 1.5 -> long++
            }
        }
        previous = ptsUs
        frames++
    }

    fun report() = DirectCaptureReport(
        depths?.first, depths?.second, videoBytes, keyFrames, (frames - 1).coerceAtLeast(0),
        equal, backwards, short, long, if (frames > 1) sqrt(sumSquaredError / (frames - 1)) else null,
    )
}

/**
 * Check the prefix of an Annex B keyframe without copying the encoded picture to the heap.
 * Stop at the first slice, just as HevcVuiTransfer.nalUnits does. Absolute reads keep the
 * codec buffer's position/limit intact for MediaMuxer.
 */
internal fun hasInBandSps(sample: ByteBuffer): Boolean {
    var zeros = 0
    var pos = sample.position()
    while (pos < sample.limit() - 1) {
        val b = sample.get(pos++).toInt() and 255
        if (b == 1 && zeros >= 2) {
            val type = (sample.get(pos).toInt() ushr 1) and 63
            if (type == 33) return true
            if (type < 32) return false
        }
        zeros = if (b == 0) zeros + 1 else 0
    }
    return false
}
