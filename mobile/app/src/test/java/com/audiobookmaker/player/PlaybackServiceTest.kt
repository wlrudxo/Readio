package com.audiobookmaker.player

import android.net.Uri
import android.os.Bundle
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackParameters
import androidx.media3.common.Player
import androidx.media3.common.Timeline
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.MaskingMediaSource
import androidx.media3.exoplayer.source.ProgressiveMediaSource
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File
import java.lang.reflect.InvocationTargetException
import java.lang.reflect.Proxy
import kotlin.coroutines.Continuation
import kotlin.coroutines.intrinsics.suspendCoroutineUninterceptedOrReturn

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36], application = BooksApplication::class)
@androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)
class PlaybackServiceTest {
    @get:Rule val folder = TemporaryFolder()
    private lateinit var service: PlaybackService
    private lateinit var fake: FakePlayer
    private lateinit var controls: Player
    private val segment = PackageSegment("sentence", 1, 20_000, 25_000, "합성 문장", SegmentSource("c.xhtml", 0, 0, 5))
    private val chapter = Chapter("chapter", "합성 챕터", ChapterAudio("c.opus", "unused.srt", 40_000), listOf(segment))
    private val book = Book("synthetic", "합성 책", listOf(chapter), chapter.id, 0, 1.25f, 0, emptyList(), 3, null, null)

    @Before fun setup() {
        // Attach a sandbox Application, but never start the real player, writer, session, or polling jobs.
        service = Robolectric.buildService(PlaybackService::class.java).get()
        fake = FakePlayer(MediaItem.Builder().setMediaId(chapter.id).build())
        field("player").set(service, fake.player)
        field("activeBook").set(service, book)
        field("sleepTimer").set(service, SleepTimer(service))
        controls = call("createSessionPlayer") as Player
        PlaybackState.mutable.value = PlaybackSnapshot()
    }

    @Test fun `forward after repeat release seeks while the new timeline duration is unknown`() {
        repeatAt(500)
        controls.seekForward()
        assertNull(field("repeating").get(service))
        assertEquals(C.TIME_UNSET, fake.duration)
        assertEquals(35_500L, fake.position)
        event()
        assertEquals(35_500L, PlaybackState.snapshot.value.positionMs)
        assertEquals(SavedPosition(book.id, chapter.id, 35_500, 1.25f, 3), positions().last())
    }

    @Test fun `media3 starts an unprepared file with an unknown duration`() {
        val item = MediaItem.fromUri("file:///synthetic-never-opened.opus")
        val source = ProgressiveMediaSource.Factory(DefaultDataSource.Factory(service)).createMediaSource(item)
        val timeline = MaskingMediaSource(source, true).timeline
        assertEquals(C.TIME_UNSET, timeline.getWindow(0, Timeline.Window()).durationMs)
    }

    @Test fun `forward during chapter preparation uses the registered chapter duration`() {
        fake.position = 4_000
        fake.duration = C.TIME_UNSET
        controls.seekForward()
        assertEquals(19_000L, fake.position)
        // A later duration callback cannot undo the seek.
        fake.duration = chapter.durationMs
        event()
        assertEquals(19_000L, positions().single().positionMs)
    }

    @Test fun `forward stays within the chapter and preserves paused state`() {
        fake.position = 38_000
        fake.playing = false
        controls.seekForward()
        assertEquals(chapter.durationMs, fake.position)
        assertFalse(fake.playing)
    }

    @Test fun `backward exits clipping with absolute positions and preserves chapter end sleep`() {
        repeatAt(500)
        field("repeatChapterEndSleep").set(service, true)
        controls.seekBack()
        assertEquals(5_500L, fake.position)
        assertTrue(fake.pauseAtEnd)
        assertEquals(Player.REPEAT_MODE_OFF, fake.repeat)
        assertTrue(fake.playing)
        event()
        assertEquals(5_500L, positions().last().positionMs)
        assertNull(PlaybackState.snapshot.value.repeatingUid)
    }

    @Test fun `stop waits for the captured absolute position then ignores late position events`() = runBlocking {
        repeatAt(700)
        val stopping = launch(start = CoroutineStart.UNDISPATCHED) { suspendCall("stopAndFlush") }
        assertFalse(stopping.isCompleted)
        val write = writes().tryReceive().getOrThrow()
        assertEquals(SavedPosition(book.id, chapter.id, 20_700, 1.25f, 3), writeField(write, "position"))
        event() // A queued old-player event during the flush must not enqueue another position.
        assertTrue(writes().tryReceive().isFailure)
        completion(write).complete(Unit)
        stopping.join()
        assertNull(field("activeBook").get(service))
        assertNull(fake.item)
        event()
        assertTrue(writes().tryReceive().isFailure)
        assertNull(PlaybackState.snapshot.value.bookId)
        assertFalse(PlaybackState.snapshot.value.isPlaying)
    }

    @Test fun `failed flush preserves the book queue and repeat position for a retry`() = runBlocking {
        repeatAt(700)
        var failure: Throwable? = null
        val stopping = launch(start = CoroutineStart.UNDISPATCHED) {
            try { suspendCall("stopAndFlush") } catch (error: IllegalStateException) { failure = error }
        }
        val write = writes().tryReceive().getOrThrow()
        completion(write).completeExceptionally(IllegalStateException("synthetic save failure"))
        stopping.join()
        assertEquals("synthetic save failure", failure?.message)
        assertEquals(book, field("activeBook").get(service))
        assertEquals(segment, field("repeating").get(service))
        assertFalse(fake.playing)
        assertEquals(20_700L, (call("capture") as SavedPosition).positionMs)
        val retry = launch(start = CoroutineStart.UNDISPATCHED) { suspendCall("stopAndFlush") }
        completion(writes().tryReceive().getOrThrow()).complete(Unit)
        retry.join()
        event()
        assertNull(PlaybackState.snapshot.value.bookId)
        assertFalse(PlaybackState.snapshot.value.isPlaying)
        assertTrue(writes().tryReceive().isFailure)
    }

    @Test fun `book and chapter switches keep position writes attached to their own queue`() = runBlocking {
        val library = (service.application as BooksApplication).library
        // Keep native SQLite's fixture path below Windows' path limit, independent of test names.
        LibraryRepository::class.java.getDeclaredField("root").apply { isAccessible = true }
            .set(library, File(folder.root, "books"))
        // The checked-in asset is a generated package with synthetic sentences and silent audio.
        val target = library.importPackage(Uri.fromFile(File("src/androidTest/assets/readio-v2.abk")))
        val oldChapter = chapter.copy(id = target.chapters.first().id)
        val oldBook = book.copy(chapters = listOf(oldChapter), chapterId = oldChapter.id)
        field("activeBook").set(service, oldBook)
        fake.item = MediaItem.Builder().setMediaId(oldChapter.id).build()
        fake.position = 800
        val saved = mutableListOf<SavedPosition>()
        val writer = launch(start = CoroutineStart.UNDISPATCHED) {
            for (write in writes()) {
                (writeField(write, "position") as SavedPosition?)?.let(saved::add)
                @Suppress("UNCHECKED_CAST")
                (writeField(write, "done") as CompletableDeferred<Unit>?)?.complete(Unit)
            }
        }
        try {
            suspendCall("openBook", Bundle().apply {
                putString("bookId", target.id); putString("chapterId", target.chapters.last().id)
                putLong("positionMs", 100); putBoolean("play", false)
            })
            event()
            yield()
            assertEquals(target.id, PlaybackState.snapshot.value.bookId)
            assertEquals(target.chapters.last().id, PlaybackState.snapshot.value.chapterId)
            assertEquals(100L, PlaybackState.snapshot.value.positionMs)
            assertEquals(SavedPosition(oldBook.id, oldChapter.id, 800, 1.25f, 3), saved.first())
            assertTrue(saved.filter { it.bookId == target.id }.all {
                it.chapterId == target.chapters.last().id && it.positionMs == 100L && it.packageVersion == target.packageVersion
            })
            suspendCall("openBook", Bundle().apply {
                putString("bookId", target.id); putString("chapterId", target.chapters.first().id)
                putLong("positionMs", 200); putBoolean("play", false)
            })
            event()
            yield()
            assertEquals(target.chapters.first().id, saved.last().chapterId)
            assertEquals(200L, saved.last().positionMs)
            assertFalse(fake.playing)
        } finally { writer.cancelAndJoin(); library.close() }
    }

    @Test fun `playback choice drains old saves and reopens only the chosen sentence paused`() = runBlocking {
        val library = (service.application as BooksApplication).library
        LibraryRepository::class.java.getDeclaredField("root").apply { isAccessible = true }.set(library, folder.root)
        val audio = library.importPackage(Uri.fromFile(File("src/androidTest/assets/readio-v2.abk")))
        val first = audio.chapters.first()
        val last = audio.chapters.last()
        field("activeBook").set(service, audio)
        fake.item = MediaItem.Builder().setMediaId(first.id).build()
        fake.position = 100
        library.savePosition(SavedPosition(audio.id, first.id, 100, 1f, audio.packageVersion))
        val remote = ListeningRecord(audio.id, "playback", "position",
            JSONObject().put("segment_uid", last.segments.first().uid).put("offset_ms", 200),
            nowStamp(library.syncedRecords().single().updatedAt), false)
        val conflict = library.mergeRecords(listOf(remote)).single()
        val writer = launch(start = CoroutineStart.UNDISPATCHED) {
            for (write in writes()) {
                (writeField(write, "position") as SavedPosition?)?.let { library.savePosition(it) }
                @Suppress("UNCHECKED_CAST")
                (writeField(write, "done") as CompletableDeferred<Unit>?)?.complete(Unit)
            }
        }
        try {
            fake.position = 500
            event()
            suspendCall("choosePlayback", conflict, false)
            suspendCall("flush", call("capture")!!)
            assertFalse(fake.playing)
            assertEquals(last.id, fake.item!!.mediaId)
            assertEquals(200L, fake.position)
            assertEquals(last.id, library.books.value.single().chapterId)
            assertTrue(library.syncedRecords().single().updatedAt > conflict.record.updatedAt)
            val next = remote.copy(value = JSONObject().put("segment_uid", first.segments.first().uid).put("offset_ms", 0),
                updatedAt = nowStamp(library.syncedRecords().single().updatedAt))
            fake.position = 700
            suspendCall("choosePlayback", library.mergeRecords(listOf(next)).single(), true)
            library.close()
            library.load()
            assertEquals(700L, library.books.value.single().positionMs)
            assertTrue(library.syncedRecords().single().updatedAt > next.updatedAt)
        } finally { writer.cancelAndJoin(); library.close() }
    }

    private fun repeatAt(position: Long) {
        field("repeating").set(service, segment)
        fake.position = position
        fake.duration = segment.endMs - segment.startMs
        fake.repeat = Player.REPEAT_MODE_ONE
    }

    @Test fun `repeat clock at or beyond clip end cannot display or save the following sentence`() {
        val next = segment.copy(uid = "next-sentence", number = 2, startMs = segment.endMs, endMs = 30_000)
        val adjacent = chapter.copy(segments = listOf(segment, next))
        field("activeBook").set(service, book.copy(chapters = listOf(adjacent)))
        for (relative in listOf(5_000L, 5_038L)) {
            repeatAt(relative)
            event()
            val position = positions().single()
            assertEquals(segment.endMs - 1, PlaybackState.snapshot.value.positionMs)
            assertEquals(segment.endMs - 1, position.positionMs)
            assertEquals(segment.uid, anchorAt(adjacent, position.positionMs).uid)
        }
        fake.position = 0 // The next loop must still return to the actual start, not stick at the cap.
        event()
        assertEquals(segment.startMs, PlaybackState.snapshot.value.positionMs)
        assertEquals(segment.startMs, positions().single().positionMs)
    }

    // Match the service's onEvents projection and capture, without an ExoPlayer or media thread.
    private fun event() { call("publish"); call("save") }
    private fun field(name: String) = PlaybackService::class.java.getDeclaredField(name).apply { isAccessible = true }
    private fun call(name: String): Any? = PlaybackService::class.java.getDeclaredMethod(name).apply { isAccessible = true }.invoke(service)
    @Suppress("UNCHECKED_CAST")
    private fun writes() = field("writes").get(service) as Channel<Any>
    private fun writeField(write: Any, name: String) = write.javaClass.getDeclaredField(name).apply { isAccessible = true }.get(write)
    @Suppress("UNCHECKED_CAST")
    private fun completion(write: Any) = writeField(write, "done") as CompletableDeferred<Unit>
    private fun positions() = buildList {
        while (true) {
            val write = writes().tryReceive().getOrNull() ?: break
            add(writeField(write, "position") as SavedPosition)
        }
    }
    private suspend fun suspendCall(name: String, vararg args: Any): Unit = suspendCoroutineUninterceptedOrReturn { continuation ->
        try {
            val types = args.map { if (it is Boolean) Boolean::class.javaPrimitiveType!! else it.javaClass } + Continuation::class.java
            PlaybackService::class.java.getDeclaredMethod(name, *types.toTypedArray())
                .apply { isAccessible = true }.invoke(service, *args, continuation)
        } catch (error: InvocationTargetException) { throw error.targetException }
    }

    private class FakePlayer(var item: MediaItem?) {
        var position = 0L
        var duration = 40_000L
        var playing = true
        var repeat = Player.REPEAT_MODE_OFF
        var pauseAtEnd = false
        var parameters = PlaybackParameters(1.25f)
        val player = Proxy.newProxyInstance(ExoPlayer::class.java.classLoader, arrayOf(ExoPlayer::class.java)) { _, method, args ->
            when (method.name) {
                "getCurrentMediaItem" -> item
                "getCurrentPosition" -> position
                "getDuration" -> duration
                "getPlayWhenReady", "isPlaying" -> playing
                "setPlayWhenReady" -> { playing = args!![0] as Boolean; null }
                "getPlaybackParameters" -> parameters
                "getPlaybackState" -> Player.STATE_READY
                "getPlayerError" -> null
                "setPlaybackSpeed" -> { parameters = PlaybackParameters(args!![0] as Float); null }
                "getPauseAtEndOfMediaItems" -> pauseAtEnd
                "setPauseAtEndOfMediaItems" -> { pauseAtEnd = args!![0] as Boolean; null }
                "setRepeatMode" -> { repeat = args!![0] as Int; null }
                "setMediaItems" -> {
                    @Suppress("UNCHECKED_CAST") val items = args!![0] as List<MediaItem>
                    item = items[args[1] as Int]
                    position = args[2] as Long
                    duration = C.TIME_UNSET // Media3's unprepared placeholder timeline.
                    null
                }
                "seekTo" -> { position = args!!.last() as Long; null }
                "pause" -> { playing = false; null }
                "play" -> { playing = true; null }
                "prepare", "stop" -> null
                "clearMediaItems" -> { item = null; position = 0; null }
                else -> error("Unexpected fake player call: ${method.name}")
            }
        } as ExoPlayer
    }
}
