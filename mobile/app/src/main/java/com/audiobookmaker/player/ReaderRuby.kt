package com.audiobookmaker.player

import org.json.JSONObject
import org.jsoup.Jsoup
import org.jsoup.nodes.Element
import org.jsoup.nodes.Node
import org.jsoup.nodes.TextNode

/** Offsets are UTF-16, as required by Compose; package offsets are Unicode code points. */
data class RubyAnnotation(val start: Int, val end: Int, val reading: String)
internal data class RubyBlock(val text: String, val ruby: List<RubyAnnotation>)

internal fun readRubyBlock(block: Element): RubyBlock {
    val text = StringBuilder()
    val ruby = mutableListOf<RubyAnnotation>()
    fun annotate(start: Int, reading: String) {
        if (reading.isNotBlank()) {
            requireValid(text.length > start, R.string.ruby_missing)
            ruby += RubyAnnotation(start, text.length, reading)
        }
    }
    fun visit(node: Node) {
        when (node) {
            is TextNode -> text.append(node.wholeText)
            is Element -> when (node.normalName()) {
                "script", "style", "rt", "rp" -> Unit
                "img" -> if (node.classNames().any { it in setOf("gaiji", "gaiji-line", "gaiji-wide") }) text.append(node.attr("alt"))
                "ruby" -> {
                    val bases = node.children().filter { it.normalName() == "rb" }
                    if (bases.isNotEmpty()) {
                        val readings = node.select("rt")
                        requireValid(readings.size == bases.size || readings.size == 1, R.string.ruby_structure)
                        val groupStart = text.length
                        bases.forEachIndexed { index, base ->
                            val start = text.length
                            base.childNodes().forEach(::visit)
                            if (readings.size == bases.size) annotate(start, readings[index].text())
                        }
                        if (readings.size == 1 && bases.size > 1) annotate(groupStart, readings.single().text())
                    } else {
                        var start = text.length
                        node.childNodes().forEach { child ->
                            if (child is Element && child.normalName() == "rt") {
                                annotate(start, child.text())
                                start = text.length
                            } else visit(child)
                        }
                    }
                }
                else -> node.childNodes().forEach(::visit)
            }
        }
    }
    visit(block)
    val raw = text.toString()
    val leading = raw.length - raw.trimStart().length
    return RubyBlock(raw.trim(), ruby.map { it.copy(start = it.start - leading, end = it.end - leading) })
}

/** Parsed text of every reader block that holds one of [chapter]'s sentences, keyed by (spine path, block index). */
internal fun chapterRubyBlocks(chapter: Chapter, reader: JSONObject): Map<Pair<String, Int>, RubyBlock> {
    val paths = chapter.segments.map { it.source.path }.toSet()
    val sections = reader.getJSONArray("sections")
    val blocks = mutableMapOf<Pair<String, Int>, RubyBlock>()
    val needed = chapter.segments.map { it.source.path to it.source.blockIndex }.toSet()
    for (index in 0 until sections.length()) {
        val section = sections.getJSONObject(index)
        val path = section.getString("path")
        if (path !in paths) continue
        Jsoup.parse(section.getString("html")).select("[data-reader-block-index]").forEach { block ->
            val key = path to block.attr("data-reader-block-index").toInt()
            if (key in needed) {
                requireValid(key !in blocks, R.string.text_duplicate, key)
                blocks[key] = readRubyBlock(block)
            }
        }
    }
    return blocks
}

internal fun chapterScriptCues(chapter: Chapter, reader: JSONObject): List<ScriptCue> =
    chapterScriptCues(chapter, chapterRubyBlocks(chapter, reader))

internal fun chapterScriptCues(chapter: Chapter, blocks: Map<Pair<String, Int>, RubyBlock>): List<ScriptCue> {
    return chapter.segments.map { segment ->
        val source = segment.source
        val block = blocks.getValue(source.path to source.blockIndex)
        val start = block.text.offsetByCodePoints(0, source.start)
        val end = block.text.offsetByCodePoints(0, source.end)
        requireValid(block.text.substring(start, end) == segment.text, R.string.text_mismatch, segment.uid)
        val annotations = block.ruby.filter { it.start < end && it.end > start }.map {
            requireValid(it.start >= start && it.end <= end, R.string.ruby_boundary, segment.uid)
            it.copy(start = it.start - start, end = it.end - start)
        }
        ScriptCue(segment.startMs, segment.endMs, segment.text, segment.uid, annotations)
    }
}
