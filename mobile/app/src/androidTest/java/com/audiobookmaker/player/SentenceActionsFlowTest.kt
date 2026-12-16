package com.audiobookmaker.player

import android.app.Activity
import android.app.Instrumentation
import android.content.ClipboardManager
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
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream

@RunWith(AndroidJUnit4::class)
class SentenceActionsFlowTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()
    private val context get() = ApplicationProvider.getApplicationContext<Context>()
    private val library get() = (context as BooksApplication).library
    private val id = "sentence-actions-fixture"
    private val title = "문장 메뉴 확인"

    private fun fixture(): Uri {
        val items = JSONArray()
        val locations = JSONObject()
        val html = texts.mapIndexed { index, text ->
            val start = listOf(0, 2_000, 38_000)[index]
            val end = listOf(2_000, 4_000, 40_000)[index]
            val uid = "action-$index"
            items.put(JSONObject().put("segment_uid", uid).put("segment_no", index + 1)
                .put("start_ms", start).put("end_ms", end).put("text", text).put("path", "chapter.xhtml")
                .put("block_index", index + 1).put("text_start", 0).put("text_end", text.length))
            locations.put(uid, JSONObject().put("segmentNo", index + 1).put("path", "chapter.xhtml").put("blockIndex", index + 1))
            "<p data-reader-block-index='${index + 1}'>${if (index == 0) "<ruby>本<rt>ほん</rt></ruby>を読む。" else text}</p>"
        }.joinToString("")
        val manifest = JSONObject().put("schema_version", 2).put("book_id", id).put("package_version", 1)
            .put("book", JSONObject().put("title", title)).put("cover_file", JSONObject.NULL)
            .put("chapters", JSONArray().put(JSONObject().put("chapter_uid", "actions").put("chapter_index", 1)
                .put("chapter_title", "격리된 무음 테스트").put("audio_file", "audio/test.opus")
                .put("subtitle_file", "audio/test.srt").put("duration_ms", 40_000).put("items", items)))
        val reader = JSONObject().put("segment_uid_index", locations)
            .put("spine_paths", JSONArray().put("chapter.xhtml"))
            .put("chapters", JSONArray().put(JSONObject().put("chapter_uid", "actions").put("path", "chapter.xhtml").put("block_index", 0)))
            .put("sections", JSONArray()
            .put(JSONObject().put("path", "chapter.xhtml").put("asset_base_path", "").put("html", html)))
        val file = File(context.cacheDir, "$id.abk")
        ZipOutputStream(file.outputStream()).use { zip ->
            fun write(name: String, bytes: ByteArray) { zip.putNextEntry(ZipEntry(name)); zip.write(bytes); zip.closeEntry() }
            write("manifest.json", manifest.toString().toByteArray())
            write("reader.json", reader.toString().toByteArray())
            write("audio/test.srt", "1\n00:00:00,000 --> 00:00:40,000\nfixture".toByteArray())
            ZipInputStream(InstrumentationRegistry.getInstrumentation().context.assets.open("readio-v1.abk")).use { source ->
                while (true) {
                    val entry = source.nextEntry ?: error("Missing silent fixture")
                    if (entry.name.endsWith(".opus")) { write("audio/test.opus", source.readBytes()); break }
                }
            }
        }
        return Uri.fromFile(file)
    }

    private val texts = listOf("本を読む。", "두 번째 문장을 반복합니다.", "챕터의 마지막 문장입니다.")

    /** The player's transcript tags each sentence; the page reader draws passages, found by their text. */
    private fun menu(uid: String) {
        val text = texts[uid.removePrefix("action-").toInt()]
        compose.waitUntil(5_000) {
            compose.onAllNodesWithTag("sentence-$uid").fetchSemanticsNodes().isNotEmpty() ||
                compose.onAllNodesWithText(text).fetchSemanticsNodes().isNotEmpty()
        }
        val tagged = compose.onAllNodesWithTag("sentence-$uid").fetchSemanticsNodes().isNotEmpty()
        (if (tagged) compose.onNodeWithTag("sentence-$uid").performScrollTo()
            else compose.onNodeWithText(text)).performTouchInput { longClick() }
        compose.onNodeWithTag("sentence-actions").assertIsDisplayed()
    }

    /** A loop must actually return to its start twice; a position stuck at the clip cap cannot pass. */
    private fun assertRepeats(uid: String, startMs: Long, endMs: Long) {
        var prior = PlaybackState.snapshot.value.positionMs
        var wraps = 0
        val deadline = SystemClock.elapsedRealtime() + 8_000
        while (wraps < 2 && SystemClock.elapsedRealtime() < deadline) {
            SystemClock.sleep(100)
            val state = PlaybackState.snapshot.value
            assertEquals(uid, state.repeatingUid)
            assertTrue("Unexpected position ${state.positionMs}", state.positionMs in startMs until endMs)
            if (state.positionMs + (endMs - startMs) / 2 < prior) wraps++
            prior = state.positionMs
        }
        assertEquals("Repeat did not return to the start twice", 2, wraps)
        assertTrue(PlaybackState.snapshot.value.isPlaying)
    }

    /** Media3 masks playWhenReady immediately; its playback thread then reports the final stopped position.
     *  Wait for that position to settle across multiple 250 ms service polls, then require exact stability. */
    private fun pausedSnapshot(): PlaybackSnapshot {
        var last = PlaybackState.snapshot.value
        var changedAt = SystemClock.elapsedRealtime()
        compose.waitUntil(5_000) {
            val current = PlaybackState.snapshot.value
            if (current.isPlaying || current != last) {
                last = current
                changedAt = SystemClock.elapsedRealtime()
            }
            !current.isPlaying && SystemClock.elapsedRealtime() - changedAt >= 750
        }
        repeat(10) {
            SystemClock.sleep(100)
            assertEquals("Paused position continued to change", last, PlaybackState.snapshot.value)
        }
        return last
    }

    @Test fun longPressActionsRepeatAndToolbar() = runBlocking<Unit> {
        val vm = ViewModelProvider(compose.activity)[BooksViewModel::class.java]
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val device = UiDevice.getInstance(instrumentation)
        fun book() = library.books.value.single { it.id == id }
        fun capture(name: String) {
            compose.waitForIdle(); device.waitForIdle(); SystemClock.sleep(400)
            check(device.takeScreenshot(File(context.getExternalFilesDir(null), name)))
        }
        compose.waitUntil(15_000) { vm.connected.value }
        library.load()
        library.books.value.find { it.id == id }?.let {
            compose.runOnIdle { vm.delete(it) }
            compose.waitUntil(5_000) { library.books.value.none { it.id == id } }
        }
        forgetListening(context, id)
        try {
            val uri = fixture()
            compose.runOnIdle { vm.choosePackage(uri) }
            compose.waitUntil(15_000) { library.books.value.any { it.id == id } && vm.busy.value == null }
            compose.onNodeWithTag("book-search").performTextInput(title)
            compose.onNode(hasText(title) and hasAnyAncestor(hasTestTag("shelf"))).performClick()
            compose.onNodeWithText(context.getString(R.string.read_text)).performClick()
            val original = book()
            menu("action-0")
            capture("readio-sentence-menu.png")
            compose.onNodeWithText(context.getString(R.string.copy)).performClick()
            compose.runOnIdle {
                assertEquals("本を読む。", context.getSystemService(ClipboardManager::class.java).primaryClip!!.getItemAt(0).text.toString())
            }
            assertNull(PlaybackState.snapshot.value.bookId)
            assertEquals(original.anchor, book().anchor)
            menu("action-0")
            compose.onNodeWithText(context.getString(R.string.clips)).performClick()
            compose.onNodeWithText(context.getString(R.string.clip_audio)).performClick()
            compose.onNodeWithTag("sentence-note").performTextInput("발음 확인")
            compose.onNodeWithText(context.getString(R.string.save), substring = false).performClick()
            compose.waitUntil(5_000) { book().scraps.size == 1 }
            assertTrue(book().bookmarks.isEmpty())
            assertEquals(original.anchor, book().anchor)
            assertEquals("action-0", book().scraps.single().segmentUid)
            // A new repository instance and Activity recreation preserve the independent record.
            val reopened = LibraryRepository(context)
            reopened.load()
            assertEquals(book().scraps, reopened.books.value.single { it.id == id }.scraps)
            compose.activityRule.scenario.recreate()
            menu("action-0")
            var outgoing: Intent? = null
            val monitor = object : Instrumentation.ActivityMonitor() {
                override fun onStartActivity(intent: Intent): Instrumentation.ActivityResult? {
                    if (intent.`package` != "com.ichi2.anki") return null
                    outgoing = Intent(intent)
                    return Instrumentation.ActivityResult(Activity.RESULT_CANCELED, null)
                }
            }
            instrumentation.addMonitor(monitor)
            try { compose.onNodeWithText(context.getString(R.string.send_anki)).performClick() }
            finally { instrumentation.removeMonitor(monitor) }
            assertEquals(Intent.ACTION_SEND, outgoing!!.action)
            assertEquals("text/plain", outgoing!!.type)
            assertEquals("本を読む。", outgoing!!.getStringExtra(Intent.EXTRA_SUBJECT))
            assertEquals("", outgoing!!.getStringExtra(Intent.EXTRA_TEXT))
            assertEquals(original.anchor, book().anchor)
            // This dedicated emulator intentionally has no AnkiDroid installed.
            menu("action-0")
            compose.onNodeWithText(context.getString(R.string.send_anki)).performClick()
            compose.onNodeWithText(context.getString(R.string.install_anki)).assertIsDisplayed()
            compose.runOnIdle { library.reportError(null) }
            menu("action-1")
            compose.onNodeWithText(context.getString(R.string.play_here)).performClick()
            compose.waitUntil(10_000) { PlaybackState.snapshot.value.isPlaying }
            assertTrue(PlaybackState.snapshot.value.positionMs >= 2_000)
            assertNull(PlaybackState.snapshot.value.repeatingUid)
            compose.runOnIdle { vm.toggle() }
            compose.waitUntil(5_000) { !PlaybackState.snapshot.value.isPlaying }
            compose.onNodeWithText(context.getString(R.string.clips)).assertDoesNotExist()
            compose.onNodeWithText(context.getString(R.string.contents)).assertDoesNotExist()
            compose.onNodeWithContentDescription(context.getString(R.string.speed)).performClick()
            compose.onNodeWithText("1.2×").performClick()
            compose.waitUntil(5_000) { PlaybackState.snapshot.value.speed == 1.2f }
            compose.onNodeWithContentDescription(context.getString(R.string.speed)).performClick()
            compose.onNodeWithText("1.0×").performClick()
            compose.waitUntil(5_000) { PlaybackState.snapshot.value.speed == 1.0f }
            compose.onNodeWithContentDescription(context.getString(R.string.timer)).performClick()
            compose.onNodeWithText(context.getString(R.string.current_end)).performClick()
            compose.waitUntil(5_000) { PlaybackState.snapshot.value.sleepAtChapterEnd }
            compose.onNodeWithContentDescription(context.getString(R.string.timer)).performClick()
            compose.onNodeWithText(context.getString(R.string.sleep_off)).performClick()
            compose.waitUntil(5_000) { !PlaybackState.snapshot.value.sleepAtChapterEnd }
            // Sentence buttons jump between audible sentences; early in one, previous goes back a sentence.
            compose.onNodeWithContentDescription(context.getString(R.string.sentence_next)).performClick()
            compose.waitUntil(5_000) { PlaybackState.snapshot.value.positionMs in 38_000..38_500 }
            compose.onNodeWithContentDescription(context.getString(R.string.sentence_previous)).performClick()
            compose.waitUntil(5_000) { PlaybackState.snapshot.value.positionMs in 2_000..2_500 }
            compose.onNodeWithContentDescription(context.getString(R.string.bookmark)).assertIsDisplayed()
            compose.onNodeWithContentDescription(context.getString(R.string.bookmark_history)).performClick()
            compose.onNodeWithText(context.getString(R.string.bookmark_history_count, 0)).assertIsDisplayed()
            device.pressBack()
            menu("action-1")
            compose.onNodeWithText(context.getString(R.string.repeat_sentence)).performClick()
            compose.waitUntil(10_000) { PlaybackState.snapshot.value.repeatingUid == "action-1" && PlaybackState.snapshot.value.isPlaying }
            assertRepeats("action-1", 2_000, 4_000)
            compose.runOnIdle { vm.bookmark() }
            compose.waitUntil(5_000) { book().bookmarks.size == 1 }
            assertEquals("action-1", book().bookmarks.single().anchor.uid)
            capture("readio-repeat-toolbar.png")
            compose.onNodeWithContentDescription(context.getString(R.string.resume_normal)).performClick()
            compose.waitUntil(5_000) { PlaybackState.snapshot.value.repeatingUid == null && PlaybackState.snapshot.value.positionMs > 4_000 }
            assertTrue(PlaybackState.snapshot.value.isPlaying)
            compose.runOnIdle { vm.toggle() }
            compose.waitUntil(5_000) { !PlaybackState.snapshot.value.isPlaying }
            // Stale package commands must fail without moving the player or altering records.
            val before = pausedSnapshot()
            compose.runOnIdle { vm.playSentence(book().copy(packageVersion = 0), "action-0", true) }
            compose.waitUntil(5_000) { library.error.value != null }
            assertEquals(before, pausedSnapshot())
            compose.runOnIdle { library.reportError(null) }
            // Last-sentence clipping loops at EOF and seeking clears repetition.
            menu("action-2")
            compose.onNodeWithText(context.getString(R.string.repeat_sentence)).performClick()
            compose.waitUntil(10_000) { PlaybackState.snapshot.value.repeatingUid == "action-2" && PlaybackState.snapshot.value.isPlaying }
            assertRepeats("action-2", 38_000, 40_000)
            compose.runOnIdle { vm.seek(10_000) }
            compose.waitUntil(5_000) { PlaybackState.snapshot.value.repeatingUid == null && PlaybackState.snapshot.value.positionMs in 10_000..12_000 }
            compose.runOnIdle { vm.toggle() }
            compose.onNodeWithContentDescription(context.getString(R.string.manage_book)).performClick()
            compose.onNodeWithText(context.getString(R.string.book_info)).performClick()
            compose.onNodeWithText(context.getString(R.string.read_text)).assertIsDisplayed()
        } finally {
            library.books.value.find { it.id == id }?.let {
                compose.runOnIdle { vm.delete(it) }
                compose.waitUntil(5_000) { library.books.value.none { it.id == id } }
            }
        }
    }
}
