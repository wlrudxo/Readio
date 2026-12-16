package com.audiobookmaker.player

import android.content.Context
import androidx.annotation.StringRes
import org.json.JSONObject
import java.io.File
import java.io.InputStream
import java.security.MessageDigest
import java.util.zip.ZipInputStream

// Package and reader parsers have no Android context. Resolve the message when it is shown.
internal class InvalidContent(@StringRes val reason: Int, vararg val args: Any) : IllegalArgumentException()

internal fun requireValid(valid: Boolean, @StringRes reason: Int, vararg args: Any) {
    if (!valid) throw InvalidContent(reason, *args)
}

internal fun Throwable.displayMessage(context: Context): String? =
    if (this is InvalidContent) context.getString(reason, *args) else message

data class SegmentSource(val path: String, val blockIndex: Int, val start: Int, val end: Int)
data class PackageSegment(val uid: String, val number: Int, val startMs: Long, val endMs: Long, val text: String, val source: SegmentSource)
data class ChapterAudio(val file: String, val subtitleFile: String, val durationMs: Long)
data class Chapter(val id: String, val title: String, val audio: ChapterAudio?, val segments: List<PackageSegment>) {
    val durationMs: Long get() = audio?.durationMs ?: 0
    val characterCount: Int get() = segments.sumOf { it.text.codePointCount(0, it.text.length) }
}
data class PackageContent(val id: String, val title: String, val version: Int, val cover: String?,
    val chapters: List<Chapter>, val description: String? = null, val notesFile: String? = null)
data class SentenceAnchor(val uid: String, val offsetMs: Long)
data class ResolvedPosition(val chapterId: String, val positionMs: Long)

internal fun packageFile(root: File, relative: String): File {
    requireValid(relative.isNotBlank() && !relative.startsWith('/') && '\\' !in relative && ':' !in relative &&
        relative.split('/').none { it == ".." || it == "." || it.isEmpty() }, R.string.package_path, relative)
    val file = File(root, relative).canonicalFile
    requireValid(file.toPath().startsWith(root.canonicalFile.toPath()), R.string.package_escape)
    return file
}

/** Stage every file before publication. No package path can escape staging. */
internal fun extractPackage(input: InputStream, root: File, progress: (Long) -> Unit) {
    val names = mutableSetOf<String>()
    var total = 0L
    ZipInputStream(input.buffered()).use { zip ->
        while (true) {
            val entry = zip.nextEntry ?: break
            val name = entry.name.removeSuffix("/")
            requireValid(names.add(name) && names.size <= 100_000, R.string.package_files)
            val target = packageFile(root, name)
            if (entry.isDirectory) target.mkdirs() else {
                target.parentFile!!.mkdirs()
                target.outputStream().use { output ->
                    val buffer = ByteArray(128 * 1024)
                    while (true) {
                        val count = zip.read(buffer)
                        if (count < 0) break
                        total += count
                        requireValid(total <= 20L * 1024 * 1024 * 1024, R.string.package_size)
                        output.write(buffer, 0, count)
                    }
                    output.fd.sync()
                }
            }
            zip.closeEntry() // Includes ZIP CRC verification.
            progress(total / (1024 * 1024))
        }
    }
}

internal fun decodePackage(data: JSONObject): PackageContent {
    val schema = data.getInt("schema_version")
    requireValid(schema in 2..3, R.string.package_version)
    val id = data.getString("book_id")
    requireValid(id.isNotBlank() && id !in setOf(".", "..") && id.none { it in "/\\:" || it.code < 32 }, R.string.package_id)
    val version = data.getInt("package_version")
    requireValid(version >= 1, R.string.package_number)
    val book = data.getJSONObject("book")
    val title = book.getString("title")
    val description = book.optJSONObject("metadata")?.takeUnless { it.isNull("description") }?.getString("description")
    val notesFile = if (data.isNull("notes_file")) null else data.getString("notes_file")
    requireValid(title.isNotBlank(), R.string.package_title)
    val entries = data.getJSONArray("chapters")
    val chapterIds = mutableSetOf<String>()
    val segmentIds = mutableSetOf<String>()
    var previousOrder = -1
    val chapters = (0 until entries.length()).map { index ->
        val row = entries.getJSONObject(index)
        val uid = row.getString("chapter_uid")
        val order = row.getInt("chapter_index")
        requireValid(uid.isNotBlank() && chapterIds.add(uid) && order > previousOrder, R.string.package_chapters)
        previousOrder = order
        val rows = row.getJSONArray("items")
        val hasAudio = row.has("audio_file")
        requireValid((schema != 2 || hasAudio) && listOf("subtitle_file", "duration_ms").all { row.has(it) == hasAudio }, R.string.package_fields)
        var previousEnd = 0L
        val segments = (0 until rows.length()).map { n ->
            val item = rows.getJSONObject(n)
            requireValid(hasAudio || listOf("start_ms", "end_ms", "duration_ms").none(item::has), R.string.package_text_timing)
            val segment = PackageSegment(item.getString("segment_uid"), item.getInt("segment_no"),
                if (hasAudio) item.getLong("start_ms") else 0, if (hasAudio) item.getLong("end_ms") else 0, item.getString("text"),
                SegmentSource(item.getString("path"), item.getInt("block_index"), item.getInt("text_start"), item.getInt("text_end")))
            requireValid(segment.uid.isNotBlank() && segmentIds.add(segment.uid) && segment.number > 0 &&
                segment.startMs >= previousEnd && segment.endMs >= segment.startMs, R.string.package_timing)
            previousEnd = segment.endMs
            segment
        }
        val audio = if (hasAudio) {
            val duration = row.getLong("duration_ms")
            requireValid(segments.isNotEmpty() && duration > 0 && duration == previousEnd, R.string.package_duration)
            ChapterAudio(row.getString("audio_file"), row.getString("subtitle_file"), duration)
        } else null
        Chapter(uid, row.getString("chapter_title"), audio, segments)
    }
    requireValid(chapters.isNotEmpty(), R.string.package_empty)
    return PackageContent(id, title, version, if (data.isNull("cover_file")) null else data.getString("cover_file"),
        chapters, description, notesFile)
}

internal fun validatePackage(root: File): PackageContent {
    val manifest = JSONObject(packageFile(root, "manifest.json").readText(Charsets.UTF_8))
    val content = decodePackage(manifest)
    val reader = JSONObject(packageFile(root, "reader.json").readText(Charsets.UTF_8))
    val locations = reader.getJSONObject("segment_uid_index")
    val chapterRows = manifest.getJSONArray("chapters")
    if (manifest.getInt("schema_version") == 3) {
        val boundaries = reader.getJSONArray("chapters")
        requireValid((0 until boundaries.length()).map { boundaries.getJSONObject(it).getString("chapter_uid") } ==
            content.chapters.map { it.id }, R.string.package_boundary)
    }
    content.chapters.forEachIndexed { chapterIndex, chapter ->
        val row = chapterRows.getJSONObject(chapterIndex)
        chapter.audio?.let { audio ->
            requireValid(packageFile(root, audio.file).let { it.isFile && it.length() > 0 }, R.string.package_audio, chapter.title)
            requireValid(packageFile(root, audio.subtitleFile).let { it.isFile && it.length() > 0 }, R.string.package_subtitle)
        }
        chapter.segments.forEachIndexed { index, segment ->
            val location = locations.getJSONObject(segment.uid)
            val item = row.getJSONArray("items").getJSONObject(index)
            requireValid(location.getInt("segmentNo") == segment.number &&
                location.getString("path") == item.getString("path") &&
                location.getInt("blockIndex") == item.getInt("block_index") &&
                item.getInt("text_start") >= 0 && item.getInt("text_end") > item.getInt("text_start"), R.string.package_link, segment.uid)
        }
    }
    content.cover?.let { requireValid(packageFile(root, it).isFile, R.string.package_cover) }
    content.notesFile?.let { requireValid(packageFile(root, it).isFile, R.string.package_notes, it) }
    return content
}

/** Stable import identity, independent of ZIP compression and entry ordering. */
internal fun packageDigest(root: File): String {
    val digest = MessageDigest.getInstance("SHA-256")
    root.walkTopDown().filter { it.isFile }.sortedBy { it.relativeTo(root).invariantSeparatorsPath }.forEach { file ->
        digest.update(file.relativeTo(root).invariantSeparatorsPath.toByteArray(Charsets.UTF_8))
        digest.update(0.toByte())
        file.inputStream().buffered().use { input ->
            val buffer = ByteArray(128 * 1024)
            while (true) { val count = input.read(buffer); if (count < 0) break; digest.update(buffer, 0, count) }
        }
    }
    return digest.digest().joinToString("") { "%02x".format(it) }
}

internal fun anchorAt(chapter: Chapter, positionMs: Long): SentenceAnchor {
    requireValid(chapter.audio != null, R.string.chapter_silent)
    requireValid(positionMs in 0..chapter.durationMs, R.string.playback_outside)
    val segment = chapter.segments.lastOrNull { it.startMs <= positionMs } ?: chapter.segments.first()
    return SentenceAnchor(segment.uid, positionMs - segment.startMs)
}

internal fun PackageContent.resolvePlayback(anchor: SentenceAnchor): ResolvedPosition? =
    resolveAnchor(chapters.filter { it.audio != null }, anchor)

internal fun resolveAnchor(chapters: List<Chapter>, anchor: SentenceAnchor): ResolvedPosition? {
    for (chapter in chapters) {
        val index = chapter.segments.indexOfFirst { it.uid == anchor.uid }
        if (index < 0) continue
        val position = chapter.segments[index].startMs + anchor.offsetMs
        val end = chapter.segments.getOrNull(index + 1)?.startMs ?: chapter.durationMs
        if (position < (if (index == 0) 0 else chapter.segments[index].startMs) || position > end) return null
        return ResolvedPosition(chapter.id, position)
    }
    return null
}
