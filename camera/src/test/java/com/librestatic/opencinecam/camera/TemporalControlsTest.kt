/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 OpenCineCam contributors */

package com.librestatic.opencinecam.camera

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TemporalControlsTest {
    private val window = RecordingBalanceWindow().apply { begin(0L) }
    private val controls = TemporalControlAudit()

    private fun matches(
        ms: Long,
        red: Double = 0.0,
        blue: Double = 0.0,
        exposure: Double = 0.0,
        lens: String? = "main",
        valid: Boolean = true,
        timestamp: Long? = ms * 1_000_000L,
    ) = window.ready(ms, timestamp, lens, valid, red, blue, exposure)

    private fun frame(
        ms: Long,
        ev: Double,
        red: Double = 0.0,
        blue: Double = 0.0,
        focus: Double = 0.0,
        lens: String? = "main",
    ) = controls.observe(ms * 1_000_000L, lens, ev, red, blue, focus)

    @Test fun focusLocksUseRealPositionsOnly() {
        assertEquals(0f, reportedFocusPosition(0f, 6f))
        assertEquals(6f, reportedFocusPosition(6f, 6f))
        assertEquals(2f, reportedFocusPosition(2f, null))
        for (position in listOf(null, Float.NaN, Float.POSITIVE_INFINITY, -0.01f, 6.1f)) {
            assertNull(reportedFocusPosition(position, 6f))
        }
    }

    @Test fun irisRequiresSuccessfulFramesFromTheCorrectPhase() {
        val gate = DirectIrisWarmup(0L)
        repeat(6) { assertEquals(DirectIrisWarmup.Step.WAIT, gate.observe(40L * it, false, true)) }
        repeat(4) { assertEquals(DirectIrisWarmup.Step.WAIT, gate.observe(250L + it, false, false)) }
        assertEquals(DirectIrisWarmup.Step.SET_TARGET, gate.observe(260L, false, true))
        repeat(8) { assertEquals(DirectIrisWarmup.Step.WAIT, gate.observe(260L + 30L * it, false, true)) }
        repeat(5) { assertEquals(DirectIrisWarmup.Step.WAIT, gate.observe(500L + 30L * it, true, true)) }
        assertEquals(DirectIrisWarmup.Step.WAIT, gate.observe(650L, true, false))
        assertEquals(DirectIrisWarmup.Step.ARM, gate.observe(680L, true, true))
        assertEquals(DirectIrisWarmup.Step.WAIT, gate.observe(710L, true, true))
        assertEquals(DirectIrisWarmup.Step.WAIT, gate.observe(3500L, false, false))
    }

    @Test fun highFrameRateStillRespectsMechanicalSettlingTime() {
        val gate = DirectIrisWarmup(10L)
        repeat(18) { assertEquals(DirectIrisWarmup.Step.WAIT, gate.observe(10L + 10L * it, false, true)) }
        assertEquals(DirectIrisWarmup.Step.WAIT, gate.observe(239L, false, true))
        assertEquals(DirectIrisWarmup.Step.SET_TARGET, gate.observe(240L, false, true))
        repeat(14) { assertEquals(DirectIrisWarmup.Step.WAIT, gate.observe(250L + 10L * it, true, true)) }
        assertEquals(DirectIrisWarmup.Step.WAIT, gate.observe(419L, true, true))
        assertEquals(DirectIrisWarmup.Step.ARM, gate.observe(420L, true, true))
    }

    @Test fun silentHalExpiresOnceAndLateFramesDoNotArm() {
        val gate = DirectIrisWarmup(100L)
        assertEquals(DirectIrisWarmup.Step.WAIT, gate.observe(3099L, false, false))
        assertEquals(DirectIrisWarmup.Step.TIMEOUT, gate.observe(3100L, false, false))
        repeat(20) { assertEquals(DirectIrisWarmup.Step.WAIT, gate.observe(3200L + it, false, true)) }
        val cancelled = DirectIrisWarmup(0L)
        cancelled.cancel()
        assertEquals(DirectIrisWarmup.Step.WAIT, cancelled.observe(4000L, true, true))
    }

    @Test fun channelRatiosRejectCommonGainAndInvalidReadback() {
        assertEquals(1.0, channelStops(2f, 0.9f, 1.1f), 0.000001)
        assertEquals(1.0, channelStops(3f, 1.5f, 1.5f), 0.000001)
        assertTrue(channelStops(null, 1f, 1f).isNaN())
        assertTrue(channelStops(1f, 0f, 1f).isNaN())
    }

    @Test fun effectiveExposureAccountsForShutterIsoBoostAndAperture() {
        val base = exposureStops(1_000_000L, 200, null, 2f)
        assertEquals(base, exposureStops(2_000_000L, 100, 100, 2f), 1e-6)
        assertEquals(base, exposureStops(1_000_000L, 100, 200, 2f), 1e-6)
        assertEquals(base - 2.0, exposureStops(1_000_000L, 200, 100, 4f), 1e-6)
        assertTrue(exposureStops(-1L, 200, null, null).isNaN())
        assertTrue(exposureStops(1L, null, null, null).isNaN())
    }

    @Test fun oneConvergedSampleOrDuplicatesCannotTriggerLock() {
        assertFalse(matches(10))
        assertFalse(matches(30))
        assertFalse(matches(70, timestamp = 30_000_000L))
        assertFalse(matches(75, timestamp = 22_000_000L))
        assertFalse(matches(80, timestamp = 50_000_000L))
        assertTrue(matches(85))
    }

    @Test fun settlingWindowIsTimeBasedAtBoth30And60Fps() {
        assertFalse(matches(1))
        assertFalse(matches(34, red = 0.01, blue = -0.02))
        assertTrue(matches(68, exposure = 0.12))
        window.begin(100)
        assertFalse(matches(101))
        assertFalse(matches(118))
        assertFalse(matches(135))
        assertTrue(matches(151))
    }

    @Test fun exposureGainAndCumulativeColourChangesRestartPreRoll() {
        assertFalse(matches(1))
        assertFalse(matches(35))
        assertFalse(matches(69, exposure = 0.5))
        assertFalse(matches(103, exposure = 0.5, red = 0.02))
        assertFalse(matches(137, exposure = 0.5, red = 0.04))
        assertFalse(matches(171, exposure = 0.5, red = 0.04))
        assertFalse(matches(205, exposure = 0.5, red = 0.04, blue = 0.15))
        assertFalse(matches(239, exposure = 0.5, red = 0.04, blue = 0.15))
        assertTrue(matches(273, exposure = 0.5, red = 0.04, blue = 0.15))
    }

    @Test fun aLensChangeGapOrSearchingResultCannotCompletePriorRun() {
        assertFalse(matches(1))
        assertFalse(matches(35))
        assertFalse(matches(70, lens = "tele"))
        assertFalse(matches(105, lens = "tele"))
        assertFalse(matches(140, lens = "tele", valid = false))
        assertFalse(matches(175, lens = "tele"))
        assertFalse(matches(210, lens = "tele"))
        assertFalse(matches(500, lens = "tele"))
        assertFalse(matches(535, lens = "tele"))
        assertTrue(matches(570, lens = "tele"))
    }

    @Test fun optionalGainAndExposureMetadataMayBeMissing() {
        for (ms in listOf(10L, 45L, 80L)) {
            assertEquals(ms == 80L, matches(ms, Double.NaN, Double.NaN, Double.NaN, null))
        }
    }

    @Test fun limitedSettlingBudgetDoesNotBypassWbConfirmation() {
        assertFalse(matches(600))
        assertFalse(matches(635, red = 1.0))
        assertFalse(matches(670, red = 2.0))
        assertTrue(matches(705, red = 3.0))
        assertFalse(matches(740, valid = false))
        assertFalse(matches(775, timestamp = null))
        assertFalse(matches(810))
        assertFalse(matches(845))
        assertTrue(matches(880))
    }

    @Test fun monotonicRampsNoiseAndIsolatedStepsAreQuiet() {
        for (i in 1..100) {
            val jitter = if (i % 2 == 0) 0.01 else -0.01
            assertEquals(0, frame(i * 20L, i * 0.03 + jitter, jitter, i * 0.04, i * 0.08))
        }
        assertEquals(0, frame(2040, 0.0, 1.0, 1.0, 1.0))
        assertEquals(0, frame(2080, 0.0, 1.0, 1.0, 1.0))
    }

    @Test fun repeatedReversalsRaiseEachWarningOnceUntilReset() {
        repeat(2) {
            for (i in 1..12) {
                val x = (i % 2).toDouble()
                val flags = frame(33L * i, x * 0.22, x * 0.08, 0.0, x * 0.4)
                assertEquals(if (i == 5) 7 else 0, flags)
            }
            controls.reset()
        }
    }

    @Test fun blueOnlyDriftDoesNotAccuseFocusOrExposure() {
        for (i in 1..5) {
            val flags = frame(i * 30L, Double.NaN, 0.0, (i % 2) * 0.1, Double.NaN)
            assertEquals(if (i == 5) TemporalControlAudit.COLOR else 0, flags)
        }
    }

    @Test fun aLensSwitchInvalidSampleOrDiscontinuityBreaksTheRun() {
        for (i in 1..4) assertEquals(0, frame(30L * i, (i % 2).toDouble()))
        for (i in 5..8) assertEquals(0, frame(30L * i, (i % 2).toDouble(), lens = "tele"))
        assertEquals(0, frame(270, Double.NaN, lens = "tele"))
        for (i in 10..13) assertEquals(0, frame(30L * i, (i % 2).toDouble(), lens = "tele"))
        for (i in 22..25) assertEquals(0, frame(30L * i, (i % 2).toDouble(), lens = "tele"))
        for (i in 2..5) assertEquals(0, frame(30L * i, (i % 2).toDouble(), lens = "tele"))
    }

    @Test fun separatedSceneChangesCannotAccumulateAcrossAWholeTake() {
        for (i in 1..120) {
            assertEquals(0, frame(i * 100L, ((i / 10) % 2).toDouble()))
        }
    }
}
