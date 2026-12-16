package com.audiobookmaker.player

import android.content.Context
import android.net.Uri
import androidx.test.core.app.ApplicationProvider
import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36])
class PackageLibraryTest {
    @get:Rule val folder = TemporaryFolder()
    private val context get() = ApplicationProvider.getApplicationContext<Context>()
    private val root get() = File(folder.root, "books")
    private fun repository() = LibraryRepository(context, root)

    @Test fun `failed position metadata write preserves both records after restart`() = runBlocking {
        val repo = repository()
        val book = repo.importPackage(fixture())
        repo.savePosition(SavedPosition(book.id, book.chapterId, 300, 1f, 1))
        val before = repo.books.value.single()
        val recordsBefore = repo.syncedRecords().map { it.value.toString() to it.updatedAt }
        // Fail the second statement, as a database write failure would, without touching real app data.
        val db = android.database.sqlite.SQLiteDatabase.openDatabase(File(root, "library.sqlite3").path, null, 0)
        db.execSQL("CREATE TRIGGER reject_device BEFORE INSERT ON listening_records WHEN NEW.kind='device' " +
            "BEGIN SELECT RAISE(ABORT, 'synthetic metadata failure'); END")
        assertTrue(runCatching { repo.savePosition(SavedPosition(book.id, book.chapterId, 1400, 1.5f, 1)) }.isFailure)
        assertEquals(before, repo.books.value.single())
        assertEquals(recordsBefore, repo.syncedRecords().map { it.value.toString() to it.updatedAt })
        db.execSQL("DROP TRIGGER reject_device")
        db.close()
        repo.close()
        val restarted = repository()
        restarted.load()
        assertEquals(before, restarted.books.value.single())
        restarted.savePosition(SavedPosition(book.id, book.chapterId, 1400, 1.5f, 1))
        assertEquals(1400L, restarted.books.value.single().positionMs)
        assertEquals(1.5f, restarted.books.value.single().speed)
        restarted.close()
    }

    private fun fixture(version: Int = 1, secondStart: Long = 1000, secondUid: String = "seg_second",
        chapterCount: Int = 1, change: (JSONObject) -> Unit = {}, extra: String? = null): Uri {
        val locations = JSONObject()
        val chapters = JSONArray()
        val sections = JSONArray()
        repeat(chapterCount) { chapter ->
            val items = JSONArray()
            listOf("seg_first", secondUid).forEachIndexed { index, uid ->
                val key = "$uid-$chapter"
                val number = chapter * 2 + index + 1
                locations.put(key, JSONObject().put("segmentNo", number).put("path", "chapter-$chapter.xhtml").put("blockIndex", index))
                items.put(JSONObject().put("segment_uid", key).put("segment_no", number)
                    .put("start_ms", if (index == 0) 0 else secondStart).put("end_ms", if (index == 0) secondStart else secondStart + 1000)
                    .put("text", "문장 $number").put("path", "chapter-$chapter.xhtml").put("block_index", index)
                    .put("text_start", 0).put("text_end", 4))
            }
            sections.put(JSONObject().put("path", "chapter-$chapter.xhtml").put("html",
                (0..1).joinToString("") { "<p data-reader-block-index='$it'>문장 ${chapter * 2 + it + 1}</p>" }))
            chapters.put(JSONObject().put("chapter_uid", "chapter-$chapter").put("chapter_index", chapter)
                .put("chapter_title", "챕터 $chapter").put("audio_file", "audio/$chapter.opus")
                .put("subtitle_file", "audio/$chapter.srt").put("duration_ms", secondStart + 1000).put("items", items))
        }
        val manifest = JSONObject().put("schema_version", 2).put("book_id", "fixture-本")
            .put("package_version", version).put("book", JSONObject().put("title", "패키지 테스트"))
            .put("cover_file", JSONObject.NULL).put("chapters", chapters)
        change(manifest)
        val file = File(folder.root, "fixture-${java.util.UUID.randomUUID()}.audiobook")
        ZipOutputStream(file.outputStream()).use { zip ->
            fun write(name: String, value: String) { zip.putNextEntry(ZipEntry(name)); zip.write(value.toByteArray()); zip.closeEntry() }
            write("manifest.json", manifest.toString())
            write("reader.json", JSONObject().put("segment_uid_index", locations).put("sections", sections)
                .put("chapters", JSONArray((0 until chapterCount).map {
                    JSONObject().put("chapter_uid", "chapter-$it").put("path", "chapter-$it.xhtml").put("block_index", 0)
                })).toString())
            repeat(chapterCount) { write("audio/$it.opus", "fixture audio $it"); write("audio/$it.srt", "fixture subtitle") }
            extra?.let { write(it, "escape") }
        }
        return Uri.fromFile(file)
    }

    private fun reading(manifest: JSONObject, audioChapters: Set<Int> = emptySet()) {
        manifest.put("schema_version", 3)
        val chapters = manifest.getJSONArray("chapters")
        for (index in 0 until chapters.length()) {
            if (index in audioChapters) continue
            val chapter = chapters.getJSONObject(index)
            listOf("audio_file", "subtitle_file", "duration_ms").forEach(chapter::remove)
            val items = chapter.getJSONArray("items")
            for (n in 0 until items.length()) listOf("start_ms", "end_ms").forEach(items.getJSONObject(n)::remove)
        }
    }

    @Test fun `legacy package needs no notes and an invalid notes path preserves it`() = runBlocking {
        val repo = repository()
        val book = repo.importPackage(fixture())
        assertNull(book.description)
        assertNull(book.notesFile)
        for (path in listOf("missing.md", "../notes.md")) {
            val invalid = fixture(2, change = { it.put("notes_file", path) })
            assertTrue(runCatching { repo.importPackage(invalid) }.exceptionOrNull() is IllegalArgumentException)
            assertEquals(book, repo.books.value.single())
        }
        repo.close()
    }

    @Test fun `reading package becomes audio while reading and scrap UIDs survive restart`() = runBlocking {
        val repo = repository()
        val book = repo.importPackage(fixture(chapterCount = 2, change = { reading(it) }))
        assertFalse(book.hasAudio)
        assertTrue(book.chapters.all { it.audio == null })
        assertEquals(listOf("문장 1", "문장 2"), repo.scriptCues(book.id, book.chapterId).map { it.text })
        repo.saveReading(book.id, 1, "seg_second-0")
        repo.saveScrap(book.id, 1, "seg_second-0", ScrapCategory.UNKNOWN, "reading")
        assertEquals(0.25f, repo.books.value.single().progress)
        assertTrue(runCatching { repo.savePosition(SavedPosition(book.id, book.chapterId, 0, 1f, 1)) }.isFailure)
        repo.close()
        val restarted = repository()
        restarted.load()
        assertEquals("seg_second-0", restarted.books.value.single().readingUid)
        val audio = restarted.importPackage(fixture(2, chapterCount = 2, change = { reading(it, setOf(0)) }))
        assertTrue(audio.hasAudio)
        assertEquals("seg_second-0", audio.readingUid)
        assertEquals("chapter-0", audio.readingChapterId)
        assertEquals("seg_second-0", audio.scraps.single().segmentUid)
        assertEquals(1000L, audio.scraps.single().position!!.positionMs)
        assertTrue(runCatching { restarted.importPackage(fixture(3, change = { reading(it) })) }.isFailure)
        assertEquals(audio, restarted.books.value.single())
        // A text-only chapter may disappear, but its records remain unresolved.
        restarted.saveReading(book.id, 2, "seg_second-1")
        val reduced = restarted.importPackage(fixture(3, change = { reading(it, setOf(0)) }))
        assertEquals("seg_second-1", reduced.readingUid)
        assertNull(reduced.readingChapterId)
        restarted.close()
    }

    @Test fun `text anchors stay readable but playback waits for the matching audio chapter`() = runBlocking {
        val repo = repository()
        val book = repo.importPackage(fixture(chapterCount = 2, change = { reading(it) }))
        val uid = "seg_second-1"
        repo.bookmarkSentence(book.id, 1, uid)
        repo.saveScrap(book.id, 1, uid, ScrapCategory.UNKNOWN, "")
        val remote = ListeningRecord(book.id, "playback", "position", JSONObject().put("segment_uid", uid)
            .put("offset_ms", 0), nowStamp(), false)
        repo.mergeRecords(listOf(remote))
        val text = repo.books.value.single()
        assertNotNull(text.positionError)
        assertTrue(text.bookmarks.single().resolved)
        assertNotNull(text.scraps.single().position)
        val other = remote.copy(value = JSONObject().put("segment_uid", "seg_first-0").put("offset_ms", 0),
            updatedAt = nowStamp(remote.updatedAt))
        val conflict = repo.mergeRecords(listOf(other)).single()
        assertTrue(conflict.here.contains(context.getString(R.string.unplayable)) && conflict.there.contains(context.getString(R.string.unplayable)))
        assertNotNull(repo.importPackage(fixture(2, chapterCount = 2, change = { reading(it, setOf(0)) })).positionError)
        val audio = repo.importPackage(fixture(3, chapterCount = 2))
        assertNull(audio.positionError)
        assertEquals("chapter-1", audio.chapterId)
        assertEquals(1000L, audio.positionMs)
        repo.close()
    }

    @Test fun `schema3 rejects incomplete audio fields and text timestamps atomically`() = runBlocking {
        val repo = repository()
        val book = repo.importPackage(fixture(change = { reading(it) }))
        val invalid = listOf(
            fixture(2, change = { reading(it); it.getJSONArray("chapters").getJSONObject(0).put("duration_ms", 2000) }),
            fixture(2, change = { reading(it); it.getJSONArray("chapters").getJSONObject(0).getJSONArray("items")
                .getJSONObject(0).put("start_ms", 0) }),
            fixture(2, change = { reading(it); it.put("schema_version", 2) }),
        )
        invalid.forEach { assertTrue(runCatching { repo.importPackage(it) }.isFailure); assertEquals(book, repo.books.value.single()) }
        repo.close()
    }

    @Test fun `audio queue ends at text chapter even when later chapters have audio`() {
        val chapter = Chapter("a", "A", ChapterAudio("a.opus", "a.srt", 100), emptyList())
        val chapters = listOf(chapter, chapter.copy(id = "b"), chapter.copy(id = "reading", audio = null), chapter.copy(id = "c"))
        assertEquals(listOf("a", "b"), audioChapterRun(chapters, "b").map { it.id })
        assertEquals(listOf("c"), audioChapterRun(chapters, "c").map { it.id })
        assertTrue(runCatching { audioChapterRun(chapters, "reading") }.isFailure)
    }

    @Test fun `package update maps positions and bookmarks by sentence UID and survives restart`() = runBlocking {
        val repo = repository()
        val first = repo.importPackage(fixture())
        repo.savePosition(SavedPosition(first.id, first.chapterId, 1300, 1.25f, 1))
        repo.bookmark(SavedPosition(first.id, first.chapterId, 1400, 1.25f, 1), 12345)
        repo.renameBook(first.id, "내 제목")
        val next = repo.importPackage(fixture(2, secondStart = 2500, chapterCount = 2))
        assertEquals(1, repo.books.value.size)
        assertEquals(2, next.chapters.size)
        assertEquals(2800L, next.positionMs)
        assertEquals(2900L, next.bookmarks.single().positionMs)
        assertEquals("내 제목", next.title)
        assertEquals(1.25f, next.speed)
        assertEquals("seg_second-0", next.anchor!!.uid)
        assertEquals(12345L, next.bookmarks.single().createdAt)
        assertFalse(repo.audioFile(first, first.chapters.first()).exists())
        assertTrue(repo.audioFile(next, next.chapters.first()).isFile)
        repo.close()
        val restarted = repository()
        restarted.load()
        assertEquals(next, restarted.books.value.single())
        assertEquals(listOf("문장 1", "문장 2"), restarted.scriptCues(next.id, "chapter-0").map { it.text })
        restarted.close()
    }

    @Test fun `reimport is idempotent and old or conflicting versions preserve records`() = runBlocking {
        val repo = repository()
        val archive = fixture(2)
        val first = repo.importPackage(archive)
        repo.savePosition(SavedPosition(first.id, first.chapterId, 1500, 1.5f, 2))
        val before = repo.books.value.single()
        assertEquals(before, repo.importPackage(archive))
        assertTrue(runCatching { repo.importPackage(fixture(1)) }.isFailure)
        assertTrue(runCatching { repo.importPackage(fixture(2, secondStart = 1500)) }.isFailure)
        assertEquals(before, repo.books.value.single())
        assertTrue(root.listFiles()!!.none { it.name.startsWith("import-") })
        repo.close()
    }

    @Test fun `removed sentence remains unresolved and reappearing UID restores its original anchor`() = runBlocking {
        val repo = repository()
        val book = repo.importPackage(fixture())
        val position = SavedPosition(book.id, book.chapterId, 1500, 1f, 1)
        repo.savePosition(position); repo.bookmark(position)
        val next = repo.importPackage(fixture(2, secondUid = "replacement"))
        assertNotNull(next.positionError)
        assertFalse(next.bookmarks.single().resolved)
        assertEquals("seg_second-0", next.bookmarks.single().anchor.uid)
        val restored = repo.importPackage(fixture(3, secondStart = 2000))
        assertNull(restored.positionError)
        assertEquals(2500L, restored.positionMs)
        assertTrue(restored.bookmarks.single().resolved)
        repo.close()
    }

    @Test fun `invalid packages never replace published files or local state`() = runBlocking {
        val repo = repository()
        val book = repo.importPackage(fixture(chapterCount = 2))
        val audio = repo.audioFile(book, book.chapters.first()).readBytes()
        val bad = listOf(
            fixture(2, extra = "../escape"), fixture(2, extra = "/absolute"),
            fixture(2, change = { it.put("schema_version", 999) }),
            fixture(2, change = { it.put("book_id", "../escape") }),
            fixture(2, change = { it.getJSONArray("chapters").getJSONObject(0).put("audio_file", "missing.opus") }),
            fixture(2, change = { it.getJSONArray("chapters").getJSONObject(0).getJSONArray("items").getJSONObject(0).put("segment_no", 999) }),
            fixture(2, chapterCount = 1),
        )
        for (uri in bad) {
            assertTrue(runCatching { repo.importPackage(uri) }.isFailure)
            assertEquals(book, repo.books.value.single())
            assertArrayEquals(audio, repo.audioFile(book, book.chapters.first()).readBytes())
        }
        assertFalse(File(root, "escape").exists())
        repo.close()
    }

    @Test fun `stale player writes and invalid positions cannot overwrite updated state`() = runBlocking {
        val repo = repository()
        val book = repo.importPackage(fixture())
        val next = repo.importPackage(fixture(2))
        for (position in listOf(SavedPosition(book.id, book.chapterId, 100, 1f, 1),
            SavedPosition(book.id, book.chapterId, 99999, 1f, 2), SavedPosition(book.id, "absent", 0, 1f, 2))) {
            assertTrue(runCatching { repo.savePosition(position) }.isFailure)
            assertEquals(next, repo.books.value.single())
        }
        repo.close()
    }

    @Test fun `delete only removes the imported copy and repeat import restores listening records`() = runBlocking {
        val repo = repository()
        val uri = fixture()
        val file = File(uri.path!!)
        val original = file.readBytes()
        val book = repo.importPackage(uri)
        repo.bookmark(SavedPosition(book.id, book.chapterId, 1100, 1f, 1))
        repo.deleteBook(book.id)
        assertTrue(repo.books.value.isEmpty())
        assertArrayEquals(original, file.readBytes())
        assertEquals(1, repo.importPackage(uri).bookmarks.size)
        repo.close()
    }

    @Test fun `timeline anchors include silent gaps and never guess a missing UID`() {
        val segments = listOf(PackageSegment("a", 1, 0, 100, "A", SegmentSource("test", 0, 0, 1)), PackageSegment("b", 2, 200, 400, "B", SegmentSource("test", 0, 1, 2)))
        val chapter = Chapter("ch", "Ch", ChapterAudio("audio.opus", "unused.srt", 400), segments)
        assertEquals(SentenceAnchor("a", 150), anchorAt(chapter, 150))
        assertEquals(ResolvedPosition("ch", 150), resolveAnchor(listOf(chapter), SentenceAnchor("a", 150)))
        assertNull(resolveAnchor(listOf(chapter), SentenceAnchor("missing", 0)))
        assertNull(resolveAnchor(listOf(chapter), SentenceAnchor("a", 201)))
        val cues = segments.map { ScriptCue(it.startMs, it.endMs, it.text, it.uid) }
        // The pause after a sentence still belongs to it.
        assertEquals(0, scriptAnchor(cues, 150))
        assertEquals(1, scriptAnchor(cues, 200))
    }

    @Test fun `sentence library is separate from listening history and survives updates and restart`() = runBlocking {
        val repo = repository()
        val book = repo.importPackage(fixture())
        val position = SavedPosition(book.id, book.chapterId, 1400, 1.25f, 1)
        repo.savePosition(position); repo.bookmark(position)
        assertFalse(repo.markOpened(book.id))
        assertTrue(repo.markOpened(book.id))
        repo.saveScrap(book.id, 1, "seg_second-0", ScrapCategory.AUDIO_ISSUE, "발음 확인")
        val saved = repo.books.value.single().scraps.single()
        repo.saveScrap(book.id, 1, saved.segmentUid, ScrapCategory.UNKNOWN, "뜻 확인")
        assertEquals(saved.id, repo.books.value.single().scraps.single().id)
        assertEquals(1400L, repo.books.value.single().positionMs)
        assertEquals(1, repo.books.value.single().bookmarks.size)
        val next = repo.importPackage(fixture(2, secondStart = 2500))
        assertTrue(next.opened)
        assertEquals(2500L, next.scraps.single().position!!.positionMs)
        assertEquals("문장 2", next.scraps.single().text)
        val before = repo.books.value.single()
        assertTrue(runCatching { repo.saveScrap(book.id, 1, saved.segmentUid, ScrapCategory.UNKNOWN, "stale") }.isFailure)
        assertTrue(runCatching { repo.saveScrap(book.id, 2, "absent", ScrapCategory.UNKNOWN, "wrong") }.isFailure)
        assertEquals(before, repo.books.value.single())
        repo.importPackage(fixture(3, secondUid = "replacement"))
        assertNull(repo.books.value.single().scraps.single().position)
        repo.editScrap(book.id, saved.id, ScrapCategory.AUDIO_ISSUE, "다시 생성할 문장")
        val missing = repo.books.value.single()
        repo.close()
        val restarted = repository()
        restarted.load()
        assertEquals(missing, restarted.books.value.single())
        assertTrue(restarted.markOpened(book.id))
        restarted.removeScrap(book.id, saved.id)
        assertTrue(restarted.books.value.single().scraps.isEmpty())
        assertEquals(missing.bookmarks, restarted.books.value.single().bookmarks)
        restarted.close()
    }

    @Test fun `records from another device merge only when newer and tombstones remove them`() = runBlocking {
        val repo = repository()
        val book = repo.importPackage(fixture())
        repo.savePosition(SavedPosition(book.id, book.chapterId, 1300, 1f, 1))
        val mark = JSONObject().put("id", "pc").put("segment_uid", "seg_second-0").put("offset_ms", 0)
            .put("text", "문장 2").put("note", "").put("created_at", "2026-09-23T00:00:00Z")
        val old = "2000-01-01T00:00:00.000000+00:00"
        val new = "2999-01-01T00:00:00.000000+00:00"
        repo.mergeRecords(listOf(
            ListeningRecord(book.id, "playback", "position", JSONObject().put("segment_uid", "seg_first-0").put("offset_ms", 0), old, false),
            ListeningRecord(book.id, "bookmark", "pc", mark, old, false),
            ListeningRecord(book.id, "device", "state", JSONObject().put("title", "다른 기기"), new, false),
        ))
        val merged = repo.books.value.single()
        assertEquals(1300L, merged.positionMs)
        assertEquals(listOf("pc"), merged.bookmarks.map { it.id })
        assertEquals(book.title, merged.title)
        repo.mergeRecords(listOf(ListeningRecord(book.id, "bookmark", "pc", mark, new, true)))
        assertTrue(repo.books.value.single().bookmarks.isEmpty())
        assertEquals(setOf("playback", "bookmark"), repo.syncedRecords().map { it.kind }.toSet())
        val compact = repo.syncedRecords().single { it.deleted }
        assertEquals(new, compact.updatedAt)
        assertEquals("pc", compact.recordId)
        assertEquals(0, compact.value.length())
        repo.close()
    }

    @Test fun `edits and deletions beat future peer timestamps and publish empty tombstones`() = runBlocking {
        val repo = repository()
        val book = repo.importPackage(fixture())
        val uid = "seg_first-0"
        repo.bookmarkSentence(book.id, 1, uid)
        repo.saveScrap(book.id, 1, uid, ScrapCategory.UNKNOWN, "old")
        val future = "2999-01-01T00:00:00.000000+00:00"
        val peers = repo.syncedRecords().map { it.copy(updatedAt = future) }
        repo.mergeRecords(peers)
        repo.saveScrap(book.id, 1, uid, ScrapCategory.AUDIO_ISSUE, "changed")
        val first = repo.syncedRecords().single { it.kind == "scrap" }
        assertTrue(first.updatedAt > future)
        repo.editScrap(book.id, first.recordId, ScrapCategory.UNKNOWN, "edited")
        val edited = repo.syncedRecords().single { it.kind == "scrap" }
        assertTrue(edited.updatedAt > first.updatedAt)
        repo.removeScrap(book.id, edited.recordId)
        repo.removeBookmark(book.id, peers.single { it.kind == "bookmark" }.recordId)
        repo.mergeRecords(peers + edited)
        repo.close()
        repo.load()
        val deleted = repo.syncedRecords()
        assertEquals(2, deleted.size)
        assertTrue(deleted.all { it.deleted && it.value.length() == 0 && it.updatedAt > future })
        assertTrue(deleted.single { it.kind == "scrap" }.updatedAt > edited.updatedAt)
        assertTrue(repo.books.value.single().scraps.isEmpty())
        assertTrue(repo.books.value.single().bookmarks.isEmpty())
        repo.saveScrap(book.id, 1, uid, ScrapCategory.UNKNOWN, "added again")
        assertNotEquals(first.recordId, repo.books.value.single().scraps.single().id)
        repo.close()
    }

    @Test fun `newer position on another sentence waits for the user's choice`() = runBlocking {
        val repo = repository()
        val book = repo.importPackage(fixture())
        repo.savePosition(SavedPosition(book.id, book.chapterId, 1300, 1f, 1))
        fun remote(uid: String, offset: Long, stamp: String) =
            ListeningRecord(book.id, "playback", "position", JSONObject().put("segment_uid", uid).put("offset_ms", offset), stamp, false)
        val older = remote("seg_first-0", 100, "2999-01-01T00:00:00.000000+00:00")
        val newest = remote("seg_first-0", 200, "2999-01-02T00:00:00.000000+00:00")
        val conflict = repo.mergeRecords(listOf(older, newest)).single()
        assertEquals(newest, conflict.record)
        assertEquals(context.getString(R.string.segment_position, 65.0, 2), conflict.here)
        assertEquals(context.getString(R.string.segment_position, 10.0, 1), conflict.there)
        assertEquals(1300L, repo.books.value.single().positionMs)
        // Same sentence, later offset: nothing to choose.
        assertTrue(repo.mergeRecords(listOf(remote("seg_second-0", 500, "2999-01-01T00:00:00.000000+00:00"))).isEmpty())
        assertEquals(1500L, repo.books.value.single().positionMs)

        val advanced = remote("seg_second-0", 700, "2999-01-02T00:00:01.000000+00:00")
        repo.mergeRecords(listOf(advanced))
        repo.choosePosition(conflict.record, keepLocal = false)
        assertTrue(repo.syncedRecords().single().updatedAt > advanced.updatedAt)
        repo.close()
        repo.load()
        assertEquals(200L, repo.books.value.single().positionMs)
        assertTrue(repo.mergeRecords(listOf(newest, advanced)).isEmpty())

        repo.savePosition(SavedPosition(book.id, book.chapterId, 300, 1f, 1))
        assertTrue(repo.syncedRecords().single { it.kind == "playback" }.updatedAt > newest.updatedAt)
        val later = remote("seg_second-0", 0, "2999-01-03T00:00:00.000000+00:00")
        repo.mergeRecords(listOf(later)).single()
        repo.choosePosition(later, keepLocal = true)
        assertEquals(300L, repo.books.value.single().positionMs)
        // Restamped, so the other device's position no longer wins here or there.
        assertTrue(repo.mergeRecords(listOf(later)).isEmpty())
        assertTrue(repo.syncedRecords().single { it.kind == "playback" }.updatedAt > later.updatedAt)
        repo.close()
    }

    @Test fun `sync exchanges desktop snapshot files in the shared format`() = runBlocking {
        val repo = repository()
        val book = repo.importPackage(fixture())
        repo.savePosition(SavedPosition(book.id, book.chapterId, 1300, 1f, 1))
        val folder = File(folder.root, "listening_sync").apply { mkdirs() }
        // Written exactly as backend/app/services/listening_sync_service.py does (write_json, indent 2).
        File(folder, "desktop.json").writeText("""{
  "schema_version": 2,
  "device_id": "desktop",
  "records": [
    {"book_id": "${book.id}", "kind": "bookmark", "record_id": "bm_pc", "updated_at": "2026-09-23T00:40:57.316705+00:00",
     "deleted": 0, "value": {"created_at": "2026-08-21T14:00:32Z", "id": "bm_pc", "note": "PC", "offset_ms": 0,
     "segment_uid": "seg_second-0", "text": "문장 2"}},
    {"book_id": "other-book", "kind": "playback", "record_id": "position", "updated_at": "2026-09-23T00:40:57.316705+00:00",
     "deleted": 0, "value": {"offset_ms": 10377, "segment_uid": "seg_x"}}
  ]
}""")
        val preferences = context.getSharedPreferences("sync-test", Context.MODE_PRIVATE)
        val own = File(folder, "readio.json")
        var merged = 0
        val files = object : SyncFiles {
            override fun configured() = true
            override fun readPeers() = folder.listFiles()!!.filter { it != own }.map { it.readText() }
            override fun peersMerged() { merged++ }
            override fun writeOwn(text: String) = own.writeText(text)
        }
        val sync = ListeningSync(context.resources, repo, preferences, files)
        sync.sync()
        assertTrue(sync.status.value is SyncStatus.Done)
        assertEquals(1, merged)
        assertEquals(listOf("PC"), repo.syncedRecords().filter { it.kind == "bookmark" }.map { it.value.getString("note") })
        assertEquals("seg_second-0 0", repo.books.value.single().bookmarks.single().anchor.let { "${it.uid} ${it.offsetMs}" })
        val snapshot = JSONObject(own.readText())
        assertEquals(2, snapshot.getInt("schema_version"))
        val rows = snapshot.getJSONArray("records")
        val kinds = (0 until rows.length()).map { rows.getJSONObject(it).getString("kind") }.toSet()
        assertEquals(setOf("playback", "bookmark"), kinds)
        assertTrue((0 until rows.length()).any { rows.getJSONObject(it).getString("book_id") == "other-book" })
        sync.sync()
        assertEquals(2, folder.listFiles()!!.size)  // this device keeps rewriting one file
        File(folder, "copy-of-mine.json").writeText(own.readText())  // picking its own file by mistake is harmless
        sync.sync()
        assertTrue(sync.status.value is SyncStatus.Done)
        File(folder, "copy-of-mine.json").delete()
        // An unanswered position conflict keeps the peer files unmerged, so they are read and asked again.
        File(folder, "position.json").writeText(JSONObject().put("schema_version", 2).put("device_id", "desktop2")
            .put("records", JSONArray().put(JSONObject().put("book_id", book.id).put("kind", "playback").put("record_id", "position")
                .put("updated_at", "2999-01-01T00:00:00.000000+00:00").put("deleted", 0)
                .put("value", JSONObject().put("segment_uid", "seg_first-0").put("offset_ms", 0)))).toString())
        val before = merged
        sync.sync()
        assertEquals(1, sync.conflicts.value.size)
        assertEquals(before, merged)
        sync.markSignedOut()
        assertEquals(SyncStatus.Off, sync.status.value)
        assertTrue(sync.conflicts.value.isEmpty())
        sync.markConfigured()
        sync.sync()
        assertEquals(1, sync.conflicts.value.size)
        assertEquals(before, merged)
        val conflict = sync.conflicts.value.single()
        android.database.sqlite.SQLiteDatabase.openDatabase(File(root, "library.sqlite3").path, null, 0).use { db ->
            db.execSQL("CREATE TRIGGER reject_choice BEFORE INSERT ON listening_records " +
                "BEGIN SELECT RAISE(ABORT, 'synthetic write failure'); END")
            for (keepLocal in listOf(false, true)) {
                assertTrue(runCatching { sync.choosePosition(conflict, keepLocal) }.isFailure)
                assertEquals(conflict, sync.conflicts.value.single())
                assertEquals(1300L, repo.books.value.single().positionMs)
            }
            db.execSQL("DROP TRIGGER reject_choice")
        }
        sync.choosePosition(conflict, keepLocal = false)
        assertTrue(sync.conflicts.value.isEmpty())
        assertEquals(0L, repo.books.value.single().positionMs)
        File(folder, "position.json").delete()
        File(folder, "old.json").writeText("""{"schema_version": 1, "device_id": "old", "records": []}""")
        sync.sync()
        assertTrue(sync.status.value is SyncStatus.Failed)
        repo.close()
    }
}
