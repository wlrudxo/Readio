package com.audiobookmaker.player

import android.content.Context
import android.net.Uri
import androidx.test.core.app.ApplicationProvider
import kotlinx.coroutines.CancellationException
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
import java.util.UUID
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36])
class CloudLibraryTest {
    @get:Rule val folder = TemporaryFolder()
    private val context get() = ApplicationProvider.getApplicationContext<Context>()
    private fun repo() = LibraryRepository(context, File(folder.root, "library"))
    private fun prefs() = context.getSharedPreferences(UUID.randomUUID().toString(), Context.MODE_PRIVATE)
    private class Source : CloudLibrarySource {
        var text: String? = null
        var connected = true
        var fail = false
        var cancel = false
        val files = mutableMapOf<String, ByteArray>()
        val reads = mutableListOf<String>()
        override fun configured() = connected
        override fun catalog(): String? { if (fail) error("offline"); return text }
        override fun download(path: String, destination: File, progress: (Long) -> Unit): Boolean {
            reads += path
            val bytes = files[path] ?: return false
            destination.writeBytes(bytes)
            progress(bytes.size.toLong())
            if (cancel) throw CancellationException("synthetic cancellation")
            return true
        }
    }
    private fun archive(id: String, version: Int = 1): File {
        val file = File(folder.root, "$id-v$version.abk")
        ZipInputStream(File("src/androidTest/assets/readio-reading-v$version.abk").inputStream()).use { input ->
            ZipOutputStream(file.outputStream()).use { output ->
                while (true) {
                    val entry = input.nextEntry ?: break
                    var bytes = input.readBytes()
                    if (entry.name == "manifest.json") bytes = JSONObject(bytes.decodeToString()).put("book_id", id).toString().toByteArray()
                    output.putNextEntry(ZipEntry(entry.name)); output.write(bytes); output.closeEntry()
                }
            }
        }
        return file
    }
    private fun row(id: String, version: Int = 1, size: Long = 100, cover: Boolean = false) = JSONObject()
        .put("book_id", id).put("title", "책 $id").put("author", JSONObject.NULL).put("package_version", version)
        .put("package_file", "$id-v$version.abk").put("package_bytes", size)
        .put("cover_file", if (cover) "covers/$id.jpg" else JSONObject.NULL)
        .put("chapter_count", 2).put("audio_chapter_count", if (version > 1) 1 else 0).put("character_count", 100)
    private fun catalog(vararg rows: JSONObject) = JSONObject().put("schema_version", 1).put("updated_at", "2026-11-03T00:00:00Z")
        .put("books", JSONArray(rows.toList())).toString()
    private fun cloud(repo: LibraryRepository, source: Source, prefs: android.content.SharedPreferences = prefs()) =
        CloudLibrary(context, repo, source, File(folder.root, "cloud"), prefs)
    private suspend fun install(cloud: CloudLibrary, repo: LibraryRepository, id: String, protected: Set<String> = emptySet()): Book? =
        cloud.download(cloud.catalog.value.single { it.id == id }, { protected }) { file, book ->
            repo.importPackage(Uri.fromFile(file), book.id to book.version)
        }

    @Test fun `250 catalog rows merge by identity and cached covers remain available offline`() = runBlocking {
        val repo = repo()
        val local = repo.importPackage(Uri.fromFile(archive("book-0")))
        val source = Source().apply {
            text = catalog(*(0 until 250).map { row("book-$it", cover = it == 0) }.toTypedArray())
            files["covers/book-0.jpg"] = byteArrayOf(1, 2, 3)
        }
        val prefs = prefs()
        val cloud = cloud(repo, source, prefs)
        cloud.refresh()
        val shelf = mergeShelf(repo.books.value, cloud.catalog.value)
        assertEquals(250, shelf.size)
        assertEquals(local, shelf.single { it.id == "book-0" }.local)
        assertEquals(249, shelf.count { it.local == null })
        assertEquals(250, sortShelf(shelf, false).size)
        assertEquals(listOf("book-249"), filterShelf(sortShelf(shelf, true), "책 book-249").map { it.id })
        cloud.refresh()
        assertEquals(listOf("covers/book-0.jpg"), source.reads)
        source.fail = true
        val restarted = cloud(repo, source, prefs)
        restarted.refresh()
        assertEquals(250, restarted.catalog.value.size)
        assertTrue(restarted.coverFile(restarted.catalog.value.first()).isFile)
        assertTrue(restarted.status.value is SyncStatus.Failed)
        repo.close()
    }

    @Test fun `download validates identity version size and preserves records through update`() = runBlocking {
        val repo = repo()
        val first = archive("book")
        val source = Source().apply { text = catalog(row("book", size = first.length())); files[first.name] = first.readBytes() }
        val cloud = cloud(repo, source)
        cloud.refresh()
        val book = install(cloud, repo, "book")!!
        val uid = book.chapters.last().segments.last().uid
        repo.saveReading(book.id, 1, uid)
        val second = archive("book", 2)
        source.text = catalog(row("book", 2, second.length()))
        source.files[second.name] = second.readBytes()
        cloud.refresh()
        val entry = mergeShelf(repo.books.value, cloud.catalog.value).single()
        assertEquals(OpenPackageAction.UPDATE, openPackageAction(entry, true))
        assertEquals(OpenPackageAction.ASK_UPDATE, openPackageAction(entry, false))
        assertEquals(OpenPackageAction.OPEN, openPackageAction(entry, true, connected = false))
        assertEquals(uid, install(cloud, repo, "book")!!.readingUid)
        assertEquals(OpenPackageAction.OPEN, openPackageAction(mergeShelf(repo.books.value, cloud.catalog.value).single(), false))
        val wrong = archive("wrong", 2)
        source.text = catalog(row("book", 3, wrong.length()))
        source.files["book-v3.abk"] = wrong.readBytes()
        cloud.refresh()
        assertTrue(runCatching { install(cloud, repo, "book") }.exceptionOrNull()!!.message!!.contains(context.getString(R.string.catalog_mismatch)))
        assertEquals(2, repo.books.value.single().packageVersion)
        assertEquals(uid, repo.books.value.single().readingUid)
        assertFalse(File(folder.root, "cloud/download.abk.part").exists())
        repo.close()
    }

    @Test fun `missing upload cancellation and wrong byte count never install a partial book`() = runBlocking {
        val repo = repo()
        val file = archive("book")
        val source = Source().apply { text = catalog(row("book", size = file.length())) }
        val cloud = cloud(repo, source)
        cloud.refresh()
        assertEquals(OpenPackageAction.DOWNLOAD, openPackageAction(mergeShelf(emptyList(), cloud.catalog.value).single(), false))
        assertNull(install(cloud, repo, "book"))
        assertEquals(setOf("book"), cloud.waiting.value)
        source.files[file.name] = file.readBytes()
        source.cancel = true
        assertTrue(runCatching { install(cloud, repo, "book") }.exceptionOrNull() is CancellationException)
        assertTrue(repo.books.value.isEmpty())
        assertNull(cloud.transfer.value)
        assertFalse(File(folder.root, "cloud/download.abk.part").exists())
        source.cancel = false
        source.files[file.name] = byteArrayOf(1)
        assertTrue(runCatching { install(cloud, repo, "book") }.isFailure)
        assertTrue(repo.books.value.isEmpty())
        source.files[file.name] = file.readBytes()
        assertNotNull(install(cloud, repo, "book"))
        assertTrue(cloud.waiting.value.isEmpty())
        repo.close()
    }

    @Test fun `quota evicts least recently opened cloud package and keeps pins active local only and reading`() = runBlocking {
        val repo = repo()
        val source = Source()
        val ids = listOf("old", "recent", "pinned", "playing", "local-only", "new")
        val archives = ids.associateWith { archive(it) }
        source.files.putAll(archives.values.associate { it.name to it.readBytes() })
        source.text = catalog(*ids.filter { it != "local-only" }.map { row(it, size = archives.getValue(it).length()) }.toTypedArray())
        val prefs = prefs()
        val cloud = cloud(repo, source, prefs)
        cloud.refresh()
        for (id in ids.filter { it != "new" }) repo.importPackage(Uri.fromFile(archives.getValue(id)))
        val old = repo.books.value.single { it.id == "old" }
        repo.saveReading("old", 1, old.chapters.last().segments.first().uid)
        repo.markOpened("recent")
        cloud.pin("pinned", true)
        val before = repo.packageSizes().values.sum()
        val size = repo.packageSizes().getValue("old")
        cloud.setLimit(before + size / 2)
        install(cloud, repo, "new", setOf("playing"))
        assertFalse(repo.books.value.any { it.id == "old" })
        assertEquals(ids.toSet() - "old", repo.books.value.map { it.id }.toSet())
        assertEquals(1, repo.syncedRecords().count { it.bookId == "old" && it.kind == "reading" })
        assertNull(mergeShelf(repo.books.value, cloud.catalog.value).single { it.id == "old" }.local)
        val restarted = cloud(repo, source, prefs)
        restarted.load()
        assertEquals(setOf("pinned"), restarted.pins.value)
        assertEquals(before + size / 2, restarted.limit.value)
        assertEquals(old.chapters.last().segments.first().uid, install(restarted, repo, "old", setOf("playing", "recent", "new"))!!.readingUid)
        repo.close()
    }

    @Test fun `quota protects manual editions missing from the catalog even when the ID matches`() = runBlocking {
        val repo = repo()
        val source = Source().apply {
            text = catalog(row("newer"), row("older", 2), row("different", 2).put("audio_chapter_count", 0), row("same", 2))
        }
        val cloud = cloud(repo, source)
        cloud.refresh()
        for (id in listOf("newer", "older", "different", "same")) {
            val book = repo.importPackage(Uri.fromFile(archive(id, if (id == "older") 1 else 2)))
            repo.saveReading(id, book.packageVersion, book.chapters.last().segments.last().uid)
        }
        cloud.setLimit(1)
        assertEquals(listOf("same"), cloud.enforceLimit { emptySet() })
        repo.close()
        repo.load()
        assertEquals(setOf("newer", "older", "different"), repo.books.value.map { it.id }.toSet())
        assertTrue(repo.books.value.single { it.id == "newer" }.hasAudio)
        assertEquals(4, repo.syncedRecords().size)
        repo.close()
    }

    @Test fun `single book writes and merges keep the other shelf entries untouched across restart`() = runBlocking {
        val repo = repo()
        val a = repo.importPackage(Uri.fromFile(archive("a", 2)))
        val b = repo.importPackage(Uri.fromFile(archive("b")))
        repo.savePosition(SavedPosition(a.id, a.chapterId, 100, 1f, 2))
        assertSame(b, repo.books.value.last())
        val playing = repo.books.value.first()
        repo.markOpened(b.id)
        val uid = b.chapters.last().segments.last().uid
        repo.saveReading(b.id, 1, uid)
        val rows = repo.syncedRecords()
        repo.saveReading(b.id, 1, uid)
        repo.mergeRecords(rows)
        assertSame(playing, repo.books.value.first())
        assertEquals(rows.map { it.updatedAt }, repo.syncedRecords().map { it.updatedAt })
        val reading = rows.single { it.kind == "reading" }
        repo.mergeRecords(listOf(reading.copy(deleted = true, updatedAt = nowStamp(reading.updatedAt))))
        assertSame(playing, repo.books.value.first())
        assertNull(repo.books.value.last().readingUid)
        val saved = repo.books.value
        repo.close()
        val restarted = repo()
        restarted.load()
        assertEquals(saved, restarted.books.value)
        restarted.close()
    }

    @Test fun `reading sync asks only for different newer sentences including evicted books`() = runBlocking {
        val repo = repo()
        val book = repo.importPackage(Uri.fromFile(archive("book")))
        val first = book.chapters.first().segments.first().uid
        val last = book.chapters.last().segments.last().uid
        repo.saveReading(book.id, 1, first)
        val same = ListeningRecord(book.id, "reading", "current", JSONObject().put("segment_uid", first), "2998-01-01T00:00:00.000000+00:00", false)
        assertTrue(repo.mergeRecords(listOf(same)).isEmpty())
        assertEquals(same.updatedAt, repo.syncedRecords().single().updatedAt)
        val next = same.copy(value = JSONObject().put("segment_uid", last), updatedAt = "2999-01-01T00:00:00.000000+00:00")
        val conflict = repo.mergeRecords(listOf(next)).single()
        assertEquals("reading", conflict.record.kind)
        assertEquals(first, repo.books.value.single().readingUid)
        repo.choosePosition(conflict.record, keepLocal = true)
        assertTrue(repo.mergeRecords(listOf(next)).isEmpty())
        assertEquals(first, repo.books.value.single().readingUid)
        repo.deleteBook(book.id)
        val later = next.copy(updatedAt = "2999-01-02T00:00:00.000000+00:00")
        assertEquals(1, repo.mergeRecords(listOf(later)).size)
        repo.importPackage(Uri.fromFile(archive("book")))
        repo.choosePosition(later, keepLocal = false)
        assertEquals(last, repo.books.value.single().readingUid)
        repo.close()
    }
}
