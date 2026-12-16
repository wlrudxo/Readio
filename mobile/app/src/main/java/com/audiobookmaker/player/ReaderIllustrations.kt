package com.audiobookmaker.player

import androidx.compose.ui.res.stringResource
import androidx.compose.ui.platform.LocalContext
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.input.pointer.positionChanged
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CancellationException
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import org.jsoup.Jsoup
import java.io.File
import java.net.URI

/** A non-gaiji image of the chapter; [file] is package-relative. */
data class ScriptIllustration(val file: String, val alt: String, val width: Int, val height: Int)

/** Chapter reading order: sentences by cue index, with illustrations at their source position. */
sealed interface ScriptItem {
    data class Sentence(val cue: Int) : ScriptItem
    data class Illustration(val image: ScriptIllustration) : ScriptItem
}

internal data class ChapterScript(val cues: List<ScriptCue>, val items: List<ScriptItem>) {
    /** List position of each cue, for following playback when illustrations are interleaved. */
    val itemIndexOfCue: IntArray = IntArray(cues.size).also { index ->
        items.forEachIndexed { position, item -> if (item is ScriptItem.Sentence) index[item.cue] = position }
    }
}

private val GAIJI_CLASSES = setOf("gaiji", "gaiji-line", "gaiji-wide")

/** Package-relative asset path of an image reference in a reader section. */
internal fun readerAssetPath(assetBase: String, src: String): String {
    val base = URI("file", null, if (assetBase.isEmpty()) "/" else "/$assetBase/", null)
    val resolved = base.resolve(URI(src))
    requireValid(resolved.scheme == "file" && resolved.rawQuery == null, R.string.image_path, src)
    return "assets" + resolved.path
}

/**
 * Illustrations use the same canonical chapter boundary as the package exporter: a chapter runs from its
 * (spine path, block index) start to the next chapter's start. Positions within the chapter follow
 * (spine order, block index), the order that sentences already follow.
 */
internal fun chapterIllustrations(chapter: Chapter, reader: JSONObject, size: (String) -> Pair<Int, Int>): List<Pair<Pair<Int, Int>, ScriptIllustration>> {
    val spine = reader.getJSONArray("spine_paths").let { paths -> (0 until paths.length()).associateBy { paths.getString(it) } }
    val starts = reader.getJSONArray("chapters").let { rows -> (0 until rows.length()).map(rows::getJSONObject) }
        .map { it.getString("chapter_uid") to (spine.getValue(it.getString("path")) to it.getInt("block_index")) }
        .sortedWith(compareBy({ it.second.first }, { it.second.second }))
    val position = starts.indexOfFirst { it.first == chapter.id }
    requireValid(position >= 0, R.string.image_chapter, chapter.id)
    val start = starts[position].second
    val end = starts.getOrNull(position + 1)?.second
    val order = compareBy<Pair<Int, Int>>({ it.first }, { it.second })
    val sections = reader.getJSONArray("sections")
    return (0 until sections.length()).map(sections::getJSONObject).flatMap { section ->
        val spineIndex = spine.getValue(section.getString("path"))
        Jsoup.parse(section.getString("html")).select("img, image").mapNotNull { node ->
            if (node.normalName() == "img" && node.classNames().any { it in GAIJI_CLASSES }) return@mapNotNull null
            val block = node.closest("[data-reader-block-index]")
                ?: throw InvalidContent(R.string.image_block, section.getString("path"))
            val key = spineIndex to block.attr("data-reader-block-index").toInt()
            if (order.compare(key, start) < 0 || (end != null && order.compare(key, end) >= 0)) return@mapNotNull null
            val src = if (node.normalName() == "img") node.attr("src") else node.attr("xlink:href").ifEmpty { node.attr("href") }
            val file = readerAssetPath(section.getString("asset_base_path"), src)
            val (width, height) = size(file)
            key to ScriptIllustration(file, node.attr("alt"), width, height)
        }
    }
}

internal fun chapterScript(chapter: Chapter, reader: JSONObject, illustrations: Boolean, size: (String) -> Pair<Int, Int>,
    cues: List<ScriptCue> = chapterScriptCues(chapter, reader)): ChapterScript {
    if (!illustrations) return ChapterScript(cues, cues.indices.map { ScriptItem.Sentence(it) })
    val spine = reader.getJSONArray("spine_paths").let { paths -> (0 until paths.length()).associateBy { paths.getString(it) } }
    val cueKeys = chapter.segments.map { spine.getValue(it.source.path) to it.source.blockIndex }
    val order = compareBy<Pair<Int, Int>>({ it.first }, { it.second })
    val images = chapterIllustrations(chapter, reader, size)
    val items = mutableListOf<ScriptItem>()
    var next = 0
    for (cue in cues.indices) {
        while (next < images.size && order.compare(images[next].first, cueKeys[cue]) < 0) items += ScriptItem.Illustration(images[next++].second)
        items += ScriptItem.Sentence(cue)
    }
    while (next < images.size) items += ScriptItem.Illustration(images[next++].second)
    return ChapterScript(cues, items)
}

/** All chapter illustrations of the book in (spine, block) order; images before the first chapter are not part of it. */
internal fun bookIllustrations(reader: JSONObject, size: (String) -> Pair<Int, Int>): List<ScriptIllustration> {
    val spine = reader.getJSONArray("spine_paths").let { paths -> (0 until paths.length()).associateBy { paths.getString(it) } }
    val order = compareBy<Pair<Int, Int>>({ it.first }, { it.second })
    val first = reader.getJSONArray("chapters").let { rows -> (0 until rows.length()).map(rows::getJSONObject) }
        .map { spine.getValue(it.getString("path")) to it.getInt("block_index") }.minWithOrNull(order) ?: return emptyList()
    val sections = reader.getJSONArray("sections")
    return (0 until sections.length()).map(sections::getJSONObject).flatMap { section ->
        val spineIndex = spine.getValue(section.getString("path"))
        Jsoup.parse(section.getString("html")).select("img, image").mapNotNull { node ->
            if (node.normalName() == "img" && node.classNames().any { it in GAIJI_CLASSES }) return@mapNotNull null
            val block = node.closest("[data-reader-block-index]")
                ?: throw InvalidContent(R.string.image_block, section.getString("path"))
            val key = spineIndex to block.attr("data-reader-block-index").toInt()
            if (order.compare(key, first) < 0) return@mapNotNull null
            val src = if (node.normalName() == "img") node.attr("src") else node.attr("xlink:href").ifEmpty { node.attr("href") }
            key to readerAssetPath(section.getString("asset_base_path"), src)
        }
    }.sortedWith(compareBy(order) { it.first }).map { it.second }.distinct().map { file ->
        val (width, height) = size(file)
        ScriptIllustration(file, "", width, height)
    }
}

internal fun imageSize(file: File): Pair<Int, Int> {
    requireValid(file.isFile, R.string.image_missing, file.name)
    val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeFile(file.absolutePath, options)
    requireValid(options.outWidth > 0 && options.outHeight > 0, R.string.image_failed, file.name)
    return options.outWidth to options.outHeight
}

/** Decodes at the smallest power-of-two reduction that still covers [targetWidth]. */
private fun decodeFitting(file: File, width: Int, targetWidth: Int): Bitmap? {
    var sample = 1
    while (width / (sample * 2) >= targetWidth) sample *= 2
    return BitmapFactory.decodeFile(file.absolutePath, BitmapFactory.Options().apply { inSampleSize = sample })
}

@Composable
internal fun rememberBitmap(file: File, image: ScriptIllustration, targetWidth: Int): Bitmap? =
    produceState<Bitmap?>(null, file, targetWidth) {
        value = withContext(Dispatchers.IO) { decodeFitting(file, image.width, targetWidth) }
    }.value

@Composable
internal fun IllustrationItem(image: ScriptIllustration, file: File, modifier: Modifier, open: () -> Unit) {
    BoxWithConstraints(modifier.fillMaxWidth().testTag("illustration")) {
        val widthPx = with(LocalDensity.current) { maxWidth.roundToPx() }
        val bitmap = rememberBitmap(file, image, widthPx)
        Box(Modifier.fillMaxWidth().aspectRatio(image.width.toFloat() / image.height)
            .background(MaterialTheme.colorScheme.surfaceVariant).clickable(onClickLabel = stringResource(R.string.illustration_open), onClick = open)) {
            if (bitmap != null) Image(bitmap.asImageBitmap(), image.alt.ifEmpty { stringResource(R.string.illustration) }, Modifier.fillMaxSize(), contentScale = ContentScale.Fit)
        }
    }
}

/** Full-screen gallery of the book's illustrations, opened at [start]: swipe for the next one, pinch or double tap to zoom,
 *  drag to pan while zoomed, single tap to close. */
@Composable
internal fun IllustrationGallery(bookId: String, library: LibraryRepository, assetFile: (String) -> File,
    start: ScriptIllustration, close: () -> Unit) {
    val context = LocalContext.current
    val images by produceState<List<ScriptIllustration>?>(null, bookId) {
        value = try { library.bookIllustrations(bookId).ifEmpty { listOf(start) } }
        catch (e: CancellationException) { throw e }
        catch (e: Exception) { library.reportError(context.getString(R.string.illustration_error, e.displayMessage(context))); listOf(start) }
    }
    Dialog(close, DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        Box(Modifier.fillMaxSize().background(Color.Black).testTag("illustration-viewer")) {
            val list = images ?: return@Box
            val initial = list.indexOfFirst { it.file == start.file }.coerceAtLeast(0)
            val pager = rememberPagerState(initial) { list.size }
            var zoomed by remember { mutableStateOf(false) }
            HorizontalPager(pager, Modifier.fillMaxSize(), userScrollEnabled = !zoomed, key = { list[it].file }) { page ->
                ZoomableIllustration(list[page], assetFile(list[page].file), page == pager.currentPage,
                    { if (page == pager.currentPage) zoomed = it }, close)
            }
            if (list.size > 1) Text("${pager.currentPage + 1} / ${list.size}",
                Modifier.align(Alignment.TopCenter).statusBarsPadding().padding(top = 12.dp)
                    .background(Color.Black.copy(alpha = 0.45f), RoundedCornerShape(50)).padding(horizontal = 12.dp, vertical = 4.dp)
                    .testTag("illustration-index"),
                color = Color.White.copy(alpha = 0.85f), style = MaterialTheme.typography.labelMedium)
        }
    }
}

@Composable
private fun ZoomableIllustration(image: ScriptIllustration, file: File, current: Boolean, zoomChanged: (Boolean) -> Unit, close: () -> Unit) {
    BoxWithConstraints(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        val widthPx = with(LocalDensity.current) { maxWidth.roundToPx() }
        val heightPx = with(LocalDensity.current) { maxHeight.roundToPx() }
        val bitmap = rememberBitmap(file, image, widthPx * 3 / 2)
        var scale by remember { mutableFloatStateOf(1f) }
        var offset by remember { mutableStateOf(Offset.Zero) }
        fun reset() { scale = 1f; offset = Offset.Zero; zoomChanged(false) }
        LaunchedEffect(current) { if (!current) reset() }
        // Keep the zoomed image covering its fitted frame so it cannot be dragged off screen.
        val fitted = minOf(widthPx.toFloat() / image.width, heightPx.toFloat() / image.height)
        fun clamp(value: Offset): Offset {
            val maxX = image.width * fitted * (scale - 1) / 2
            val maxY = image.height * fitted * (scale - 1) / 2
            return Offset(value.x.coerceIn(-maxX, maxX), value.y.coerceIn(-maxY, maxY))
        }
        if (bitmap != null) Image(bitmap.asImageBitmap(), image.alt.ifEmpty { stringResource(R.string.illustration) },
            Modifier.fillMaxSize()
                .pointerInput(Unit) {
                    // One finger at normal size is left to the pager; two fingers, or any drag while zoomed, is ours.
                    awaitEachGesture {
                        awaitFirstDown(requireUnconsumed = false)
                        do {
                            val event = awaitPointerEvent()
                            if (event.changes.count { it.pressed } >= 2 || scale > 1f) {
                                scale = (scale * event.calculateZoom()).coerceIn(1f, 5f)
                                offset = clamp(offset + event.calculatePan())
                                zoomChanged(scale > 1f)
                                event.changes.forEach { if (it.positionChanged()) it.consume() }
                            }
                        } while (event.changes.any { it.pressed })
                    }
                }
                .pointerInput(Unit) {
                    detectTapGestures(onTap = { close() }, onDoubleTap = { point ->
                        if (scale > 1f) reset()
                        else {
                            scale = 2.5f
                            offset = clamp((Offset(size.width / 2f, size.height / 2f) - point) * (scale - 1))
                            zoomChanged(true)
                        }
                    })
                }
                .graphicsLayer { scaleX = scale; scaleY = scale; translationX = offset.x; translationY = offset.y },
            contentScale = ContentScale.Fit)
    }
}
