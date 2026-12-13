/* SPDX-License-Identifier: Apache-2.0 */
package com.librestatic.opencinecam.capture

import com.librestatic.opencinecam.camera.HdrVideoFormat
import com.librestatic.opencinecam.camera.OpenCineLogSourcePath
import com.librestatic.opencinecam.camera.RecordingWhiteBalancePolicy
import com.librestatic.opencinecam.settings.CameraSettings
import org.junit.Assert.*
import org.junit.Test

class PuraMasterTest {
    @Test fun noUpsampledOrConstrainedModes() {
        val hlg = OpenCineLogSourcePath.HLG10_BT2020
        for (rate in listOf(30, 60)) assertTrue(supportsMaster(3840, 2160, rate, true, false, hlg))
        assertFalse(supportsMaster(3840, 2160, 30, false, false, hlg))
        assertFalse(supportsMaster(3840, 2160, 30, true, false, OpenCineLogSourcePath.SDR_BT709_ISP))
        assertFalse(supportsMaster(3840, 2160, 60, true, true, hlg))
        assertFalse(supportsMaster(1920, 1080, 30, true, false, hlg))
        assertFalse(supportsMaster(3840, 2160, 120, true, false, hlg))
    }

    @Test fun explicitMasterProtectsRoutePreservingAudioAndManualControls() {
        val original = CameraSettings(audioEnabled = false, lensCorrectionVideo = true, videoOffSpeed = true)
        val next = original.forPuraMaster(30, true)
        assertEquals(original.exposure, next.exposure)
        assertEquals(original.whiteBalance, next.whiteBalance)
        assertFalse(next.audioEnabled)
        assertEquals(RecordingWhiteBalancePolicy.LOCK_ON_RECORD, next.recordingWhiteBalance)
        assertTrue(next.acceptsMaster(30))
        assertFalse(next.acceptsMaster(60))
        assertFalse(next.copy(lensCorrectionVideo = true).acceptsMaster(30))
        assertFalse(next.copy(hdrVideoFormat = HdrVideoFormat.HDR10).acceptsMaster(30))
        assertEquals(original.recordingWhiteBalance, original.forPuraMaster(60, false).recordingWhiteBalance)
    }
}
