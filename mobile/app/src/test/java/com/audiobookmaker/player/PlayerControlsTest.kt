package com.audiobookmaker.player

import org.junit.Assert.*
import org.junit.Test

class PlayerControlsTest {
    private fun chapter(vararg ranges: Pair<Long, Long>) = Chapter("c", "챕터", ChapterAudio("c.opus", "unused.srt", 10_000),
        ranges.mapIndexed { index, (start, end) -> PackageSegment("s$index", index + 1, start, end, "문장 $index", SegmentSource("c.xhtml", index, 0, 1)) })

    @Test fun `sentence steps skip silent segments, restart the current one, and end past the last`() {
        // The 2000..2000 segment has no audio and is never a target.
        val chapter = chapter(0L to 1000L, 1000L to 2000L, 2000L to 2000L, 2000L to 4000L)
        assertEquals(1000L, sentenceStep(chapter, 200, forward = true))
        assertEquals(2000L, sentenceStep(chapter, 1000, forward = true))
        assertNull(sentenceStep(chapter, 2500, forward = true))
        // Early in a sentence goes to the previous one; later restarts the current one.
        assertEquals(1000L, sentenceStep(chapter, 2500, forward = false))
        assertEquals(2000L, sentenceStep(chapter, 3600, forward = false))
        assertEquals(0L, sentenceStep(chapter, 500, forward = false))
    }

    @Test fun `a shake needs a strong jolt and counts once per cooldown`() {
        val gesture = ShakeGesture(thresholdG = 2.5f, cooldownMs = 1_500)
        assertFalse(gesture.accept(0f, 0f, 9.8f, 0))
        assertTrue(gesture.accept(30f, 0f, 9.8f, 100))
        assertFalse(gesture.accept(30f, 0f, 9.8f, 1_000))
        assertTrue(gesture.accept(0f, 30f, 9.8f, 1_700))
    }
}
