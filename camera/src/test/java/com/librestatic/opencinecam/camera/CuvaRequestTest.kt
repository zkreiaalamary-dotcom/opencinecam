/* SPDX-License-Identifier: Apache-2.0 */
package com.librestatic.opencinecam.camera

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CuvaRequestTest {
    @Test fun failClosedForMissingUnsupportedOrDisabledVendorValues() {
        for (value in listOf(null, 1, intArrayOf(), byteArrayOf(0), byteArrayOf(1, 0), intArrayOf(2))) {
            assertFalse(cuvaRequestEnabled(value))
        }
        assertTrue(cuvaRequestEnabled(byteArrayOf(1)))
        assertTrue(cuvaRequestEnabled(intArrayOf(1)))
    }
}
