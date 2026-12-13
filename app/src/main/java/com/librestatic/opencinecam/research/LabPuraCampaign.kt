/* SPDX-License-Identifier: Apache-2.0 */
package com.librestatic.opencinecam.research

import com.librestatic.opencinecam.camera.HevcSpsInfo
import com.librestatic.opencinecam.camera.RecordingDataRate

/** Deliberately separate from the historical sweep. No synthetic modes or guessed camera tuples. */
internal class LabPuraCampaign(
    camera: String,
    codecMaxByFps: Map<Int, Int?>,
    private val soak: Boolean,
) {
    private val arms = listOf(30, 60).filter { it in codecMaxByFps }.map { fps ->
        val maxBps = codecMaxByFps[fps]
        fun arm(mbps: Int) = LabCase(camera, LabPath.HLG, 3840, 2160, fps, variant = "cuva_${mbps}m")
        fun target(mbps: Int) = minOf(arm(mbps).scaledBps(), maxBps ?: Int.MAX_VALUE)
        // Raising a request above the same codec cap is not a second experiment.
        Arms(
            arm(40),
            arm(80).takeIf { target(80) > target(40) },
            arm(24).takeIf { target(24) < target(40) },
        )
    }

    private data class Arms(val baseline: LabCase, val high: LabCase?, val low: LabCase?)
    val supported get() = arms.isNotEmpty()

    fun next(history: List<LabResult>, skipped: Set<String>): LabDecision? {
        val resolved = history.filter { it.verdict != LabVerdict.STOPPED }.associateBy { it.attempt.key }
        fun pending(case: LabCase) = case.key !in skipped && case.key !in resolved
        fun observation(case: LabCase?) = case?.let { resolved[it.key] }?.takeIf { it.verdict == LabVerdict.OBSERVED }
        // Always run the short controls before a sustained test on either cadence.
        for (set in arms) {
            if (pending(set.baseline)) return LabDecision(
                set.baseline, null, "Direct CUVA control. Verify the recorded route, SPS, file timing and moving marker.",
            )
        }
        for (set in arms) {
            val base = resolved[set.baseline.key] ?: continue
            if (base.verdict == LabVerdict.OBSERVED && set.high != null && pending(set.high)) {
                return LabDecision(set.high, base.id, "Raise VBR target only. Compare detail, clipping and noise offline.")
            }
            // The direct inspector reserves file-stage MISMATCH for temporal misses.
            // A route, profile or decode ambiguity cannot be resolved by changing bitrate.
            if (base.verdict == LabVerdict.MISMATCH && base.stage == LabStage.FILE && set.low != null && pending(set.low)) {
                return LabDecision(set.low, base.id, "Lower target only to test sensitivity to encoder or storage load.")
            }
        }
        // Exercise the Master preset under load. No automatic promotion to a production default.
        // If its 30 s cadence fails, test the lower screened control before a soak.
        for (duration in if (soak) listOf(30, 300) else listOf(30)) {
            for (set in arms) {
                val candidate = observation(set.high)
                val failedSustain = candidate?.let { resolved[it.attempt.copy(longer = true).key] }
                val timingMiss = failedSustain?.verdict == LabVerdict.MISMATCH && failedSustain.stage == LabStage.FILE
                val control = candidate?.takeUnless { timingMiss } ?: observation(set.baseline) ?: observation(set.low) ?: continue
                val sustained = control.attempt.copy(longer = true)
                val parent = if (duration == 30) control else observation(sustained) ?: continue
                val test = if (duration == 30) sustained else sustained.copy(variant = sustained.variant + "_soak")
                if (pending(test)) return LabDecision(
                    test, parent.id, "Extend only duration to ${duration}s. Recheck gaps, frame count, heat and controls.",
                )
            }
        }
        return null
    }

    /** Conditional upper estimate assuming remaining control and repeat gates pass. */
    fun remaining(history: List<LabResult>, skipped: Set<String>): Int {
        val simulated = history.toMutableList()
        repeat(arms.size * 4 + 1) { index ->
            val choice = next(simulated, skipped) ?: return index
            simulated += LabResult(choice.attempt, LabVerdict.OBSERVED, LabStage.FILE, "estimate_$index")
        }
        return 0
    }

    companion object {
        const val QUICK = "pura-cuva-v1"
        const val SOAK = "pura-cuva-soak-v1"

        fun issue(
            case: LabCase,
            cadence: LabCadence,
            samples: Int,
            sps: HevcSpsInfo?,
            direct: Boolean,
            encodedFrames: Long?,
            limited: Boolean,
            signalOk: Boolean,
        ): Pair<LabVerdict, String>? {
            val review = when {
                !direct -> "Direct CUVA transport unconfirmed. Reject this clip as a direct reference."
                sps == null -> "Could not parse the HEVC SPS."
                !signalOk || !limited -> "Container does not confirm limited-range Main10 HLG."
                sps.profileIdc != 2 || sps.chromaFormatIdc != 1 || sps.bitDepthLuma != 10 || sps.bitDepthChroma != 10 ->
                    "Expected 10-bit 4:2:0 Main10 SPS."
                sps.displayWidth != case.width || sps.displayHeight != case.height -> "SPS raster mismatch."
                sps.fullRange != false || sps.colourPrimaries != 9 || sps.transferCharacteristics != 18 || sps.matrixCoeffs != 9 ->
                    "SPS does not confirm limited-range BT.2020 non-constant luminance HLG."
                cadence.samples != samples || encodedFrames != samples.toLong() -> "Incomplete timestamps or encoder/file sample mismatch."
                else -> null
            }
            if (review != null) return LabVerdict.REVIEW to review
            val temporal = when {
                cadence.spanUs < case.windowSeconds() * 1_000_000L - 500_000L -> "Incomplete requested window."
                cadence.repeatedPts > 0 || cadence.longIntervals > 0 -> "Repeated PTS or gap longer than 1.5 frame periods."
                cadence.fps == null || kotlin.math.abs(cadence.fps - case.fps) > case.fps * 0.005 -> "Mean cadence outside 0.5%."
                (cadence.p99Us ?: Long.MAX_VALUE) > 1_150_000L / case.fps -> "P99 frame interval above 1.15 periods."
                else -> null
            }
            return temporal?.let { LabVerdict.MISMATCH to it }
        }
    }
}

internal fun LabCase.isPuraDirect() = path == LabPath.HLG && variant.startsWith("cuva_")

internal fun LabCase.referenceBps(): Int {
    require(isPuraDirect())
    val mbps = variant.removePrefix("cuva_").substringBefore('m').toInt()
    require(mbps in setOf(24, 40, 80))
    return mbps * 1_000_000
}

internal fun LabCase.scaledBps() = RecordingDataRate.gpuVideoBps(referenceBps(), fps)

internal fun LabCase.windowSeconds(): Int = when {
    !longer -> 6
    variant.endsWith("_soak") -> 300
    else -> 30
}
