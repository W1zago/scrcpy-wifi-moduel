package com.scrcpywifi.tunnel

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AppUpdaterTest {
    @Test
    fun versionCompare() {
        assertTrue(AppUpdater.isNewer("1.3.0", "1.2.0"))
        assertTrue(AppUpdater.isNewer("v1.10", "1.9.9"))
        assertTrue(AppUpdater.isNewer("1.2.0", "0.1.0"))
        assertFalse(AppUpdater.isNewer("1.2.0", "1.2.0"))
        assertFalse(AppUpdater.isNewer("1.1.9", "1.2"))
        assertEquals(listOf(2, 0, 0), AppUpdater.versionParts("2"))
    }

    @Test
    fun parsesReleaseWithApk() {
        val json = """{"tag_name":"v1.3.0","html_url":"https://github.com/x/y/releases/tag/v1.3.0",
            "assets":[{"name":"scrcpy-wifi-module-win64.zip","browser_download_url":"https://a/w.zip","size":5},
                      {"name":"scrcpy-wifi-tunnel.apk","browser_download_url":"https://a/t.apk","size":1234}]}"""
        val r = AppUpdater.parseRelease(json)!!
        assertEquals("1.3.0", r.version)
        assertEquals("https://a/t.apk", r.apkUrl)
        assertEquals(1234L, r.size)
    }

    @Test
    fun releaseWithoutApkIsNull() {
        assertNull(AppUpdater.parseRelease("""{"tag_name":"v1.3.0","assets":[]}"""))
    }
}
