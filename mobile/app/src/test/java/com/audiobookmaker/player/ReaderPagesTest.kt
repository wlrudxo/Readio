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
class ReaderPagesTest {
    /** A stand-in measurer: fixed-width glyphs, so line breaks depend only on the text size like the real engine. */
    private fun measure(paragraphs: List<List<Int>>, textSize: Int, width: Int = 360): List<MeasuredBlock> {
        val perLine = width / textSize
        var sentence = 0
        return paragraphs.map { lengths ->
            var offset = 0
            val starts = lengths.map { length -> ("s${sentence++}" to offset / perLine).also { offset += length } }
            MeasuredBlock.Text(List((offset + perLine - 1) / perLine) { textSize * 16 / 10 }, starts)
        }
    }

    private val book = List(40) { paragraph -> List(1 + paragraph % 4) { 12 + (paragraph * 7 + it * 13) % 50 } }

    @Test fun `pages hold whole lines in order and never overflow`() {
        val blocks = measure(book, 20)
        val pages = paginate(blocks, 360, 600, 10)
        assertEquals(pages, paginate(blocks, 360, 600, 10))
        val lines = pages.flatMap { page -> page.pieces.map { it as PagePiece.Lines }.map { Triple(it.block, it.from, it.to) } }
        var expected = 0 to 0
        lines.forEach { (block, from, to) ->
            if (from == 0) assertEquals(expected.first, block) else assertEquals(expected, block to from)
            expected = if (to == (blocks[block] as MeasuredBlock.Text).lineHeights.size) block + 1 to 0 else block to to
        }
        assertEquals(blocks.size, expected.first)
        pages.forEach { page ->
            val last = page.pieces.last() as PagePiece.Lines
            val height = (blocks[last.block] as MeasuredBlock.Text).lineHeights.subList(last.from, last.to).sum()
            assertTrue(last.top + height <= 600)
        }
        assertEquals((0 until book.sumOf { it.size }).map { "s$it" }, pages.flatMap { it.starts })
    }

    @Test fun `saved page anchor restores the same page`() {
        val pages = paginate(measure(book, 20), 360, 600, 10)
        assertTrue(pages.size > 5)
        pages.forEachIndexed { index, page ->
            val restored = pageOf(pages, page.anchor!!)!!
            assertTrue(restored == index || page.anchor in pages[restored].starts)
        }
    }

    @Test fun `changing the text size keeps the anchor sentence on screen`() {
        val small = paginate(measure(book, 16), 360, 600, 10)
        for (size in listOf(18, 24, 30)) {
            val large = paginate(measure(book, size), 360, 600, 10)
            small.forEach { page ->
                val uid = page.anchor!!
                val target = large[pageOf(large, uid)!!]
                assertTrue("$uid at $size", uid in target.starts || target.anchor == uid)
            }
        }
    }

    @Test fun `a sentence longer than a page anchors the page it continues on`() {
        val pages = paginate(listOf(MeasuredBlock.Text(List(30) { 30 }, listOf("long" to 0, "after" to 29))), 300, 300, 0)
        assertEquals(listOf("long", "long", "after"), pages.map { it.anchor })
        assertEquals(listOf("after"), pages.last().starts)
        assertEquals(0, pageOf(pages, "long"))
        assertEquals(2, pageOf(pages, "after"))
    }

    @Test fun `large pictures take a fitted page, small ones stay inline`() {
        val blocks = listOf(MeasuredBlock.Text(listOf(30, 30), listOf("a" to 0)),
            MeasuredBlock.Image(100, 50),
            MeasuredBlock.Image(1200, 1800),
            MeasuredBlock.Text(listOf(30), listOf("b" to 0)))
        val pages = paginate(blocks, 400, 700, 10, imageScale = 2f)
        assertEquals(3, pages.size)
        assertEquals(PagePiece.Picture(1, 70, 200, 100), pages[0].pieces[1])
        assertEquals(listOf(PagePiece.Picture(2, 50, 400, 600)), pages[1].pieces)
        assertEquals("a", pages[1].anchor)
        assertEquals("b", pages[2].anchor)
    }

    @Test fun `a sentence before a full page picture restores to the text`() {
        val pages = paginate(listOf(MeasuredBlock.Text(listOf(30), listOf("a" to 0, "b" to 0)),
            MeasuredBlock.Image(800, 1200)), 400, 700, 10)
        assertEquals("b", pages[1].anchor)
        assertEquals(0, pageOf(pages, "b"))
    }

    @Test fun `an image only chapter shows one picture per page`() {
        val pages = paginate(List(3) { MeasuredBlock.Image(800, 1200) }, 400, 700, 10)
        assertEquals(3, pages.size)
        pages.forEach { assertEquals(1, it.pieces.size); assertEquals(null, it.anchor) }
        assertEquals(1, paginate(emptyList(), 400, 700, 10).size)
    }

    @Test fun `sentences of one block flow as a passage keeping the text between them`() {
        val html = """<p data-reader-block-index="0">「<ruby>雨<rt>あめ</rt></ruby>だ」 彼は言った。</p><img src="../image/a.jpg" data-reader-block-index="1"/>""" +
            """<p data-reader-block-index="2">次。</p>"""
        val reader = JSONObject().put("spine_paths", JSONArray(listOf("item/text/a.xhtml")))
            .put("chapters", JSONArray(listOf(JSONObject().put("chapter_uid", "c").put("path", "item/text/a.xhtml").put("block_index", 0))))
            .put("sections", JSONArray(listOf(JSONObject().put("path", "item/text/a.xhtml").put("asset_base_path", "item/text").put("html", html))))
        fun segment(uid: String, block: Int, start: Int, text: String) =
            PackageSegment(uid, 1, 0, 0, text, SegmentSource("item/text/a.xhtml", block, start, start + text.length))
        val chapter = Chapter("c", "c", null, listOf(segment("u1", 0, 0, "「雨だ」"), segment("u2", 0, 5, "彼は言った。"), segment("u3", 2, 0, "次。")))
        val blocks = chapterRubyBlocks(chapter, reader)
        val script = chapterScript(chapter, reader, true, { 400 to 300 }, chapterScriptCues(chapter, blocks))
        val result = readerBlocks(chapter, script, blocks)
        assertEquals(3, result.size)
        val first = result[0] as ReaderBlock.Passage
        assertEquals("「雨だ」 彼は言った。", first.text)
        assertEquals(listOf(RubyAnnotation(1, 2, "あめ")), first.ruby)
        assertEquals(listOf(PassageSentence("u1", 0, 4), PassageSentence("u2", 5, 11)), first.sentences)
        assertEquals("assets/item/image/a.jpg", (result[1] as ReaderBlock.Picture).image.file)
        assertEquals("次。", (result[2] as ReaderBlock.Passage).text)
    }

    @Test fun `shelf filters split cloud, audio and reading books`() {
        fun book(id: String, audio: Boolean, opened: Long) = Book(id, id,
            listOf(Chapter("c", "c", if (audio) ChapterAudio("a.opus", "a.json", 1000) else null,
                listOf(PackageSegment("u-$id", 1, 0, 0, "本文", SegmentSource("p", 0, 0, 2))))),
            "c", 0, 1f, 0, emptyList(), 1, null, null, lastOpened = opened)
        val cloudOnly = CatalogBook("cloud", "雲", "著者", 1, "cloud-v1.abk", 10, null, 1, 1, 10)
        val entries = mergeShelf(listOf(book("read", false, 5), book("audio", true, 0)), listOf(cloudOnly))
        val ordered = sortShelf(entries, true)
        fun ids(filter: ShelfFilter, query: String = "") = filterShelf(ordered, query, filter).map { it.id }
        assertEquals(listOf("audio", "read", "cloud"), ids(ShelfFilter.ALL))
        assertEquals(listOf("read"), ids(ShelfFilter.READING))
        assertEquals(listOf("audio", "cloud"), ids(ShelfFilter.AUDIO))
        assertEquals(listOf("audio", "read"), ids(ShelfFilter.DOWNLOADED))
        assertEquals(listOf("cloud"), ids(ShelfFilter.ALL, "著者"))
    }

    @Test fun `title order reads volume numbers as numbers`() {
        val titles = listOf("物語 第10巻", "物語 第2巻", "物語 第1巻", "Alpha", "物語 第02巻 上", "物語 第02巻", "alpha")
        val entries = mergeShelf(emptyList(), titles.mapIndexed { i, title ->
            CatalogBook("$i", title, null, 1, "$i.abk", 0, null, 1, 0, 100)
        }.reversed())
        assertEquals(listOf("3", "6", "2", "1", "5", "4", "0"), sortShelf(entries, true).map { it.id })
    }
}
