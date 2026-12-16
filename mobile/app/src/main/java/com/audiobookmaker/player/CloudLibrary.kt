package com.audiobookmaker.player

import android.content.Context
import android.content.SharedPreferences
import android.util.AtomicFile
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File

/** The only remote boundary for the cloud shelf. Calls are blocking and run on IO. No writes to Drive. */
interface CloudLibrarySource {
    fun configured(): Boolean
    fun catalog(): String?
    fun download(path: String, destination: File, progress: (Long) -> Unit): Boolean
}

data class CatalogBook(val id: String, val title: String, val author: String?, val version: Int,
    val packageFile: String, val packageBytes: Long, val coverFile: String?, val chapterCount: Int,
    val audioChapterCount: Int, val characterCount: Long)

internal fun decodeCatalog(text: String): List<CatalogBook> {
    val root = JSONObject(text)
    requireValid(root.getInt("schema_version") == 1, R.string.catalog_version)
    val rows = root.getJSONArray("books")
    val books = (0 until rows.length()).map { index ->
        val row = rows.getJSONObject(index)
        CatalogBook(row.getString("book_id"), row.getString("title"),
            if (row.isNull("author")) null else row.getString("author"), row.getInt("package_version"),
            row.getString("package_file"), row.getLong("package_bytes"),
            if (row.isNull("cover_file")) null else row.getString("cover_file"), row.getInt("chapter_count"),
            row.getInt("audio_chapter_count"), row.getLong("character_count"))
    }
    requireValid(books.map { it.id }.distinct().size == books.size, R.string.catalog_duplicate)
    return books
}

data class ShelfEntry(val id: String, val local: Book?, val cloud: CatalogBook?) {
    val title get() = local?.title ?: cloud!!.title
    val updateAvailable get() = local != null && cloud != null && cloud.version > local.packageVersion
}
internal fun mergeShelf(local: List<Book>, catalog: List<CatalogBook>): List<ShelfEntry> {
    val remote = catalog.associateBy { it.id }
    val installed = local.map { it.id }.toSet()
    return local.map { ShelfEntry(it.id, it, remote[it.id]) } +
        catalog.filter { it.id !in installed }.map { ShelfEntry(it.id, null, it) }
}
private val titleRuns = Regex("""\d+|\D+""")
/** Title order that reads digit runs as numbers, so volume 2 comes before volume 10. */
private fun naturalCompare(left: List<String>, right: List<String>): Int {
    for (i in 0 until minOf(left.size, right.size)) {
        val x = left[i]
        val y = right[i]
        val order = if (x[0].isDigit() && y[0].isDigit()) {
            val p = x.trimStart('0'); val q = y.trimStart('0')
            if (p.length != q.length) p.length - q.length else p.compareTo(q)
        } else x.compareTo(y)
        if (order != 0) return order
    }
    return left.size - right.size
}
enum class ShelfFilter(@androidx.annotation.StringRes val label: Int) { ALL(R.string.all), READING(R.string.reading), AUDIO(R.string.audiobook), DOWNLOADED(R.string.downloaded) }
internal fun ShelfEntry.matches(filter: ShelfFilter): Boolean = when (filter) {
    ShelfFilter.ALL -> true
    ShelfFilter.READING -> local != null && local.lastOpened > 0 && local.progress < 0.995f
    ShelfFilter.AUDIO -> local?.hasAudio ?: (cloud!!.audioChapterCount > 0)
    ShelfFilter.DOWNLOADED -> local != null
}
internal fun sortShelf(books: List<ShelfEntry>, titleOrder: Boolean): List<ShelfEntry> {
    if (!titleOrder) return books.sortedWith(compareByDescending<ShelfEntry> { it.local?.lastOpened ?: 0L }
        .thenBy { it.title }.thenBy { it.id })
    val keyed = books.map { entry -> entry to titleRuns.findAll(entry.title.lowercase()).map { it.value }.toList() }
    return keyed.sortedWith { a, b ->
        val order = naturalCompare(a.second, b.second)
        if (order == 0) a.first.id.compareTo(b.first.id) else order
    }.map { it.first }
}

internal fun filterShelf(books: List<ShelfEntry>, query: String, filter: ShelfFilter = ShelfFilter.ALL): List<ShelfEntry> {
    val term = query.trim()
    if (term.isEmpty() && filter == ShelfFilter.ALL) return books
    return books.filter { entry ->
        entry.matches(filter) && (term.isEmpty() || entry.title.contains(term, ignoreCase = true) ||
            entry.cloud?.author?.contains(term, ignoreCase = true) == true)
    }
}
enum class OpenPackageAction { OPEN, DOWNLOAD, UPDATE, ASK_UPDATE }
internal fun openPackageAction(entry: ShelfEntry, wifi: Boolean, connected: Boolean = true): OpenPackageAction = when {
    entry.local == null -> OpenPackageAction.DOWNLOAD
    !connected -> OpenPackageAction.OPEN
    entry.updateAvailable -> if (wifi) OpenPackageAction.UPDATE else OpenPackageAction.ASK_UPDATE
    else -> OpenPackageAction.OPEN
}
data class CloudTransfer(val bookId: String, val bytes: Long, val total: Long, val importing: Boolean = false)

/** Catalog and covers survive offline restarts. Package ownership remains in LibraryRepository. */
class CloudLibrary(private val context: Context, private val library: LibraryRepository, val source: CloudLibrarySource,
    private val root: File = File(context.filesDir, "cloud-library"),
    private val preferences: SharedPreferences = context.getSharedPreferences("cloud-library", Context.MODE_PRIVATE)) {
    private val cache = AtomicFile(File(root, "catalog.json"))
    private val refreshing = Mutex()
    private val downloading = Mutex()
    private val mutableCatalog = MutableStateFlow<List<CatalogBook>>(emptyList())
    val catalog = mutableCatalog.asStateFlow()
    private val mutableCovers = MutableStateFlow<Set<String>>(emptySet())
    val cachedCovers = mutableCovers.asStateFlow()
    private val mutableStatus = MutableStateFlow<SyncStatus>(SyncStatus.Off)
    val status = mutableStatus.asStateFlow()
    private val mutableTransfer = MutableStateFlow<CloudTransfer?>(null)
    val transfer = mutableTransfer.asStateFlow()
    private val mutableWaiting = MutableStateFlow<Set<String>>(emptySet())
    val waiting = mutableWaiting.asStateFlow()
    private val mutablePins = MutableStateFlow(if (source === DisabledDrive) emptySet<String>() else preferences.getStringSet("pinned", emptySet())!!.toSet())
    val pins = mutablePins.asStateFlow()
    private val mutableLimit = MutableStateFlow(preferences.getLong("limit", 4L * 1024 * 1024 * 1024))
    val limit = mutableLimit.asStateFlow()
    private var loaded = false

    suspend fun load() = withContext(Dispatchers.IO) { refreshing.withLock { loadLocked() } }
    private fun loadLocked() {
        if (source === DisabledDrive || loaded) return
        root.mkdirs()
        if (cache.baseFile.exists()) mutableCatalog.value = decodeCatalog(cache.openRead().bufferedReader().use { it.readText() })
        mutableCovers.value = catalog.value.map(::coverFile).filter { it.isFile }.map { it.path }.toSet()
        loaded = true
    }
    fun coverFile(book: CatalogBook): File = packageFile(root, "covers/${book.id}-v${book.version}.jpg")

    suspend fun refresh() {
        load()
        if (!source.configured() || !refreshing.tryLock()) return
        try {
            mutableStatus.value = SyncStatus.Syncing
            withContext(Dispatchers.IO) {
                val text = source.catalog() ?: error(context.getString(R.string.catalog_publish))
                val incoming = decodeCatalog(text)
                val job = currentCoroutineContext()
                job.ensureActive()
                val output = cache.startWrite()
                try { output.write(text.toByteArray()); cache.finishWrite(output) }
                catch (error: Exception) { cache.failWrite(output); throw error }
                mutableCatalog.value = incoming
                mutableWaiting.value = emptySet()
                for (book in incoming.filter { it.coverFile != null }) {
                    val cover = coverFile(book)
                    if (!cover.exists()) {
                        cover.parentFile!!.mkdirs()
                        val partial = File(cover.path + ".part")
                        try {
                            if (source.download(book.coverFile!!, partial) { job.ensureActive() }) {
                                job.ensureActive()
                                check(partial.renameTo(cover)) { context.getString(R.string.cover_failed) }
                                mutableCovers.value += cover.path
                            }
                        } finally { partial.delete() }
                    }
                }
                job.ensureActive()
            }
            mutableStatus.value = SyncStatus.Done(System.currentTimeMillis())
        } catch (error: CancellationException) { mutableStatus.value = SyncStatus.Off; throw error }
        catch (error: Exception) { mutableStatus.value = if (error is DriveDisconnectedException) SyncStatus.Disconnected else SyncStatus.Failed(error.displayMessage(context) ?: context.getString(R.string.catalog_failed)) }
        finally { refreshing.unlock() }
    }

    suspend fun pin(id: String, pinned: Boolean) = withContext(Dispatchers.IO) {
        val next = if (pinned) pins.value + id else pins.value - id
        check(preferences.edit().putStringSet("pinned", next).commit()) { context.getString(R.string.pin_failed) }
        mutablePins.value = next
    }
    suspend fun setLimit(bytes: Long) = withContext(Dispatchers.IO) {
        require(bytes >= 0)
        check(preferences.edit().putLong("limit", bytes).commit()) { context.getString(R.string.storage_failed) }
        mutableLimit.value = bytes
    }

    /** Cancellation ends before import starts. Once the service commits, finish cleanup and return its book. */
    suspend fun download(book: CatalogBook, protected: () -> Set<String>,
        import: suspend (File, CatalogBook) -> Book): Book? = downloading.withLock {
        check(source.configured()) { context.getString(R.string.drive_sign_in) }
        root.mkdirs()
        val file = File(root, "download.abk.part")
        mutableTransfer.value = CloudTransfer(book.id, 0, book.packageBytes)
        try {
            val found = withContext(Dispatchers.IO) {
                val job = currentCoroutineContext()
                source.download(book.packageFile, file) { bytes ->
                    job.ensureActive()
                    mutableTransfer.value = CloudTransfer(book.id, bytes, book.packageBytes)
                }.also { job.ensureActive() }
            }
            if (!found) {
                mutableWaiting.value += book.id
                return@withLock null
            }
            check(file.length() == book.packageBytes) { context.getString(R.string.catalog_size) }
            currentCoroutineContext().ensureActive()
            mutableTransfer.value = CloudTransfer(book.id, book.packageBytes, book.packageBytes, true)
            withContext(NonCancellable) {
                val installed = import(file, book)
                mutableWaiting.value -= book.id
                enforceLimit { protected() + installed.id }
                installed
            }
        } finally {
            withContext(Dispatchers.IO + NonCancellable) {
                file.delete()
                mutableTransfer.value = null
            }
        }
    }

    /** A manual import can have the same ID as a different edition on Drive. */
    suspend fun enforceLimit(protected: () -> Set<String>): List<String> = library.packageOperations.withLock {
        if (limit.value == 0L) return emptyList()
        val sizes = library.packageSizes()
        var used = sizes.values.sum()
        val evicted = mutableListOf<String>()
        val remote = catalog.value.associateBy { it.id }
        for (book in library.books.value.sortedWith(compareBy<Book> { it.lastOpened }.thenBy { it.id })) {
            if (used <= limit.value) break
            val listed = remote[book.id] ?: continue
            if (book.packageVersion != listed.version || book.chapters.count { it.audio != null } != listed.audioChapterCount) continue
            if (book.id in pins.value || book.id in protected()) continue
            library.deleteBook(book.id)
            used -= sizes.getValue(book.id)
            evicted += book.id
        }
        evicted
    }
}

internal fun byteLabel(bytes: Long): String = when {
    bytes >= 1024L * 1024 * 1024 -> "%.1f GB".format(bytes / (1024.0 * 1024 * 1024))
    bytes >= 1024L * 1024 -> "%.1f MB".format(bytes / (1024.0 * 1024))
    bytes >= 1024L -> "%.1f KB".format(bytes / 1024.0)
    else -> "$bytes B"
}
