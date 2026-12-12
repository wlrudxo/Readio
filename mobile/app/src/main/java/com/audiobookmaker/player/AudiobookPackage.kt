package com.audiobookmaker.player

import org.json.JSONObject
import java.io.File
import java.io.InputStream
import java.security.MessageDigest
import java.util.zip.ZipInputStream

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
    require(relative.isNotBlank() && !relative.startsWith('/') && '\\' !in relative && ':' !in relative &&
        relative.split('/').none { it == ".." || it == "." || it.isEmpty() }) { "패키지 내부 경로 오류: $relative" }
    val file = File(root, relative).canonicalFile
    require(file.toPath().startsWith(root.canonicalFile.toPath())) { "패키지 경로가 저장 폴더를 벗어납니다." }
    return file
}

/** Stage every file before publication. No package path can escape staging. */
internal fun extractPackage(input: InputStream, root: File, progress: (String) -> Unit) {
    val names = mutableSetOf<String>()
    var total = 0L
    ZipInputStream(input.buffered()).use { zip ->
        while (true) {
            val entry = zip.nextEntry ?: break
            val name = entry.name.removeSuffix("/")
            require(names.add(name) && names.size <= 100_000) { "중복되거나 너무 많은 패키지 파일" }
            val target = packageFile(root, name)
            if (entry.isDirectory) target.mkdirs() else {
                target.parentFile!!.mkdirs()
                target.outputStream().use { output ->
                    val buffer = ByteArray(128 * 1024)
                    while (true) {
                        val count = zip.read(buffer)
                        if (count < 0) break
                        total += count
                        require(total <= 20L * 1024 * 1024 * 1024) { "패키지의 압축 해제 크기가 20GiB를 넘습니다." }
                        output.write(buffer, 0, count)
                    }
                    output.fd.sync()
                }
            }
            zip.closeEntry() // Includes ZIP CRC verification.
            progress("패키지 가져오는 중 · ${total / (1024 * 1024)}MiB")
        }
    }
}

internal fun decodePackage(data: JSONObject): PackageContent {
    val schema = data.getInt("schema_version")
    require(schema in 2..3) { "지원하지 않는 패키지 버전입니다." }
    val id = data.getString("book_id")
    require(id.isNotBlank() && id !in setOf(".", "..") && id.none { it in "/\\:" || it.code < 32 }) { "패키지 책 ID 오류" }
    val version = data.getInt("package_version")
    require(version >= 1) { "패키지 버전 번호 오류" }
    val book = data.getJSONObject("book")
    val title = book.getString("title")
    val description = book.optJSONObject("metadata")?.takeUnless { it.isNull("description") }?.getString("description")
    val notesFile = if (data.isNull("notes_file")) null else data.getString("notes_file")
    require(title.isNotBlank()) { "패키지 책 제목 누락" }
    val entries = data.getJSONArray("chapters")
    val chapterIds = mutableSetOf<String>()
    val segmentIds = mutableSetOf<String>()
    var previousOrder = -1
    val chapters = (0 until entries.length()).map { index ->
        val row = entries.getJSONObject(index)
        val uid = row.getString("chapter_uid")
        val order = row.getInt("chapter_index")
        require(uid.isNotBlank() && chapterIds.add(uid) && order > previousOrder) { "패키지 챕터 ID·순서 오류" }
        previousOrder = order
        val rows = row.getJSONArray("items")
        val hasAudio = row.has("audio_file")
        require((schema != 2 || hasAudio) && listOf("subtitle_file", "duration_ms").all { row.has(it) == hasAudio }) {
            "챕터 오디오 필드 계약 오류"
        }
        var previousEnd = 0L
        val segments = (0 until rows.length()).map { n ->
            val item = rows.getJSONObject(n)
            require(hasAudio || listOf("start_ms", "end_ms", "duration_ms").none(item::has)) { "본문 문장에 오디오 시간표가 있습니다." }
            val segment = PackageSegment(item.getString("segment_uid"), item.getInt("segment_no"),
                if (hasAudio) item.getLong("start_ms") else 0, if (hasAudio) item.getLong("end_ms") else 0, item.getString("text"),
                SegmentSource(item.getString("path"), item.getInt("block_index"), item.getInt("text_start"), item.getInt("text_end")))
            require(segment.uid.isNotBlank() && segmentIds.add(segment.uid) && segment.number > 0 &&
                segment.startMs >= previousEnd && segment.endMs >= segment.startMs) { "패키지 문장 ID·시간표 오류" }
            previousEnd = segment.endMs
            segment
        }
        val audio = if (hasAudio) {
            val duration = row.getLong("duration_ms")
            require(segments.isNotEmpty() && duration > 0 && duration == previousEnd) { "패키지 챕터 길이 오류" }
            ChapterAudio(row.getString("audio_file"), row.getString("subtitle_file"), duration)
        } else null
        Chapter(uid, row.getString("chapter_title"), audio, segments)
    }
    require(chapters.isNotEmpty()) { "패키지에 챕터가 없습니다." }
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
        require((0 until boundaries.length()).map { boundaries.getJSONObject(it).getString("chapter_uid") } ==
            content.chapters.map { it.id }) { "본문 챕터 경계와 패키지 챕터 목록이 다릅니다." }
    }
    content.chapters.forEachIndexed { chapterIndex, chapter ->
        val row = chapterRows.getJSONObject(chapterIndex)
        chapter.audio?.let { audio ->
            require(packageFile(root, audio.file).let { it.isFile && it.length() > 0 }) { "챕터 음원 누락: ${chapter.title}" }
            require(packageFile(root, audio.subtitleFile).let { it.isFile && it.length() > 0 }) { "챕터 자막 누락" }
        }
        chapter.segments.forEachIndexed { index, segment ->
            val location = locations.getJSONObject(segment.uid)
            val item = row.getJSONArray("items").getJSONObject(index)
            require(location.getInt("segmentNo") == segment.number &&
                location.getString("path") == item.getString("path") &&
                location.getInt("blockIndex") == item.getInt("block_index") &&
                item.getInt("text_start") >= 0 && item.getInt("text_end") > item.getInt("text_start")) { "본문과 음원의 문장 연결 오류: ${segment.uid}" }
        }
    }
    content.cover?.let { require(packageFile(root, it).isFile) { "패키지 표지 누락" } }
    content.notesFile?.let { require(packageFile(root, it).isFile) { "패키지 노트 누락: $it" } }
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
    require(chapter.audio != null) { "오디오가 없는 챕터입니다." }
    require(positionMs in 0..chapter.durationMs) { "재생 위치가 챕터 범위를 벗어났습니다." }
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
