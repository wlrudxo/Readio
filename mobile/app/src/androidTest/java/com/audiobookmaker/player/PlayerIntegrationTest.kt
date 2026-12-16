package com.audiobookmaker.player

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.SystemClock
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.lifecycle.ViewModelProvider
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.uiautomator.UiDevice
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File

@RunWith(AndroidJUnit4::class)
class PlayerIntegrationTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()
    private val context get() = ApplicationProvider.getApplicationContext<Context>()
    private val library get() = (context as BooksApplication).library
    private val arguments get() = InstrumentationRegistry.getArguments()

    private fun fixture(version: Int): Uri {
        val file = File(context.cacheDir, "readio-v$version.abk")
        InstrumentationRegistry.getInstrumentation().context.assets.open(file.name).use { input ->
            file.outputStream().use { input.copyTo(it) }
        }
        return Uri.fromFile(file)
    }

    @Test fun desktopPackageImportPlaybackUpdateAndResume() = runBlocking<Unit> {
        assumeTrue(arguments.getString("verifyRestart") != "true")
        library.load()
        val vm = ViewModelProvider(compose.activity)[BooksViewModel::class.java]
        compose.waitUntil(15_000) { vm.connected.value }
        library.books.value.find { it.id == "readio-fixture" }?.let { prior ->
            compose.runOnIdle { vm.delete(prior) }
            compose.waitUntil(5_000) { library.books.value.none { it.id == prior.id } }
        }
        forgetListening(context, "readio-fixture")
        val versionOne = fixture(1)
        compose.runOnIdle { vm.choosePackage(versionOne) }
        compose.waitUntil(15_000) { library.books.value.any { it.id == "readio-fixture" } && vm.busy.value == null }
        val first = library.books.value.single { it.id == "readio-fixture" }
        assertEquals(1, first.packageVersion)
        compose.onNodeWithText(first.title).performScrollTo().performClick()
        compose.waitUntil(5_000) { library.books.value.single { it.id == first.id }.opened }
        compose.onNodeWithText(context.getString(R.string.read_text)).performClick()
        compose.waitUntil(5_000) { compose.onAllNodesWithText("문장 1", substring = true).fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithText("문장 1", substring = true).assertIsDisplayed()
        val device = UiDevice.getInstance(InstrumentationRegistry.getInstrumentation())
        device.pressBack()
        compose.onNodeWithText(context.getString(R.string.listen_start)).performClick()
        compose.waitUntil(15_000) { PlaybackState.snapshot.value.isPlaying }
        compose.waitUntil(5_000) { compose.onAllNodesWithTag("active-script").fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithTag("active-script").assertTextEquals("문장 1")
        val position = PlaybackState.snapshot.value.positionMs
        device.pressHome()
        SystemClock.sleep(1_500)
        assertTrue(PlaybackState.snapshot.value.isPlaying)
        assertTrue(PlaybackState.snapshot.value.positionMs > position)
        device.sleep()
        SystemClock.sleep(1_500)
        assertTrue(PlaybackState.snapshot.value.isPlaying)
        device.wakeUp()
        device.executeShellCommand("wm dismiss-keyguard")
        context.startActivity(Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP))
        compose.waitForIdle()
        compose.runOnIdle { vm.toggle(); vm.seek(25_000); vm.speed(1.25f) }
        compose.waitUntil(5_000) { !PlaybackState.snapshot.value.isPlaying && PlaybackState.snapshot.value.positionMs == 25_000L }
        compose.onAllNodesWithText(first.title).assertCountEquals(1)
        compose.onNodeWithTag("viewer-chapter").assertTextEquals(first.chapters.first().title)
        compose.onNodeWithTag("position").assertTextEquals("0:25 / 0:40")
        compose.onNodeWithTag("book-remaining").assertTextEquals("-0:12")
        val thumb = compose.onNodeWithTag("seek-thumb", useUnmergedTree = true).fetchSemanticsNode().boundsInRoot
        assertEquals(thumb.width, thumb.height, 0.1f)
        compose.runOnIdle { vm.notice.value = null }
        // Selecting and saving a sentence must not seek or start playback.
        compose.onNodeWithText("문장 1").performScrollTo().performClick()
        compose.onNodeWithText("문장 1").assertIsSelected()
        assertEquals(25_000L, PlaybackState.snapshot.value.positionMs)
        assertFalse(PlaybackState.snapshot.value.isPlaying)
        compose.onNodeWithText("문장 1").performTouchInput { longClick() }
        compose.onNodeWithText(context.getString(R.string.clips)).performClick()
        compose.onNodeWithTag("sentence-preview").assertTextEquals("문장 1")
        compose.onNodeWithText(context.getString(R.string.clip_audio)).performClick()
        compose.onNodeWithTag("sentence-note").performTextInput("발음 재확인")
        compose.onNodeWithText(context.getString(R.string.save), substring = false).performClick()
        compose.waitUntil(5_000) { library.books.value.single { it.id == first.id }.scraps.size == 1 }
        compose.onNodeWithText("문장 2").performScrollTo().performTouchInput { longClick() }
        compose.onNodeWithText(context.getString(R.string.clips)).performClick()
        compose.onNodeWithTag("sentence-preview").assertTextEquals("문장 2")
        compose.onNodeWithText(context.getString(R.string.save), substring = false).performClick()
        compose.waitUntil(5_000) { library.books.value.single { it.id == first.id }.scraps.size == 2 }
        compose.onNodeWithContentDescription(context.getString(R.string.manage_book)).performClick()
        compose.onNodeWithText(context.getString(R.string.clips)).performClick()
        compose.onNodeWithTag("saved-sentences").assertIsDisplayed()
        compose.onNodeWithContentDescription(context.getString(R.string.clip_close)).performClick()
        compose.onNodeWithContentDescription(context.getString(R.string.back)).performClick()
        compose.onNode(hasText(first.title) and hasAnyAncestor(hasTestTag("shelf"))).performClick()
        compose.onNodeWithTag("playback-times").assertIsDisplayed()
        compose.onNodeWithText(context.getString(R.string.listen_start)).assertDoesNotExist()
        // The table of contents opens over the player instead of leaving it.
        compose.onNodeWithContentDescription(context.getString(R.string.contents)).performClick()
        compose.onNodeWithTag("chapter-sheet").assertIsDisplayed()
        compose.onNodeWithContentDescription(context.getString(R.string.contents_close)).performClick()
        compose.waitUntil(5_000) { compose.onAllNodesWithTag("chapter-sheet").fetchSemanticsNodes().isEmpty() }
        compose.onNodeWithTag("playback-times").assertIsDisplayed()
        compose.onNodeWithContentDescription(context.getString(R.string.manage_book)).performClick()
        compose.onNodeWithText(context.getString(R.string.book_info)).performClick()
        compose.onNodeWithText(context.getString(R.string.read_text)).assertIsDisplayed()
        compose.onNodeWithContentDescription(context.getString(R.string.back)).performClick()
        compose.onNode(hasText(first.title) and hasAnyAncestor(hasTestTag("shelf"))).performClick()
        compose.waitForIdle()
        device.takeScreenshot(File(context.getExternalFilesDir(null), "readio-player-030.png"))
        compose.runOnIdle { vm.bookmark() }
        compose.waitUntil(5_000) { library.books.value.single { it.id == first.id }.bookmarks.size == 1 }
        val before = library.books.value.single { it.id == first.id }
        val versionTwo = fixture(2)
        compose.runOnIdle { vm.choosePackage(versionTwo) }
        compose.waitUntil(15_000) { library.books.value.single { it.id == first.id }.packageVersion == 2 && vm.busy.value == null }
        val updated = library.books.value.single { it.id == first.id }
        assertEquals(2, updated.chapters.size)
        assertEquals(before.positionMs + 5_000, updated.positionMs)
        assertEquals(before.bookmarks.single().positionMs + 5_000, updated.bookmarks.single().positionMs)
        assertEquals(before.bookmarks.single().id, updated.bookmarks.single().id)
        assertEquals(1.25f, updated.speed)
        assertEquals(2, updated.scraps.size)
        assertEquals(25_075L, updated.scraps.last().position!!.positionMs)
        assertNull(PlaybackState.snapshot.value.bookId)
        compose.runOnIdle { vm.open(updated) }
        compose.waitUntil(15_000) { PlaybackState.snapshot.value.isPlaying }
        assertTrue(PlaybackState.snapshot.value.positionMs >= updated.positionMs)
        compose.runOnIdle { vm.toggle() }
        compose.waitUntil(5_000) { !PlaybackState.snapshot.value.isPlaying }
        compose.waitUntil(5_000) { library.books.value.single { it.id == first.id }.positionMs == PlaybackState.snapshot.value.positionMs }
        val saved = library.books.value.single { it.id == first.id }
        File(context.filesDir, "readio-restart-expected.json").writeText(JSONObject()
            .put("bookId", saved.id).put("chapterId", saved.chapterId).put("positionMs", saved.positionMs)
            .put("speed", saved.speed).put("bookmarkId", saved.bookmarks.single().id)
            .put("sentenceId", saved.scraps.first().id).toString())
    }

    @Test fun restartRestoresPackageAndListeningState() = runBlocking<Unit> {
        assumeTrue(arguments.getString("verifyRestart") == "true")
        val expected = JSONObject(File(context.filesDir, "readio-restart-expected.json").readText())
        library.load()
        val restored = library.books.value.single { it.id == expected.getString("bookId") }
        assertEquals(2, restored.packageVersion)
        assertEquals(expected.getLong("positionMs"), restored.positionMs)
        assertEquals(expected.getString("chapterId"), restored.chapterId)
        assertEquals(expected.getDouble("speed").toFloat(), restored.speed)
        assertEquals(expected.getString("bookmarkId"), restored.bookmarks.single().id)
        assertTrue(restored.opened)
        assertEquals(expected.getString("sentenceId"), restored.scraps.first().id)
        assertEquals("발음 재확인", restored.scraps.first().note)
        compose.onNodeWithText(restored.title).performScrollTo().performClick()
        compose.onNodeWithTag("playback-times").assertIsDisplayed()
        compose.onNodeWithContentDescription(context.getString(R.string.play)).performClick()
        compose.waitUntil(15_000) { PlaybackState.snapshot.value.isPlaying }
        assertEquals(restored.chapterId, PlaybackState.snapshot.value.chapterId)
        assertTrue(PlaybackState.snapshot.value.positionMs in restored.positionMs..(restored.positionMs + 5_000))
        compose.onNodeWithContentDescription(context.getString(R.string.pause)).performClick()
    }
}
