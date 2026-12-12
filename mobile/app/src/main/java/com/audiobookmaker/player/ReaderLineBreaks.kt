package com.audiobookmaker.player

import android.icu.text.BreakIterator
import java.util.Locale

internal data class ReaderLineRange(val start: Int, val drawEnd: Int, val end: Int, val justify: Boolean)

/** Greedy wrapping uses measured advances and Unicode break opportunities, not OS phrase wrapping. */
internal fun readerLineRanges(text: String, advances: FloatArray, width: Float,
    ruby: List<RubyAnnotation>): List<ReaderLineRange> {
    fun boundaries(iterator: BreakIterator): Set<Int> {
        iterator.setText(text)
        val result = mutableSetOf<Int>()
        var offset = iterator.first()
        while (offset != BreakIterator.DONE) {
            if (ruby.none { offset > it.start && offset < it.end }) result += offset
            offset = iterator.next()
        }
        return result
    }
    val graphemes = boundaries(BreakIterator.getCharacterInstance(Locale.ROOT)).sorted()
    val breaks = boundaries(BreakIterator.getLineInstance(Locale.ROOT))
    val sums = FloatArray(advances.size + 1)
    advances.forEachIndexed { index, advance -> sums[index + 1] = sums[index] + advance }
    val lines = mutableListOf<ReaderLineRange>()
    var paragraphStart = 0
    while (paragraphStart <= text.length) {
        val paragraphEnd = text.indexOf('\n', paragraphStart).let { if (it < 0) text.length else it }
        val sourceEnd = if (paragraphEnd < text.length) paragraphEnd + 1 else paragraphEnd
        var start = paragraphStart
        if (start == paragraphEnd) lines += ReaderLineRange(start, start, sourceEnd, false)
        while (start < paragraphEnd) {
            var fitting = start
            var legal = start
            val candidates = graphemes.asSequence().filter { it > start && it <= paragraphEnd }
            for (end in candidates) {
                if (sums[end] - sums[start] > width) break
                fitting = end
                if (end in breaks) legal = end
            }
            val end = when {
                fitting == paragraphEnd -> paragraphEnd
                legal > start -> legal
                fitting > start -> fitting
                else -> graphemes.first { it > start }
            }
            lines += ReaderLineRange(start, end, if (end == paragraphEnd) sourceEnd else end, end < paragraphEnd)
            start = end
        }
        if (paragraphEnd == text.length) break
        paragraphStart = sourceEnd
    }
    return lines
}
