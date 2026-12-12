package com.audiobookmaker.player

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Shader
import android.os.SystemClock
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.lifecycle.ViewModelStore
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.uiautomator.UiDevice
import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import java.util.UUID

/** A 250-book fake catalog (no account, no packages) for the cover grid, filters and search. */
@RunWith(AndroidJUnit4::class)
class ShelfGridFlowTest {
    @get:Rule val compose = createComposeRule()

    @Test fun twoHundredFiftyBooksScrollFilterAndSearch() {
        val app = ApplicationProvider.getApplicationContext<BooksApplication>()
        val root = File(app.cacheDir, "shelf-grid-${UUID.randomUUID()}").apply { mkdirs() }
        val ids = (1..250).map { "grid-%03d".format(it) }
        val text = JSONObject().put("schema_version", 1).put("updated_at", "2026-11-03T00:00:00Z")
            .put("books", JSONArray(ids.mapIndexed { index, id -> JSONObject().put("book_id", id).put("title", "架空の物語 第${index + 1}巻")
                .put("author", if (index % 2 == 0) "作者A" else "作者B").put("package_version", 1).put("package_file", "$id-v1.abk")
                .put("package_bytes", 3_000_000L + index * 10_000L).put("cover_file", if (index % 3 == 0) JSONObject.NULL else "covers/$id.jpg")
                .put("chapter_count", 10).put("audio_chapter_count", if (index % 5 == 0) 10 else 0).put("character_count", 120_000) })).toString()
        val source = object : CloudLibrarySource {
            override fun configured() = true
            override fun catalog() = text
            override fun download(path: String, destination: File, progress: (Long) -> Unit): Boolean {
                val hue = path.hashCode().mod(360).toFloat()
                val bitmap = Bitmap.createBitmap(300, 440, Bitmap.Config.ARGB_8888)
                Canvas(bitmap).drawPaint(Paint().apply {
                    shader = LinearGradient(0f, 0f, 300f, 440f, Color.HSVToColor(floatArrayOf(hue, 0.35f, 0.75f)),
                        Color.HSVToColor(floatArrayOf((hue + 40) % 360, 0.5f, 0.35f)), Shader.TileMode.CLAMP)
                })
                destination.outputStream().use { bitmap.compress(Bitmap.CompressFormat.JPEG, 85, it) }
                progress(destination.length())
                return true
            }
        }
        val cloud = CloudLibrary(app, app.library, source, File(root, "cache"), app.getSharedPreferences(root.name, Context.MODE_PRIVATE))
        runBlocking { cloud.refresh() }
        lateinit var vm: BooksViewModel
        val store = ViewModelStore()
        compose.runOnIdle { vm = BooksViewModel(app, cloud); store.put("grid", vm) }
        val device = UiDevice.getInstance(InstrumentationRegistry.getInstrumentation())
        fun capture(name: String) {
            compose.waitForIdle(); SystemClock.sleep(600)
            check(device.takeScreenshot(File(app.getExternalFilesDir(null), name)))
        }
        compose.setContent { ReadioTheme { BooksApp(vm) } }
        compose.waitUntil(20_000) { cloud.catalog.value.size == 250 && cloud.status.value != SyncStatus.Syncing }
        capture("readio-shelf-250.png")
        compose.onNodeWithTag("shelf").performScrollToIndex(200)
        capture("readio-shelf-250-scrolled.png")
        compose.onNodeWithTag("shelf-sort").performClick()
        compose.onNodeWithTag("shelf-filter-audio").performClick()
        compose.waitForIdle()
        assertEquals(ids.size / 5, filterShelf(mergeShelf(app.library.books.value, cloud.catalog.value), "", ShelfFilter.AUDIO)
            .count { it.id.startsWith("grid-") })
        compose.onNodeWithText("架空の物語 第1巻").assertIsDisplayed()
        compose.onNodeWithTag("book-search").performTextInput("第25巻")
        compose.onNodeWithText("架空の物語 第25巻").assertDoesNotExist()
        compose.onNodeWithTag("shelf-filter-all").performClick()
        compose.onNodeWithText("架空の物語 第25巻").assertIsDisplayed()
        compose.runOnIdle { store.clear() }
    }
}
