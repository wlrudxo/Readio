package com.audiobookmaker.player

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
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
import java.io.IOException
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36])
class ListeningSyncTest {
    @get:Rule val folder = TemporaryFolder()
    private val context get() = ApplicationProvider.getApplicationContext<Context>()
    private fun repository() = LibraryRepository(context, File(folder.root, UUID.randomUUID().toString()))
    private fun sync(repo: LibraryRepository, files: SyncFiles) = ListeningSync(context.resources, repo,
        context.getSharedPreferences(UUID.randomUUID().toString(), Context.MODE_PRIVATE), files)

    private fun snapshot(): String = JSONObject().put("schema_version", 2).put("device_id", "peer")
        .put("records", JSONArray().put(JSONObject().put("book_id", "synthetic-book").put("kind", "playback")
            .put("record_id", "position").put("value", JSONObject().put("segment_uid", "sentence-a").put("offset_ms", 40))
            .put("updated_at", "2026-01-01T00:00:00.000000+00:00").put("deleted", 0))).toString()

    private class Files : SyncFiles {
        @Volatile var connected = true
        var reads = 0
        var merged = 0
        var writes = 0
        var read: () -> List<String> = { emptyList() }
        var write: (String) -> Unit = {}
        override fun configured() = connected
        override fun readPeers(): List<String> { reads++; return read() }
        override fun peersMerged() { merged++ }
        override fun writeOwn(text: String) { writes++; write(text) }
    }

    @Test fun `sign out during peer read prevents merge publish and late status`() = runBlocking {
        for (fail in listOf(false, true)) {
            val repo = repository()
            val files = Files()
            val entered = CountDownLatch(1)
            val release = CountDownLatch(1)
            files.read = {
                entered.countDown()
                check(release.await(5, TimeUnit.SECONDS))
                if (fail) throw IOException("late read failure")
                listOf(snapshot())
            }
            val sync = sync(repo, files)
            val operation = async(Dispatchers.Default) { sync.sync() }
            try {
                assertTrue(entered.await(5, TimeUnit.SECONDS))
                sync.sync() // An overlapping request must remain skipped.
                assertEquals(1, files.reads)
                files.connected = false
                sync.markSignedOut()
            } finally { release.countDown() }
            try { operation.await() } catch (_: CancellationException) { }
            assertEquals(SyncStatus.Off, sync.status.value)
            assertTrue(repo.syncedRecords().isEmpty())
            assertEquals(0, files.merged)
            assertEquals(0, files.writes)
            // A cancelled session must release the mutex for a new connection.
            files.connected = true
            files.read = { listOf(snapshot()) }
            sync.markConfigured()
            sync.sync()
            assertTrue(sync.status.value is SyncStatus.Done)
            assertEquals(1, repo.syncedRecords().size)
            repo.close()
        }
    }

    @Test fun `sign out during publish stays off after late success or failure`() = runBlocking {
        for (fail in listOf(false, true)) for (reconnect in listOf(false, true)) {
            val repo = repository()
            val files = Files()
            val entered = CountDownLatch(1)
            val release = CountDownLatch(1)
            files.write = {
                entered.countDown()
                check(release.await(5, TimeUnit.SECONDS))
                if (fail) throw IOException("late publish failure")
            }
            val sync = sync(repo, files)
            val operation = async(Dispatchers.Default) { sync.sync() }
            try {
                assertTrue(entered.await(5, TimeUnit.SECONDS))
                files.connected = false
                sync.markSignedOut()
                if (reconnect) {
                    files.connected = true
                    sync.markConfigured()
                }
            } finally { release.countDown() }
            try { operation.await() } catch (_: CancellationException) { }
            assertEquals(if (reconnect) SyncStatus.Done(0) else SyncStatus.Off, sync.status.value)
            assertTrue(sync.conflicts.value.isEmpty())
            repo.close()
        }
    }

    @Test fun `cancellation propagates restores idle status and permits retry`() = runBlocking {
        val repo = repository()
        val files = Files().apply { read = { throw CancellationException("cancelled read") } }
        val sync = sync(repo, files)
        var cancelled = false
        try { sync.sync() } catch (_: CancellationException) { cancelled = true }
        assertTrue(cancelled)
        assertEquals(SyncStatus.Done(0), sync.status.value)
        assertEquals(0, files.merged)
        assertEquals(0, files.writes)
        files.read = { listOf(snapshot()) }
        sync.sync()
        assertTrue(sync.status.value is SyncStatus.Done)
        assertEquals(1, repo.syncedRecords().size)
        repo.close()
    }

    @Test fun `publish failure retains merged records and retry publishes snapshot v2`() = runBlocking {
        val repo = repository()
        val files = Files().apply {
            read = { listOf(snapshot()) }
            write = { throw IOException("publish failed") }
        }
        val sync = sync(repo, files)
        sync.sync()
        assertEquals(SyncStatus.Failed("publish failed"), sync.status.value)
        assertEquals(1, repo.syncedRecords().size)
        files.write = { text ->
            val own = JSONObject(text)
            assertEquals(2, own.getInt("schema_version"))
            assertEquals(sync.deviceId(), own.getString("device_id"))
            assertEquals("sentence-a", own.getJSONArray("records").getJSONObject(0)
                .getJSONObject("value").getString("segment_uid"))
        }
        sync.sync()
        assertTrue(sync.status.value is SyncStatus.Done)
        assertEquals(2, files.writes)
        repo.close()
    }
}
