package com.audiobookmaker.player

import androidx.compose.ui.res.stringResource
import androidx.compose.ui.res.pluralStringResource
import android.graphics.BitmapFactory
import android.util.LruCache
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.grid.LazyGridState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import kotlin.math.roundToInt

/** Decoded cover thumbnails, so scrolling a 200-book grid does not decode the same file again. */
private object CoverThumbnails {
    private val cache = object : LruCache<String, ImageBitmap>((Runtime.getRuntime().maxMemory() / 16).toInt()) {
        override fun sizeOf(key: String, value: ImageBitmap) = value.width * value.height * 4
    }

    fun cached(key: String): ImageBitmap? = cache.get(key)

    /** Decoded at the smallest power-of-two reduction still at least [targetWidth] wide. */
    fun decode(key: String, file: File, targetWidth: Int): ImageBitmap? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(file.absolutePath, bounds)
        if (bounds.outWidth <= 0) return null
        var sample = 1
        while (bounds.outWidth / (sample * 2) >= targetWidth) sample *= 2
        val bitmap = BitmapFactory.decodeFile(file.absolutePath, BitmapFactory.Options().apply { inSampleSize = sample }) ?: return null
        return bitmap.asImageBitmap().also { cache.put(key, it) }
    }
}

private val placeholderColors = listOf(0xFF5B6B7A, 0xFF7A6152, 0xFF55705F, 0xFF6E5C78, 0xFF7B6E4F, 0xFF4F6873).map { Color(it) }

@Composable
internal fun Cover(book: Book, library: LibraryRepository, modifier: Modifier) {
    FileCover(library.coverFile(book), book.title, modifier)
}

/** A cover image, or a plain coloured cover with the title when the book has none (or it is not cached yet). */
@Composable
internal fun FileCover(file: File, title: String, modifier: Modifier, available: Boolean = true) {
    BoxWithConstraints(modifier.clip(RoundedCornerShape(4.dp))) {
        val target = with(LocalDensity.current) { maxWidth.roundToPx() }
        val wide = maxWidth > 60.dp
        val key = "${file.path}:$target"
        val bitmap by produceState(CoverThumbnails.cached(key), key, available) {
            if (value == null && available && file.isFile) value = withContext(Dispatchers.IO) { CoverThumbnails.decode(key, file, target) }
        }
        if (bitmap != null) Image(bitmap!!, stringResource(R.string.cover, title), Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
        else Box(Modifier.fillMaxSize().background(placeholderColors[Math.floorMod(title.hashCode(), placeholderColors.size)]),
            contentAlignment = Alignment.Center) {
            if (wide) Text(title, Modifier.padding(10.dp).clearAndSetSemantics {}, color = Color.White.copy(alpha = 0.92f), fontFamily = FontFamily.Serif,
                fontSize = 13.sp, lineHeight = 18.sp, textAlign = TextAlign.Center, maxLines = 5, overflow = TextOverflow.Ellipsis)
            else Icon(Icons.Rounded.MenuBook, null, tint = Color.White.copy(alpha = 0.8f), modifier = Modifier.size(24.dp))
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun ShelfScreen(books: List<ShelfEntry>, grid: LazyGridState, library: LibraryRepository, cloud: CloudLibrary, waiting: Set<String>, pins: Set<String>,
    transfer: CloudTransfer?, select: (ShelfEntry) -> Unit, add: () -> Unit,
    query: String, search: (String) -> Unit, titleOrder: Boolean, sort: () -> Unit, filter: ShelfFilter, choose: (ShelfFilter) -> Unit) {
    val covers by cloud.cachedCovers.collectAsStateWithLifecycle()
    val ordered = remember(books, titleOrder) { sortShelf(books, titleOrder) }
    val visible = remember(ordered, query, filter) { filterShelf(ordered, query, filter) }
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(query, search, modifier = Modifier.weight(1f).testTag("book-search"), singleLine = true,
                shape = RoundedCornerShape(14.dp),
                colors = OutlinedTextFieldDefaults.colors(unfocusedBorderColor = MaterialTheme.colorScheme.outlineVariant,
                    unfocusedContainerColor = MaterialTheme.colorScheme.surface, focusedContainerColor = MaterialTheme.colorScheme.surface),
                placeholder = { Text(stringResource(R.string.shelf_search)) }, leadingIcon = { Icon(Icons.Rounded.Search, null) },
                trailingIcon = { if (query.isNotEmpty()) IconButton(onClick = { search("") }) { Icon(Icons.Rounded.Close, stringResource(R.string.shelf_clear)) } })
            TextButton(onClick = sort, modifier = Modifier.testTag("shelf-sort")) {
                Icon(Icons.Rounded.SwapVert, null, Modifier.size(18.dp)); Text(if (titleOrder) stringResource(R.string.sort_title) else stringResource(R.string.sort_recent), Modifier.padding(start = 4.dp))
            }
        }
        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 4.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            ShelfFilter.entries.forEach { option ->
                FilterChip(selected = filter == option, onClick = { choose(option) }, label = { Text(stringResource(option.label)) },
                    modifier = Modifier.testTag("shelf-filter-${option.name.lowercase()}"))
            }
        }
        if (books.isEmpty()) {
            Surface(Modifier.padding(20.dp), color = MaterialTheme.colorScheme.surfaceVariant, shape = RoundedCornerShape(24.dp)) {
                Column(Modifier.fillMaxWidth().padding(28.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                    Text(stringResource(R.string.shelf_empty), fontWeight = FontWeight.SemiBold)
                    Spacer(Modifier.height(16.dp)); Button(onClick = add) { Text(stringResource(R.string.import_package)) }
                }
            }
            return@Column
        }
        LazyVerticalGrid(GridCells.Adaptive(104.dp), Modifier.weight(1f).testTag("shelf"), grid,
            contentPadding = PaddingValues(start = 14.dp, end = 14.dp, top = 8.dp, bottom = 96.dp),
            horizontalArrangement = Arrangement.spacedBy(10.dp), verticalArrangement = Arrangement.spacedBy(18.dp)) {
            item(span = { GridItemSpan(maxLineSpan) }) {
                val summary = when {
                    visible.isNotEmpty() -> pluralStringResource(R.plurals.book_count, visible.size, visible.size)
                    query.isBlank() -> stringResource(R.string.shelf_empty_filter)
                    else -> stringResource(R.string.shelf_empty_search)
                }
                Text(summary, Modifier.padding(horizontal = 4.dp), style = MaterialTheme.typography.labelMedium, color = muted)
            }
            items(visible, key = { it.id }) { entry ->
                ShelfCell(entry, library, cloud, covers, entry.id in waiting, entry.id in pins, transfer?.takeIf { it.bookId == entry.id }) { select(entry) }
            }
        }
    }
}

@Composable
private fun ShelfCell(entry: ShelfEntry, library: LibraryRepository, cloud: CloudLibrary, covers: Set<String>,
    waiting: Boolean, pinned: Boolean, transfer: CloudTransfer?, open: () -> Unit) {
    val local = entry.local
    val remote = entry.cloud
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    Column(Modifier.clip(RoundedCornerShape(8.dp)).clickable(onClick = open).padding(4.dp).testTag("shelf-book-${entry.id}")) {
        Box(Modifier.fillMaxWidth().aspectRatio(0.68f)) {
            val coverModifier = Modifier.fillMaxSize().shadow(3.dp, RoundedCornerShape(4.dp))
                .border(0.5.dp, Color.Black.copy(alpha = 0.08f), RoundedCornerShape(4.dp))
            if (local != null) Cover(local, library, coverModifier)
            else {
                val file = cloud.coverFile(remote!!)
                FileCover(file, entry.title, coverModifier, file.path in covers)
            }
            val badge: (@Composable () -> Unit)? = when {
                transfer != null -> {{
                    CircularProgressIndicator(progress = { if (transfer.total == 0L) 0f else transfer.bytes.toFloat() / transfer.total },
                        Modifier.size(16.dp), strokeWidth = 2.dp, color = Color.White, trackColor = Color.White.copy(alpha = 0.3f))
                }}
                waiting -> {{ Icon(Icons.Rounded.HourglassEmpty, stringResource(R.string.waiting_upload), Modifier.size(15.dp), tint = Color.White) }}
                local == null -> {{ Icon(Icons.Rounded.CloudQueue, stringResource(R.string.cloud), Modifier.size(15.dp), tint = Color.White) }}
                entry.updateAvailable -> {{ Icon(Icons.Rounded.Update, stringResource(R.string.can_update), Modifier.size(15.dp), tint = Color.White) }}
                pinned -> {{ Icon(Icons.Rounded.PushPin, stringResource(R.string.pin), Modifier.size(14.dp), tint = Color.White) }}
                local.hasAudio -> {{ Icon(Icons.Rounded.Headphones, stringResource(R.string.audiobook), Modifier.size(14.dp), tint = Color.White) }}
                else -> null
            }
            if (badge != null) Box(Modifier.align(Alignment.BottomEnd).padding(5.dp).size(24.dp)
                .background(Color.Black.copy(alpha = 0.5f), CircleShape), contentAlignment = Alignment.Center) { badge() }
        }
        val progress = local?.progress ?: 0f
        Box(Modifier.fillMaxWidth().padding(top = 7.dp).height(2.dp).clip(CircleShape)
            .background(if (local != null) MaterialTheme.colorScheme.outlineVariant else Color.Transparent)) {
            if (progress > 0f) Box(Modifier.fillMaxWidth(progress).fillMaxHeight().background(MaterialTheme.colorScheme.primary))
        }
        Text(entry.title, Modifier.padding(top = 6.dp), style = MaterialTheme.typography.bodySmall, fontWeight = FontWeight.SemiBold,
            maxLines = 2, overflow = TextOverflow.Ellipsis, lineHeight = 17.sp)
        Text(when {
            waiting -> stringResource(R.string.waiting_upload)
            transfer != null -> stringResource(R.string.downloading)
            local == null -> stringResource(R.string.cloud_book, if (remote!!.audioChapterCount > 0) stringResource(R.string.audio) else stringResource(R.string.read), byteLabel(remote.packageBytes))
            entry.updateAvailable -> stringResource(R.string.update_version, remote!!.version)
            progress > 0f -> "${(progress * 100).roundToInt()}%" + if (local.hasAudio) " · " + stringResource(R.string.audiobook) else ""
            local.hasAudio -> stringResource(R.string.audio_duration, formatTime(local.durationMs))
            else -> pluralStringResource(R.plurals.character_count, local.characterCount, local.characterCount)
        } + if (pinned) " · " + stringResource(R.string.pinned) else "", style = MaterialTheme.typography.labelSmall, color = muted, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}
