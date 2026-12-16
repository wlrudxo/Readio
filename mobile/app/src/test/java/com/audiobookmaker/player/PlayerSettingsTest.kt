package com.audiobookmaker.player

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36])
class PlayerSettingsTest {
    private val resources get() = ApplicationProvider.getApplicationContext<Context>().resources
    private fun preferences() = ApplicationProvider.getApplicationContext<Context>()
        .getSharedPreferences("fixture-${java.util.UUID.randomUUID()}", Context.MODE_PRIVATE)

    @Test fun `skip time text size and layout persist together and reject invalid values before writes`() = runBlocking {
        val prefs = preferences()
        val settings = PlayerSettings(resources, prefs)
        assertEquals(15, settings.seekSeconds.value)
        settings.saveAll(10, 28, ReaderLayoutSettings(0, 8))
        val saved = PlayerSettings(resources, prefs)
        assertEquals(10, saved.seekSeconds.value)
        assertEquals(28, saved.textSize.value)
        assertEquals(ReaderLayoutSettings(0, 8), saved.readerLayout.value)
        val invalid = listOf(
            Triple(0, 20, ReaderLayoutSettings()), Triple(121, 20, ReaderLayoutSettings()), Triple(15, 31, ReaderLayoutSettings()))
        for ((seek, size, layout) in invalid) {
            assertTrue(runCatching { settings.saveAll(seek, size, layout) }.isFailure)
            assertEquals(10, PlayerSettings(resources, prefs).seekSeconds.value)
            assertEquals(28, PlayerSettings(resources, prefs).textSize.value)
        }
        for (layout in listOf(-1 to 8, 49 to 8, 0 to -1, 0 to 49)) {
            assertTrue(runCatching { settings.saveAll(10, 20, ReaderLayoutSettings(layout.first, layout.second)) }.isFailure)
            assertEquals(ReaderLayoutSettings(0, 8), PlayerSettings(resources, prefs).readerLayout.value)
        }
        settings.saveAll(30, 28, ReaderLayoutSettings(48, 0))
        assertEquals(ReaderLayoutSettings(48, 0), PlayerSettings(resources, prefs).readerLayout.value)
        assertEquals(30, PlayerSettings(resources, prefs).seekSeconds.value)
    }

    @Test fun `each font persists with layout`() = runBlocking {
        val prefs = preferences()
        val settings = PlayerSettings(resources, prefs)
        for (font in ReaderFont.entries) {
            val layout = ReaderLayoutSettings(4, 8, font)
            settings.saveAll(10, 21, layout)
            assertEquals(layout, PlayerSettings(resources, prefs).readerLayout.value)
        }
    }

    @Test fun `sleep deadline continues without playback across reconstruction and expires once`() {
        val prefs = preferences()
        var elapsed = 1000L
        val timer = SleepTimer(resources, prefs, { elapsed }, { 1 })
        timer.start(900_000)
        elapsed += 150_000
        assertEquals(750_000L, timer.remainingMs())
        val recreated = SleepTimer(resources, prefs, { elapsed }, { 1 })
        assertEquals(750_000L, recreated.remainingMs())
        elapsed += 750_000
        assertTrue(recreated.consumeExpired())
        assertFalse(recreated.consumeExpired())
        assertNull(timer.remainingMs())
    }

    @Test fun `sleep replacement cancellation invalid duration and reboot are explicit`() {
        val prefs = preferences()
        var elapsed = 10_000L
        var boot = 1
        val timer = SleepTimer(resources, prefs, { elapsed }, { boot })
        timer.start(60_000)
        elapsed += 30_000
        timer.start(120_000)
        assertEquals(120_000L, timer.remainingMs())
        assertTrue(runCatching { timer.start(0) }.isFailure)
        assertEquals(120_000L, timer.remainingMs())
        timer.cancel()
        assertNull(timer.remainingMs())
        // The length stays for a shake to restart it after the timer ended.
        assertEquals(120_000L, SleepTimer(resources, prefs, { elapsed }, { boot }).lastDurationMs())
        timer.start(60_000)
        boot += 1
        elapsed = 0
        assertNull(timer.remainingMs())
        assertFalse(prefs.contains("deadline"))
    }
}
