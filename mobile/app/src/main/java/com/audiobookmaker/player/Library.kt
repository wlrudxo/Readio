package com.audiobookmaker.player

import android.app.Application
import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.net.Uri
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.time.Instant
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.util.UUID

data class Bookmark(val id: String, val chapterId: String, val positionMs: Long, val label: String,
    val createdAt: Long, val anchor: SentenceAnchor, val resolved: Boolean = true)
enum class ScrapCategory(@androidx.annotation.StringRes val label: Int) { UNKNOWN(R.string.clip_unknown), AUDIO_ISSUE(R.string.clip_audio) }
data class Scrap(val id: String, val segmentUid: String, val text: String, val chapterTitle: String,
    val category: ScrapCategory, val note: String, val createdAt: Long, val position: ResolvedPosition?)
data class Book(val id: String, val title: String, val chapters: List<Chapter>, val chapterId: String,
    val positionMs: Long, val speed: Float, val lastPlayed: Long, val bookmarks: List<Bookmark>,
    val packageVersion: Int, val cover: String?, val anchor: SentenceAnchor?, @androidx.annotation.StringRes val positionError: Int? = null,
    val opened: Boolean = false, val scraps: List<Scrap> = emptyList(), val readingUid: String? = null,
    val lastOpened: Long = 0, val description: String? = null, val notesFile: String? = null) {
    val hasAudio: Boolean get() = chapters.any { it.audio != null }
    val characterCount: Int get() = chapters.sumOf { it.characterCount }
    val readingChapterId: String? get() = if (readingUid == null) chapters.first().id
        else chapters.find { chapter -> chapter.segments.any { it.uid == readingUid } }?.id
    val durationMs: Long get() = chapters.sumOf { it.durationMs }
    val progress: Float get() {
        if (!hasAudio) return readingFraction(readingUid)
        val index = chapters.indexOfFirst { it.id == chapterId }
        if (positionError != null || index < 0 || durationMs == 0L) return 0f
        return ((chapters.take(index).sumOf { it.durationMs } + positionMs).toDouble() / durationMs).toFloat().coerceIn(0f, 1f)
    }
}
/** Share of the book's characters before sentence [uid]; 0 when it is not in this version. */
fun Book.readingFraction(uid: String?): Float {
    val segments = chapters.flatMap { it.segments }
    val index = segments.indexOfFirst { it.uid == uid }
    val total = characterCount
    return if (index < 0 || total == 0) 0f else
        segments.take(index).sumOf { it.text.codePointCount(0, it.text.length) }.toFloat() / total
}
data class SavedPosition(val bookId: String, val chapterId: String, val positionMs: Long, val speed: Float, val packageVersion: Int)
enum class LibraryLoadState { LOADING, READY, FAILED }

/** One stored listening record, identical to the desktop `listening_records` row and sync file entry. */
data class ListeningRecord(val bookId: String, val kind: String, val recordId: String, val value: JSONObject,
    val updatedAt: String, val deleted: Boolean)
/** Another device's newer position that points at a different sentence than this phone's. */
data class PositionConflict(val bookId: String, val here: String, val there: String, val record: ListeningRecord)

/** Shared with Studio, packages on other PCs, and other devices; everything else stays on this phone. */
val SYNCED_KINDS = listOf("playback", "reading", "bookmark", "scrap")
private const val DEVICE_KIND = "device"

private val stampFormat = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss.SSSSSS'+00:00'").withZone(ZoneOffset.UTC)
/** UTC with microseconds so string order equals time order on every device. */
internal fun nowStamp(after: String? = null): String {
    val now = stampFormat.format(Instant.now())
    return if (after == null || now > after) now else stampFormat.format(Instant.parse(after).plusNanos(1000))
}
private fun isoMillis(value: String) = Instant.parse(value.replace("+00:00", "Z")).toEpochMilli()
private fun isoString(millis: Long) = DateTimeFormatter.ISO_INSTANT.format(Instant.ofEpochMilli(millis))

class BooksApplication : Application() {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    val library by lazy { LibraryRepository(this) }
    val playerSettings by lazy { PlayerSettings(this) }
    val googleDrive by lazy { if (BuildConfig.DRIVE_ENABLED) GoogleDriveAccount(this) else null }
    val sync by lazy { googleDrive?.let { ListeningSync.googleDrive(this, library, it) }
        ?: ListeningSync(resources, library, getSharedPreferences("listening_sync", MODE_PRIVATE), DisabledDrive) }
    val cloud by lazy { CloudLibrary(this, library, googleDrive?.let { GoogleDriveLibrarySource(it) } ?: DisabledDrive) }
}

/** Package registrations and listening records in one local DB. */
class LibraryRepository(private val context: Context, private val root: File = File(context.filesDir, "readio")) {
    internal val packageOperations = Mutex()
    private val mutex = Mutex()
    private var database: SQLiteDatabase? = null
    private val contents = mutableMapOf<String, PackageContent>()
    private val installedBytes = mutableMapOf<String, Long>()
    /** The last parsed reader.json; page turns load neighbouring chapters of the same book. */
    private var readerCache: Triple<String, Int, JSONObject>? = null
    private val illustrationCache = mutableMapOf<Pair<String, Int>, List<ScriptIllustration>>()
    private val mutableBooks = MutableStateFlow<List<Book>>(emptyList())
    val books = mutableBooks.asStateFlow()
    private val mutableLoadState = MutableStateFlow(LibraryLoadState.LOADING)
    val loadState = mutableLoadState.asStateFlow()
    private val mutableError = MutableStateFlow<String?>(null)
    val error = mutableError.asStateFlow()

    suspend fun load() = withContext(Dispatchers.IO) { mutex.withLock { loadLocked() } }
    private fun loadLocked() {
        if (database != null) return
        mutableLoadState.value = LibraryLoadState.LOADING
        try {
            openLibrary()
            mutableLoadState.value = LibraryLoadState.READY
        } catch (error: Exception) {
            mutableLoadState.value = LibraryLoadState.FAILED
            throw error
        }
    }
    private fun openLibrary() {
        root.mkdirs()
        val db = SQLiteDatabase.openOrCreateDatabase(File(root, "library.sqlite3"), null)
        try {
            require(db.version in setOf(0, 4)) { context.getString(R.string.db_version) }
            if (db.version == 0) {
                db.execSQL("CREATE TABLE packages (id TEXT PRIMARY KEY, version INTEGER NOT NULL, digest TEXT NOT NULL)")
                db.execSQL("""CREATE TABLE listening_records (book_id TEXT NOT NULL, kind TEXT NOT NULL, record_id TEXT NOT NULL,
                    value TEXT NOT NULL, updated_at TEXT NOT NULL, deleted INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (book_id, kind, record_id))""")
            }
            // Package JSON can exceed CursorWindow's row limit, so its authoritative copy is the extracted manifest.
            db.rawQuery("SELECT id, version FROM packages", null).use { rows ->
                while (rows.moveToNext()) {
                    val id = rows.getString(0)
                    val version = rows.getInt(1)
                    val manifest = packageFile(versionDir(id, version), "manifest.json")
                    check(manifest.isFile) { context.getString(R.string.manifest_missing, id, version) }
                    val item = decodePackage(JSONObject(manifest.readText(Charsets.UTF_8)))
                    check(item.id == id && item.version == version) { context.getString(R.string.manifest_mismatch, id, version) }
                    contents[id] = item
                }
            }
            db.version = 4
            database = db
            val byBook = records().groupBy { it.bookId }
            mutableBooks.value = contents.values.map { projectBook(it, byBook[it.id].orEmpty()) }
        } catch (error: Exception) { database = null; contents.clear(); db.close(); throw error }
    }

    fun close() {
        database?.close()
        database = null
        contents.clear()
        installedBytes.clear()
        readerCache = null
        illustrationCache.clear()
        mutableLoadState.value = LibraryLoadState.LOADING
    }
    fun reportError(message: String?) { mutableError.value = message }
    private fun versionDir(id: String, version: Int) = packageFile(root, "packages/$id/$version")
    fun audioFile(book: Book, chapter: Chapter): File = packageFile(versionDir(book.id, book.packageVersion), requireNotNull(chapter.audio).file)
    fun coverFile(book: Book): File = book.cover?.let { packageFile(versionDir(book.id, book.packageVersion), it) }
        ?: File(root, "no-cover")

    suspend fun scriptCues(bookId: String, chapterId: String): List<ScriptCue> = withContext(Dispatchers.IO) {
        mutex.withLock {
            loadLocked()
            val content = contents.getValue(bookId)
            val chapter = content.chapters.single { it.id == chapterId }
            val reader = JSONObject(packageFile(versionDir(bookId, content.version), "reader.json").readText(Charsets.UTF_8))
            chapterScriptCues(chapter, reader)
        }
    }

    internal suspend fun chapterScript(bookId: String, chapterId: String, illustrations: Boolean): ChapterScript = withContext(Dispatchers.IO) {
        mutex.withLock {
            loadLocked()
            val content = contents.getValue(bookId)
            val chapter = content.chapters.single { it.id == chapterId }
            val dir = versionDir(bookId, content.version)
            chapterScript(chapter, readerJson(bookId, content.version), illustrations, size = { imageSize(packageFile(dir, it)) })
        }
    }

    private fun readerJson(id: String, version: Int): JSONObject =
        readerCache?.takeIf { it.first == id && it.second == version }?.third
            ?: JSONObject(packageFile(versionDir(id, version), "reader.json").readText(Charsets.UTF_8))
                .also { readerCache = Triple(id, version, it) }

    /** Page-mode content: the chapter script plus its sentences grouped into source paragraphs. */
    internal suspend fun readerChapter(bookId: String, chapterId: String, illustrations: Boolean): ReaderChapter = withContext(Dispatchers.IO) {
        mutex.withLock {
            loadLocked()
            val content = contents.getValue(bookId)
            val chapter = content.chapters.single { it.id == chapterId }
            val dir = versionDir(bookId, content.version)
            val reader = readerJson(bookId, content.version)
            val blocks = chapterRubyBlocks(chapter, reader)
            val script = chapterScript(chapter, reader, illustrations, { imageSize(packageFile(dir, it)) }, chapterScriptCues(chapter, blocks))
            ReaderChapter(script, readerBlocks(chapter, script, blocks))
        }
    }

    /** Every illustration of the book in reading order, for the full-screen gallery. */
    internal suspend fun bookIllustrations(bookId: String): List<ScriptIllustration> = withContext(Dispatchers.IO) {
        mutex.withLock {
            loadLocked()
            val content = contents.getValue(bookId)
            illustrationCache.getOrPut(bookId to content.version) {
                val dir = versionDir(bookId, content.version)
                bookIllustrations(readerJson(bookId, content.version)) { imageSize(packageFile(dir, it)) }
            }
        }
    }

    fun packageAsset(book: Book, relative: String): File = packageFile(versionDir(book.id, book.packageVersion), relative)

    /** Complete extraction and validation precede any book/version mutation. */
    suspend fun importPackage(uri: Uri, expected: Pair<String, Int>? = null, onProgress: (String) -> Unit = {}): Book = withContext(Dispatchers.IO) {
        load()
        val staging = File(root, "import-${UUID.randomUUID()}")
        check(staging.mkdirs()) { context.getString(R.string.staging_failed) }
        try {
            val input = context.contentResolver.openInputStream(uri) ?: error(context.getString(R.string.package_open_failed))
            extractPackage(input, staging) { onProgress(context.getString(R.string.import_progress, it)) }
            val incoming = validatePackage(staging)
            require(expected == null || expected == (incoming.id to incoming.version)) { context.getString(R.string.catalog_mismatch) }
            val digest = packageDigest(staging)
            mutex.withLock {
                val old = contents[incoming.id]
                if (old != null) {
                    require(incoming.version >= old.version) { context.getString(R.string.package_downgrade) }
                    if (incoming.version == old.version) {
                        val existingDigest = database!!.rawQuery("SELECT digest FROM packages WHERE id=?", arrayOf(incoming.id)).use { it.moveToFirst(); it.getString(0) }
                        require(existingDigest == digest) { context.getString(R.string.package_conflict) }
                        return@withLock mutableBooks.value.single { it.id == incoming.id }
                    }
                    require(incoming.chapters.filter { it.audio != null }.map { it.id }
                        .containsAll(old.chapters.filter { it.audio != null }.map { it.id })) { context.getString(R.string.missing_audio_update) }
                }
                val destination = versionDir(incoming.id, incoming.version)
                var moved = false
                if (destination.exists()) {
                    // Recovery of a crash between the directory rename and DB commit.
                    require(packageDigest(destination) == digest) { context.getString(R.string.unregistered_conflict) }
                } else {
                    destination.parentFile!!.mkdirs()
                    check(staging.renameTo(destination)) { context.getString(R.string.package_save_failed) }
                    moved = true
                }
                try {
                    check(database!!.insertWithOnConflict("packages", null, ContentValues().apply {
                        put("id", incoming.id); put("version", incoming.version); put("digest", digest)
                    }, SQLiteDatabase.CONFLICT_REPLACE) != -1L)
                } catch (error: Exception) { if (moved) destination.deleteRecursively(); throw error }
                contents[incoming.id] = incoming
                installedBytes.remove(incoming.id)
                refreshBook(incoming)
                // The service has released the old queue and the new version is committed.
                destination.parentFile!!.listFiles()?.filter { it.isDirectory && it != destination }?.forEach {
                    if (!it.deleteRecursively()) android.util.Log.w("Readio", "이전 패키지 파일 삭제 실패: $it")
                }
                mutableBooks.value.single { it.id == incoming.id }
            }
        } finally { staging.deleteRecursively() }
    }

    private fun putRecord(db: SQLiteDatabase, bookId: String, kind: String, recordId: String, value: JSONObject,
        stamp: String = nowStamp(), deleted: Boolean = false) {
        check(db.insertWithOnConflict("listening_records", null, ContentValues().apply {
            put("book_id", bookId); put("kind", kind); put("record_id", recordId)
            put("value", value.toString()); put("updated_at", stamp); put("deleted", if (deleted) 1 else 0)
        }, SQLiteDatabase.CONFLICT_REPLACE) != -1L) { context.getString(R.string.record_save_failed) }
    }

    private fun records(bookId: String? = null): List<ListeningRecord> {
        val filter = if (bookId == null) "book_id IN (SELECT id FROM packages)" else "book_id=?"
        return database!!.rawQuery("SELECT book_id, kind, record_id, value, updated_at FROM listening_records WHERE $filter AND deleted=0",
            bookId?.let { arrayOf(it) }).use { rows ->
            generateSequence { if (rows.moveToNext()) ListeningRecord(rows.getString(0), rows.getString(1), rows.getString(2),
                JSONObject(rows.getString(3)), rows.getString(4), false) else null }.toList()
        }
    }

    private fun refreshBook(content: PackageContent) {
        val book = projectBook(content, records(content.id))
        val updated = mutableBooks.value.toMutableList()
        val index = updated.indexOfFirst { it.id == book.id }
        if (index < 0) updated.add(book) else updated[index] = book
        mutableBooks.value = updated
    }

    private fun projectBook(content: PackageContent, records: List<ListeningRecord>): Book {
        fun of(kind: String) = records.filter { it.kind == kind }
        val device = of(DEVICE_KIND).singleOrNull()?.value ?: JSONObject()
        val anchor = of("playback").singleOrNull()?.value?.let { SentenceAnchor(it.getString("segment_uid"), it.getLong("offset_ms")) }
        val position = anchor?.let { content.resolvePlayback(it) }
        val bookmarks = of("bookmark").map { record ->
            val value = record.value
            val target = SentenceAnchor(value.getString("segment_uid"), value.getLong("offset_ms"))
            val resolved = resolveAnchor(content.chapters, target)
            val chapter = resolved?.let { spot -> content.chapters.single { it.id == spot.chapterId } }
            Bookmark(value.getString("id"), resolved?.chapterId ?: "", resolved?.positionMs ?: 0,
                chapter?.let { "${it.title} · ${formatTime(resolved.positionMs)}" } ?: value.getString("text"),
                isoMillis(value.getString("created_at")), target, resolved != null)
        }.sortedBy { it.createdAt }
        val scraps = of("scrap").map { record ->
            val value = record.value
            val uid = value.getString("segment_uid")
            Scrap(value.getString("id"), uid, value.getString("text"), value.getString("chapter_title"),
                ScrapCategory.valueOf(value.getString("category")), value.getString("note"),
                isoMillis(value.getString("created_at")), resolveAnchor(content.chapters, SentenceAnchor(uid, 0)))
        }.sortedBy { it.createdAt }
        return Book(content.id, device.optString("title", content.title), content.chapters,
            position?.chapterId ?: content.chapters.first().id, position?.positionMs ?: 0,
            device.optDouble("speed", 1.0).toFloat(), device.optLong("lastPlayed", 0), bookmarks, content.version,
            content.cover, anchor,
            if (anchor != null && position == null) R.string.saved_unplayable else null,
            device.optBoolean("opened", false), scraps, of("reading").singleOrNull()?.value?.getString("segment_uid"),
            device.optLong("lastOpened", 0), content.description, content.notesFile)
    }

    private suspend fun <T> change(bookId: String, block: (SQLiteDatabase, PackageContent, List<ListeningRecord>) -> T): T =
        withContext(Dispatchers.IO) {
            mutex.withLock {
                loadLocked()
                val content = contents[bookId] ?: error(context.getString(R.string.book_id_unknown, bookId))
                val result = block(database!!, content, records(bookId))
                refreshBook(content)
                result
            }
        }

    private fun deviceState(records: List<ListeningRecord>) =
        records.singleOrNull { it.kind == DEVICE_KIND }?.value?.let { JSONObject(it.toString()) } ?: JSONObject()

    suspend fun markOpened(bookId: String): Boolean = change(bookId) { db, _, records ->
        val state = deviceState(records)
        val alreadyOpened = state.optBoolean("opened", false)
        putRecord(db, bookId, DEVICE_KIND, "state", state.put("opened", true).put("lastOpened", System.currentTimeMillis()))
        alreadyOpened
    }

    suspend fun saveReading(bookId: String, version: Int, uid: String) = withContext(Dispatchers.IO) {
        mutex.withLock {
            loadLocked()
            val content = contents.getValue(bookId)
            require(content.version == version && content.chapters.any { chapter -> chapter.segments.any { it.uid == uid } }) {
                context.getString(R.string.reading_mismatch)
            }
            if (mutableBooks.value.first { it.id == bookId }.readingUid == uid) return@withLock
            val previous = records(bookId).singleOrNull { it.kind == "reading" }
            putRecord(database!!, bookId, "reading", "current", JSONObject().put("segment_uid", uid), nowStamp(previous?.updatedAt))
            refreshBook(content)
        }
    }

    private fun positionAnchor(content: PackageContent, position: SavedPosition): SentenceAnchor {
        require(content.version == position.packageVersion) { context.getString(R.string.playback_changed) }
        require(position.speed.isFinite() && position.speed in 0.5f..3f) { context.getString(R.string.invalid_speed) }
        return anchorAt(content.chapters.single { it.id == position.chapterId }, position.positionMs)
    }

    suspend fun savePosition(position: SavedPosition) = change(position.bookId) { db, content, records ->
        val anchor = positionAnchor(content, position)
        db.beginTransaction()
        try {
            putRecord(db, position.bookId, "playback", "position",
                JSONObject().put("segment_uid", anchor.uid).put("offset_ms", anchor.offsetMs),
                nowStamp(records.singleOrNull { it.kind == "playback" }?.updatedAt))
            putRecord(db, position.bookId, DEVICE_KIND, "state", deviceState(records)
                .put("speed", position.speed.toDouble()).put("lastPlayed", System.currentTimeMillis()))
            db.setTransactionSuccessful()
        } finally { db.endTransaction() }
    }

    suspend fun bookmark(position: SavedPosition, createdAt: Long = System.currentTimeMillis()) = change(position.bookId) { db, content, _ ->
        val anchor = positionAnchor(content, position)
        val id = UUID.randomUUID().toString()
        val text = content.chapters.flatMap { it.segments }.single { it.uid == anchor.uid }.text
        putRecord(db, position.bookId, "bookmark", id, JSONObject().put("id", id).put("segment_uid", anchor.uid)
            .put("offset_ms", anchor.offsetMs).put("text", text).put("note", "").put("created_at", isoString(createdAt)))
    }

    /** A reading bookmark: the sentence at the top of the page, with no audio offset. */
    suspend fun bookmarkSentence(bookId: String, version: Int, uid: String, createdAt: Long = System.currentTimeMillis()) = change(bookId) { db, content, _ ->
        require(content.version == version) { context.getString(R.string.page_changed) }
        val id = UUID.randomUUID().toString()
        val text = content.chapters.flatMap { it.segments }.single { it.uid == uid }.text
        putRecord(db, bookId, "bookmark", id, JSONObject().put("id", id).put("segment_uid", uid)
            .put("offset_ms", 0).put("text", text).put("note", "").put("created_at", isoString(createdAt)))
    }

    private fun tombstone(db: SQLiteDatabase, bookId: String, kind: String, records: List<ListeningRecord>, id: String) {
        val record = records.single { it.kind == kind && it.recordId == id }
        putRecord(db, bookId, kind, id, JSONObject(), nowStamp(record.updatedAt), deleted = true)
    }

    suspend fun removeBookmark(bookId: String, bookmarkId: String) = change(bookId) { db, _, records ->
        tombstone(db, bookId, "bookmark", records, bookmarkId)
    }

    suspend fun renameBook(bookId: String, title: String) = change(bookId) { db, _, records ->
        require(title.isNotBlank() && title.trim().length <= 200) { context.getString(R.string.invalid_title) }
        putRecord(db, bookId, DEVICE_KIND, "state", deviceState(records).put("title", title.trim()))
    }

    suspend fun saveScrap(bookId: String, version: Int, uid: String, category: ScrapCategory, note: String) =
        change(bookId) { db, content, records ->
            require(content.version == version) { context.getString(R.string.sentence_changed) }
            val chapter = content.chapters.single { chapter -> chapter.segments.any { it.uid == uid } }
            val existing = records.find { it.kind == "scrap" && it.value.getString("segment_uid") == uid }
            val id = existing?.recordId ?: UUID.randomUUID().toString()
            val value = existing?.value ?: JSONObject().put("id", id).put("segment_uid", uid)
                .put("text", chapter.segments.single { it.uid == uid }.text).put("chapter_title", chapter.title)
                .put("created_at", isoString(System.currentTimeMillis()))
            putRecord(db, bookId, "scrap", id, value.put("category", category.name).put("note", note.trim()),
                nowStamp(existing?.updatedAt))
        }

    suspend fun editScrap(bookId: String, id: String, category: ScrapCategory, note: String) = change(bookId) { db, _, records ->
        val record = records.single { it.kind == "scrap" && it.recordId == id }
        putRecord(db, bookId, "scrap", id, record.value.put("category", category.name).put("note", note.trim()),
            nowStamp(record.updatedAt))
    }

    suspend fun removeScrap(bookId: String, id: String) = change(bookId) { db, _, records ->
        tombstone(db, bookId, "scrap", records, id)
    }

    /** Removes this phone's copy only; listening records stay so a later import or sync restores them. */
    suspend fun deleteBook(bookId: String) = withContext(Dispatchers.IO) {
        mutex.withLock {
            loadLocked()
            require(contents.containsKey(bookId)) { context.getString(R.string.delete_book_missing) }
            database!!.delete("packages", "id=?", arrayOf(bookId))
            contents.remove(bookId)
            installedBytes.remove(bookId)
            mutableBooks.value = mutableBooks.value.filterNot { it.id == bookId }
            packageFile(root, "packages/$bookId").deleteRecursively()
        }
    }

    /** Installed files do not change until a package is replaced or removed. */
    suspend fun packageSizes(bookId: String? = null): Map<String, Long> = withContext(Dispatchers.IO) {
        mutex.withLock {
            loadLocked()
            val packages = if (bookId == null) contents.values else listOfNotNull(contents[bookId])
            packages.associate { book ->
                book.id to installedBytes.getOrPut(book.id) {
                    versionDir(book.id, book.version).walkTopDown().filter { it.isFile }.sumOf { it.length() }
                }
            }
        }
    }

    /** Records of the shared kinds, for this device's sync snapshot. */
    suspend fun syncedRecords(): List<ListeningRecord> = withContext(Dispatchers.IO) {
        mutex.withLock {
            loadLocked()
            val placeholders = SYNCED_KINDS.joinToString(",") { "?" }
            database!!.rawQuery("SELECT book_id, kind, record_id, value, updated_at, deleted FROM listening_records " +
                "WHERE kind IN ($placeholders) ORDER BY book_id, kind, record_id", SYNCED_KINDS.toTypedArray()).use { rows ->
                buildList {
                    while (rows.moveToNext()) {
                        val deleted = rows.getInt(5) == 1
                        add(ListeningRecord(rows.getString(0), rows.getString(1), rows.getString(2),
                            if (deleted) JSONObject() else JSONObject(rows.getString(3)), rows.getString(4), deleted))
                    }
                }
            }
        }
    }

    /** Apply other devices' records; a record replaces a local one only when strictly newer. A newer position on
     *  a different sentence of a book on this phone is not applied but returned for the user to choose. */
    suspend fun mergeRecords(incoming: List<ListeningRecord>): List<PositionConflict> = withContext(Dispatchers.IO) {
        mutex.withLock {
            loadLocked()
            val db = database!!
            val conflicts = mutableListOf<PositionConflict>()
            val changed = mutableSetOf<String>()
            db.beginTransaction()
            try {
                val newest = incoming.filter { it.kind in SYNCED_KINDS }.groupBy { Triple(it.bookId, it.kind, it.recordId) }
                    .values.map { versions -> versions.maxBy { it.updatedAt } }
                for (record in newest) {
                    val current = db.rawQuery("SELECT updated_at, value, deleted FROM listening_records WHERE book_id=? AND kind=? AND record_id=?",
                        arrayOf(record.bookId, record.kind, record.recordId)).use {
                        if (it.moveToFirst()) ListeningRecord(record.bookId, record.kind, record.recordId, JSONObject(it.getString(1)),
                            it.getString(0), it.getInt(2) == 1) else null
                    }
                    if (current != null && record.updatedAt <= current.updatedAt) continue
                    val content = contents[record.bookId]
                    if ((record.kind == "reading" || (record.kind == "playback" && content != null)) && current != null && !current.deleted && !record.deleted &&
                        current.value.getString("segment_uid") != record.value.getString("segment_uid")) {
                        conflicts += PositionConflict(record.bookId, positionLabel(content, current.value, record.kind),
                            positionLabel(content, record.value, record.kind), record)
                        continue
                    }
                    putRecord(db, record.bookId, record.kind, record.recordId, record.value, record.updatedAt, record.deleted)
                    if (content != null) changed += record.bookId
                }
                db.setTransactionSuccessful()
            } finally { db.endTransaction() }
            if (changed.isNotEmpty()) mutableBooks.value = mutableBooks.value.map { book ->
                if (book.id in changed) projectBook(contents.getValue(book.id), records(book.id)) else book
            }
            conflicts
        }
    }

    /** Share of the whole book and the sentence's segment number, e.g. `47.3% · 세그먼트 1234`. */
    private fun positionLabel(content: PackageContent?, value: JSONObject, kind: String): String {
        val uid = value.getString("segment_uid")
        if (content == null) return context.getString(R.string.sentence_uid, uid)
        if (kind == "reading") {
            val segments = content.chapters.flatMap { it.segments }
            val index = segments.indexOfFirst { it.uid == uid }
            if (index < 0) return context.getString(R.string.sentence_missing)
            val total = content.chapters.sumOf { it.characterCount }
            val before = segments.take(index).sumOf { it.text.codePointCount(0, it.text.length) }
            return context.getString(R.string.segment_position, if (total == 0) 0.0 else before * 100.0 / total, segments[index].number)
        }
        val position = content.resolvePlayback(SentenceAnchor(uid, value.getLong("offset_ms")))
            ?: return context.getString(R.string.unplayable)
        val index = content.chapters.indexOfFirst { it.id == position.chapterId }
        val elapsed = content.chapters.take(index).sumOf { it.durationMs } + position.positionMs
        val number = content.chapters[index].segments.single { it.uid == uid }.number
        return context.getString(R.string.segment_position, elapsed * 100.0 / content.chapters.sumOf { it.durationMs }, number)
    }

    /** An explicit choice is a new edit, even if playback advanced while the question was visible. */
    suspend fun choosePosition(remote: ListeningRecord, keepLocal: Boolean) = change(remote.bookId) { db, _, records ->
        val local = records.single { it.kind == remote.kind && it.recordId == remote.recordId }
        putRecord(db, local.bookId, local.kind, local.recordId, if (keepLocal) local.value else remote.value,
            nowStamp(maxOf(local.updatedAt, remote.updatedAt)))
    }
}

internal fun remainingListeningMs(book: Book, chapterId: String, positionMs: Long, speed: Float): Long {
    val index = book.chapters.indexOfFirst { it.id == chapterId }
    require(index >= 0 && speed.isFinite() && speed > 0) { "남은 시간 계산 계약 오류" }
    require(positionMs in 0..book.chapters[index].durationMs) { "재생 위치 범위 오류" }
    return kotlin.math.ceil((book.chapters.drop(index).sumOf { it.durationMs } - positionMs) / speed.toDouble()).toLong()
}
fun formatTime(ms: Long): String {
    val total = ms.coerceAtLeast(0) / 1000
    return if (total >= 3600) "%d:%02d:%02d".format(total / 3600, total / 60 % 60, total % 60)
    else "%d:%02d".format(total / 60, total % 60)
}
