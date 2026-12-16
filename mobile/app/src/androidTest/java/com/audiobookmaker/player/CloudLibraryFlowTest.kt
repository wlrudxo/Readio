package com.audiobookmaker.player

import android.content.Context
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.lifecycle.ViewModelStore
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.uiautomator.UiDevice
import kotlinx.coroutines.runBlocking
import androidx.compose.ui.geometry.Offset
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import java.util.UUID
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream

/** Fake source exists only in the instrumentation APK; no account or real Drive files are used. */
@RunWith(AndroidJUnit4::class)
class CloudLibraryFlowTest {
    @get:Rule val compose = createComposeRule()

    @Test fun cloudShelfDownloadsReadsAndEvictsOnlyTheDeviceCopy() = runBlocking<Unit> {
        val app = ApplicationProvider.getApplicationContext<BooksApplication>()
        val library = app.library
        library.load()
        val ids = listOf("cloud-flow-a", "cloud-flow-b", "cloud-flow-playing")
        val root = File(app.cacheDir, "cloud-flow-${UUID.randomUUID()}").apply { mkdirs() }
        val prefs = app.getSharedPreferences(root.name, Context.MODE_PRIVATE)
        val archives = ids.associateWith { id ->
            val file = File(root, "$id-v1.abk")
            val assets = InstrumentationRegistry.getInstrumentation().context.assets
            ZipInputStream(assets.open(if (id == ids[2]) "readio-v1.abk" else "readio-reading-v1.abk")).use { input ->
                ZipOutputStream(file.outputStream()).use { output ->
                    while (true) {
                        val entry = input.nextEntry ?: break
                        var bytes = input.readBytes()
                        if (entry.name == "manifest.json") {
                            val manifest = JSONObject(bytes.decodeToString()).put("book_id", id)
                            manifest.getJSONObject("book").put("title", id)
                            bytes = manifest.toString().toByteArray()
                        }
                        output.putNextEntry(ZipEntry(entry.name)); output.write(bytes); output.closeEntry()
                    }
                }
            }
            file
        }
        val text = JSONObject().put("schema_version", 1).put("updated_at", "2026-11-03T00:00:00Z")
            .put("books", JSONArray(ids.map { id -> JSONObject().put("book_id", id).put("title", id)
                .put("author", JSONObject.NULL).put("package_version", 1).put("package_file", "$id-v1.abk")
                .put("package_bytes", archives.getValue(id).length()).put("cover_file", JSONObject.NULL)
                .put("chapter_count", 2).put("audio_chapter_count", if (id == ids[2]) 2 else 0).put("character_count", 16) })).toString()
        val source = object : CloudLibrarySource {
            override fun configured() = true
            override fun catalog() = text
            override fun download(path: String, destination: File, progress: (Long) -> Unit): Boolean {
                val file = archives.values.single { it.name == path }
                file.inputStream().use { input -> destination.outputStream().use { input.copyTo(it) } }
                progress(file.length())
                return true
            }
        }
        val cloud = CloudLibrary(app, library, source, File(root, "cache"), prefs)
        cloud.refresh()
        lateinit var vm: BooksViewModel
        val store = ViewModelStore()
        compose.runOnIdle { vm = BooksViewModel(app, cloud); store.put("cloud", vm) }
        compose.waitUntil(15_000) { vm.connected.value }
        for (id in ids) {
            library.books.value.find { it.id == id }?.let { previous ->
                compose.runOnIdle { vm.delete(previous) }
                compose.waitUntil(5_000) { library.books.value.none { it.id == id } }
            }
            forgetListening(app, id)
        }
        // The page reader shows its back button only with the page menu open, so use system back.
        val device = UiDevice.getInstance(InstrumentationRegistry.getInstrumentation())
        fun back() { compose.waitForIdle(); device.pressBack(); compose.waitForIdle() }
        compose.setContent { ReadioTheme { BooksApp(vm) } }
        compose.waitUntil(10_000) { cloud.catalog.value.size == 3 }
        compose.onAllNodesWithText(app.getString(R.string.cloud), substring = true).assertCountEquals(3)
        compose.onNodeWithText(ids[0]).performScrollTo().performClick()
        compose.waitUntil(15_000) { library.books.value.any { it.id == ids[0] } && vm.busy.value == null }
        compose.waitUntil(5_000) { compose.onAllNodesWithText("문장 1", substring = true).fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithTag("reader-page").assertIsDisplayed()
        compose.onNodeWithTag("reader-page").performTouchInput { click(Offset(width - 10f, height / 2f)) }
        compose.waitUntil(5_000) { library.books.value.single { it.id == ids[0] }.readingUid == "seg_000000000003" }
        val uid = library.books.value.single { it.id == ids[0] }.readingUid
        back()
        back()
        compose.runOnIdle {
            vm.visitEntry(mergeShelf(library.books.value, cloud.catalog.value).single { it.id == ids[2] }, false) { book, _ -> vm.open(book) }
        }
        compose.waitUntil(15_000) { PlaybackState.snapshot.value.bookId == ids[2] && PlaybackState.snapshot.value.isPlaying && vm.busy.value == null }
        // The tiny test quota requires eviction when the next book arrives. Production settings use GB choices.
        cloud.setLimit(1)
        compose.onNodeWithText(ids[1]).performScrollTo().performClick()
        compose.waitUntil(15_000) { library.books.value.any { it.id == ids[1] } && vm.busy.value == null }
        compose.waitUntil(5_000) { compose.onAllNodesWithText("문장 1", substring = true).fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithTag("reader-page").assertIsDisplayed()
        assertFalse(library.books.value.any { it.id == ids[0] })
        assertTrue(library.books.value.any { it.id == ids[2] })
        assertEquals(ids[2], PlaybackState.snapshot.value.bookId)
        assertTrue(PlaybackState.snapshot.value.isPlaying)
        assertEquals(uid, library.syncedRecords().single { it.bookId == ids[0] && it.kind == "reading" }.value.getString("segment_uid"))
        back()
        back()
        compose.onNodeWithText(ids[0]).assertExists()
        assertNull(mergeShelf(library.books.value, cloud.catalog.value).single { it.id == ids[0] }.local)
        compose.onNodeWithText(ids[0]).performScrollTo().performClick()
        compose.waitUntil(15_000) { library.books.value.any { it.id == ids[0] } && vm.busy.value == null }
        compose.waitUntil(5_000) { compose.onAllNodesWithText("문장 3", substring = true).fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithText("문장 3", substring = true).assertIsDisplayed()
        assertEquals(uid, library.books.value.single { it.id == ids[0] }.readingUid)
        compose.runOnIdle { vm.delete(library.books.value.single { it.id == ids[2] }) }
        compose.waitUntil(5_000) { PlaybackState.snapshot.value.bookId == null }
        compose.runOnIdle { store.clear() }
    }
}
