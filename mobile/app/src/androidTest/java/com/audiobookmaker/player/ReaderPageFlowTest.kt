package com.audiobookmaker.player

import android.content.Context
import android.net.Uri
import android.os.SystemClock
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.semantics.SemanticsProperties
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
import java.util.zip.ZipOutputStream

/** Page reader: turn pages, recreate the app, return to the same page. Synthetic text only. */
@RunWith(AndroidJUnit4::class)
class ReaderPageFlowTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()
    private val context get() = ApplicationProvider.getApplicationContext<Context>()
    private val id = "reader-page-fixture"
    private val title = "쪽 넘김 확인"

    /** Two chapters of 40 paragraphs, two sentences each; schema 3 without audio. */
    private fun fixture(): Uri {
        val chapters = JSONArray()
        val sections = JSONArray()
        val readerChapters = JSONArray()
        val index = JSONObject()
        var number = 0
        for (chapter in 0..1) {
            val path = "chapter-$chapter.xhtml"
            val items = JSONArray()
            val html = StringBuilder("<h2 data-reader-block-index=\"0\">第${chapter + 1}章</h2>")
            readerChapters.put(JSONObject().put("chapter_uid", "page-$chapter").put("path", path).put("block_index", 0))
            for (block in 1..40) {
                val first = "第${chapter + 1}章の${block}段落目、静かな宿の廊下を歩きながら、私は昨夜の出来事を思い返していた。"
                val second = "窓の外では雪が降り続け、誰もがそれぞれの理由で口を閉ざしていた。"
                html.append("<p data-reader-block-index=\"$block\">$first$second</p>")
                listOf(first to 0, second to first.length).forEach { (text, start) ->
                    number++
                    val uid = "page-%04d".format(number)
                    items.put(JSONObject().put("segment_uid", uid).put("segment_no", number).put("text", text).put("path", path)
                        .put("block_index", block).put("text_start", start).put("text_end", start + text.length)
                        .put("sentence_index", 0).put("text_kind", "body").put("skip_tts", false))
                    index.put(uid, JSONObject().put("segmentNo", number).put("path", path).put("blockIndex", block))
                }
            }
            chapters.put(JSONObject().put("chapter_uid", "page-$chapter").put("chapter_index", chapter)
                .put("chapter_title", "第${chapter + 1}章").put("chapter_href", path).put("items", items))
            sections.put(JSONObject().put("path", path).put("spine_index", chapter).put("asset_base_path", "").put("html", html.toString()))
        }
        val manifest = JSONObject().put("schema_version", 3).put("book_id", id).put("package_version", 1)
            .put("created_at", "2026-11-03T00:00:00+00:00").put("book", JSONObject().put("title", title).put("id", id))
            .put("cover_file", JSONObject.NULL).put("chapters", chapters).put("export_sources", JSONObject())
        val reader = JSONObject().put("position_scheme", "spine-block-segment-v2-reader-model").put("sections", sections)
            .put("segment_uid_index", index).put("chapters", readerChapters)
            .put("spine_paths", JSONArray(listOf("chapter-0.xhtml", "chapter-1.xhtml")))
        val file = File(context.cacheDir, "$id.abk")
        ZipOutputStream(file.outputStream()).use { zip ->
            fun write(name: String, text: String) { zip.putNextEntry(ZipEntry(name)); zip.write(text.toByteArray()); zip.closeEntry() }
            write("manifest.json", manifest.toString())
            write("reader.json", reader.toString())
        }
        return Uri.fromFile(file)
    }

    private fun pageTexts(): List<String> = compose.onAllNodes(hasAnyAncestor(hasTestTag("reader-page")) and
        SemanticsMatcher.keyIsDefined(SemanticsProperties.Text)).fetchSemanticsNodes()
        .flatMap { node -> node.config[SemanticsProperties.Text].map { it.text } }

    @Test fun turnedPageSurvivesRecreation() = runBlocking<Unit> {
        val vm = ViewModelProvider(compose.activity)[BooksViewModel::class.java]
        val library = (context as BooksApplication).library
        val device = UiDevice.getInstance(InstrumentationRegistry.getInstrumentation())
        fun book() = library.books.value.single { it.id == id }
        compose.waitUntil(15_000) { vm.connected.value }
        library.load()
        library.books.value.find { it.id == id }?.let { prior ->
            compose.runOnIdle { vm.delete(prior) }
            compose.waitUntil(5_000) { library.books.value.none { it.id == id } }
        }
        forgetListening(context, id)
        val prior = vm.settings.readerLayout.value
        try {
            vm.settings.saveAll(vm.settings.seekSeconds.value, 21, prior.copy(pageMode = true))
            compose.runOnIdle { vm.choosePackage(fixture()) }
            compose.waitUntil(15_000) { library.books.value.any { it.id == id } && vm.busy.value == null }
            compose.runOnIdle { vm.notice.value = null }
            compose.onNodeWithTag("book-search").performTextInput(title)
            compose.onNode(hasText(title) and hasAnyAncestor(hasTestTag("shelf"))).performClick()
            compose.waitUntil(5_000) { pageTexts().isNotEmpty() }
            assertTrue(pageTexts().first().startsWith("第1章の1段落目"))
            repeat(3) {
                compose.onNodeWithTag("reader-page").performTouchInput { click(Offset(width - 10f, height / 2f)) }
                compose.waitForIdle()
            }
            compose.onNodeWithTag("reader-page").performTouchInput { swipeLeft() }
            compose.waitUntil(5_000) { book().readingUid != null && book().readingUid != "page-0001" }
            SystemClock.sleep(400)
            val before = pageTexts()
            val uid = book().readingUid
            assertFalse(before.first().startsWith("第1章の1段落目"))
            check(device.takeScreenshot(File(context.getExternalFilesDir(null), "readio-page-turned.png")))
            compose.activityRule.scenario.recreate()
            compose.waitUntil(5_000) { pageTexts().isNotEmpty() }
            assertEquals(before, pageTexts())
            assertEquals(uid, book().readingUid)
            // A larger text size keeps the saved sentence on the shown page.
            vm.settings.saveAll(vm.settings.seekSeconds.value, 30, vm.settings.readerLayout.value)
            val sentence = book().chapters.flatMap { it.segments }.single { it.uid == uid }.text
            compose.waitUntil(5_000) { pageTexts().joinToString("").contains(sentence.take(12)) && pageTexts() != before }
            compose.onNodeWithTag("reader-page").performTouchInput { click(center) }
            compose.onNodeWithTag("page-progress").assertIsDisplayed()
            check(device.takeScreenshot(File(context.getExternalFilesDir(null), "readio-page-chrome.png")))
        } finally {
            vm.settings.saveAll(vm.settings.seekSeconds.value, 21, prior)
            library.books.value.find { it.id == id }?.let {
                compose.runOnIdle { vm.delete(it) }
                compose.waitUntil(5_000) { library.books.value.none { it.id == id } }
            }
        }
    }
}
