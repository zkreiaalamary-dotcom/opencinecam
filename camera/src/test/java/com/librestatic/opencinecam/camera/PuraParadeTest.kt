/* SPDX-License-Identifier: Apache-2.0 */
package com.librestatic.opencinecam.camera

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Test

class PuraParadeTest {
    @Test fun channelPositionAndLevelAreIndependent() {
        val result = analyzeMonitoringRgb(2, 1, byteArrayOf(-1, 0, 0, 0, -1, -128),
            MonitoringOptions(waveformEnabled = true), MonitoringSignalDomain.HLG10_BT2020_CODE)
        assertEquals(1, result.paradeCount(0, 0, 0))
        assertEquals(1, result.paradeCount(0, 16, 63))
        assertEquals(1, result.paradeCount(1, 16, 0))
        assertEquals(1, result.paradeCount(2, 16, 31))
        assertEquals(0, result.paradeCount(2, 16, 32))
    }

    @Test fun disabledWaveformDoesNotBuildParade() {
        val result = analyzeMonitoringRgb(1, 1, byteArrayOf(1, 2, 3),
            MonitoringOptions(waveformEnabled = false), MonitoringSignalDomain.SDR_BT709_CODE)
        assertFalse(result.hasParade)
    }
}
