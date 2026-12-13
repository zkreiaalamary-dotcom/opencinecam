/* SPDX-License-Identifier: Apache-2.0 */
package com.librestatic.opencinecam.driver

import android.graphics.Bitmap
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.captureToImage
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.printToString
import androidx.compose.ui.unit.dp
import com.librestatic.opencinecam.CaptureMode
import com.librestatic.opencinecam.capture.CaptureModeChoice
import com.librestatic.opencinecam.capture.CaptureModeContent
import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], qualifiers = "w360dp-h740dp-port-xxhdpi")
class PuraUiTest {
    @get:Rule val ui = createComposeRule()

    @Test fun english() = verify("en")

    @Config(qualifiers = "ar-rSA-w360dp-h740dp-port-xxhdpi")
    @Test fun arabic() = verify("ar")

    private fun verify(language: String) {
        var chosen = 0
        ui.setContent {
            DriverTheme(forceDark = true) {
                CaptureModeContent(
                    listOf(CaptureMode.HLG, CaptureMode.LOG, CaptureMode.VIDEO, CaptureMode.PHOTO).map {
                        CaptureModeChoice(it, it.name, null, Color.White, true, it == CaptureMode.HLG)
                    },
                    recording = false, onSelect = { chosen = -1 }, onClose = null,
                    modifier = Modifier.fillMaxWidth().padding(12.dp), masterRates = listOf(30, 60),
                    masterLock = true, onMaster = { chosen = it },
                )
            }
        }
        ui.onNodeWithTag("pura-master-30").assertIsDisplayed().performClick()
        assertEquals(30, chosen)
        ui.onNodeWithTag("pura-master-60").assertIsDisplayed().performClick()
        assertEquals(60, chosen)
        val folder = File("build/pura-ui").apply { mkdirs() }
        val root = ui.onRoot()
        File(folder, "master-$language.txt").writeText(root.printToString())
        File(folder, "master-$language.png").outputStream().use {
            root.captureToImage().asAndroidBitmap().compress(Bitmap.CompressFormat.PNG, 100, it)
        }
        ui.onNodeWithTag("capture-mode-hlg").performClick()
        assertEquals(-1, chosen)
    }
}
