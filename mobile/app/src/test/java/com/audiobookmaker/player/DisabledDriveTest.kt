package com.audiobookmaker.player

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import kotlinx.coroutines.test.runTest
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36])
class DisabledDriveTest {
    @Test fun disabledBoundaryIgnoresCachedCatalogAndPins() = runTest {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val root = File(context.cacheDir, "disabled-cloud").apply { mkdirs() }
        File(root, "catalog.json").writeText("must not be read")
        val prefs = context.getSharedPreferences("disabled-cloud", Context.MODE_PRIVATE)
        prefs.edit().putStringSet("pinned", setOf("old-book")).commit()
        val library = LibraryRepository(context)
        val cloud = CloudLibrary(context, library, DisabledDrive, root, prefs)
        cloud.load()
        cloud.refresh()
        assertTrue(cloud.catalog.value.isEmpty())
        assertTrue(cloud.pins.value.isEmpty())
        assertEquals(SyncStatus.Off, cloud.status.value)
        val sync = ListeningSync(context.resources, library, prefs, DisabledDrive)
        sync.sync()
        assertEquals(SyncStatus.Off, sync.status.value)
        assertTrue(sync.conflicts.value.isEmpty())
    }
}
