package com.audiobookmaker.player

import org.json.JSONArray
import org.json.JSONObject
import org.jsoup.Jsoup
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36])
class ReaderRubyTest {
    @Test fun `ruby preserves base text entities nested markup and ignores fallback parentheses`() {
        val block = readRubyBlock(Jsoup.parse("<p>　<ruby><b>漢字</b><rp>(</rp><rt>かんじ</rt><rp>)</rp></ruby>&amp;<ruby>本<rt>ほん</rt>棚<rt>だな</rt></ruby>。</p>").selectFirst("p")!!)
        assertEquals("漢字&本棚。", block.text)
        assertEquals(listOf(RubyAnnotation(0, 2, "かんじ"), RubyAnnotation(3, 4, "ほん"), RubyAnnotation(4, 5, "だな")), block.ruby)
        val explicit = readRubyBlock(Jsoup.parse("<p><ruby><rb>東</rb><rb>京</rb><rt>とう</rt><rt>きょう</rt></ruby></p>").selectFirst("p")!!)
        assertEquals(listOf(RubyAnnotation(0, 1, "とう"), RubyAnnotation(1, 2, "きょう")), explicit.ruby)
    }

    private fun reader(html: String) = JSONObject().put("sections", JSONArray().put(JSONObject()
        .put("path", "chapter.xhtml").put("html", html)))

    @Test fun `package code point offsets resolve ruby after supplementary characters without changing identity or timing`() {
        val segment = PackageSegment("stable-uid", 7, 100, 200, "本。", SegmentSource("chapter.xhtml", 3, 2, 4))
        val chapter = Chapter("chapter", "Test", ChapterAudio("unused", "unused.srt", 200), listOf(segment))
        val cue = chapterScriptCues(chapter, reader("<p data-reader-block-index='3'>😀。<ruby>本<rt>ほん</rt></ruby>。</p>")).single()
        assertEquals(ScriptCue(100, 200, "本。", "stable-uid", listOf(RubyAnnotation(0, 1, "ほん"))), cue)
    }

    @Test fun `missing block mismatched text and split ruby are explicit errors`() {
        val segment = PackageSegment("stable-uid", 7, 100, 200, "本。", SegmentSource("chapter.xhtml", 3, 0, 2))
        val chapter = Chapter("chapter", "Test", ChapterAudio("unused", "unused.srt", 200), listOf(segment))
        for (html in listOf("<p>本。</p>", "<p data-reader-block-index='3'>別。</p>",
            "<p data-reader-block-index='3'><ruby>本。棚<rt>ほんだな</rt></ruby></p>")) {
            assertTrue(runCatching { chapterScriptCues(chapter, reader(html)) }.isFailure)
        }
    }

    @Test fun `plain text continues to display without adding readings`() {
        val segment = PackageSegment("uid", 1, 0, 100, "문장 & 1", SegmentSource("chapter.xhtml", 1, 0, 6))
        val cue = chapterScriptCues(Chapter("ch", "", ChapterAudio("", "unused.srt", 100), listOf(segment)),
            reader("<p data-reader-block-index='1'>문장 &amp; 1</p>")).single()
        assertEquals(segment.text, cue.text)
        assertTrue(cue.ruby.isEmpty())
    }
}
