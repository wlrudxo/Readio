package com.audiobookmaker.player

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.net.Uri
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import java.io.File
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream

/** Native Android CursorWindow regression: use generated metadata, never a user's book. */
@RunWith(AndroidJUnit4::class)
class LargePackageStorageTest {
    @get:Rule val folder = TemporaryFolder()
    private val context get() = ApplicationProvider.getApplicationContext<Context>()

    private fun archive(version: Int): Uri {
        val file = File(folder.root, "large-v$version.abk")
        val assets = InstrumentationRegistry.getInstrumentation().context.assets
        ZipOutputStream(file.outputStream()).use { output ->
            ZipInputStream(assets.open("readio-v$version.abk")).use { input ->
                while (true) {
                    val entry = input.nextEntry ?: break
                    output.putNextEntry(ZipEntry(entry.name))
                    if (entry.name == "manifest.json") {
                        val manifest = JSONObject(String(input.readBytes(), Charsets.UTF_8))
                        manifest.getJSONObject("book").put("fixture_metadata", "x".repeat(8 * 1024 * 1024))
                        output.write(manifest.toString().toByteArray())
                    } else input.copyTo(output)
                    output.closeEntry()
                }
            }
        }
        return Uri.fromFile(file)
    }

    @Test fun largePackageImportReopenUpdateAndFailedImportPreserveListeningState() = runBlocking<Unit> {
        val root = File(folder.root, "fresh-library")
        var repo = LibraryRepository(context, root)
        val source = archive(1)
        val book = repo.importPackage(source)
        repo.savePosition(SavedPosition(book.id, book.chapterId, 25_000, 1.25f, 1))
        repo.bookmark(SavedPosition(book.id, book.chapterId, 25_000, 1.25f, 1))
        repo.markOpened(book.id)
        repo.saveScrap(book.id, 1, book.chapters.first().segments.last().uid, ScrapCategory.AUDIO_ISSUE, "확인할 문장")
        val before = repo.books.value.single()
        repo.close()
        repo = LibraryRepository(context, root)
        try {
            repo.load()
            assertEquals(before, repo.books.value.single())
            assertEquals(before, repo.importPackage(source))
            val updated = repo.importPackage(archive(2))
            assertEquals(30_000L, updated.positionMs)
            assertEquals(30_000L, updated.bookmarks.single().positionMs)
            assertEquals(before.scraps.single().id, updated.scraps.single().id)
            assertEquals("확인할 문장", updated.scraps.single().note)
            val broken = File(folder.root, "broken.abk").apply { writeText("not a package") }
            assertTrue(runCatching { repo.importPackage(Uri.fromFile(broken)) }.isFailure)
            assertEquals(updated, repo.books.value.single())
            repo.close()
            repo = LibraryRepository(context, root)
            repo.load()
            assertEquals(updated, repo.books.value.single())
        } finally { repo.close() }
        assertSmallRegistry(root)
    }

    private fun assertSmallRegistry(root: File) {
        SQLiteDatabase.openOrCreateDatabase(File(root, "library.sqlite3"), null).use { db ->
            assertEquals(4, db.version)
            db.rawQuery("SELECT * FROM packages", null).use { rows ->
                assertTrue(rows.moveToFirst())
                assertEquals(listOf("id", "version", "digest"), rows.columnNames.toList())
            }
        }
    }
}
