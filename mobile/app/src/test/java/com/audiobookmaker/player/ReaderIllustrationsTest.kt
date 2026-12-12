package com.audiobookmaker.player

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36])
class ReaderIllustrationsTest {
    private val sizes = mutableListOf<String>()
    private val size: (String) -> Pair<Int, Int> = { sizes += it; 400 to 300 }

    private fun reader(chapters: List<Triple<String, String, Int>>, vararg sections: Pair<String, String>) = JSONObject()
        .put("spine_paths", JSONArray(sections.map { it.first }))
        .put("chapters", JSONArray(chapters.map { (uid, path, block) ->
            JSONObject().put("chapter_uid", uid).put("path", path).put("block_index", block) }))
        .put("sections", JSONArray(sections.map { (path, html) ->
            JSONObject().put("path", path).put("asset_base_path", "item/text").put("html", html) }))

    private fun segment(uid: String, path: String, block: Int, text: String) =
        PackageSegment(uid, 1, 0, 0, text, SegmentSource(path, block, 0, text.codePointCount(0, text.length)))

    @Test fun `image only chapter uses reader boundaries without any sentence`() {
        val chapter = Chapter("a", "口絵", null, emptyList())
        val script = chapterScript(chapter, reader(listOf(Triple("a", "item/text/a.xhtml", 0), Triple("b", "item/text/a.xhtml", 2)),
            "item/text/a.xhtml" to "<img src='../image/plate.jpg' data-reader-block-index='1'><img src='../image/next.jpg' data-reader-block-index='2'>"), true, size)
        assertTrue(script.cues.isEmpty())
        assertEquals(listOf("assets/item/image/plate.jpg"), script.items.filterIsInstance<ScriptItem.Illustration>().map { it.image.file })
    }

    @Test fun `illustrations sit between sentences at their block and gaiji stay inline text`() {
        val chapter = Chapter("a", "A", ChapterAudio("", "unused.srt", 0), listOf(segment("s1", "item/text/a.xhtml", 1, "前。"),
            segment("s2", "item/text/a.xhtml", 3, "𠮟る。")))
        val script = chapterScript(chapter, reader(listOf(Triple("a", "item/text/a.xhtml", 0)), "item/text/a.xhtml" to
            "<p data-reader-block-index='1'>前。</p><div><img src='../image/one.jpg' alt='挿絵' data-reader-block-index='2'></div>" +
            "<p data-reader-block-index='3'><img class='gaiji' src='../image/g.png' alt='𠮟'>る。</p>"), true, size)
        assertEquals(listOf(ScriptItem.Sentence(0), ScriptItem.Illustration(ScriptIllustration("assets/item/image/one.jpg", "挿絵", 400, 300)),
            ScriptItem.Sentence(1)), script.items)
        assertEquals(listOf(0, 2), script.itemIndexOfCue.toList())
        assertEquals(listOf("assets/item/image/one.jpg"), sizes)
    }

    @Test fun `chapters sharing a file split images at the canonical chapter start`() {
        val first = Chapter("a", "A", ChapterAudio("", "unused.srt", 0), listOf(segment("s1", "item/text/a.xhtml", 1, "一。")))
        val second = Chapter("b", "B", ChapterAudio("", "unused.srt", 0), listOf(segment("s2", "item/text/a.xhtml", 6, "二。")))
        val book = reader(listOf(Triple("b", "item/text/a.xhtml", 5), Triple("a", "item/text/a.xhtml", 0)),
            "item/text/a.xhtml" to "<p data-reader-block-index='1'>一。</p><img src='../image/a.jpg' data-reader-block-index='4'>" +
                "<p data-reader-block-index='6'>二。</p><img src='../image/b.jpg' data-reader-block-index='7'>",
            "item/text/plate.xhtml" to "<svg data-reader-block-index='1'><image xlink:href='../image/plate.jpg'></image></svg>")
        assertEquals(listOf("assets/item/image/a.jpg"), chapterScript(first, book, true, size).items
            .filterIsInstance<ScriptItem.Illustration>().map { it.image.file })
        val items = chapterScript(second, book, true, size).items
        assertEquals(ScriptItem.Sentence(0), items.first())
        assertEquals(listOf("assets/item/image/b.jpg", "assets/item/image/plate.jpg"),
            items.filterIsInstance<ScriptItem.Illustration>().map { it.image.file })
    }

    @Test fun `turning illustrations off keeps only sentences and reads no image`() {
        val chapter = Chapter("a", "A", ChapterAudio("", "unused.srt", 0), listOf(segment("s1", "item/text/a.xhtml", 2, "文。")))
        val script = chapterScript(chapter, reader(listOf(Triple("a", "item/text/a.xhtml", 0)), "item/text/a.xhtml" to
            "<img src='../image/one.jpg' data-reader-block-index='1'><p data-reader-block-index='2'>文。</p>"), false, size)
        assertEquals(listOf(ScriptItem.Sentence(0)), script.items)
        assertTrue(sizes.isEmpty())
    }

    @Test fun `an image outside any reader block is a contract error`() {
        val chapter = Chapter("a", "A", ChapterAudio("", "unused.srt", 0), listOf(segment("s1", "item/text/a.xhtml", 1, "文。")))
        assertTrue(runCatching { chapterScript(chapter, reader(listOf(Triple("a", "item/text/a.xhtml", 0)), "item/text/a.xhtml" to
            "<p data-reader-block-index='1'>文。</p><img src='../image/loose.jpg'>"), true, size) }.isFailure)
    }

    @Test fun `asset paths resolve relative to the section and keep escaped names`() {
        assertEquals("assets/item/image/カバー 1.jpg", readerAssetPath("item/text", "../image/%E3%82%AB%E3%83%90%E3%83%BC%201.jpg"))
        assertEquals("assets/cover.png", readerAssetPath("", "cover.png"))
        assertTrue(runCatching { packageFile(java.io.File("root"), readerAssetPath("item/text", "../../../outside.jpg")) }.isFailure)
    }
}
