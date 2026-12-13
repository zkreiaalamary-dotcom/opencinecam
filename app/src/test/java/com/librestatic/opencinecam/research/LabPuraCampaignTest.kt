/* SPDX-License-Identifier: Apache-2.0 */
package com.librestatic.opencinecam.research

import com.librestatic.opencinecam.camera.HevcSpsInfo
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class LabPuraCampaignTest {
    private val campaign = LabPuraCampaign("0", mapOf(30 to null, 60 to null), true)
    private val base = requireNotNull(campaign.next(emptyList(), emptySet())).attempt
    private val sps = HevcSpsInfo(0, 1, 2, 153, 1, 3840, 2160, 3840, 2160, 10, 10, true, false, 9, 18, 9)
    private val pts = (0 until 180).map { it * 1_000_000L / 30 }

    private fun series(
        plan: LabPuraCampaign,
        decide: (LabCase) -> LabVerdict = { LabVerdict.OBSERVED },
    ): List<LabResult> {
        val history = mutableListOf<LabResult>()
        while (true) {
            val next = plan.next(history, emptySet()) ?: return history
            assertTrue(history.size < 10)
            assertTrue(history.none { it.attempt.key == next.attempt.key })
            if (next.parent != null) assertTrue(history.any { it.id == next.parent })
            history += LabResult(next.attempt, decide(next.attempt), LabStage.FILE, history.size.toString())
        }
    }

    @Test
    fun plansBothRatesAndOnlyExtendsScreenedMaster() {
        val cases = series(campaign).map { it.attempt }
        assertEquals(listOf(30, 60, 30, 60, 30, 60, 30, 60), cases.map { it.fps })
        assertEquals(listOf(6, 6, 6, 6, 30, 30, 300, 300), cases.map { it.windowSeconds() })
        assertEquals(listOf(40, 80, 80, 160, 80, 160, 80, 160), cases.map { it.scaledBps() / 1_000_000 })
        assertEquals(8, campaign.remaining(emptyList(), emptySet()))
        assertTrue(cases.all { it.isPuraDirect() })
    }

    @Test
    fun resumesAtNextDecisionAndFiltersUnlistedRatesAndCappedDuplicates() {
        val one = LabPuraCampaign("5", mapOf(60 to 80_000_000), false)
        val history = series(one)
        assertEquals(2, history.size)
        assertEquals(history[1].attempt, one.next(history.take(1), emptySet())?.attempt)
        assertNull(one.next(history, emptySet()))
        assertNull(one.next(emptyList(), setOf(history.first().attempt.key)))
        assertFalse(LabPuraCampaign("4", emptyMap(), true).supported)
        assertNull(LabPuraCampaign("4", mapOf(24 to null), true).next(emptyList(), emptySet()))
    }

    @Test
    fun dropsLoadOnlyOnTimingFailureAndNeverRepeatsAmbiguousRoute() {
        val runs = series(campaign) {
            when {
                it.fps == 60 -> LabVerdict.REVIEW
                it == base -> LabVerdict.MISMATCH
                it.longer -> LabVerdict.FAILED
                else -> LabVerdict.OBSERVED
            }
        }
        assertEquals(listOf(40, 80, 24, 24), runs.map { it.attempt.scaledBps() / 1_000_000 })
        assertTrue(runs.last().attempt.longer)
        assertEquals(30, runs.last().attempt.windowSeconds())
    }

    @Test
    fun sustainedTimingFailureDropsBackToScreenedControlBeforeAnySoak() {
        val runs = series(LabPuraCampaign("0", mapOf(30 to null), true)) {
            if (it.longer && it.referenceBps() == 80_000_000) LabVerdict.MISMATCH else LabVerdict.OBSERVED
        }
        assertEquals(listOf(40, 80, 80, 40, 40), runs.map { it.attempt.scaledBps() / 1_000_000 })
        assertEquals(listOf(6, 6, 30, 30, 300), runs.map { it.attempt.windowSeconds() })
    }

    private fun check(
        info: HevcSpsInfo? = sps,
        direct: Boolean = true,
        timestamps: List<Long> = pts,
        count: Long = timestamps.size.toLong(),
        limited: Boolean = true,
    ) = LabPuraCampaign.issue(base, labCadence(timestamps, 30), timestamps.size, info, direct, count, limited, true)

    @Test
    fun spsAndDirectEvidenceBothRequiredEvenWithCleanCadence() {
        assertNull(check())
        listOf(
            check(null), check(sps.copy(bitDepthLuma = 8)), check(sps.copy(bitDepthChroma = 8)),
            check(sps.copy(fullRange = true)), check(sps.copy(transferCharacteristics = 16)),
            check(sps.copy(matrixCoeffs = 1)), check(sps.copy(colourPrimaries = null)),
            check(direct = false), check(count = 181L), check(limited = false),
        ).forEach { assertEquals(LabVerdict.REVIEW, it?.first) }
    }

    @Test
    fun verifiesDurationPacingAndJitterInPresentationOrder() {
        assertNull(check(timestamps = pts.reversed()))
        assertEquals(LabVerdict.MISMATCH, check(timestamps = pts.take(90))?.first)
        assertEquals(LabVerdict.MISMATCH, check(timestamps = pts - pts[88])?.first)
        assertEquals(LabVerdict.MISMATCH, check(timestamps = pts + pts[76])?.first)
        assertEquals(LabVerdict.MISMATCH, check(timestamps = pts.mapIndexed { i, p -> p + i % 2 * 7_000L })?.first)
    }

    @Test
    fun stoppedWorkCanResumeButResolvedFailuresRemainResolved() {
        assertEquals(base, campaign.next(listOf(LabResult(base, LabVerdict.STOPPED, LabStage.CAMERA, "a")), emptySet())?.attempt)
        assertEquals(2, series(campaign) { LabVerdict.FAILED }.size)
    }
}
