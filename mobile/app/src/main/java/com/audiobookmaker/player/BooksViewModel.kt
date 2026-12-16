package com.audiobookmaker.player

import android.app.Application
import android.app.PendingIntent
import android.content.ComponentName
import android.content.Intent
import android.net.Uri
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.Bundle
import android.widget.Toast
import androidx.core.content.ContextCompat
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import androidx.media3.session.MediaController
import androidx.media3.session.SessionCommand
import androidx.media3.session.SessionToken
import kotlinx.coroutines.Job
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import androidx.media3.session.SessionResult

internal fun Throwable.operationMessage(context: android.content.Context): String {
    val full = generateSequence(this) { it.cause }.any {
        it is android.database.sqlite.SQLiteFullException ||
            (it is android.system.ErrnoException && it.errno == android.system.OsConstants.ENOSPC) ||
            it.message?.contains("ENOSPC") == true
    }
    return if (full) context.getString(R.string.storage_full)
        else displayMessage(context) ?: context.getString(R.string.operation_failed)
}

class BooksViewModel @JvmOverloads constructor(application: Application,
    val cloud: CloudLibrary = (application as BooksApplication).cloud) : AndroidViewModel(application) {
    val library = (application as BooksApplication).library
    val settings = (application as BooksApplication).playerSettings
    private val app = application as BooksApplication
    val sync = app.sync
    val driveEnabled get() = app.googleDrive != null
    val readingJump = MutableStateFlow<Pair<String, String>?>(null)
    var selectedBookId: String? = null
    private var operationJob: Job? = null
    private var catalogJob: Job? = null
    private fun protectedBooks() = setOfNotNull(selectedBookId, PlaybackState.snapshot.value.bookId)
    val busy = MutableStateFlow<String?>(null)
    val pendingUpdate = MutableStateFlow<Pair<ShelfEntry, String>?>(null)
    val notice = MutableStateFlow<String?>(null)
    val connected = MutableStateFlow(false)
    private var controller: MediaController? = null
    private val controllerFuture = MediaController.Builder(application,
        SessionToken(application, ComponentName(application, PlaybackService::class.java))).buildAsync()

    init {
        viewModelScope.launch { runCatching { library.load(); cloud.load() }.onFailure { library.reportError(app.getString(R.string.shelf_error, it.displayMessage(app))) } }
        controllerFuture.addListener({
            runCatching { controllerFuture.get() }.onSuccess { controller = it; connected.value = true }
                .onFailure { library.reportError(app.getString(R.string.player_connection_failed, it.message)) }
        }, ContextCompat.getMainExecutor(application))
    }

    fun choosePackage(uri: Uri?) {
        if (uri == null) return
        if (busy.value != null) {
            library.reportError(app.getString(R.string.import_busy))
            return
        }
        operation(app.getString(R.string.importing)) {
            val book = importFromService(uri)
            notice.value = app.getString(R.string.import_ready, book.title, book.packageVersion)
        }
    }
    private suspend fun importFromService(uri: Uri, expected: CatalogBook? = null): Book {
        val result = awaitCommand(PlaybackService.IMPORT_PACKAGE, Bundle().apply {
            putString("uri", uri.toString())
            expected?.let { putString("expectedId", it.id); putInt("expectedVersion", it.version) }
        })
        return library.books.value.single { it.id == result.extras.getString("bookId") }
    }
    private suspend fun awaitCommand(action: String, args: Bundle): SessionResult {
        val player = suspendCancellableCoroutine<MediaController> { continuation ->
            controllerFuture.addListener({
                if (continuation.isActive) try { continuation.resume(controllerFuture.get()) }
                catch (error: Exception) { continuation.resumeWithException(error) }
            }, ContextCompat.getMainExecutor(getApplication()))
        }
        val result = suspendCancellableCoroutine<SessionResult> { continuation ->
            val future = player.sendCustomCommand(SessionCommand(action, Bundle.EMPTY), args)
            future.addListener({
                if (continuation.isActive) try { continuation.resume(future.get()) }
                catch (error: Exception) { continuation.resumeWithException(error) }
            }, ContextCompat.getMainExecutor(getApplication()))
        }
        check(result.resultCode == SessionResult.RESULT_SUCCESS) { result.extras.getString("error") ?: app.getString(R.string.playback_failed) }
        return result
    }
    fun wifi(): Boolean {
        val connectivity = app.getSystemService(ConnectivityManager::class.java)
        val network = connectivity.getNetworkCapabilities(connectivity.activeNetwork)
        return network?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true && network.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
    }
    fun visitEntry(entry: ShelfEntry, update: Boolean, navigate: (Book, Boolean) -> Unit) {
        operation(app.getString(R.string.opening)) {
            val book = if (entry.local == null || update) downloadEntry(entry) ?: return@operation
                else library.books.value.single { it.id == entry.id }
            navigate(book, library.markOpened(book.id))
        }
    }
    private suspend fun downloadEntry(entry: ShelfEntry): Book? {
        val reason = try {
            val installed = cloud.download(requireNotNull(entry.cloud), ::protectedBooks) { file, catalog ->
                importFromService(Uri.fromFile(file), catalog)
            }
            if (installed != null || entry.local == null) return installed
            app.getString(R.string.uploading)
        } catch (error: Exception) {
            // Cleanup can also fail after a successful install. Never offer the superseded version.
            if (entry.local == null || library.books.value.none { it.id == entry.id && it.packageVersion == entry.local.packageVersion })
                throw error
            if (error is CancellationException) {
                pendingUpdate.value = entry to app.getString(R.string.download_cancelled)
                throw error
            }
            error.operationMessage(app)
        }
        pendingUpdate.value = entry to reason
        return null
    }
    fun cancelDownload() { if (cloud.transfer.value?.importing == false) operationJob?.cancel() }
    fun pin(bookId: String, value: Boolean) { operation(app.getString(R.string.pin_saving)) { cloud.pin(bookId, value) } }
    fun storageLimit(bytes: Long) { operation(app.getString(R.string.storage_cleaning)) { cloud.setLimit(bytes); cloud.enforceLimit(::protectedBooks) } }
    private fun operation(label: String, block: suspend () -> Unit) {
        if (busy.value != null) return
        busy.value = label
        operationJob = viewModelScope.launch {
            try { block() } catch (e: CancellationException) { throw e } catch (e: Exception) { library.reportError(e.operationMessage(app)) }
            finally { busy.value = null }
        }
    }
    fun open(book: Book, chapterId: String? = null, position: Long? = null) {
        val args = Bundle().apply {
            putString("bookId", book.id)
            chapterId?.let { putString("chapterId", it) }
            position?.let { putLong("positionMs", it) }
        }
        command(PlaybackService.OPEN_BOOK, args)
    }
    private fun command(action: String, args: Bundle) {
        val player = controller ?: return library.reportError(app.getString(R.string.player_connecting))
        player.sendCustomCommand(SessionCommand(action, Bundle.EMPTY), args)
    }
    fun playSentence(book: Book, uid: String, repeat: Boolean) {
        command(PlaybackService.OPEN_BOOK, Bundle().apply {
            putString("bookId", book.id); putInt("version", book.packageVersion)
            putString("segmentUid", uid); putBoolean("repeat", repeat)
        })
    }
    fun closePlayback() { command(PlaybackService.CLOSE_BOOK, Bundle.EMPTY) }
    fun toggle() { command(PlaybackService.TOGGLE, Bundle.EMPTY) }
    fun back() { controller?.seekBack() }
    fun forward() { controller?.seekForward() }
    fun seek(position: Long) { command(PlaybackService.SEEK, Bundle().apply { putLong("positionMs", position) }) }
    /** Previous/next sentence of the playing chapter; past the last sentence goes to the next chapter. */
    fun stepSentence(book: Book, forward: Boolean) {
        val state = PlaybackState.snapshot.value
        if (!state.hasQueueFor(book.id)) return
        val index = book.chapters.indexOfFirst { it.id == state.chapterId }
        val target = sentenceStep(book.chapters[index], state.positionMs, forward)
        if (target != null) seek(target)
        else if (index < book.chapters.lastIndex) open(book, book.chapters[index + 1].id, 0)
    }
    fun speed(speed: Float) { controller?.setPlaybackSpeed(speed) }
    /** Runs in the application scope so a sync started when the app is closed can finish. */
    fun syncNow(message: String? = null, refreshCatalog: Boolean = true) {
        if (!driveEnabled) return
        if (!sync.files.configured() && CloudConnectionNotice.claim())
            notice.value = app.getString(R.string.drive_signed_out)
        if (message != null && sync.files.configured()) Toast.makeText(app, message, Toast.LENGTH_SHORT).show()
        app.scope.launch { sync.sync() }
        if (refreshCatalog && catalogJob?.isActive != true) catalogJob = app.scope.launch { cloud.refresh() }
    }
    private var positionChoice: Job? = null

    fun choosePosition(conflict: PositionConflict, keepLocal: Boolean) {
        if (positionChoice?.isActive == true) return
        positionChoice = viewModelScope.launch {
            try {
                if (conflict.record.kind == "playback") {
                    awaitCommand(PlaybackService.CHOOSE_PLAYBACK, Bundle().apply {
                        putString("bookId", conflict.bookId)
                        putString("updatedAt", conflict.record.updatedAt)
                        putBoolean("keepLocal", keepLocal)
                    })
                } else readingWrites.withLock {
                    sync.choosePosition(conflict, keepLocal)
                    if (!keepLocal) showSavedSentence(conflict.bookId)
                }
                syncNow(refreshCatalog = false)
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                library.reportError(app.getString(R.string.position_failed, error.message))
            }
        }
    }

    val googleDriveSignedIn = MutableStateFlow(app.googleDrive?.signedIn() == true)
    /** [consent] shows Google's account choice and consent screen when access is not granted yet. */
    fun signInGoogleDrive(consent: (PendingIntent) -> Unit) {
        viewModelScope.launch {
            try {
                val screen = requireNotNull(app.googleDrive).startLogin()
                if (screen != null) consent(screen) else googleDriveConnected()
            }
            catch (e: CancellationException) { throw e }
            catch (e: Exception) { library.reportError(app.getString(R.string.drive_login_failed, e.message)) }
        }
    }
    fun finishGoogleDriveSignIn(data: Intent?) {
        try { requireNotNull(app.googleDrive).completeLogin(data) }
        catch (e: Exception) { return library.reportError(app.getString(R.string.drive_login_failed, e.message)) }
        googleDriveConnected()
    }
    private fun googleDriveConnected() {
        googleDriveSignedIn.value = true
        sync.markConfigured()
        syncNow()
    }
    fun signOutGoogleDrive() {
        requireNotNull(app.googleDrive).signOut()
        googleDriveSignedIn.value = false
        sync.markSignedOut()
        catalogJob?.cancel()
        cancelDownload()
    }
    private val settingsWrites = Mutex()
    /** Saved as soon as a setting changes; the lock keeps rapid changes in order. */
    fun applySettings(seekSeconds: Int, textSize: Int, layout: ReaderLayoutSettings) {
        viewModelScope.launch {
            settingsWrites.withLock {
                runCatching { settings.saveAll(seekSeconds, textSize, layout) }.onFailure { library.reportError(it.message ?: app.getString(R.string.settings_failed)) }
            }
        }
    }
    fun rename(book: Book, title: String) {
        operation(app.getString(R.string.rename_saving)) { library.renameBook(book.id, title) }
    }
    fun delete(book: Book) { command(PlaybackService.DELETE_BOOK, Bundle().apply { putString("bookId", book.id) }) }
    fun sleep(minutes: Int) { command(PlaybackService.SLEEP, Bundle().apply { putInt("minutes", minutes) }) }
    fun bookmark() {
        val state = PlaybackState.snapshot.value
        val createdAt = System.currentTimeMillis()
        val bookId = state.bookId ?: return
        val chapterId = state.chapterId ?: return
        viewModelScope.launch {
            runCatching { library.bookmark(SavedPosition(bookId, chapterId, state.positionMs, state.speed, library.books.value.single { it.id == bookId }.packageVersion), createdAt) }
                .onSuccess { notice.value = app.getString(R.string.bookmark_saved) }
                .onFailure { library.reportError(app.getString(R.string.bookmark_save_failed, it.message)) }
        }
    }
    fun bookmarkSentence(book: Book, uid: String) {
        viewModelScope.launch {
            runCatching { library.bookmarkSentence(book.id, book.packageVersion, uid) }
                .onSuccess { notice.value = app.getString(R.string.bookmark_saved) }
                .onFailure { library.reportError(app.getString(R.string.bookmark_save_failed, it.message)) }
        }
    }
    fun removeBookmark(book: Book, mark: Bookmark) {
        viewModelScope.launch {
            runCatching { library.removeBookmark(book.id, mark.id) }
                .onFailure { library.reportError(app.getString(R.string.bookmark_delete_failed, it.message)) }
        }
    }
    fun visit(book: Book, navigate: (Boolean) -> Unit) {
        operation(app.getString(R.string.opening)) { navigate(library.markOpened(book.id)) }
    }
    private val readingWrites = Mutex()
    private fun showSavedSentence(bookId: String) {
        val book = library.books.value.single { it.id == bookId }
        val chapter = book.readingChapterId ?: error(app.getString(R.string.reading_unavailable))
        readingJump.value = book.id to chapter
    }
    fun openSentence(book: Book, uid: String) = readPosition(book, uid) { showSavedSentence(book.id) }
    fun readPosition(book: Book, uid: String, saved: () -> Unit = {}) {
        viewModelScope.launch {
            runCatching {
                readingWrites.withLock {
                    library.saveReading(book.id, book.packageVersion, uid)
                    saved()
                }
            }.onFailure { library.reportError(app.getString(R.string.reading_save_failed, it.message)) }
        }
    }
    fun saveScrap(book: Book, uid: String, category: ScrapCategory, note: String) {
        operation(app.getString(R.string.clip_saving)) {
            library.saveScrap(book.id, book.packageVersion, uid, category, note)
            notice.value = app.getString(R.string.clip_saved)
        }
    }
    fun editScrap(book: Book, sentence: Scrap, category: ScrapCategory, note: String) {
        operation(app.getString(R.string.clip_saving)) { library.editScrap(book.id, sentence.id, category, note) }
    }
    fun removeScrap(book: Book, sentence: Scrap) {
        operation(app.getString(R.string.clip_deleting)) { library.removeScrap(book.id, sentence.id) }
    }
    override fun onCleared() { MediaController.releaseFuture(controllerFuture); super.onCleared() }
}
