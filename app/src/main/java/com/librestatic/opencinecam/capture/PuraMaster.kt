/* SPDX-License-Identifier: Apache-2.0 */
package com.librestatic.opencinecam.capture

import com.librestatic.opencinecam.CameraUiState
import com.librestatic.opencinecam.CaptureMode
import com.librestatic.opencinecam.camera.AnamorphicOutputMode
import com.librestatic.opencinecam.camera.AnamorphicSqueeze
import com.librestatic.opencinecam.camera.Camera2LogProfile
import com.librestatic.opencinecam.camera.HdrVideoFormat
import com.librestatic.opencinecam.camera.OpenCineLogSourcePath
import com.librestatic.opencinecam.camera.RecordingGeometryMode
import com.librestatic.opencinecam.camera.RecordingWhiteBalancePolicy
import com.librestatic.opencinecam.settings.CameraSettings

/** A candidate is a requestable graph. It has not yet been accepted by the HAL or measured. */
internal fun supportsMaster(width: Int, height: Int, fps: Int, cuva: Boolean, constrained: Boolean,
    source: OpenCineLogSourcePath): Boolean =
    cuva && !constrained && source == OpenCineLogSourcePath.HLG10_BT2020 &&
        width == 3840 && height == 2160 && (fps == 30 || fps == 60)

internal fun Camera2LogProfile.isPuraMaster() =
    supportsMaster(size.width, size.height, fps, huaweiCuvaHdr, constrainedHighSpeed, sourcePath)

/** Keep aperture, focus, exposure, user audio preferences and any manual WB. The bitrate
 * setting is a 30p reference. An 80 Mbps reference requests 160 Mbps at 60p before codec caps. */
internal fun CameraSettings.forPuraMaster(rate: Int, hasAwbLock: Boolean): CameraSettings {
    require(rate == 30 || rate == 60)
    return copy(
        logWidth = 3840, logHeight = 2160, logFps = rate, puraMasterFps = rate,
        hdrVideoFormat = HdrVideoFormat.HLG, recordingGeometryMode = RecordingGeometryMode.NATIVE_RASTER,
        anamorphicSqueeze = AnamorphicSqueeze.NONE, anamorphicOutputMode = AnamorphicOutputMode.SQUEEZED,
        lensCorrectionVideo = false, smoothLensSwitch = false, videoOffSpeed = false,
        imageProcessing = imageProcessing.copy(huaweiSmoothColor = false),
        videoBitrateMbps = 80, fpsLock = true,
        recordingWhiteBalance = if (hasAwbLock) RecordingWhiteBalancePolicy.LOCK_ON_RECORD else recordingWhiteBalance,
    )
}

internal fun CameraSettings.acceptsMaster(target: Int): Boolean =
    puraMasterFps == target && (target == 30 || target == 60) && !lensCorrectionVideo &&
        hdrVideoFormat == HdrVideoFormat.HLG && recordingGeometryMode == RecordingGeometryMode.NATIVE_RASTER &&
        anamorphicSqueeze == AnamorphicSqueeze.NONE && !videoOffSpeed

internal fun masterReady(state: CameraUiState, settings: CameraSettings): Boolean =
    state.selectedMode == CaptureMode.HLG && settings.acceptsMaster(state.targetFps) &&
        state.activeLogProfile?.let { it.fps == state.targetFps && it.isPuraMaster() } == true
