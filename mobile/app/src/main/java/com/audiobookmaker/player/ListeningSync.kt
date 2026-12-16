package com.audiobookmaker.player

import android.content.Context
import android.content.SharedPreferences
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

sealed interface SyncStatus {
    data object Disconnected : SyncStatus
    data object Off : SyncStatus
    data object Syncing : SyncStatus
    data class Done(val at: Long) : SyncStatus
    data class Failed(val message: String) : SyncStatus
}

/** Where snapshots are read from and written to: Google Drive in the app, plain files in tests. */
interface SyncFiles {
    fun configured(): Boolean
    /** Other devices' snapshots not yet merged. */
    fun readPeers(): List<String>
    /** The snapshots returned by the last [readPeers] are merged and need not be read again. */
    fun peersMerged()
    fun writeOwn(text: String)
}

/** Same file format and merge rule as the desktop `listening_sync_service.py`: newer `updated_at` wins. */
class ListeningSync(
    private val resources: android.content.res.Resources,
    private val library: LibraryRepository,
    private val preferences: SharedPreferences,
    val files: SyncFiles,
) {
    private val running = Mutex()
    private var runningJob: Job? = null
    private var connectionGeneration = 0
    private val mutableStatus = MutableStateFlow<SyncStatus>(if (files.configured()) SyncStatus.Done(0) else SyncStatus.Off)
    val status = mutableStatus.asStateFlow()
    private val mutableConflicts = MutableStateFlow<List<PositionConflict>>(emptyList())
    /** Positions still waiting for the user's choice; each sync replaces them with what it found. */
    val conflicts = mutableConflicts.asStateFlow()

    suspend fun choosePosition(conflict: PositionConflict, keepLocal: Boolean) {
        library.choosePosition(conflict.record, keepLocal)
        mutableConflicts.value = mutableConflicts.value.filterNot {
            it.bookId == conflict.bookId && it.record.kind == conflict.record.kind && it.record.updatedAt == conflict.record.updatedAt
        }
    }

    fun deviceId(): String = deviceIdIn(preferences, resources)

    /** Merge the PC snapshots, then publish this device's. A second call while running is skipped. */
    suspend fun sync() {
        if (!files.configured() || !running.tryLock()) return
        val generation = connectionGeneration
        val previousStatus = mutableStatus.value
        mutableStatus.value = SyncStatus.Syncing
        try {
            coroutineScope {
                runningJob = currentCoroutineContext().job
                val found = withContext(Dispatchers.IO) {
                    val id = deviceId()
                    val snapshots = files.readPeers().map(::JSONObject).filter { it.getString("device_id") != id }
                    currentCoroutineContext().ensureActive()
                    snapshots.forEach { snapshot ->
                        check(snapshot.getInt("schema_version") == SYNC_SCHEMA_VERSION) {
                            resources.getString(R.string.sync_schema, snapshot.optString("device_id"))
                        }
                    }
                    library.mergeRecords(snapshots.flatMap { snapshot ->
                        val rows = snapshot.getJSONArray("records")
                        (0 until rows.length()).map { index ->
                            val row = rows.getJSONObject(index)
                            ListeningRecord(row.getString("book_id"), row.getString("kind"), row.getString("record_id"),
                                row.getJSONObject("value"), row.getString("updated_at"), row.getInt("deleted") == 1)
                        }
                    })
                }
                mutableConflicts.value = found
                withContext(Dispatchers.IO) {
                    // Unresolved positions are read again next time, so a restart cannot lose the question.
                    if (found.isEmpty()) files.peersMerged()
                    val records = JSONArray(library.syncedRecords().map { record ->
                        JSONObject().put("book_id", record.bookId).put("kind", record.kind).put("record_id", record.recordId)
                            .put("value", record.value).put("updated_at", record.updatedAt).put("deleted", if (record.deleted) 1 else 0)
                    })
                    currentCoroutineContext().ensureActive()
                    files.writeOwn(JSONObject().put("schema_version", SYNC_SCHEMA_VERSION).put("device_id", deviceId())
                        .put("records", records).toString())
                }
            }
            if (generation == connectionGeneration) mutableStatus.value = SyncStatus.Done(System.currentTimeMillis())
        } catch (error: CancellationException) {
            if (generation == connectionGeneration) mutableStatus.value = previousStatus
            throw error
        } catch (error: Exception) {
            if (generation == connectionGeneration) mutableStatus.value = if (error is DriveDisconnectedException) SyncStatus.Disconnected else SyncStatus.Failed(error.message ?: resources.getString(R.string.sync_failure))
        } finally {
            runningJob = null
            running.unlock()
        }
    }

    fun markSignedOut() {
        connectionGeneration++
        runningJob?.cancel()
        mutableConflicts.value = emptyList()
        mutableStatus.value = SyncStatus.Off
    }

    fun markConfigured() {
        if (mutableStatus.value == SyncStatus.Off && files.configured()) mutableStatus.value = SyncStatus.Done(0)
    }

    companion object {
        const val SYNC_SCHEMA_VERSION = 2

        fun googleDrive(context: Context, library: LibraryRepository, account: GoogleDriveAccount): ListeningSync {
            val preferences = context.getSharedPreferences("listening_sync", Context.MODE_PRIVATE)
            return ListeningSync(context.resources, library, preferences, GoogleDriveSyncFiles(account, preferences) { "readio-${deviceIdIn(preferences, context.resources)}.json" })
        }

        private fun deviceIdIn(preferences: SharedPreferences, resources: android.content.res.Resources): String =
            preferences.getString("device_id", null) ?: UUID.randomUUID().toString().replace("-", "").also {
                check(preferences.edit().putString("device_id", it).commit()) { resources.getString(R.string.sync_device) }
            }
    }
}
