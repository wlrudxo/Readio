package com.audiobookmaker.player

import android.content.Context
import android.net.Uri
import androidx.compose.ui.semantics.SemanticsActions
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
import org.jsoup.Jsoup
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream

@RunWith(AndroidJUnit4::class)
class ReaderSettingsFlowTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()
    private val context get() = ApplicationProvider.getApplicationContext<Context>()
    private val fixtureId = "readio-ruby-ui-fixture"
    private val title = "루비·글꼴 확인"
    private val paragraphs = listOf(
        "ぬるい缶ビールを片手に受話器を取った探偵の大峙<ruby>宗<rt>たかし</rt></ruby>に、宮城県警本部の<ruby>小<rt>こ</rt>牛<rt>ご</rt>田<rt>た</rt></ruby>刑事部長はそう切り出した。",
        "「<ruby>明日<rt>あした</rt></ruby>もここで会いましょう」と、<ruby>少年<rt>しょうねん</rt></ruby>は言った。<ruby>約束<rt>やくそく</rt></ruby>を忘れないように。",
        "<ruby>彼女<rt>かのじょ</rt></ruby>はゆっくりとページをめくり、<ruby>物語<rt>ものがたり</rt></ruby>の続きを読み始めた。",
    )

    private fun fixture(): Uri {
        val items = JSONArray()
        val locations = JSONObject()
        paragraphs.forEachIndexed { index, html ->
            val text = readRubyBlock(Jsoup.parse("<p>$html</p>").selectFirst("p")!!).text
            val uid = "ruby-ui-$index"
            items.put(JSONObject().put("segment_uid", uid).put("segment_no", index + 1)
                .put("start_ms", index * 13_000).put("end_ms", if (index == 2) 40_000 else (index + 1) * 13_000)
                .put("text", text).put("path", "chapter.xhtml").put("block_index", index + 1)
                .put("text_start", 0).put("text_end", text.codePointCount(0, text.length)))
            locations.put(uid, JSONObject().put("segmentNo", index + 1).put("path", "chapter.xhtml").put("blockIndex", index + 1))
        }
        val manifest = JSONObject().put("schema_version", 2).put("book_id", fixtureId).put("package_version", 1)
            .put("book", JSONObject().put("title", title)).put("cover_file", JSONObject.NULL)
            .put("chapters", JSONArray().put(JSONObject().put("chapter_uid", "ruby-chapter").put("chapter_index", 1)
                .put("chapter_title", "루비가 있는 테스트 본문").put("audio_file", "audio/test.opus")
                .put("subtitle_file", "audio/test.srt").put("duration_ms", 40_000).put("items", items)))
        val html = paragraphs.mapIndexed { index, text -> "<p data-reader-block-index='${index + 1}'>$text</p>" }.joinToString("")
        val reader = JSONObject().put("segment_uid_index", locations)
            .put("spine_paths", JSONArray().put("chapter.xhtml"))
            .put("chapters", JSONArray().put(JSONObject().put("chapter_uid", "ruby-chapter").put("path", "chapter.xhtml").put("block_index", 0)))
            .put("sections", JSONArray()
            .put(JSONObject().put("path", "chapter.xhtml").put("asset_base_path", "").put("html", html)))
        val file = File(context.cacheDir, "$fixtureId.abk")
        ZipOutputStream(file.outputStream()).use { zip ->
            fun write(name: String, bytes: ByteArray) { zip.putNextEntry(ZipEntry(name)); zip.write(bytes); zip.closeEntry() }
            write("manifest.json", manifest.toString().toByteArray())
            write("reader.json", reader.toString().toByteArray())
            write("audio/test.srt", "1\n00:00:00,000 --> 00:00:40,000\nfixture".toByteArray())
            // Reuse only the isolated, silent Opus fixture, never user audio.
            ZipInputStream(InstrumentationRegistry.getInstrumentation().context.assets.open("readio-v1.abk")).use { source ->
                while (true) {
                    val entry = source.nextEntry ?: error("Silent Opus fixture missing")
                    if (entry.name.endsWith(".opus")) { write("audio/test.opus", source.readBytes()); break }
                }
            }
        }
        return Uri.fromFile(file)
    }

    @Test fun playerSettingsApplyAtOnceAndSurviveRecreateWithRubyAndPosition() = runBlocking<Unit> {
        val app = context as BooksApplication
        val settings = app.playerSettings
        val priorSeek = settings.seekSeconds.value
        val priorSize = settings.textSize.value
        val priorLayout = settings.readerLayout.value
        val vm = ViewModelProvider(compose.activity)[BooksViewModel::class.java]
        val device = UiDevice.getInstance(InstrumentationRegistry.getInstrumentation())
        fun capture(name: String) {
            compose.waitForIdle()
            device.waitForIdle()
            android.os.SystemClock.sleep(400) // Let the Android dialog window's exit animation finish.
            check(device.takeScreenshot(File(context.getExternalFilesDir(null), name)))
        }
        compose.waitUntil(15_000) { vm.connected.value }
        app.library.load()
        app.library.books.value.find { it.id == fixtureId }?.let { prior ->
            compose.runOnIdle { vm.delete(prior) }
            compose.waitUntil(5_000) { app.library.books.value.none { it.id == fixtureId } }
        }
        forgetListening(context, fixtureId)
        try {
            // This flow checks the scrolling transcript reader.
            settings.saveAll(15, 21, ReaderLayoutSettings(pageMode = false))
            val uri = fixture()
            compose.runOnIdle { vm.choosePackage(uri) }
            compose.waitUntil(15_000) { app.library.books.value.any { it.id == fixtureId } && vm.busy.value == null }
            compose.runOnIdle { vm.notice.value = null }
            compose.onNodeWithTag("book-search").performTextInput(title)
            compose.onNode(hasText(title) and hasAnyAncestor(hasTestTag("shelf"))).performClick()
            compose.onNodeWithText(context.getString(R.string.read_text)).performClick()
            compose.waitUntil(5_000) { compose.onAllNodesWithTag("transcript").fetchSemanticsNodes().isNotEmpty() }
            val first = app.library.scriptCues(fixtureId, "ruby-chapter").first()
            val before = app.library.books.value.single { it.id == fixtureId }
            assertTrue(first.ruby.any { it.reading == "たかし" })
            compose.onNodeWithText(first.text).assertIsDisplayed()
            capture("readio-ruby-default-reader.png")
            compose.onNodeWithContentDescription(context.getString(R.string.player_settings)).performClick()
            compose.onNodeWithTag("reader-preview").assertIsDisplayed()
            capture("readio-ruby-default-settings.png")
            // Every change applies at once; there is no save or cancel.
            compose.onNodeWithContentDescription(context.getString(R.string.reader_larger)).performScrollTo().performClick()
            compose.onNodeWithContentDescription(context.getString(R.string.reader_larger)).performClick()
            compose.onNodeWithTag("text-size-value").assertTextEquals("23")
            compose.onNode(hasText(context.getString(R.string.reader_serif)) and hasAnyAncestor(hasTestTag("reader-font-setting"))).performScrollTo().performClick()
            compose.onNodeWithTag("segment-spacing-setting").performScrollTo().performSemanticsAction(SemanticsActions.SetProgress) { it(0f) }
            compose.onNodeWithTag("horizontal-margin-setting").performScrollTo().performSemanticsAction(SemanticsActions.SetProgress) { it(14f) }
            compose.onNode(hasText(context.getString(R.string.seek_seconds, 30)) and hasAnyAncestor(hasTestTag("seek-setting"))).performScrollTo().performClick()
            val expected = ReaderLayoutSettings(0, 14, ReaderFont.SERIF, pageMode = false)
            compose.waitUntil(5_000) { settings.readerLayout.value == expected && settings.seekSeconds.value == 30 }
            assertEquals(23, PlayerSettings(context).textSize.value)
            assertEquals(expected, PlayerSettings(context).readerLayout.value)
            capture("readio-player-settings.png")
            compose.onNodeWithContentDescription(context.getString(R.string.back)).performClick()
            compose.onNodeWithText(first.text).assertIsDisplayed()
            capture("readio-ruby-moon-reader.png")
            compose.activityRule.scenario.recreate()
            compose.onNodeWithText(first.text).assertIsDisplayed()
            assertEquals(expected, PlayerSettings(context).readerLayout.value)
            val restored = app.library.books.value.single { it.id == fixtureId }
            assertEquals(before.anchor, restored.anchor)
            assertEquals(before.positionMs, restored.positionMs)
            assertEquals(before.bookmarks, restored.bookmarks)
            compose.onNodeWithContentDescription(context.getString(R.string.back)).performClick()
            compose.onNodeWithText(context.getString(R.string.listen_start)).performClick()
            compose.waitUntil(15_000) { PlaybackState.snapshot.value.isPlaying }
            compose.runOnIdle { vm.toggle() }
            compose.waitUntil(5_000) { !PlaybackState.snapshot.value.isPlaying }
            compose.onNodeWithTag("active-script").assertTextEquals(first.text)
            compose.onNodeWithContentDescription(context.resources.getQuantityString(R.plurals.seek_back, 30, 30)).assertIsDisplayed()
            compose.onNodeWithContentDescription(context.resources.getQuantityString(R.plurals.seek_forward, 30, 30)).assertIsDisplayed()
            capture("readio-ruby-player.png")
        } finally {
            app.library.books.value.find { it.id == fixtureId }?.let { book ->
                compose.runOnIdle { vm.delete(book) }
                compose.waitUntil(5_000) { app.library.books.value.none { it.id == fixtureId } }
            }
            settings.saveAll(priorSeek, priorSize, priorLayout)
        }
    }
}
