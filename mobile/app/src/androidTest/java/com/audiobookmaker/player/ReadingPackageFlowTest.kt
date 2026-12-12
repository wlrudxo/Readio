package com.audiobookmaker.player

import android.content.Context
import android.net.Uri
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.lifecycle.ViewModelProvider
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File

@RunWith(AndroidJUnit4::class)
class ReadingPackageFlowTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()

    @Test fun readingImportOpensReaderAndAudioUpdatePreservesReadingUid() = runBlocking<Unit> {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val library = (context as BooksApplication).library
        val vm = ViewModelProvider(compose.activity)[BooksViewModel::class.java]
        compose.waitUntil(15_000) { vm.connected.value }
        library.load()
        val id = "readio-reading-fixture"
        library.books.value.find { it.id == id }?.let { prior ->
            compose.runOnIdle { vm.delete(prior) }
            compose.waitUntil(5_000) { library.books.value.none { it.id == id } }
        }
        forgetListening(context, id)
        fun fixture(version: Int): Uri {
            val file = File(context.cacheDir, "readio-reading-v$version.abk")
            InstrumentationRegistry.getInstrumentation().context.assets.open(file.name).use { input ->
                file.outputStream().use { input.copyTo(it) }
            }
            return Uri.fromFile(file)
        }
        compose.runOnIdle { vm.choosePackage(fixture(1)) }
        compose.waitUntil(15_000) { library.books.value.any { it.id == id } && vm.busy.value == null }
        val first = library.books.value.single { it.id == id }
        assertFalse(first.hasAudio)
        compose.runOnIdle { vm.notice.value = null }
        compose.onNodeWithText(first.title).performScrollTo().performClick()
        compose.waitUntil(5_000) { compose.onAllNodesWithTag("reader-page").fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithTag("reader-page").assertIsDisplayed()
        compose.onNodeWithText("문장 1", substring = true).assertIsDisplayed()
        compose.onNodeWithTag("playback-times").assertDoesNotExist()
        compose.onNodeWithTag("reader-page").performTouchInput { click(Offset(width - 10f, height / 2f)) }
        compose.waitUntil(5_000) { library.books.value.single { it.id == id }.readingUid == "seg_000000000003" }
        val uid = library.books.value.single { it.id == id }.readingUid
        compose.runOnIdle { vm.choosePackage(fixture(2)) }
        compose.waitUntil(15_000) { library.books.value.single { it.id == id }.packageVersion == 2 && vm.busy.value == null }
        val updated = library.books.value.single { it.id == id }
        assertTrue(updated.hasAudio)
        assertEquals(uid, updated.readingUid)
        assertEquals("chapter-1", updated.readingChapterId)
        compose.onNodeWithText("문장 3", substring = true).assertIsDisplayed()
        assertFalse(PlaybackState.snapshot.value.isPlaying)
        compose.activityRule.scenario.recreate()
        compose.waitUntil(5_000) { compose.onAllNodesWithTag("reader-page").fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithText("문장 3", substring = true).assertIsDisplayed()
        assertEquals(uid, library.books.value.single { it.id == id }.readingUid)
        // Opening a text chapter clears the queue; a later normal audio start must rebuild it.
        compose.runOnIdle { vm.open(updated, "chapter-1") }
        compose.waitUntil(5_000) { PlaybackState.snapshot.value.readingChapterId == "chapter-1" }
        compose.runOnIdle { vm.open(updated) }
        compose.waitUntil(5_000) { PlaybackState.snapshot.value.isPlaying }
        assertEquals("chapter-0", PlaybackState.snapshot.value.chapterId)
        compose.waitUntil(10_000) { PlaybackState.snapshot.value.readingChapterId == "chapter-1" }
        assertFalse(PlaybackState.snapshot.value.isPlaying)
        assertEquals(uid, library.books.value.single { it.id == id }.readingUid)
    }
}
