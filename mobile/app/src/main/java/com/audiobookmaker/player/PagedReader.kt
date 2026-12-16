package com.audiobookmaker.player

import androidx.compose.ui.res.stringResource
import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.graphics.Typeface
import android.os.LocaleList
import android.view.KeyEvent as AndroidKeyEvent
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.EnterTransition
import androidx.compose.animation.ExitTransition
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.slideOutVertically
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.focusable
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.nativeKeyCode
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFontFamilyResolver
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.text
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontSynthesis
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.view.WindowCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import kotlin.math.roundToInt

/** Everything a chapter's page split depends on; a change re-measures and keeps the current sentence's page. */
private data class PageMetrics(val textSize: Float, val typeface: Typeface, val ink: Int, val width: Int, val height: Int,
    val gap: Int, val imageScale: Float, val illustrations: Boolean)

/** [layouts] holds the measured paragraph of each passage block (null for pictures). */
internal class PagedChapter(val blocks: List<ReaderBlock>, val layouts: List<ReaderParagraph?>, val pages: List<ReaderPage>)

private fun measureChapter(content: ReaderChapter, metrics: PageMetrics): PagedChapter {
    val locales = LocaleList.getDefault()
    val layouts = content.blocks.map { block ->
        (block as? ReaderBlock.Passage)?.let { readerParagraph(it.text, it.ruby, metrics.textSize, metrics.typeface, metrics.ink, metrics.width, locales) }
    }
    val measured = content.blocks.mapIndexed { index, block ->
        when (block) {
            is ReaderBlock.Passage -> {
                val lines = layouts[index]!!.layout.lines
                MeasuredBlock.Text(lines.map { it.height }, block.sentences.map { sentence ->
                    sentence.uid to lines.indexOfLast { it.range.start <= sentence.start }
                })
            }
            is ReaderBlock.Picture -> MeasuredBlock.Image(block.image.width, block.image.height)
        }
    }
    return PagedChapter(content.blocks, layouts, paginate(measured, metrics.width, metrics.height, metrics.gap, metrics.imageScale))
}

/** [pages] is the split the page index was resolved against; another split resolves the page again from [uid].
 *  [end] opens the chapter at its last page (turning back from the next chapter). */
private data class ReaderSpot(val chapterId: String, val page: Int, val uid: String?, val pages: List<ReaderPage>? = null,
    val end: Boolean = false, val forward: Boolean = true, val turned: Boolean = false)

private tailrec fun Context.activity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.activity()
    else -> null
}

private const val EDGE = 0.3f

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun PagedReader(book: Book, chapterId: String, vm: BooksViewModel, select: (String) -> Unit, played: () -> Unit,
    back: () -> Unit, openSettings: () -> Unit, bookActions: @Composable () -> Unit) {
    val textSize by vm.settings.textSize.collectAsStateWithLifecycle()
    val layout by vm.settings.readerLayout.collectAsStateWithLifecycle()
    val connected by vm.connected.collectAsStateWithLifecycle()
    val playback by PlaybackState.snapshot.collectAsStateWithLifecycle()
    val palette = layout.theme.palette(isSystemInDarkTheme())
    val density = LocalDensity.current
    val typeface = LocalFontFamilyResolver.current.resolve(layout.font.family, FontWeight.Normal, FontStyle.Normal, FontSynthesis.All).value as Typeface
    val scope = rememberCoroutineScope()
    var chrome by rememberSaveable { mutableStateOf(false) }
    var actionUid by remember(book.id, book.packageVersion) { mutableStateOf<String?>(null) }
    var gallery by remember { mutableStateOf<ScriptIllustration?>(null) }
    var chapterMenu by remember { mutableStateOf(false) }
    var bookmarkMenu by remember { mutableStateOf(false) }
    var spot by remember(book.id, book.packageVersion) {
        mutableStateOf(ReaderSpot(chapterId, 0, book.readingUid?.takeIf { book.readingChapterId == chapterId }))
    }
    // A chapter chosen outside the reader (목차 in the top bar, a playback hand-off) starts at its first page.
    LaunchedEffect(chapterId) { if (chapterId != spot.chapterId) spot = ReaderSpot(chapterId, 0, null) }
    val prefix = remember(book.id, book.packageVersion) {
        var total = 0
        book.chapters.flatMap { it.segments }.associate { segment ->
            (segment.uid to total).also { total += segment.text.codePointCount(0, segment.text.length) }
        }
    }
    val scrapped = remember(book.scraps) { book.scraps.mapTo(HashSet()) { it.segmentUid } }
    val marks = remember(book.bookmarks) { book.bookmarks.filter { it.resolved }.groupBy { it.anchor.uid } }
    val view = LocalView.current
    DisposableEffect(palette.dark) {
        val window = view.context.activity()?.window ?: return@DisposableEffect onDispose {}
        val controller = WindowCompat.getInsetsController(window, view)
        val light = controller.isAppearanceLightStatusBars to controller.isAppearanceLightNavigationBars
        controller.isAppearanceLightStatusBars = !palette.dark
        controller.isAppearanceLightNavigationBars = !palette.dark
        onDispose { controller.isAppearanceLightStatusBars = light.first; controller.isAppearanceLightNavigationBars = light.second }
    }
    val focus = remember { FocusRequester() }

    BoxWithConstraints(Modifier.fillMaxSize().background(palette.background)) {
        val margin = with(density) { layout.horizontalMargin.dp.roundToPx() }
        val top = with(density) { 40.dp.roundToPx() }
        val bottom = with(density) { 44.dp.roundToPx() }
        val metrics = PageMetrics(with(density) { textSize.sp.toPx() }, typeface, palette.ink.toArgb(),
            constraints.maxWidth - 2 * margin, constraints.maxHeight - top - bottom,
            with(density) { (layout.segmentSpacing / 2).dp.roundToPx() }, density.density, layout.illustrations)
        val chapters = remember(book.id, book.packageVersion, metrics) { mutableStateMapOf<String, Result<PagedChapter>>() }
        val requested = remember(chapters) { mutableSetOf<String>() }
        fun request(id: String) {
            if (!requested.add(id)) return
            scope.launch {
                chapters[id] = try {
                    val content = vm.library.readerChapter(book.id, id, metrics.illustrations)
                    Result.success(withContext(Dispatchers.Default) { measureChapter(content, metrics) })
                } catch (e: CancellationException) { throw e }
                catch (e: Exception) { Result.failure(e) }
            }
        }
        val index = book.chapters.indexOfFirst { it.id == spot.chapterId }
        val current = chapters[spot.chapterId]?.getOrNull()
        LaunchedEffect(spot.chapterId, chapters) {
            request(spot.chapterId)
            // Neighbours are measured ahead so a page turn across chapters is immediate.
            book.chapters.getOrNull(index + 1)?.let { request(it.id) }
            book.chapters.getOrNull(index - 1)?.let { request(it.id) }
        }
        LaunchedEffect(current, spot) {
            val pages = current?.pages ?: return@LaunchedEffect
            if (spot.pages === pages) return@LaunchedEffect
            val page = when {
                spot.end -> pages.lastIndex
                else -> spot.uid?.let { pageOf(pages, it) } ?: spot.page.coerceIn(0, pages.lastIndex)
            }
            // Reflow locates the saved sentence. Only a page or chapter change chooses a new anchor.
            if (spot.uid == null) pages[page].anchor?.let { vm.readPosition(book, it) }
            spot = spot.copy(page = page, uid = spot.uid ?: pages[page].anchor, pages = pages, end = false, turned = false)
        }
        fun goPage(page: Int, animate: Boolean) {
            val anchor = spot.pages!![page].anchor
            if (anchor != null) vm.readPosition(book, anchor)
            spot = spot.copy(page = page, uid = anchor ?: spot.uid, forward = page > spot.page, turned = animate)
        }
        fun goChapter(target: Int, end: Boolean, forward: Boolean, turned: Boolean) {
            spot = ReaderSpot(book.chapters[target].id, 0, null, end = end, forward = forward, turned = turned)
            select(book.chapters[target].id)
        }
        fun turn(forward: Boolean) {
            val pages = spot.pages ?: return
            val next = spot.page + if (forward) 1 else -1
            when {
                next in pages.indices -> goPage(next, animate = true)
                forward && index < book.chapters.lastIndex -> goChapter(index + 1, end = false, forward = true, turned = true)
                !forward && index > 0 -> goChapter(index - 1, end = true, forward = false, turned = true)
                else -> vm.notice.value = if (forward) view.context.getString(R.string.page_last) else view.context.getString(R.string.page_first)
            }
        }
        fun jump(uid: String) {
            val chapter = book.chapters.single { chapter -> chapter.segments.any { it.uid == uid } }
            vm.readPosition(book, uid)
            spot = ReaderSpot(chapter.id, 0, uid)
            select(chapter.id)
        }
        val turnThreshold = with(density) { 48.dp.toPx() }
        // Requested here, in the same subcomposition as the focus target, so it is attached first.
        LaunchedEffect(Unit) { focus.requestFocus() }
        Box(Modifier.fillMaxSize().testTag("reader-page")
            .focusRequester(focus).focusable()
            .onPreviewKeyEvent { event ->
                val forward = when (event.key.nativeKeyCode) {
                    AndroidKeyEvent.KEYCODE_VOLUME_DOWN -> true
                    AndroidKeyEvent.KEYCODE_VOLUME_UP -> false
                    else -> return@onPreviewKeyEvent false
                }
                if (!layout.volumeKeys) return@onPreviewKeyEvent false
                if (event.type == KeyEventType.KeyDown) turn(forward)
                true
            }
            .pointerInput(spot, current) {
                var drag = 0f
                detectHorizontalDragGestures(onDragStart = { drag = 0f }, onDragEnd = {
                    if (drag < -turnThreshold) turn(true) else if (drag > turnThreshold) turn(false)
                }) { change, amount -> drag += amount; change.consume() }
            }
            .pointerInput(spot, current, metrics, chrome) {
                detectTapGestures(
                    onTap = { point ->
                        val page = spot.pages?.getOrNull(spot.page)
                        val chapter = current
                        when {
                            chrome -> chrome = false
                            point.x < size.width * EDGE -> turn(false)
                            point.x > size.width * (1 - EDGE) -> turn(true)
                            else -> {
                                val picture = if (page != null && chapter != null)
                                    pictureAt(chapter, page, metrics.width, point.x - margin, point.y - top) else null
                                if (picture != null) gallery = picture else chrome = true
                            }
                        }
                    },
                    onLongPress = { point ->
                        val page = spot.pages?.getOrNull(spot.page) ?: return@detectTapGestures
                        val chapter = current ?: return@detectTapGestures
                        sentenceAt(chapter, page, point.x - margin, point.y - top)?.let { actionUid = it }
                    })
            }) {
            val failure = chapters[spot.chapterId]?.exceptionOrNull()
            when {
                failure != null -> Text(stringResource(R.string.text_error, failure.operationMessage(view.context)), Modifier.align(Alignment.Center).padding(24.dp),
                    color = MaterialTheme.colorScheme.error)
                spot.pages == null -> CircularProgressIndicator(Modifier.align(Alignment.Center).size(28.dp), color = palette.muted, strokeWidth = 2.dp)
                else -> AnimatedContent(Triple(spot.chapterId, spot.page, spot.pages), Modifier.fillMaxSize(), transitionSpec = {
                    if (!spot.turned) EnterTransition.None togetherWith ExitTransition.None
                    else {
                        val sign = if (spot.forward) 1 else -1
                        (slideInHorizontally(tween(240)) { sign * it / 3 } + fadeIn(tween(240))) togetherWith
                            (slideOutHorizontally(tween(240)) { -sign * it / 3 } + fadeOut(tween(180)))
                    }
                }, label = "page") { (shownChapter, shownPage, shownPages) ->
                    val paged = chapters[shownChapter]?.getOrNull()?.takeIf { it.pages === shownPages }
                    val page = paged?.pages?.getOrNull(shownPage)
                    if (paged != null && page != null) {
                        ReaderPageView(paged, page, metrics, palette, scrapped, actionUid, { vm.library.packageAsset(book, it) },
                            Modifier.fillMaxSize().padding(horizontal = with(density) { margin.toDp() })
                                .padding(top = with(density) { top.toDp() }, bottom = with(density) { bottom.toDp() }))
                        if (page.starts.any { it in marks } || page.anchor in marks) BookmarkRibbon(palette.accent,
                            Modifier.align(Alignment.TopEnd).padding(end = with(density) { margin.toDp() }))
                    }
                }
            }
        }
        val pages = spot.pages
        AnimatedVisibility(chrome, Modifier.align(Alignment.TopCenter), enter = fadeIn() + slideInVertically { -it / 2 },
            exit = fadeOut() + slideOutVertically { -it / 2 }) {
            Surface(color = palette.chrome, contentColor = palette.ink, shadowElevation = 2.dp) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = back) { Icon(Icons.Rounded.ArrowBack, stringResource(R.string.back)) }
                    Column(Modifier.weight(1f).padding(horizontal = 4.dp)) {
                        Text(book.title, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.testTag("viewer-title"))
                        Text(book.chapters.getOrNull(index)?.title ?: "", style = MaterialTheme.typography.bodySmall, color = palette.muted,
                            maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.testTag("viewer-chapter"))
                    }
                    bookActions()
                }
            }
        }
        AnimatedVisibility(chrome, Modifier.align(Alignment.BottomCenter), enter = fadeIn() + slideInVertically { it / 2 },
            exit = fadeOut() + slideOutVertically { it / 2 }) {
            Surface(color = palette.chrome, contentColor = palette.ink, shadowElevation = 2.dp) {
                Column(Modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, top = 8.dp, bottom = 4.dp)) {
                    var scrub by remember(spot.chapterId, pages) { mutableStateOf<Float?>(null) }
                    val shown = scrub?.roundToInt() ?: spot.page
                    val uid = if (scrub == null) spot.uid else pages?.getOrNull(shown)?.anchor
                    val percent = ((uid?.let { prefix[it] } ?: 0) * 100f / book.characterCount.coerceAtLeast(1)).roundToInt()
                    if (pages != null && pages.size > 1) Slider(value = scrub ?: spot.page.toFloat(), onValueChange = { scrub = it },
                        onValueChangeFinished = {
                            scrub?.roundToInt()?.let { target -> goPage(target, animate = false) }
                            scrub = null
                        }, valueRange = 0f..pages.lastIndex.toFloat(), modifier = Modifier.testTag("page-slider"),
                        thumb = { Box(Modifier.size(14.dp).background(palette.accent, CircleShape)) },
                        track = { state ->
                            val fraction = (state.value - state.valueRange.start) / (state.valueRange.endInclusive - state.valueRange.start)
                            Box(Modifier.fillMaxWidth().height(3.dp).background(palette.muted.copy(alpha = 0.25f), CircleShape)) {
                                Box(Modifier.fillMaxWidth(fraction.coerceIn(0f, 1f)).fillMaxHeight().background(palette.accent, CircleShape))
                            }
                        })
                    Text(if (pages == null) "" else stringResource(R.string.page_progress, shown + 1, pages.size, percent), Modifier.align(Alignment.CenterHorizontally).testTag("page-progress"),
                        style = MaterialTheme.typography.labelMedium, color = palette.muted)
                    val textPage = pages?.getOrNull(spot.page)?.takeIf { page -> page.pieces.any { it is PagePiece.Lines } }
                    if (pages != null && textPage == null) Text(stringResource(R.string.bookmark_text_only),
                        Modifier.align(Alignment.CenterHorizontally), style = MaterialTheme.typography.labelMedium, color = palette.muted)
                    Row(Modifier.fillMaxWidth().padding(top = 4.dp), horizontalArrangement = Arrangement.SpaceEvenly) {
                        val pageUids = textPage?.let { listOfNotNull(it.anchor) + it.starts }.orEmpty()
                        val pageMark = pageUids.firstNotNullOfOrNull { marks[it]?.firstOrNull() }
                        ChromeAction(Icons.Rounded.FormatListBulleted, stringResource(R.string.contents)) { chapterMenu = true }
                        ChromeAction(if (pageMark != null) Icons.Rounded.Bookmark else Icons.Rounded.BookmarkBorder,
                            if (pageMark != null) stringResource(R.string.bookmark_remove) else stringResource(R.string.bookmark), enabled = textPage?.anchor != null) {
                            if (pageMark != null) vm.removeBookmark(book, pageMark)
                            else textPage?.anchor?.let { vm.bookmarkSentence(book, it) }
                        }
                        ChromeAction(Icons.Rounded.Bookmarks, stringResource(R.string.bookmark_history)) { bookmarkMenu = true }
                        if (book.hasAudio) {
                            val start = uid?.takeIf { book.chapters[index].audio != null }
                            ChromeAction(Icons.Rounded.Headphones, if (start != null) stringResource(R.string.play_here) else stringResource(R.string.player_screen),
                                connected && (start != null || playback.hasQueueFor(book.id))) {
                                if (start != null) vm.playSentence(book, start, false)
                                played()
                            }
                        }
                        ChromeAction(Icons.Rounded.Tune, stringResource(R.string.reader_settings), onClick = openSettings)
                    }
                }
            }
        }
        if (chapterMenu) ChapterSheet(book, spot.chapterId, stringResource(R.string.reading), { chapterMenu = false }) { id ->
            goChapter(book.chapters.indexOfFirst { it.id == id }, end = false, forward = true, turned = false)
        }
        if (bookmarkMenu) ReaderBookmarkSheet(book, { bookmarkMenu = false }, { mark -> bookmarkMenu = false; jump(mark.anchor.uid) },
            { vm.removeBookmark(book, it) })
        gallery?.let { start -> IllustrationGallery(book.id, vm.library, { vm.library.packageAsset(book, it) }, start) { gallery = null } }
        actionUid?.let { uid ->
            SentenceActions(book, book.chapters.flatMap { it.segments }.single { it.uid == uid }, vm,
                dismiss = { actionUid = null }, played = played)
        }
    }
}

@Composable
private fun ChromeAction(icon: ImageVector, label: String, enabled: Boolean = true, onClick: () -> Unit) {
    IconButton(onClick = onClick, enabled = enabled) { Icon(icon, label, Modifier.size(24.dp)) }
}

@Composable
private fun BookmarkRibbon(color: Color, modifier: Modifier) {
    Canvas(modifier.size(14.dp, 26.dp).testTag("page-bookmark")) {
        drawPath(Path().apply {
            moveTo(0f, 0f); lineTo(size.width, 0f); lineTo(size.width, size.height)
            lineTo(size.width / 2, size.height * 0.74f); lineTo(0f, size.height); close()
        }, color.copy(alpha = 0.8f))
    }
}

private fun passageOf(chapter: PagedChapter, piece: PagePiece.Lines) =
    chapter.blocks[piece.block] as ReaderBlock.Passage to chapter.layouts[piece.block]!!

private fun pieceHeight(chapter: PagedChapter, piece: PagePiece): Int = when (piece) {
    is PagePiece.Lines -> chapter.layouts[piece.block]!!.layout.let { it.getLineBottom(piece.to - 1) - it.getLineTop(piece.from) }
    is PagePiece.Picture -> piece.height
}

/** The sentence under a long press, in page-content coordinates. */
private fun sentenceAt(chapter: PagedChapter, page: ReaderPage, x: Float, y: Float): String? {
    val piece = page.pieces.filterIsInstance<PagePiece.Lines>().find { y >= it.top && y < it.top + pieceHeight(chapter, it) } ?: return null
    val (passage, paragraph) = passageOf(chapter, piece)
    val lines = paragraph.layout.lines
    val local = y - piece.top + lines[piece.from].top
    val line = (piece.from until piece.to).map { lines[it] }.find { local >= it.top && local < it.top + it.height } ?: return null
    val offset = line.range.start + line.native.getOffsetForHorizontal(0, x)
    return passage.sentences.last { it.start <= offset }.uid
}

private fun pictureAt(chapter: PagedChapter, page: ReaderPage, width: Int, x: Float, y: Float): ScriptIllustration? =
    page.pieces.filterIsInstance<PagePiece.Picture>().find {
        val left = (width - it.width) / 2
        x >= left && x < left + it.width && y >= it.top && y < it.top + it.height
    }?.let { (chapter.blocks[it.block] as ReaderBlock.Picture).image }

@Composable
private fun ReaderPageView(chapter: PagedChapter, page: ReaderPage, metrics: PageMetrics, palette: ReaderPalette,
    scrapped: Set<String>, selected: String?, assetFile: (String) -> File, modifier: Modifier) {
    val density = LocalDensity.current
    Box(modifier) {
        page.pieces.forEach { piece ->
            when (piece) {
                is PagePiece.Lines -> {
                    val (passage, paragraph) = passageOf(chapter, piece)
                    val lines = paragraph.layout.lines
                    val shift = lines[piece.from].top
                    val visible = passage.text.substring(lines[piece.from].range.start, lines[piece.to - 1].range.end)
                    Canvas(Modifier.offset { IntOffset(0, piece.top) }
                        .size(with(density) { metrics.width.toDp() }, with(density) { pieceHeight(chapter, piece).toDp() })
                        .semantics { text = AnnotatedString(visible) }) {
                        // Marks are drawn per wrapped line so a sentence keeps its line breaks.
                        passage.sentences.filter { it.uid == selected || it.uid in scrapped }.forEach { sentence ->
                            for (index in piece.from until piece.to) {
                                val line = lines[index]
                                val start = maxOf(sentence.start, line.range.start)
                                val end = minOf(sentence.end, line.range.drawEnd)
                                if (start >= end) continue
                                val left = line.native.getPrimaryHorizontal(start - line.range.start)
                                val right = if (end >= line.range.drawEnd) line.native.getLineRight(0)
                                    else line.native.getPrimaryHorizontal(end - line.range.start)
                                if (sentence.uid == selected) drawRect(palette.accent.copy(alpha = 0.14f),
                                    Offset(left, (line.top - shift).toFloat()), Size(right - left, line.height.toFloat()))
                                if (sentence.uid in scrapped) {
                                    val baseline = line.textTop - shift + line.native.getLineBaseline(0) + metrics.textSize * 0.2f
                                    drawLine(palette.accent.copy(alpha = 0.6f), Offset(left, baseline), Offset(right, baseline),
                                        strokeWidth = metrics.textSize * 0.07f)
                                }
                            }
                        }
                        paragraph.drawLines(drawContext.canvas.nativeCanvas, piece.from, piece.to)
                    }
                }
                is PagePiece.Picture -> {
                    val image = (chapter.blocks[piece.block] as ReaderBlock.Picture).image
                    val description = image.alt.ifEmpty { stringResource(R.string.illustration) }
                    val bitmap = rememberBitmap(assetFile(image.file), image, piece.width)
                    Box(Modifier.offset { IntOffset((metrics.width - piece.width) / 2, piece.top) }
                        .size(with(density) { piece.width.toDp() }, with(density) { piece.height.toDp() })
                        .clip(RoundedCornerShape(2.dp)).background(palette.muted.copy(alpha = 0.12f))
                        .testTag("illustration").semantics { contentDescription = description }) {
                        if (bitmap != null) Image(bitmap.asImageBitmap(), null, Modifier.fillMaxSize(), contentScale = ContentScale.Fit)
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ReaderBookmarkSheet(book: Book, dismiss: () -> Unit, open: (Bookmark) -> Unit, remove: (Bookmark) -> Unit) {
    val texts = remember(book.id, book.packageVersion) { book.chapters.flatMap { it.segments }.associate { it.uid to it.text } }
    ModalBottomSheet(onDismissRequest = dismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(R.string.bookmark_count, book.bookmarks.size), Modifier.weight(1f), style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                IconButton(onClick = dismiss) { Icon(Icons.Rounded.Close, stringResource(R.string.bookmark_close)) }
            }
            if (book.bookmarks.isEmpty()) Text(stringResource(R.string.bookmarks_empty), color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(vertical = 32.dp))
            else LazyColumn(Modifier.fillMaxWidth().weight(1f, fill = false).testTag("bookmark-history"), contentPadding = PaddingValues(bottom = 24.dp)) {
                items(book.bookmarks.asReversed(), key = { it.id }) { mark ->
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Surface(onClick = { open(mark) }, enabled = mark.resolved, shape = RoundedCornerShape(12.dp),
                            color = Color.Transparent, modifier = Modifier.weight(1f).testTag("bookmark-${mark.id}")) {
                            Column(Modifier.padding(vertical = 14.dp, horizontal = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                Text("${book.chapters.find { it.id == mark.chapterId }?.title ?: ""} · ${bookmarkTimestamp(mark.createdAt)}",
                                    style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                Text(texts[mark.anchor.uid] ?: mark.label, maxLines = 2, overflow = TextOverflow.Ellipsis)
                                if (!mark.resolved) Text(stringResource(R.string.bookmark_unresolved), color = MaterialTheme.colorScheme.error)
                            }
                        }
                        IconButton(onClick = { remove(mark) }) { Icon(Icons.Rounded.DeleteOutline, stringResource(R.string.bookmark_delete), tint = MaterialTheme.colorScheme.onSurfaceVariant) }
                    }
                    HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                }
            }
        }
    }
}
