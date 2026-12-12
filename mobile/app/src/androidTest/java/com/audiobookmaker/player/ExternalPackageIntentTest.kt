package com.audiobookmaker.player

import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.SystemClock
import android.provider.MediaStore
import androidx.lifecycle.ViewModelProvider
import androidx.test.core.app.ActivityScenario
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream

@RunWith(AndroidJUnit4::class)
class ExternalPackageIntentTest {
    private val context get() = ApplicationProvider.getApplicationContext<Context>()
    private val library get() = (context as BooksApplication).library
    private val bookId = "external-intent-fixture"

    private fun view(uri: Uri, type: String? = "application/octet-stream") = Intent(Intent.ACTION_VIEW)
        .setDataAndType(uri, type).setPackage(context.packageName)
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)

    private fun eventually(predicate: () -> Boolean) {
        val deadline = SystemClock.elapsedRealtime() + 15_000
        while (!predicate()) {
            check(SystemClock.elapsedRealtime() < deadline) { "Timed out; library error: ${library.error.value}" }
            SystemClock.sleep(50)
        }
    }

    private fun document(version: Int?): Uri {
        val resolver = context.contentResolver
        val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, "Readio.intent.fixture.abk")
            put(MediaStore.MediaColumns.MIME_TYPE, "application/octet-stream")
        })!!
        resolver.openOutputStream(uri)!!.use { output ->
            if (version == null) output.write("Not an audiobook package".toByteArray())
            else ZipOutputStream(output).use { zip ->
                val assets = InstrumentationRegistry.getInstrumentation().context.assets
                ZipInputStream(assets.open("readio-v$version.abk")).use { input ->
                    while (true) {
                        val entry = input.nextEntry ?: break
                        zip.putNextEntry(ZipEntry(entry.name))
                        val bytes = input.readBytes()
                        if (entry.name == "manifest.json") {
                            val manifest = JSONObject(String(bytes, Charsets.UTF_8))
                            manifest.put("book_id", bookId)
                            manifest.getJSONObject("book").put("id", bookId)
                            zip.write(manifest.toString().toByteArray())
                        } else zip.write(bytes)
                        zip.closeEntry()
                    }
                }
            }
        }
        return uri
    }

    @Test fun androidResolvesFileAndDocumentOpenAndShare() {
        val opaque = Uri.parse("content://documents.example/document/42")
        assertResolves(view(opaque, null))
        for (type in listOf("application/octet-stream", "application/zip", "application/x-zip-compressed")) {
            assertResolves(view(opaque, type))
            assertResolves(Intent(Intent.ACTION_SEND).setType(type).setPackage(context.packageName).putExtra(Intent.EXTRA_STREAM, opaque))
        }
        assertResolves(view(Uri.parse("content://documents.example/folder/book.abk"), null))
        assertResolves(view(Uri.parse("file:///storage/emulated/0/Download/book.v1.abk"), null))
        assertTrue(context.packageManager.queryIntentActivities(view(opaque, "image/png"), PackageManager.MATCH_DEFAULT_ONLY).isEmpty())
    }

    private fun assertResolves(intent: Intent) {
        assertTrue("Readio did not resolve: $intent", context.packageManager
            .queryIntentActivities(intent, PackageManager.MATCH_DEFAULT_ONLY).any { it.activityInfo.name == MainActivity::class.java.name })
    }

    @Test fun externalOpenWaitsForPlayerUpdatesExistingActivityAndPreservesFailedImport() = runBlocking<Unit> {
        library.load()
        library.books.value.find { it.id == bookId }?.let { library.deleteBook(it.id) }
        forgetListening(context, bookId)
        library.reportError(null)
        val documents = listOf(document(1), document(2), document(null))
        try {
            // Real content URI with an opaque numeric ID, as used by document providers.
            ActivityScenario.launch<MainActivity>(view(documents[0])).use { scenario ->
                lateinit var original: MainActivity
                lateinit var vm: BooksViewModel
                scenario.onActivity { original = it; vm = ViewModelProvider(it)[BooksViewModel::class.java] }
                eventually { library.books.value.any { it.id == bookId } && vm.busy.value == null }
                val first = library.books.value.single { it.id == bookId }
                library.savePosition(SavedPosition(bookId, first.chapterId, 25_000, 1.25f, 1))
                library.bookmark(SavedPosition(bookId, first.chapterId, 25_000, 1.25f, 1))
                context.startActivity(view(documents[1]))
                eventually { library.books.value.single { it.id == bookId }.packageVersion == 2 && vm.busy.value == null }
                scenario.onActivity { assertSame(original, it) }
                val updated = library.books.value.single { it.id == bookId }
                assertEquals(30_000L, updated.positionMs)
                assertEquals(30_000L, updated.bookmarks.single().positionMs)
                assertEquals(1.25f, updated.speed)
                scenario.recreate()
                scenario.onActivity { vm = ViewModelProvider(it)[BooksViewModel::class.java] }
                assertEquals(updated, library.books.value.single { it.id == bookId })
                assertNull(library.error.value)
                scenario.onActivity { vm.notice.value = null }
                context.startActivity(Intent(Intent.ACTION_SEND).setType("application/octet-stream")
                    .setPackage(context.packageName).putExtra(Intent.EXTRA_STREAM, documents[1])
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_GRANT_READ_URI_PERMISSION))
                eventually { vm.notice.value != null && vm.busy.value == null }
                assertEquals(updated, library.books.value.single { it.id == bookId })
                context.startActivity(view(documents[2]))
                eventually { library.error.value != null && vm.busy.value == null }
                assertEquals(updated, library.books.value.single { it.id == bookId })
                assertTrue(library.audioFile(updated, updated.chapters.first()).isFile)
            }
        } finally {
            documents.forEach { context.contentResolver.delete(it, null, null) }
            library.deleteBook(bookId)
            library.reportError(null)
        }
    }
}
