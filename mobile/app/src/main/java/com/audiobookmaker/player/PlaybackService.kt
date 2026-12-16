package com.audiobookmaker.player

import android.app.PendingIntent
import android.content.Intent
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.net.Uri
import android.os.Bundle
import android.os.PowerManager
import android.os.VibrationEffect
import android.os.VibratorManager
import android.os.SystemClock
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.ForwardingPlayer
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.session.MediaSession
import androidx.media3.session.MediaSessionService
import androidx.media3.session.SessionCommand
import androidx.media3.session.SessionError
import androidx.media3.session.SessionResult
import com.google.common.util.concurrent.Futures
import com.google.common.util.concurrent.ListenableFuture
import com.google.common.util.concurrent.SettableFuture
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

data class PlaybackSnapshot(
    val bookId: String? = null, val chapterId: String? = null, val positionMs: Long = 0,
    val durationMs: Long = 0, val isPlaying: Boolean = false, val speed: Float = 1f,
    val sleepRemainingMs: Long? = null, val sleepAtChapterEnd: Boolean = false,
    val repeatingUid: String? = null,
    val readingChapterId: String? = null,
) {
    // A hand-off to a text chapter keeps the book ID even after the audio queue is cleared.
    fun hasQueueFor(id: String) = bookId == id && chapterId != null
}

/** Playback stops at the next reading-only chapter instead of jumping over it. */
internal fun audioChapterRun(chapters: List<Chapter>, chapterId: String): List<Chapter> {
    val index = chapters.indexOfFirst { it.id == chapterId }
    requireValid(index >= 0 && chapters[index].audio != null, R.string.no_audio_chapter)
    val start = chapters.take(index).indexOfLast { it.audio == null } + 1
    return chapters.drop(start).takeWhile { it.audio != null }
}

/** UI projection only. Playback and position capture belong to the service. */
object PlaybackState {
    internal val mutable = MutableStateFlow(PlaybackSnapshot())
    val snapshot = mutable.asStateFlow()
}

@androidx.annotation.OptIn(UnstableApi::class)
class PlaybackService : MediaSessionService() {
    private val library get() = (application as BooksApplication).library
    private val settings get() = (application as BooksApplication).playerSettings
    private lateinit var player: ExoPlayer
    private var session: MediaSession? = null
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val switching get() = library.packageOperations
    private var activeBook: Book? = null
    private var readingChapterId: String? = null
    private lateinit var sleepTimer: SleepTimer
    private var lastSave = 0L
    private var loading = false
    private var repeating: PackageSegment? = null
    private var repeatChapterEndSleep = false
    private data class Write(val position: SavedPosition?, val done: CompletableDeferred<Unit>? = null)
    private val writes = Channel<Write>(Channel.UNLIMITED)
    private val shake = ShakeGesture()
    private var shakeListening = false
    /** When the minutes timer paused playback; a shake within [SHAKE_GRACE_MS] resumes. */
    private var timerStoppedAt: Long? = null
    private lateinit var graceLock: PowerManager.WakeLock
    private val shakeListener = object : SensorEventListener {
        override fun onSensorChanged(event: SensorEvent) {
            if (shake.accept(event.values[0], event.values[1], event.values[2], SystemClock.elapsedRealtime())) extendSleep()
        }
        override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {}
    }

    override fun onCreate() {
        super.onCreate()
        sleepTimer = SleepTimer(this)
        graceLock = getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "Readio:shake")
            .apply { setReferenceCounted(false) }
        // One FIFO writer avoids old asynchronous saves overwriting newer positions.
        CoroutineScope(Dispatchers.IO).launch {
            for (write in writes) {
                try {
                    write.position?.let { library.savePosition(it) }
                    write.done?.complete(Unit)
                } catch (e: Exception) {
                    library.reportError(getString(R.string.playback_save_failed, e.message))
                    write.done?.completeExceptionally(e)
                }
            }
        }
        player = ExoPlayer.Builder(this)
            .setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA)
                .setContentType(C.AUDIO_CONTENT_TYPE_SPEECH).build(), true)
            .setHandleAudioBecomingNoisy(true)
            .setSeekBackIncrementMs(settings.seekSeconds.value * 1000L)
            .setSeekForwardIncrementMs(settings.seekSeconds.value * 1000L).build()
        player.setWakeMode(C.WAKE_MODE_LOCAL)
        player.addListener(object : Player.Listener {
            override fun onEvents(player: Player, events: Player.Events) {
                publish()
                if (!loading) save()
            }
            override fun onPlayerError(error: PlaybackException) {
                library.reportError(getString(R.string.audio_error, error.errorCodeName, error.message))
            }
            override fun onPlayWhenReadyChanged(playWhenReady: Boolean, reason: Int) {
                if (playWhenReady) timerStoppedAt = null
                if (playWhenReady && sleepTimer.consumeExpired()) stopForTimer()
                if (!playWhenReady && reason == Player.PLAY_WHEN_READY_CHANGE_REASON_END_OF_MEDIA_ITEM) {
                    player.pauseAtEndOfMediaItems = false
                    publish()
                }
            }
        })
        val activity = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        session = MediaSession.Builder(this, createSessionPlayer()).setSessionActivity(activity)
            .setCallback(object : MediaSession.Callback {
                override fun onConnect(session: MediaSession, controller: MediaSession.ControllerInfo): MediaSession.ConnectionResult {
                    val base = super.onConnect(session, controller)
                    if (controller.packageName != packageName) return base
                    return MediaSession.ConnectionResult.AcceptedResultBuilder(session)
                        .setAvailableSessionCommands(base.availableSessionCommands.buildUpon()
                            .add(SessionCommand(OPEN_BOOK, Bundle.EMPTY))
                            .add(SessionCommand(CHOOSE_PLAYBACK, Bundle.EMPTY))
                            .add(SessionCommand(CLOSE_BOOK, Bundle.EMPTY))
                            .add(SessionCommand(DELETE_BOOK, Bundle.EMPTY))
                            .add(SessionCommand(IMPORT_PACKAGE, Bundle.EMPTY))
                            .add(SessionCommand(TOGGLE, Bundle.EMPTY))
                            .add(SessionCommand(SEEK, Bundle.EMPTY))
                            .add(SessionCommand(SLEEP, Bundle.EMPTY)).build()).build()
                }

                override fun onAddMediaItems(session: MediaSession, controller: MediaSession.ControllerInfo,
                    mediaItems: MutableList<MediaItem>): ListenableFuture<MutableList<MediaItem>> {
                    // No caller can supply arbitrary file paths or replace the authoritative queue.
                    return Futures.immediateFailedFuture(IllegalArgumentException(getString(R.string.select_book)))
                }

                override fun onCustomCommand(session: MediaSession, controller: MediaSession.ControllerInfo,
                    customCommand: SessionCommand, args: Bundle): ListenableFuture<SessionResult> {
                    if (controller.packageName != packageName) return Futures.immediateFuture(SessionResult(SessionError.ERROR_PERMISSION_DENIED))
                    val result = SettableFuture.create<SessionResult>()
                    scope.launch {
                        try {
                            val extras = Bundle()
                            when (customCommand.customAction) {
                                CLOSE_BOOK -> {
                                    switching.withLock {
                                        stopAndFlush()
                                        sleepTimer.cancel()
                                        timerStoppedAt = null
                                        graceLock.release()
                                        publish()
                                    }
                                    (application as BooksApplication).sync.sync()
                                }
                                OPEN_BOOK -> switching.withLock { openBook(args) }
                                CHOOSE_PLAYBACK -> switching.withLock {
                                    val conflict = (application as BooksApplication).sync.conflicts.value.singleOrNull {
                                        it.bookId == args.getString("bookId") && it.record.kind == "playback" &&
                                            it.record.updatedAt == args.getString("updatedAt")
                                    } ?: error(getString(R.string.choose_again))
                                    choosePlayback(conflict, args.getBoolean("keepLocal"))
                                }
                                TOGGLE -> switching.withLock {
                                    if (repeating != null) { endRepeat(); player.play() }
                                    else if (player.playWhenReady) player.pause() else player.play()
                                }
                                SEEK -> switching.withLock {
                                    val chapter = activeBook?.chapters?.single { it.id == player.currentMediaItem?.mediaId }
                                        ?: error(getString(R.string.no_active_chapter))
                                    val position = args.getLong("positionMs")
                                    require(position in 0..chapter.durationMs) { getString(R.string.playback_range) }
                                    endRepeat()
                                    player.seekTo(position)
                                }
                                DELETE_BOOK -> switching.withLock { deleteBook(args) }
                                IMPORT_PACKAGE -> switching.withLock {
                                    val uri = Uri.parse(args.getString("uri") ?: error(getString(R.string.package_missing)))
                                    val expected = args.getString("expectedId")?.let { it to args.getInt("expectedVersion") }
                                    // A catalog import validates identity before mutation, so another book's queue can keep playing.
                                    if (expected == null || expected.first == activeBook?.id) stopAndFlush()
                                    else flush(capture())
                                    val book = library.importPackage(uri, expected)
                                    extras.putString("bookId", book.id)
                                }
                                SLEEP -> {
                                    val minutes = args.getInt("minutes", 0)
                                    require(minutes in -1..180) { getString(R.string.invalid_timer) }
                                    if (repeating != null) repeatChapterEndSleep = minutes == -1
                                    player.pauseAtEndOfMediaItems = minutes == -1 && repeating == null
                                    if (minutes > 0) sleepTimer.start(minutes * 60_000L) else sleepTimer.cancel()
                                    timerStoppedAt = null
                                    publish()
                                }
                                else -> error(getString(R.string.unknown_command))
                            }
                            result.set(SessionResult(SessionResult.RESULT_SUCCESS, extras))
                        } catch (e: Exception) {
                            if (customCommand.customAction != IMPORT_PACKAGE && customCommand.customAction != CHOOSE_PLAYBACK)
                                library.reportError(e.displayMessage(this@PlaybackService) ?: getString(R.string.playback_failed))
                            result.set(SessionResult(SessionError.ERROR_BAD_VALUE, Bundle().apply { putString("error", e.operationMessage(this@PlaybackService)) }))
                        }
                    }
                    return result
                }
            }).build()
        scope.launch {
            library.books.collect { books ->
                val current = activeBook
                val updated = books.find { it.id == current?.id }
                if (current != null && updated != null && current.title != updated.title) {
                    activeBook = updated
                    for (index in 0 until player.mediaItemCount) {
                        val item = player.getMediaItemAt(index)
                        player.replaceMediaItem(index, item.buildUpon().setMediaMetadata(item.mediaMetadata.buildUpon()
                            .setArtist(updated.title).setAlbumTitle(updated.title).build()).build())
                    }
                }
            }
        }
        scope.launch {
            while (true) {
                if (sleepTimer.consumeExpired()) stopForTimer()
                timerStoppedAt?.let { if (SystemClock.elapsedRealtime() - it > SHAKE_GRACE_MS) timerStoppedAt = null }
                listenForShake(sleepTimer.remainingMs() != null || timerStoppedAt != null)
                publish()
                if (player.isPlaying && SystemClock.elapsedRealtime() - lastSave >= 2_000) save()
                delay(250)
            }
        }
    }

    private fun createSessionPlayer() = object : ForwardingPlayer(player) {
        override fun getSeekBackIncrement() = settings.seekSeconds.value * 1000L
        override fun getSeekForwardIncrement() = settings.seekSeconds.value * 1000L
        override fun seekBack() {
            endRepeat()
            player.seekTo((player.currentPosition - seekBackIncrement).coerceAtLeast(0))
        }
        override fun seekForward() {
            endRepeat()
            // Rebuilding the queue leaves player.duration unset until preparation finishes.
            val end = activeBook?.chapters?.single { it.id == player.currentMediaItem?.mediaId }?.durationMs ?: return
            player.seekTo((player.currentPosition + seekForwardIncrement).coerceAtMost(end))
        }
    }

    private suspend fun choosePlayback(conflict: PositionConflict, keepLocal: Boolean) {
        val active = activeBook?.id == conflict.bookId && player.currentMediaItem != null
        // Drain the old queue before the choice. A subsequent open must not capture that queue again.
        if (active && !keepLocal) stopAndFlush() else flush(if (active) capture() else null)
        (application as BooksApplication).sync.choosePosition(conflict, keepLocal)
        if (active && !keepLocal) {
            val book = library.books.value.single { it.id == conflict.bookId }
            if (book.positionError == null) openBook(Bundle().apply {
                putString("bookId", book.id); putString("chapterId", book.chapterId)
                putLong("positionMs", book.positionMs); putBoolean("play", false)
            })
        }
    }

    private suspend fun openBook(args: Bundle) {
        val id = args.getString("bookId") ?: error(getString(R.string.book_id_missing))
        flush(capture())
        library.load()
        library.markOpened(id)
        val book = library.books.value.singleOrNull { it.id == id } ?: error(getString(R.string.book_missing, id))
        val uid = args.getString("segmentUid")
        if (uid != null) require(args.getInt("version") == book.packageVersion) { getString(R.string.sentence_changed) }
        val targetChapter = uid?.let { target -> book.chapters.single { chapter -> chapter.segments.any { it.uid == target } } }
        val target = targetChapter?.segments?.single { it.uid == uid }
        if (args.getBoolean("repeat")) require(target != null && target.endMs > target.startMs) { getString(R.string.sentence_no_audio) }
        if (!args.containsKey("chapterId") && target == null) require(book.positionError == null) { getString(book.positionError!!) }
        val chapterId = targetChapter?.id ?: args.getString("chapterId") ?: book.chapterId
        val index = book.chapters.indexOfFirst { it.id == chapterId }
        require(index >= 0) { getString(R.string.chapter_id_unknown, chapterId) }
        if (book.chapters[index].audio == null) {
            stopAndFlush()
            activeBook = book
            readingChapterId = chapterId
            publish()
            return
        }
        val queue = audioChapterRun(book.chapters, chapterId)
        val position = target?.startMs ?: if (args.containsKey("positionMs")) args.getLong("positionMs")
            else if (args.containsKey("chapterId")) 0L else book.positionMs
        require(position in 0..book.chapters[index].durationMs) { getString(R.string.playback_outside) }
        withContext(Dispatchers.IO) {
            queue.forEach { require(library.audioFile(book, it).isFile) { getString(R.string.chapter_file_missing, it.title) } }
        }
        if (activeBook?.id == book.id && activeBook?.packageVersion == book.packageVersion && readingChapterId == null && !args.containsKey("chapterId") && target == null && player.playbackState != Player.STATE_ENDED && player.playerError == null) {
            endRepeat()
            player.play()
            return
        }
        // Stop position events from being attributed to the new book while swapping queues.
        save()
        loading = true
        try {
            player.pause()
            player.pauseAtEndOfMediaItems = false
            activeBook = book
            readingChapterId = null
            repeating = target?.takeIf { args.getBoolean("repeat") }
            repeatChapterEndSleep = false
            val repeat = repeating
            if (repeat != null) {
                val item = mediaItem(book, book.chapters[index]).buildUpon().setClippingConfiguration(
                    MediaItem.ClippingConfiguration.Builder().setStartPositionMs(repeat.startMs)
                        .setEndPositionMs(repeat.endMs).build()).build()
                player.setMediaItems(listOf(item), 0, 0)
            } else player.setMediaItems(queue.map { mediaItem(book, it) }, queue.indexOfFirst { it.id == chapterId }, position)
            player.repeatMode = if (repeat != null) Player.REPEAT_MODE_ONE else Player.REPEAT_MODE_OFF
            player.setPlaybackSpeed(book.speed)
            player.prepare()
            if (args.getBoolean("play", true)) player.play()
        } finally { loading = false }
        save()
        publish()
    }

    private fun stopForTimer() {
        player.pause()
        save()
        timerStoppedAt = SystemClock.elapsedRealtime()
        graceLock.acquire(SHAKE_GRACE_MS)  // Keep the shake listener alive with the screen off.
    }

    private fun listenForShake(on: Boolean) {
        if (on == shakeListening) return
        val sensors = getSystemService(SensorManager::class.java)
        if (on) sensors.registerListener(shakeListener, sensors.getDefaultSensor(Sensor.TYPE_ACCELEROMETER) ?: return, SensorManager.SENSOR_DELAY_UI)
        else sensors.unregisterListener(shakeListener)
        shakeListening = on
    }

    /** Shaking while the minutes timer runs, or shortly after it stopped playback, restarts it at full length. */
    private fun extendSleep() {
        val length = sleepTimer.lastDurationMs() ?: return
        if (sleepTimer.remainingMs() == null && timerStoppedAt == null) return
        sleepTimer.start(length)
        if (timerStoppedAt != null) { timerStoppedAt = null; player.play() }
        graceLock.release()
        getSystemService(VibratorManager::class.java).defaultVibrator
            .vibrate(VibrationEffect.createOneShot(120, VibrationEffect.DEFAULT_AMPLITUDE))
        publish()
    }

    private fun mediaItem(book: Book, chapter: Chapter): MediaItem =
        MediaItem.Builder().setMediaId(chapter.id).setUri(library.audioFile(book, chapter).toURI().toString())
            .setMediaMetadata(MediaMetadata.Builder().setTitle(chapter.title).setArtist(book.title)
                .setAlbumTitle(book.title).build()).build()

    /** Clip-relative player time must never leak into saved positions or the transcript. */
    private fun endRepeat() {
        val repeat = repeating ?: return
        val book = activeBook!!
        val index = book.chapters.indexOfFirst { it.id == player.currentMediaItem!!.mediaId }
        val position = (repeat.startMs + player.currentPosition).coerceAtMost(repeat.endMs)
        val playing = player.playWhenReady
        loading = true
        try {
            repeating = null
            player.repeatMode = Player.REPEAT_MODE_OFF
            val queue = audioChapterRun(book.chapters, book.chapters[index].id)
            player.setMediaItems(queue.map { mediaItem(book, it) }, queue.indexOfFirst { it.id == book.chapters[index].id }, position)
            player.pauseAtEndOfMediaItems = repeatChapterEndSleep
            player.prepare()
            player.playWhenReady = playing
        } finally { loading = false }
        save()
        publish()
    }

    private suspend fun stopAndFlush() {
        player.pause()
        val position = capture()
        loading = true
        try {
            flush(position)
            activeBook = null
            readingChapterId = null
            repeating = null
            player.repeatMode = Player.REPEAT_MODE_OFF
            player.stop()
            player.clearMediaItems()
            player.pauseAtEndOfMediaItems = false
        } finally { loading = false }
        publish()
    }

    private suspend fun deleteBook(args: Bundle) {
        val id = args.getString("bookId") ?: error(getString(R.string.delete_id_missing))
        library.load()
        require(library.books.value.any { it.id == id }) { getString(R.string.delete_book_missing) }
        if (activeBook?.id == id) stopAndFlush() else flush(null)
        library.deleteBook(id)
    }

    /** Wait until every queued position write, plus [position], has been committed. */
    private suspend fun flush(position: SavedPosition?) {
        val done = CompletableDeferred<Unit>()
        writes.send(Write(position, done))
        done.await()
    }

    private fun capture(): SavedPosition? {
        if (loading) return null
        val book = activeBook ?: return null
        val chapter = book.chapters.singleOrNull { it.id == player.currentMediaItem?.mediaId } ?: return null
        // The media clock can briefly pass the clip end before its loop transition is published.
        // Keep both display and saved anchors inside this sentence's [start, end) interval.
        val position = repeating?.let { repeat ->
            repeat.startMs + player.currentPosition.coerceIn(0, repeat.endMs - repeat.startMs - 1)
        } ?: player.currentPosition
        return SavedPosition(book.id, chapter.id, position.coerceIn(0, chapter.durationMs), player.playbackParameters.speed, book.packageVersion)
    }
    private fun save() {
        capture()?.let { writes.trySend(Write(it)) }
        lastSave = SystemClock.elapsedRealtime()
    }
    private fun publish() {
        val position = capture()
        if (position == null) {
            PlaybackState.mutable.value = PlaybackSnapshot(bookId = activeBook?.id,
                sleepRemainingMs = sleepTimer.remainingMs(), readingChapterId = readingChapterId)
            return
        }
        val chapter = activeBook!!.chapters.single { it.id == position.chapterId }
        val nextReading = if (player.playbackState == Player.STATE_ENDED)
            activeBook!!.chapters.getOrNull(activeBook!!.chapters.indexOf(chapter) + 1)?.takeIf { it.audio == null }?.id else null
        PlaybackState.mutable.value = PlaybackSnapshot(position.bookId, position.chapterId, position.positionMs,
            chapter.durationMs, player.isPlaying, position.speed,
            sleepTimer.remainingMs(), if (repeating != null) repeatChapterEndSleep else player.pauseAtEndOfMediaItems, repeating?.uid,
            nextReading)
    }

    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo) = session
    override fun onTaskRemoved(rootIntent: Intent?) { save(); super.onTaskRemoved(rootIntent) }
    override fun onDestroy() {
        save()
        listenForShake(false)
        graceLock.release()
        scope.cancel()
        writes.close() // Let queued writes drain even after the service is released.
        session?.release()
        player.release()
        PlaybackState.mutable.value = PlaybackSnapshot()
        super.onDestroy()
    }

    companion object {
        const val CLOSE_BOOK = "com.audiobookmaker.CLOSE_BOOK"
        const val OPEN_BOOK = "com.audiobookmaker.OPEN_BOOK"
        const val CHOOSE_PLAYBACK = "com.audiobookmaker.CHOOSE_PLAYBACK"
        const val TOGGLE = "com.audiobookmaker.TOGGLE"
        const val SEEK = "com.audiobookmaker.SEEK"
        const val SLEEP = "com.audiobookmaker.SLEEP"
        /** How long after the timer stops a shake still resumes playback. */
        const val SHAKE_GRACE_MS = 60_000L
        const val DELETE_BOOK = "com.audiobookmaker.DELETE_BOOK"
        const val IMPORT_PACKAGE = "com.audiobookmaker.IMPORT_PACKAGE"
    }
}
