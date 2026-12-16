package com.audiobookmaker.player

import kotlin.math.roundToInt

/** A sentence inside a passage; offsets are UTF-16 in the passage text. */
internal data class PassageSentence(val uid: String, val start: Int, val end: Int)

/** Page-mode content: the sentences of one source block flow together as a paragraph; illustrations stand alone. */
internal sealed interface ReaderBlock {
    data class Passage(val text: String, val ruby: List<RubyAnnotation>, val sentences: List<PassageSentence>) : ReaderBlock
    data class Picture(val image: ScriptIllustration) : ReaderBlock
}

internal data class ReaderChapter(val script: ChapterScript, val blocks: List<ReaderBlock>)

/** Groups consecutive sentences of the same (path, block) into one passage, keeping the source text between them. */
internal fun readerBlocks(chapter: Chapter, script: ChapterScript, blocks: Map<Pair<String, Int>, RubyBlock>): List<ReaderBlock> {
    val result = mutableListOf<ReaderBlock>()
    var group = mutableListOf<PackageSegment>()
    fun flush() {
        if (group.isEmpty()) return
        val source = blocks.getValue(group[0].source.path to group[0].source.blockIndex)
        fun offset(codePoint: Int) = source.text.offsetByCodePoints(0, codePoint)
        val from = offset(group.first().source.start)
        val to = offset(group.last().source.end)
        result += ReaderBlock.Passage(source.text.substring(from, to),
            source.ruby.filter { it.start >= from && it.end <= to }.map { it.copy(start = it.start - from, end = it.end - from) },
            group.map { PassageSentence(it.uid, offset(it.source.start) - from, offset(it.source.end) - from) })
        group = mutableListOf()
    }
    for (item in script.items) when (item) {
        is ScriptItem.Sentence -> {
            val segment = chapter.segments[item.cue]
            val last = group.lastOrNull()?.source
            if (last != null && (last.path != segment.source.path || last.blockIndex != segment.source.blockIndex)) flush()
            group += segment
        }
        is ScriptItem.Illustration -> { flush(); result += ReaderBlock.Picture(item.image) }
    }
    flush()
    return result
}

/** Pixel sizes of a block for pagination, independent of fonts so the split can be tested exactly. */
internal sealed interface MeasuredBlock {
    /** [sentenceLines]: each sentence's uid with the line its text starts on. */
    data class Text(val lineHeights: List<Int>, val sentenceLines: List<Pair<String, Int>>) : MeasuredBlock
    data class Image(val width: Int, val height: Int) : MeasuredBlock
}

internal sealed interface PagePiece {
    val block: Int
    val top: Int
    /** Lines [from] until [to] of text block [block]. */
    data class Lines(override val block: Int, val from: Int, val to: Int, override val top: Int) : PagePiece
    data class Picture(override val block: Int, override val top: Int, val width: Int, val height: Int) : PagePiece
}

/** [starts] are the sentences beginning on this page. [anchor] is the reading position saved for it:
 *  the first sentence starting here, otherwise the sentence continuing from the previous page. */
internal data class ReaderPage(val pieces: List<PagePiece>, val anchor: String?, val starts: List<String>)

/**
 * Splits a chapter into pages of [width]×[height]. Text breaks only between measured lines. An image is shown at
 * [imageScale] px per image px, never wider than the page; one taller than [largeImage] of the page gets a page
 * of its own, fitted and centred. [gap] separates blocks on the same page.
 */
internal fun paginate(blocks: List<MeasuredBlock>, width: Int, height: Int, gap: Int,
    imageScale: Float = 1f, largeImage: Float = 0.5f): List<ReaderPage> {
    requireValid(width > 0 && height > 0, R.string.page_size_error, width, height)
    val pages = mutableListOf<ReaderPage>()
    var pieces = mutableListOf<PagePiece>()
    var starts = mutableListOf<String>()
    var y = 0
    var latest: String? = null
    var covering: String? = null
    fun close() {
        if (pieces.isEmpty()) return
        pages += ReaderPage(pieces, starts.firstOrNull() ?: covering, starts)
        pieces = mutableListOf(); starts = mutableListOf(); y = 0; covering = latest
    }
    fun nextTop() = if (pieces.isEmpty()) 0 else y + gap
    blocks.forEachIndexed { index, block ->
        when (block) {
            is MeasuredBlock.Image -> {
                val shownWidth = minOf(width.toFloat(), block.width * imageScale)
                val shownHeight = block.height * shownWidth / block.width
                if (shownHeight > height * largeImage) {
                    close()
                    val scale = minOf(width.toFloat() / block.width, height.toFloat() / block.height)
                    val fittedHeight = (block.height * scale).roundToInt()
                    pieces += PagePiece.Picture(index, (height - fittedHeight) / 2, (block.width * scale).roundToInt(), fittedHeight)
                    close()
                } else {
                    if (nextTop() + shownHeight > height) close()
                    val top = nextTop()
                    pieces += PagePiece.Picture(index, top, shownWidth.roundToInt(), shownHeight.roundToInt())
                    y = top + shownHeight.roundToInt()
                }
            }
            is MeasuredBlock.Text -> {
                val heights = block.lineHeights
                if (nextTop() + heights.first() > height) close()
                val startsAt = block.sentenceLines.groupBy({ it.second }, { it.first })
                var pieceTop = nextTop()
                var from = 0
                y = pieceTop
                heights.forEachIndexed { line, lineHeight ->
                    if (line > from && y + lineHeight > height) {
                        pieces += PagePiece.Lines(index, from, line, pieceTop)
                        close()
                        from = line; pieceTop = 0
                    }
                    startsAt[line]?.let { starts += it; latest = it.last() }
                    y += lineHeight
                }
                pieces += PagePiece.Lines(index, from, heights.size, pieceTop)
            }
        }
    }
    close()
    return pages.ifEmpty { listOf(ReaderPage(emptyList(), null, emptyList())) }
}

/** A picture or continuation may inherit an earlier sentence as its anchor. Restore its actual start. */
internal fun pageOf(pages: List<ReaderPage>, uid: String): Int? =
    pages.indexOfFirst { uid in it.starts }.takeIf { it >= 0 } ?: pages.indexOfFirst { it.anchor == uid }.takeIf { it >= 0 }
