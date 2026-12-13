/* SPDX-License-Identifier: Apache-2.0 */
package com.librestatic.opencinecam.camera

import java.nio.ByteBuffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class DirectCaptureDiagnosticsTest {
    @Test fun rawPtsAreNotHiddenByLaterClamping() {
        val stats = DirectCaptureDiagnostics(30)
        listOf(0L, 33333L, 33333L, 33200L, 43200L, 109866L).forEachIndexed { i, pts ->
            stats.onPicture(pts, 200, i == 0)
        }
        val result = stats.report()
        assertEquals(5L, result.ptsIntervals)
        assertEquals(1L, result.equalPts)
        assertEquals(1L, result.backwardsPts)
        assertEquals(1L, result.shortIntervals)
        assertEquals(1L, result.longIntervals)
        assertEquals(1L, result.keyFrames)
        assertEquals(1200L, result.videoBytes)
        assertTrue(requireNotNull(result.rmsPeriodErrorUs) > 20000)
    }

    @Test fun regularSixtyFpsHasSubMicrosecondRoundingError() {
        val stats = DirectCaptureDiagnostics(60)
        repeat(3601) { stats.onPicture(9_000_000_000L + it * 1_000_000L / 60, 512, it % 60 == 0) }
        val result = stats.report()
        assertEquals(3600L, result.ptsIntervals)
        assertEquals(61L, result.keyFrames)
        assertEquals(0L, result.longIntervals + result.shortIntervals + result.backwardsPts + result.equalPts)
        assertTrue(requireNotNull(result.rmsPeriodErrorUs) < 1.0)
    }

    @Test fun missingOrTruncatedConfigurationDoesNotBecomeTenBitEvidence() {
        val stats = DirectCaptureDiagnostics(24)
        stats.readConfig(byteArrayOf(0, 0, 1, 0x42, 1))
        stats.onPicture(0, 100, true)
        assertNull(stats.report().codedLumaBits)
        assertNull(stats.report().codedChromaBits)
        assertNull(stats.report().rmsPeriodErrorUs)
    }

    @Test fun keyframeInspectionRespectsCodecOffsetAndLeavesBufferUntouched() {
        val sample = ByteBuffer.allocateDirect(32)
        sample.put(byteArrayOf(0, 0, 0, 1, 0x40, 1, 0, 0, 1, 0x42, 1, 0, 0, 0, 1, 0x26, 1))
        sample.flip()
        sample.position(1)
        assertTrue(hasInBandSps(sample))
        assertEquals(1, sample.position())
        assertEquals(17, sample.limit())
        sample.position(11)
        assertFalse(hasInBandSps(sample))
        sample.position(0)
        sample.limit(9)
        assertFalse(hasInBandSps(sample))
    }
}
