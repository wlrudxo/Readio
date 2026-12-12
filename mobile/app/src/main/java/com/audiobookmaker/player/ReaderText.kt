package com.audiobookmaker.player

import android.graphics.Canvas as AndroidCanvas
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.Typeface
import android.os.LocaleList
import android.text.Layout
import android.text.StaticLayout
import android.text.TextPaint
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.runtime.Composable
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFontFamilyResolver
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.text
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontSynthesis
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp
import java.util.Locale
import kotlin.math.ceil

/** Measure and wrap plain text first; ruby is drawn above it without changing glyph spacing.
 *  [underline] is drawn under each wrapped line, so marking a sentence never rewraps it. */
@Composable
internal fun ReaderText(text: String, ruby: List<RubyAnnotation>, textSize: Int, fontFamily: FontFamily,
    color: Color, modifier: Modifier = Modifier, fontWeight: FontWeight = FontWeight.Normal,
    underline: Color? = null, onTextLayout: (ReaderLayout) -> Unit = {}) {
    val density = LocalDensity.current
    val size = with(density) { textSize.sp.toPx() }
    val typeface = LocalFontFamilyResolver.current.resolve(fontFamily, fontWeight, FontStyle.Normal, FontSynthesis.All).value as Typeface
    val locales = LocaleList.getDefault()
    BoxWithConstraints(modifier.semantics { this.text = AnnotatedString(text) }) {
        val paragraph = remember(text, ruby, size, typeface, color, constraints.maxWidth, locales) {
            readerParagraph(text, ruby, size, typeface, color.toArgb(), constraints.maxWidth, locales)
        }
        SideEffect { onTextLayout(paragraph.layout) }
        Canvas(Modifier.fillMaxWidth().height(with(density) { paragraph.layout.height.toDp() })) {
            paragraph.draw(drawContext.canvas.nativeCanvas)
            underline?.let { stroke ->
                paragraph.layout.lines.forEach { line ->
                    val y = line.textTop + line.native.getLineBaseline(0) + size * 0.18f
                    drawLine(stroke, Offset(line.native.getLineLeft(0), y), Offset(line.native.getLineRight(0), y), strokeWidth = size * 0.07f)
                }
            }
        }
    }
}

internal fun readerParagraph(text: String, ruby: List<RubyAnnotation>, size: Float, typeface: Typeface,
    color: Int, width: Int, locales: LocaleList): ReaderParagraph {
    val paint = TextPaint(Paint.ANTI_ALIAS_FLAG).apply {
        textSize = size
        this.typeface = typeface
        this.color = color
        // Japanese wrapping and fallback glyphs must not depend on the phone's UI language.
        textLocales = if (text.any { it in '\u3040'..'\u30ff' }) LocaleList(Locale.JAPANESE) else locales
    }
    val advances = FloatArray(text.length)
    paint.getTextWidths(text, advances)
    var top = 0
    val lines = readerLineRanges(text, advances, width.toFloat(), ruby).map { range ->
        val lineText = text.substring(range.start, range.drawEnd)
        val annotations = ruby.filter { it.start >= range.start && it.end <= range.drawEnd }
            .map { it.copy(start = it.start - range.start, end = it.end - range.start) }
        val linePaint = TextPaint(paint)
        fun buildLine(): StaticLayout {
            // Only paint one already-wrapped line; the platform cannot choose new breaks.
            val drawWidth = maxOf(width, ceil(Layout.getDesiredWidth(lineText, linePaint)).toInt() + 2)
            return StaticLayout.Builder.obtain(lineText, 0, lineText.length, linePaint, drawWidth)
                .setIncludePad(false)
                .setHyphenationFrequency(Layout.HYPHENATION_FREQUENCY_NONE)
                .setAlignment(Layout.Alignment.ALIGN_NORMAL)
                .setUseBoundsForWidth(false)
                .setUseLineSpacingFromFallbacks(true)
                .build().also {
                    check(it.lineCount == 1) { "Measured reader line wrapped unexpectedly: ${range.start}..${range.end}" }
                }
        }
        var native = buildLine()
        if (range.justify) {
            val naturalWidth = native.getLineRight(0)
            // Measure the renderer's spacing, including its treatment of punctuation at edges.
            linePaint.letterSpacing = 1f / size
            val spacingUnits = buildLine().getLineRight(0) - naturalWidth
            // Only distribute a small remainder after filling a line. Never stretch a short line.
            val gap = if (spacingUnits > 0f)
                ((width - naturalWidth) / spacingUnits).coerceIn(0f, size * 0.12f) else 0f
            linePaint.letterSpacing = gap / size
            native = buildLine()
        }
        val readings = annotations.map { ReaderRuby(lineText, it, linePaint, native) }
        val extraTop = readings.maxOfOrNull { maxOf(0, -it.inkTop) } ?: 0
        val height = maxOf(native.height + extraTop, ceil(size * 1.6f).toInt())
        ReaderLine(range, native, readings, top, height, extraTop).also { top += height }
    }
    return ReaderParagraph(ReaderLayout(text, paint, width, lines))
}

internal data class ReaderLine(val range: ReaderLineRange, val native: StaticLayout,
    val ruby: List<ReaderRuby>, val top: Int, val height: Int, val extraTop: Int) {
    val textTop get() = top + extraTop + (height - native.height - extraTop) / 2
}

/** Source offsets are retained even though each visual line is drawn separately. */
internal class ReaderLayout(val text: String, val paint: TextPaint, val width: Int, val lines: List<ReaderLine>) {
    val lineCount get() = lines.size
    val height get() = lines.last().let { it.top + it.height }
    fun getLineStart(line: Int) = lines[line].range.start
    fun getLineEnd(line: Int) = lines[line].range.end
    fun getLineTop(line: Int) = lines[line].top
    fun getLineBottom(line: Int) = lines[line].top + lines[line].height
    fun getLineRight(line: Int) = lines[line].native.getLineRight(0)
    fun getPrimaryHorizontal(offset: Int): Float {
        val line = lines.last { it.range.start <= offset }
        return line.native.getPrimaryHorizontal((offset - line.range.start).coerceAtMost(line.native.text.length))
    }
}

internal class ReaderParagraph(val layout: ReaderLayout) {
    fun draw(canvas: AndroidCanvas) { layout.lines.forEach { drawLine(canvas, it) } }

    /** Lines [from] until [to], with line [from] at the canvas top; a page shows a slice of the paragraph. */
    fun drawLines(canvas: AndroidCanvas, from: Int, to: Int) {
        canvas.save()
        canvas.translate(0f, -layout.lines[from].top.toFloat())
        for (index in from until to) drawLine(canvas, layout.lines[index])
        canvas.restore()
    }

    private fun drawLine(canvas: AndroidCanvas, line: ReaderLine) {
        canvas.save()
        canvas.translate(0f, line.textTop.toFloat())
        line.native.draw(canvas)
        line.ruby.forEachIndexed { index, span ->
            val center = span.x + span.advance / 2
            fun neighbour(other: ReaderRuby?) = other?.let { it.x + it.advance / 2 }
            val left = neighbour(line.ruby.getOrNull(index - 1))?.let { (it + center) / 2 } ?: 0f
            val right = neighbour(line.ruby.getOrNull(index + 1))?.let { (it + center) / 2 } ?: layout.width.toFloat()
            span.drawReading(canvas, left, right)
        }
        canvas.restore()
    }
}

internal class ReaderRuby(text: String, val annotation: RubyAnnotation, paint: TextPaint, layout: StaticLayout) {
    private val base = text.substring(annotation.start, annotation.end)
    private val readingPaint = TextPaint(paint).apply { textSize *= 0.5f; letterSpacing = 0f }
    private val baseBounds = Rect().also { paint.getTextBounds(base, 0, base.length, it) }
    private val readingBounds = Rect().also { readingPaint.getTextBounds(annotation.reading, 0, annotation.reading.length, it) }
    private val readingWidth = readingPaint.measureText(annotation.reading)
    private val readingBaseline = layout.getLineBaseline(0) + baseBounds.top - 1f - readingBounds.bottom
    val inkTop = (readingBaseline + readingBounds.top).toInt()
    val x = layout.getPrimaryHorizontal(annotation.start)
    val advance = layout.getPrimaryHorizontal(annotation.end) - x

    fun drawReading(canvas: AndroidCanvas, leftLimit: Float, rightLimit: Float) {
        val visibleWidth = minOf(readingWidth, rightLimit - leftLimit)
        val readingX = (x + (advance - visibleWidth) / 2).coerceIn(leftLimit, rightLimit - visibleWidth)
        canvas.save()
        canvas.scale(visibleWidth / readingWidth, 1f, readingX, readingBaseline)
        canvas.drawText(annotation.reading, readingX, readingBaseline, readingPaint)
        canvas.restore()
    }
}
