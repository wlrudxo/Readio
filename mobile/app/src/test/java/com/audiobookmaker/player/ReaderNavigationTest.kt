package com.audiobookmaker.player

import android.content.ComponentName
import android.content.Intent
import android.net.Uri
import androidx.activity.ComponentActivity
import androidx.compose.runtime.*
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.lifecycle.ViewModelStore
import androidx.test.core.app.ApplicationProvider
import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.ExternalResource
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File
import java.io.IOException
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.zip.ZipEntry
import java.util.zip.ZipFile
import java.util.zip.ZipOutputStream

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], application = BooksApplication::class, qualifiers = "w420dp-h860dp-mdpi")
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)
class ReaderNavigationTest {
    // ui-test-manifest is debug-only; the release unit-test variant must register the Compose host activity itself.
    @get:Rule(order = 0) val composeHost = object : ExternalResource() {
        override fun before() {
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app.packageName, ComponentActivity::class.java.name))
        }
    }
    @get:Rule(order = 1) val ui = createComposeRule()
    @get:Rule val folder = TemporaryFolder()
    private val app get() = ApplicationProvider.getApplicationContext<BooksApplication>()
    private val library get() = app.library
    private val service by lazy { Robolectric.buildService(PlaybackService::class.java) }
    private val store = ViewModelStore()
    private lateinit var vm: BooksViewModel
    private var attached by mutableStateOf(true)

    @Before fun setup() {
        // Keep the native SQLite path short on Windows.
        LibraryRepository::class.java.getDeclaredField("root").apply { isAccessible = true }.set(library, folder.root)
        val component = ComponentName(app, PlaybackService::class.java)
        val bind = Intent("androidx.media3.session.MediaSessionService").setComponent(component)
        shadowOf(app).setComponentNameAndServiceForBindService(component, service.create().get().onBind(bind))
    }

    @After fun tearDown() {
        ui.runOnIdle { attached = false; store.clear(); service.destroy() }
        library.close()
    }

    private fun showShelf(cloud: CloudLibrary = app.cloud) {
        ui.runOnIdle { vm = BooksViewModel(app, cloud); store.put("books", vm) }
        ui.setContent { if (attached) ReadioTheme { BooksApp(vm) } }
    }

    private fun open(book: Book) {
        showShelf()
        ui.onNodeWithTag("shelf-book-${book.id}").performClick()
        ui.waitUntil(10_000) { ui.waitForIdle(); vm.connected.value && vm.busy.value == null }
    }

    private fun waitForText(text: String) = ui.waitUntil(10_000) {
        ui.onAllNodesWithText(text, substring = true).fetchSemanticsNodes().isNotEmpty()
    }

    @Test
    @Config(qualifiers = "ja-w420dp-h860dp-mdpi")
    fun japaneseShelfAndLanguagePicker() {
        showShelf()
        waitForText(app.getString(R.string.shelf_empty))
        ui.onNodeWithContentDescription("設定").performClick()
        ui.onNodeWithText("言語").performClick()
        ui.onNodeWithText(app.getString(R.string.cancel)).assertIsDisplayed()
        val korean = java.util.Locale.KOREAN
        ui.onNodeWithText(korean.getDisplayName(korean)).performClick()
        val manager = app.getSystemService(android.app.LocaleManager::class.java)
        assertEquals("ko", manager.applicationLocales.toLanguageTags())
    }

    @Test fun shelfReturnsToItsLastRowUntilSortOrSearchChanges() = runBlocking<Unit> {
        val source = object : CloudLibrarySource {
            override fun configured() = true
            override fun catalog() = JSONObject().put("schema_version", 1).put("books", JSONArray((1..5000).map {
                val id = it.toString().padStart(4, '0')
                JSONObject().put("book_id", id).put("title", "book$id").put("package_version", 1)
                    .put("package_file", "$id.abk").put("package_bytes", 100).put("chapter_count", 1)
                    .put("audio_chapter_count", 0).put("character_count", 100)
            })).toString()
            override fun download(path: String, destination: File, progress: (Long) -> Unit) = error("Unexpected download")
        }
        val cloud = CloudLibrary(app, library, source, folder.newFolder())
        library.load()
        cloud.refresh()
        assertEquals(cloud.status.value.toString(), 5000, cloud.catalog.value.size)
        showShelf(cloud)
        repeat(2) { pass ->
            ui.onNodeWithTag("shelf-book-0001").assertExists("pass $pass").assertIsDisplayed()
            ui.onNodeWithTag("shelf").performScrollToIndex(5000)
            ui.onNodeWithTag("shelf-book-5000").assertIsDisplayed()
            ui.onNodeWithContentDescription(app.getString(R.string.settings)).performClick()
            ui.onNodeWithTag("shelf").assertDoesNotExist()
            ui.onNodeWithContentDescription(app.getString(R.string.back)).performClick()
            ui.onNodeWithTag("shelf-book-4999").assertIsDisplayed()
            if (pass == 0) ui.onNodeWithTag("shelf-sort").performClick()
            else ui.onNodeWithTag("book-search").performTextInput("book")
        }
        ui.onNodeWithTag("shelf-book-0001").assertIsDisplayed()
    }

    @Test fun interruptedUpdateOffersInstalledEditionAndRetryKeepsReadingUid() = runBlocking<Unit> {
        val book = library.importPackage(Uri.fromFile(File("src/androidTest/assets/readio-reading-v1.abk")))
        val uid = book.chapters.last().segments.last().uid
        library.saveReading(book.id, 1, uid)
        val oldSize = library.packageSizes(book.id).getValue(book.id)
        val update = File("src/androidTest/assets/readio-reading-v2.abk")
        val remote = CatalogBook(book.id, book.title, null, 2, update.name, update.length(), null, 2, 1, 100)
        val entry = ShelfEntry(book.id, library.books.value.single(), remote)
        val resume = CountDownLatch(1)
        val source = object : CloudLibrarySource {
            var attempts = 0
            override fun configured() = true
            override fun catalog() = error("No refresh")
            override fun download(path: String, destination: File, progress: (Long) -> Unit): Boolean {
                when (++attempts) {
                    1 -> return false
                    2 -> {
                        destination.writeBytes(ByteArray(4))
                        progress(4)
                        check(resume.await(10, TimeUnit.SECONDS))
                        progress(5)
                    }
                    3 -> throw IOException("ENOSPC")
                    4 -> destination.writeBytes(ByteArray(update.length().toInt()))
                    else -> update.copyTo(destination)
                }
                return true
            }
        }
        val cache = folder.newFolder()
        val cloud = CloudLibrary(app, library, source, cache)
        showShelf(cloud)
        fun checkOldEdition() {
            waitForText(app.getString(R.string.open_existing))
            assertEquals(1, library.books.value.single().packageVersion)
            assertEquals(uid, library.books.value.single().readingUid)
            assertNull(cloud.transfer.value)
            assertFalse(File(cache, "download.abk.part").exists())
        }
        ui.runOnIdle { vm.visitEntry(entry, true) { _, _ -> fail("Missing update opened") } }
        checkOldEdition()
        ui.onNodeWithText(app.getString(R.string.open_existing)).performClick()
        waitForText("문장 4")
        ui.runOnIdle { vm.visitEntry(entry, true) { _, _ -> fail("Cancelled update opened") } }
        try {
            waitForText(app.getString(R.string.download_cancel))
            ui.onNodeWithText(app.getString(R.string.download_cancel)).performClick()
        } finally { resume.countDown() }
        checkOldEdition()
        ui.onNodeWithText(app.getString(R.string.download)).performClick()
        waitForText(app.getString(R.string.storage_full))
        checkOldEdition()
        ui.onNodeWithText(app.getString(R.string.download)).performClick()
        waitForText(app.getString(R.string.open_existing))
        checkOldEdition()
        ui.onNodeWithText(app.getString(R.string.download)).performClick()
        ui.waitUntil(10_000) { ui.waitForIdle(); library.books.value.single().packageVersion == 2 && vm.busy.value == null }
        ui.onNodeWithText(app.getString(R.string.open_existing)).assertDoesNotExist()
        assertEquals(uid, library.books.value.single().readingUid)
        assertTrue(library.packageSizes().getValue(book.id) > oldSize)
        assertNull(library.error.value)
    }

    @Test fun bookInfoFromReaderShowsDescriptionAndFormattedPackageNotesAfterRestart() = runBlocking<Unit> {
        val file = folder.newFile("notes.abk")
        ZipFile("src/androidTest/assets/readio-reading-v1.abk").use { original ->
            ZipOutputStream(file.outputStream()).use { zip ->
                for (entry in original.entries()) {
                    zip.putNextEntry(ZipEntry(entry.name))
                    val data = original.getInputStream(entry).use { it.readBytes() }
                    if (entry.name == "manifest.json") {
                        val manifest = JSONObject(data.decodeToString()).put("notes_file", "notes.md")
                        manifest.getJSONObject("book").getJSONObject("metadata").put("description", "책의 소개문")
                        zip.write(manifest.toString().toByteArray())
                    } else zip.write(data)
                }
                zip.putNextEntry(ZipEntry("notes.md"))
                zip.write("# 등장인물\n- **민**과 친구들".toByteArray())
            }
        }
        library.importPackage(Uri.fromFile(file))
        library.close()
        library.load()
        open(library.books.value.single())
        waitForText("문장 1")
        ui.onNodeWithTag("reader-page").performTouchInput { click(center) }
        ui.onNodeWithContentDescription(app.getString(R.string.manage_book)).performClick()
        ui.onNodeWithText(app.getString(R.string.book_info)).performClick()
        waitForText("민과 친구들")
        ui.onNodeWithText("책의 소개문").assertIsDisplayed()
        ui.onNodeWithText("등장인물").assertIsDisplayed()
        ui.onNodeWithText("• 민과 친구들").assertIsDisplayed()
    }

    @Test fun textChapterHasNoPlaybackQueue() = runBlocking<Unit> {
        val book = library.importPackage(Uri.fromFile(File("src/androidTest/assets/readio-reading-v2.abk")))
        open(book)
        ui.onNodeWithText(book.chapters.last().title).performScrollTo().performClick()
        waitForText("문장 3")
        ui.onNodeWithTag("reader-page").performTouchInput { click(center) }
        ui.onNodeWithContentDescription(app.getString(R.string.player_screen)).assertIsNotEnabled()
        assertEquals(book.id, PlaybackState.snapshot.value.bookId)
        assertNull(PlaybackState.snapshot.value.chapterId)
        ui.runOnIdle { vm.stepSentence(book, true) }
        ui.onNodeWithTag("reader-page").performTouchInput { click(center) }
        ui.onNodeWithTag("reader-page").performTouchInput { click(centerLeft) }
        waitForText("문장 1")
        ui.onNodeWithTag("reader-page").performTouchInput { click(center) }
        ui.onNodeWithContentDescription(app.getString(R.string.play_here)).assertIsEnabled()
    }

    @Test fun textBookmarkAndScrapOpenTheirSentenceWithoutStartingPlayback() = runBlocking<Unit> {
        val book = library.importPackage(Uri.fromFile(File("src/androidTest/assets/readio-reading-v2.abk")))
        val (third, fourth) = book.chapters.last().segments
        library.bookmarkSentence(book.id, 2, fourth.uid)
        library.saveScrap(book.id, 2, third.uid, ScrapCategory.UNKNOWN, "메모")
        val mark = library.books.value.single().bookmarks.single()
        open(book)
        ui.onNodeWithText(app.getString(R.string.bookmark_history), substring = true).performScrollTo().performClick()
        ui.onNodeWithTag("bookmark-${mark.id}").assertTextContains(fourth.text).performClick()
        waitForText("문장 4")
        assertEquals(fourth.uid, library.books.value.single().readingUid)
        ui.onNodeWithTag("reader-page").performTouchInput { click(center) }
        ui.onNodeWithContentDescription(app.getString(R.string.player_screen)).assertIsNotEnabled()
        app.playerSettings.saveAll(15, 21, ReaderLayoutSettings(pageMode = false, theme = ReaderTheme.BLACK))
        waitForText("문장 4")
        ui.onNodeWithTag("transcript").assertIsDisplayed()
        assertEquals(fourth.uid, library.books.value.single().readingUid)
        ui.onNodeWithContentDescription(app.getString(R.string.manage_book)).performClick()
        ui.onNodeWithText(app.getString(R.string.clips)).performClick()
        ui.onNodeWithText(app.getString(R.string.view_text)).performClick()
        ui.waitUntil(10_000) { ui.waitForIdle(); library.books.value.single().readingUid == third.uid }
        ui.onNodeWithTag("transcript").assertIsDisplayed()
        assertNull(PlaybackState.snapshot.value.bookId)
    }

    @Test fun cloudSentenceSurvivesReflowAndJumpIsConsumed() = runBlocking<Unit> {
        val book = library.importPackage(Uri.fromFile(File("src/androidTest/assets/readio-reading-v1.abk")))
        val (first, second) = book.chapters.first().segments
        library.saveReading(book.id, 1, first.uid)
        val local = library.syncedRecords().single()
        val peer = local.copy(value = JSONObject().put("segment_uid", second.uid), updatedAt = nowStamp(local.updatedAt))
        val conflict = library.mergeRecords(listOf(peer)).single()
        open(book)
        waitForText("문장 2")
        ui.runOnIdle { vm.choosePosition(conflict, false) }
        ui.waitUntil(10_000) { ui.waitForIdle(); library.books.value.single().readingUid == second.uid && vm.readingJump.value == null }
        val chosen = library.syncedRecords().single()
        app.playerSettings.saveAll(15, 28, ReaderLayoutSettings())
        waitForText("문장 2")
        ui.onNodeWithTag("reader-page").performTouchInput { click(center) }
        ui.onNodeWithContentDescription(app.getString(R.string.back)).performClick()
        ui.onNodeWithContentDescription(app.getString(R.string.back)).performClick()
        ui.onNodeWithTag("shelf").assertExists()
        ui.runOnIdle { attached = false }
        ui.waitForIdle()
        library.close()
        library.load()
        assertEquals(second.uid, library.books.value.single().readingUid)
        assertEquals(chosen.updatedAt, library.syncedRecords().single().updatedAt)
        ui.runOnIdle { attached = true }
        ui.onNodeWithTag("shelf-book-${book.id}").performClick()
        waitForText("문장 2")
        ui.onNodeWithTag("reader-page").performTouchInput { click(centerRight) }
        waitForText("문장 3")
        ui.waitUntil(10_000) { library.books.value.single().readingUid == book.chapters.last().segments.first().uid }
        assertTrue(library.syncedRecords().single().updatedAt > chosen.updatedAt)
    }
}
