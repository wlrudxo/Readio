package com.audiobookmaker.player

import androidx.compose.ui.res.stringResource
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalConfiguration
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.tween
import androidx.compose.foundation.gestures.animateScrollBy
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.filterNotNull
import kotlinx.coroutines.launch
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.io.File
import java.io.IOException
import java.time.format.FormatStyle

private val Ink: Color @Composable get() = MaterialTheme.colorScheme.onSurface
private val Paper: Color @Composable get() = MaterialTheme.colorScheme.background
private val Muted: Color @Composable get() = MaterialTheme.colorScheme.onSurfaceVariant

@Composable
fun ReadioTheme(dark: Boolean = isSystemInDarkTheme(), content: @Composable () -> Unit) {
    val colors = if (dark) darkColorScheme(
        primary = Color(0xFFA2B8FF), onPrimary = Color(0xFF17234B),
        primaryContainer = Color(0xFF242F4B), onPrimaryContainer = Color(0xFFDCE5FF),
        secondary = Color(0xFFB8C5E1), onSecondary = Color(0xFF202C43),
        secondaryContainer = Color(0xFF2A3448), onSecondaryContainer = Color(0xFFE1E7F5),
        tertiary = Color(0xFFA2B8FF), onTertiary = Color(0xFF17234B),
        tertiaryContainer = Color(0xFF242F4B), onTertiaryContainer = Color(0xFFDCE5FF),
        background = Color(0xFF12151C), onBackground = Color(0xFFEEF1F7),
        surface = Color(0xFF1C212C), onSurface = Color(0xFFEEF1F7),
        surfaceVariant = Color(0xFF303747), onSurfaceVariant = Color(0xFFA4ADBF),
        surfaceTint = Color(0xFFA2B8FF), outline = Color(0xFF7D889E), outlineVariant = Color(0xFF303747),
        inverseSurface = Color(0xFFEEF1F7), inverseOnSurface = Color(0xFF171B24), inversePrimary = Color(0xFF315BE8),
        surfaceDim = Color(0xFF12151C), surfaceBright = Color(0xFF303747),
        surfaceContainerLowest = Color(0xFF0D1016), surfaceContainerLow = Color(0xFF181D26),
        surfaceContainer = Color(0xFF1C212C), surfaceContainerHigh = Color(0xFF242B38),
        surfaceContainerHighest = Color(0xFF303747))
    else lightColorScheme(
        primary = Color(0xFF315BE8), onPrimary = Color.White,
        primaryContainer = Color(0xFFE8EEFF), onPrimaryContainer = Color(0xFF233C89),
        secondary = Color(0xFF52627D), onSecondary = Color.White,
        secondaryContainer = Color(0xFFE8EDF5), onSecondaryContainer = Color(0xFF26364F),
        tertiary = Color(0xFF315BE8), onTertiary = Color.White,
        tertiaryContainer = Color(0xFFE8EEFF), onTertiaryContainer = Color(0xFF233C89),
        background = Color(0xFFF6F7F9), onBackground = Color(0xFF171B24),
        surface = Color.White, onSurface = Color(0xFF171B24),
        surfaceVariant = Color(0xFFE8ECF2), onSurfaceVariant = Color(0xFF626B7C),
        surfaceTint = Color(0xFF315BE8), outline = Color(0xFF747E90), outlineVariant = Color(0xFFDCE1E9),
        inverseSurface = Color(0xFF252B37), inverseOnSurface = Color(0xFFEEF1F7), inversePrimary = Color(0xFFA2B8FF),
        surfaceDim = Color(0xFFE0E4EB), surfaceBright = Color.White,
        surfaceContainerLowest = Color.White, surfaceContainerLow = Color(0xFFF6F7F9),
        surfaceContainer = Color(0xFFF0F2F6), surfaceContainerHigh = Color(0xFFE8ECF2),
        surfaceContainerHighest = Color(0xFFE1E6EF))
    MaterialTheme(colorScheme = colors, shapes = Shapes(
        small = RoundedCornerShape(10.dp), medium = RoundedCornerShape(16.dp),
        large = RoundedCornerShape(20.dp), extraLarge = RoundedCornerShape(24.dp)), content = content)
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun BooksApp(vm: BooksViewModel = viewModel()) {
    val context = LocalContext.current
    val books by vm.library.books.collectAsStateWithLifecycle()
    val catalog by vm.cloud.catalog.collectAsStateWithLifecycle()
    val transfer by vm.cloud.transfer.collectAsStateWithLifecycle()
    val cloudStatus by vm.cloud.status.collectAsStateWithLifecycle()
    val pins by vm.cloud.pins.collectAsStateWithLifecycle()
    val waiting by vm.cloud.waiting.collectAsStateWithLifecycle()
    val readingJump by vm.readingJump.collectAsStateWithLifecycle()
    val entries = remember(books, catalog) { mergeShelf(books, catalog) }
    val pendingUpdate by vm.pendingUpdate.collectAsStateWithLifecycle()
    val loadState by vm.library.loadState.collectAsStateWithLifecycle()
    val state by PlaybackState.snapshot.collectAsStateWithLifecycle()
    val busy by vm.busy.collectAsStateWithLifecycle()
    val error by vm.library.error.collectAsStateWithLifecycle()
    val notice by vm.notice.collectAsStateWithLifecycle()
    val connected by vm.connected.collectAsStateWithLifecycle()
    var selectedId by rememberSaveable { mutableStateOf<String?>(null) }
    var showPlayer by rememberSaveable { mutableStateOf(false) }
    var readingChapter by rememberSaveable { mutableStateOf<String?>(null) }
    var readerRevision by rememberSaveable { mutableIntStateOf(0) }
    var appSettings by rememberSaveable { mutableStateOf(false) }
    var playerSettings by rememberSaveable { mutableStateOf(false) }
    val settingsPage = if (playerSettings) SettingsPage.PLAYER else if (appSettings) SettingsPage.APP else null
    var shelfQuery by rememberSaveable { mutableStateOf("") }
    var shelfTitleOrder by rememberSaveable { mutableStateOf(false) }
    var shelfFilter by rememberSaveable { mutableStateOf(ShelfFilter.ALL) }
    val shelfGrid = rememberLazyGridState()
    var bookMenu by remember { mutableStateOf(false) }
    var showBookmarks by rememberSaveable(selectedId) { mutableStateOf(false) }
    var showScraps by rememberSaveable(selectedId) { mutableStateOf(false) }
    var renameBook by remember { mutableStateOf<Book?>(null) }
    var deleteBook by remember { mutableStateOf<Book?>(null) }
    val selected = books.find { it.id == selectedId }
    SideEffect { vm.selectedBookId = selectedId }
    val currentBook = books.find { it.id == state.bookId }
    val snackbar = remember { SnackbarHostState() }
    val packagePicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument(), vm::choosePackage)
    val syncStatus by vm.sync.status.collectAsStateWithLifecycle()
    val conflicts by vm.sync.conflicts.collectAsStateWithLifecycle()
    LifecycleEventEffect(Lifecycle.Event.ON_START) { vm.syncNow(context.getString(R.string.sync_from)) }
    LifecycleEventEffect(Lifecycle.Event.ON_STOP) { vm.syncNow(context.getString(R.string.sync_to), refreshCatalog = false) }
    fun pickPackage() = packagePicker.launch(arrayOf("*/*"))
    fun goBack() {
        if (playerSettings) playerSettings = false
        else if (appSettings) appSettings = false
        else if (readingChapter != null) readingChapter = null
        else { vm.closePlayback(); selectedId = null; showPlayer = false }
    }
    BackHandler(selectedId != null || settingsPage != null) {
        if (busy == null) goBack()
    }
    fun navigate(book: Book, opened: Boolean) {
        val readable = !book.hasAudio || book.chapters.single { it.id == book.chapterId }.audio == null
        if (state.bookId != null && (state.bookId != book.id || !book.hasAudio)) vm.closePlayback()
        selectedId = book.id; showPlayer = opened && !readable
        readingChapter = if (readable) book.readingChapterId else null
        if (readable && readingChapter == null) vm.library.reportError(context.getString(R.string.reading_missing))
    }
    fun selectEntry(entry: ShelfEntry) {
        when (openPackageAction(entry, vm.wifi(), vm.cloud.source.configured())) {
            OpenPackageAction.ASK_UPDATE -> vm.pendingUpdate.value = entry to context.getString(R.string.no_wifi)
            OpenPackageAction.UPDATE -> vm.visitEntry(entry, true, ::navigate)
            else -> vm.visitEntry(entry, false, ::navigate)
        }
    }
    LaunchedEffect(readingJump) { readingJump?.let { (bookId, chapterId) ->
        selectedId = bookId; readingChapter = chapterId; showPlayer = false
        readerRevision++
        vm.readingJump.value = null
    } }
    LaunchedEffect(syncStatus, cloudStatus) {
        if ((syncStatus == SyncStatus.Disconnected || cloudStatus == SyncStatus.Disconnected) && CloudConnectionNotice.claim())
            vm.notice.value = context.getString(R.string.drive_permission)
    }
    LaunchedEffect(notice) { notice?.let { snackbar.showSnackbar(it); vm.notice.value = null } }
    LaunchedEffect(state.bookId, state.readingChapterId) {
        if (state.bookId == selectedId && state.readingChapterId != null) {
            readingChapter = state.readingChapterId; showPlayer = false
        }
    }
    LaunchedEffect(books, selectedId, loadState) {
        if (loadState == LibraryLoadState.READY && selectedId != null && books.none { it.id == selectedId }) {
            selectedId = null; showPlayer = false; readingChapter = null
        }
        if (selected != null && readingChapter != null && selected.chapters.none { it.id == readingChapter }) {
            readingChapter = null; showPlayer = false
            vm.library.reportError(context.getString(R.string.chapter_missing))
        }
    }
    val bookActions: @Composable () -> Unit = { if (selected != null) Box {
        IconButton(onClick = { bookMenu = true }, enabled = busy == null) { Icon(Icons.Rounded.MoreVert, stringResource(R.string.manage_book)) }
        DropdownMenu(expanded = bookMenu, onDismissRequest = { bookMenu = false }) {
            if (showPlayer || readingChapter != null) DropdownMenuItem(text = { Text(stringResource(R.string.book_info)) },
                leadingIcon = { Icon(Icons.Rounded.Info, null) }, onClick = {
                bookMenu = false; readingChapter = null; showPlayer = false
            })
            DropdownMenuItem(text = { Text(stringResource(R.string.clips)) }, leadingIcon = { Icon(Icons.Rounded.CollectionsBookmark, null) }, onClick = {
                bookMenu = false; showScraps = true
            })
            DropdownMenuItem(text = { Text(stringResource(R.string.import_package)) }, enabled = connected, onClick = {
                bookMenu = false; pickPackage()
            })
            DropdownMenuItem(text = { Text(stringResource(R.string.rename)) }, onClick = { bookMenu = false; renameBook = selected })
            if (vm.driveEnabled) DropdownMenuItem(text = { Text(if (selected.id in pins) stringResource(R.string.unpin) else stringResource(R.string.pin)) },
                onClick = { bookMenu = false; vm.pin(selected.id, selected.id !in pins) })
            entries.singleOrNull { it.id == selected.id && it.updateAvailable }?.let { entry ->
                DropdownMenuItem(text = { Text(stringResource(R.string.get_update, entry.cloud!!.version)) },
                    onClick = { bookMenu = false; selectEntry(entry) })
            }
            DropdownMenuItem(text = { Text(stringResource(R.string.remove_local)) }, onClick = { bookMenu = false; deleteBook = selected }, enabled = connected)
        }
    } }
    val readerLayout by vm.settings.readerLayout.collectAsStateWithLifecycle()
    val pageReading = settingsPage == null && readingChapter != null && selected != null && readerLayout.pageMode &&
        loadState == LibraryLoadState.READY
    Scaffold(
        containerColor = if (pageReading) readerLayout.theme.palette(isSystemInDarkTheme()).background else MaterialTheme.colorScheme.background,
        snackbarHost = { if (!showPlayer) SnackbarHost(snackbar) },
        topBar = {
            if (!pageReading) Column {
            TopAppBar(title = {
                if (settingsPage != null) Text(stringResource(settingsPage.title), fontWeight = FontWeight.Bold)
                else Column {
                    Text(selected?.title ?: stringResource(R.string.app_name), fontWeight = FontWeight.Bold, maxLines = 1,
                        overflow = TextOverflow.Ellipsis, modifier = Modifier.testTag("viewer-title"))
                    if (selected != null && (showPlayer || readingChapter != null)) {
                        val chapterId = readingChapter ?: if (state.hasQueueFor(selected.id)) state.chapterId else selected.chapterId
                        Text(selected.chapters.find { it.id == chapterId }?.title ?: stringResource(R.string.check_chapter),
                            style = MaterialTheme.typography.bodySmall, color = Muted, maxLines = 1,
                            overflow = TextOverflow.Ellipsis, modifier = Modifier.testTag("viewer-chapter"))
                    }
                }
            },
                navigationIcon = {
                    if (selected != null || settingsPage != null) IconButton(enabled = busy == null, onClick = {
                        goBack()
                    }) { Icon(Icons.Rounded.ArrowBack, stringResource(R.string.back)) }
                },
                actions = {
                    if (settingsPage != null) return@TopAppBar
                    if (selected == null) {
                        IconButton(enabled = busy == null && connected, onClick = { pickPackage() }) { Icon(Icons.Rounded.Add, stringResource(R.string.import_package)) }
                        IconButton(enabled = busy == null, onClick = { appSettings = true }) { Icon(Icons.Rounded.Settings, stringResource(R.string.settings)) }
                    }
                    if (selected != null) IconButton(enabled = busy == null, onClick = { playerSettings = true }) { Icon(Icons.Rounded.Tune, stringResource(R.string.player_settings)) }
                    bookActions()
                },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = Paper))
                if (syncStatus == SyncStatus.Syncing || cloudStatus == SyncStatus.Syncing) {
                    Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp).testTag("sync-progress"),
                        verticalAlignment = Alignment.CenterVertically) {
                        CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 2.dp)
                        Text(stringResource(R.string.syncing), Modifier.padding(start = 8.dp), style = MaterialTheme.typography.labelMedium, color = Muted)
                    }
                }
                ((cloudStatus as? SyncStatus.Failed) ?: (syncStatus as? SyncStatus.Failed))?.let { failed ->
                    Text(stringResource(R.string.sync_failed, failed.message), Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp),
                        style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.error, maxLines = 2)
                }
                if (state.sleepRemainingMs != null || state.sleepAtChapterEnd) {
                    Surface(color = MaterialTheme.colorScheme.primaryContainer) {
                        Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 8.dp).testTag("sleep-countdown"), verticalAlignment = Alignment.CenterVertically) {
                            Icon(Icons.Rounded.Bedtime, null, Modifier.size(18.dp))
                            Text(stringResource(R.string.sleep_status, state.sleepRemainingMs?.let { formatTime(((it + 999) / 1000) * 1000) } ?: stringResource(R.string.chapter_end)),
                                Modifier.weight(1f).padding(horizontal = 8.dp), fontWeight = FontWeight.SemiBold)
                            IconButton(onClick = { vm.sleep(0) }, enabled = connected) { Icon(Icons.Rounded.Close, stringResource(R.string.sleep_cancel)) }
                        }
                    }
                }
            }
        },
        bottomBar = {
            if (!pageReading && !showPlayer && settingsPage == null && currentBook != null && selected?.id == currentBook.id && state.hasQueueFor(currentBook.id) && state.readingChapterId == null) {
                Surface(color = MaterialTheme.colorScheme.surface, shape = RoundedCornerShape(16.dp),
                    modifier = Modifier.navigationBarsPadding().padding(horizontal = 16.dp, vertical = 8.dp)) {
                    Row(Modifier.fillMaxWidth().testTag("mini-player").clickable { selectedId = currentBook.id; readingChapter = null; showPlayer = true }.padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Rounded.Headphones, null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.padding(8.dp))
                        Column(Modifier.weight(1f)) {
                            Text(currentBook.title, maxLines = 1, overflow = TextOverflow.Ellipsis, fontWeight = FontWeight.SemiBold)
                            Text(formatTime(state.positionMs) + " · " + if (state.isPlaying) stringResource(R.string.listening) else stringResource(R.string.pause), color = Muted, style = MaterialTheme.typography.bodySmall)
                        }
                        FilledIconButton(onClick = vm::toggle, shape = RoundedCornerShape(14.dp), modifier = Modifier.size(48.dp)) {
                            Icon(if (state.isPlaying && state.repeatingUid == null) Icons.Rounded.Pause else Icons.Rounded.PlayArrow,
                                if (state.repeatingUid != null) stringResource(R.string.resume_normal) else if (state.isPlaying) stringResource(R.string.pause) else stringResource(R.string.play))
                        }
                    }
                }
            }
        },
    ) { padding ->
        Box(Modifier.fillMaxSize().padding(padding)) {
            when {
                loadState == LibraryLoadState.LOADING -> Column(
                    Modifier.align(Alignment.Center), horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(16.dp),
                ) {
                    CircularProgressIndicator(Modifier.size(28.dp))
                    Text(stringResource(R.string.shelf_loading), color = Muted)
                }
                loadState == LibraryLoadState.FAILED -> Text(stringResource(R.string.shelf_failed), Modifier.align(Alignment.Center), color = Muted)
                settingsPage == SettingsPage.PLAYER -> PlayerSettingsScreen(vm)
                settingsPage == SettingsPage.APP -> AppSettingsScreen(vm) { playerSettings = true }
                pageReading -> key(readerRevision, selected!!.id) {
                    PagedReader(selected, readingChapter!!, vm, { readingChapter = it }, { readingChapter = null; showPlayer = true },
                        { if (busy == null) goBack() }, { playerSettings = true }, bookActions)
                }
                readingChapter != null && selected != null -> key(readerRevision) {
                    ReaderScreen(selected, readingChapter!!, vm, { readingChapter = it }) {
                        readingChapter = null; showPlayer = true
                    }
                }
                showPlayer && selected != null -> PlayerScreen(selected, state, vm, connected) { showBookmarks = true }
                selected != null -> DetailScreen(selected, vm, connected, { showBookmarks = true }, {
                    if (selected.readingChapterId != null) readingChapter = selected.readingChapterId
                    else vm.library.reportError(context.getString(R.string.reading_missing))
                }) { chapter, position ->
                    vm.open(selected, chapter, position); showPlayer = true
                }
                else -> ShelfScreen(entries, shelfGrid, vm.library, vm.cloud, waiting, pins, transfer, ::selectEntry, { pickPackage() },
                    shelfQuery, { if (shelfQuery != it) { shelfQuery = it; shelfGrid.requestScrollToItem(0) } },
                    shelfTitleOrder, { shelfTitleOrder = !shelfTitleOrder; shelfGrid.requestScrollToItem(0) },
                    shelfFilter, { if (shelfFilter != it) { shelfFilter = it; shelfGrid.requestScrollToItem(0) } })
            }
            // Keep save feedback away from playback controls so repeated bookmark taps remain reachable.
            if (showPlayer) SnackbarHost(snackbar, Modifier.align(Alignment.TopCenter))
            if (busy != null) Surface(Modifier.align(Alignment.Center), shape = RoundedCornerShape(16.dp), shadowElevation = 8.dp) {
                Column(Modifier.padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    if (transfer != null) {
                        val active = transfer!!
                        Text(if (active.importing) stringResource(R.string.package_checking) else stringResource(R.string.download_progress, byteLabel(active.bytes), byteLabel(active.total)))
                        LinearProgressIndicator(progress = { if (active.total == 0L) 0f else active.bytes.toFloat() / active.total },
                            modifier = Modifier.testTag("cloud-download-progress"))
                        if (!active.importing) TextButton(onClick = vm::cancelDownload) { Text(stringResource(R.string.download_cancel)) }
                    } else Row(verticalAlignment = Alignment.CenterVertically) {
                        CircularProgressIndicator(Modifier.size(24.dp)); Spacer(Modifier.width(16.dp)); Text(busy!!)
                    }
                }
            }
        }
    }
    pendingUpdate?.let { (entry, reason) ->
        AlertDialog(onDismissRequest = { vm.pendingUpdate.value = null }, title = { Text(stringResource(R.string.update_available)) },
            text = { Text(stringResource(R.string.update_prompt, reason, entry.cloud!!.version, byteLabel(entry.cloud.packageBytes))) },
            confirmButton = { TextButton(onClick = { vm.pendingUpdate.value = null; vm.visitEntry(entry, true, ::navigate) }) { Text(stringResource(R.string.download)) } },
            dismissButton = { TextButton(onClick = { vm.pendingUpdate.value = null; vm.visitEntry(entry, false, ::navigate) }) { Text(stringResource(R.string.open_existing)) } })
    }
    if (error != null) AlertDialog(onDismissRequest = { vm.library.reportError(null) }, title = { Text(stringResource(R.string.error_title)) },
        text = { Text(error!!) }, confirmButton = { TextButton(onClick = { vm.library.reportError(null) }) { Text(stringResource(R.string.confirm)) } })
    // Asked only inside the book it concerns, so other books on the shelf stay usable.
    conflicts.firstOrNull { it.bookId == selectedId }?.let { conflict ->
        AlertDialog(onDismissRequest = {}, title = { Text(if (conflict.record.kind == "reading") stringResource(R.string.choose_reading) else stringResource(R.string.choose_playback)) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOf(stringResource(R.string.this_device) to conflict.here, stringResource(R.string.cloud) to conflict.there).forEach { (label, value) ->
                        Row(Modifier.fillMaxWidth()) {
                            Text(label, Modifier.weight(1f), fontWeight = FontWeight.SemiBold)
                            Text(value, color = Muted)
                        }
                    }
                }
            },
            confirmButton = { TextButton(onClick = { vm.choosePosition(conflict, keepLocal = false) }, Modifier.testTag("position-move")) { Text(stringResource(R.string.use_cloud)) } },
            dismissButton = { TextButton(onClick = { vm.choosePosition(conflict, keepLocal = true) }, Modifier.testTag("position-keep")) { Text(stringResource(R.string.use_local)) } })
    }
    if (showBookmarks && selected != null) BookmarkHistorySheet(selected, connected,
        dismiss = { showBookmarks = false },
        open = { mark ->
            showBookmarks = false
            if (selected.chapters.single { it.id == mark.chapterId }.audio == null) vm.openSentence(selected, mark.anchor.uid)
            else {
                vm.open(selected, mark.chapterId, mark.positionMs)
                showPlayer = true
            }
        },
        remove = { mark -> vm.removeBookmark(selected, mark) })
    if (showScraps && selected != null) ScrapSheet(selected, vm, { showScraps = false },
        read = { sentence -> showScraps = false; vm.openSentence(selected, sentence.segmentUid) }) { sentence ->
        sentence.position?.let { position ->
            vm.open(selected, position.chapterId, position.positionMs)
            showScraps = false; readingChapter = null; showPlayer = true
        }
    }
    renameBook?.let { book ->
        var title by remember(book.id) { mutableStateOf(book.title) }
        AlertDialog(onDismissRequest = { renameBook = null }, title = { Text(stringResource(R.string.rename)) }, text = {
            OutlinedTextField(title, { title = it }, label = { Text(stringResource(R.string.book_title)) }, singleLine = true, modifier = Modifier.testTag("rename-title"))
        }, confirmButton = { TextButton(enabled = title.isNotBlank() && title.trim().length <= 200, onClick = { vm.rename(book, title); renameBook = null }) { Text(stringResource(R.string.save)) } },
            dismissButton = { TextButton(onClick = { renameBook = null }) { Text(stringResource(R.string.cancel)) } })
    }
    deleteBook?.let { book ->
        AlertDialog(onDismissRequest = { deleteBook = null }, title = { Text(stringResource(R.string.remove_local)) },
            text = { Text(stringResource(R.string.remove_prompt, book.title)) },
            confirmButton = { TextButton(onClick = { vm.delete(book); deleteBook = null }) { Text(stringResource(R.string.delete), color = MaterialTheme.colorScheme.error) } },
            dismissButton = { TextButton(onClick = { deleteBook = null }) { Text(stringResource(R.string.cancel)) } })
    }
}

@Composable
private fun DetailScreen(book: Book, vm: BooksViewModel, connected: Boolean, bookmarks: () -> Unit, read: () -> Unit, play: (String?, Long?) -> Unit) {
    val context = LocalContext.current
    val installed by produceState<Long?>(null, book.id, book.packageVersion) {
        value = vm.library.packageSizes(book.id)[book.id]
    }
    val notes by produceState(emptyList<AnnotatedString>(), book.id, book.packageVersion) {
        value = emptyList()
        val file = book.notesFile ?: return@produceState
        try {
            value = withContext(Dispatchers.IO) {
                bookNoteLines(vm.library.packageAsset(book, file).readText(Charsets.UTF_8))
            }
        } catch (error: IOException) {
            vm.library.reportError(context.getString(R.string.notes_error, error.message))
        }
    }
    LazyColumn(contentPadding = PaddingValues(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Cover(book, vm.library, Modifier.size(72.dp, 100.dp)); Spacer(Modifier.width(20.dp))
                Column(Modifier.weight(1f)) { Text(book.title, fontSize = 22.sp, fontWeight = FontWeight.Bold); Spacer(Modifier.height(8.dp))
                    Text(book.summary("\n"), color = Muted, style = MaterialTheme.typography.bodyMedium)
                    installed?.let { Text(stringResource(R.string.installed_size, byteLabel(it)), color = Muted, style = MaterialTheme.typography.bodyMedium) }
                }
            }
            Spacer(Modifier.height(24.dp))
            if (book.hasAudio) Button(onClick = { play(null, null) }, enabled = connected && book.positionError == null, shape = RoundedCornerShape(16.dp), modifier = Modifier.fillMaxWidth().height(52.dp)) {
                Icon(Icons.Rounded.PlayArrow, null); Spacer(Modifier.width(8.dp)); Text(if (book.lastPlayed > 0) stringResource(R.string.listen_resume) else stringResource(R.string.listen_start))
            }
            OutlinedButton(onClick = read, modifier = Modifier.fillMaxWidth().padding(top = 8.dp)) { Text(stringResource(R.string.read_text)) }
            book.positionError?.let { Text(stringResource(it), color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(top = 12.dp)) }
        }
        if (!book.description.isNullOrBlank()) {
            item { Text(stringResource(R.string.description), fontSize = 20.sp, fontWeight = FontWeight.Bold) }
            item { Text(book.description, style = MaterialTheme.typography.bodyMedium) }
        }
        if (notes.isNotEmpty()) {
            item { Text(stringResource(R.string.notes), fontSize = 20.sp, fontWeight = FontWeight.Bold) }
            items(notes) { Text(it, style = MaterialTheme.typography.bodyMedium) }
        }
        item { Text(stringResource(R.string.contents), fontSize = 20.sp, fontWeight = FontWeight.Bold) }
        itemsIndexed(book.chapters, key = { _, it -> it.id }) { index, chapter ->
            Surface(onClick = { play(chapter.id, 0) }, enabled = connected, shape = RoundedCornerShape(12.dp),
                color = if (chapter.id == book.chapterId && book.lastPlayed > 0) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surface) {
                Row(Modifier.padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("%02d".format(index + 1), color = MaterialTheme.colorScheme.primary, modifier = Modifier.width(36.dp))
                    Text(chapter.title, Modifier.weight(1f), maxLines = 2, overflow = TextOverflow.Ellipsis)
                    Text(if (chapter.audio != null) formatTime(chapter.durationMs) else stringResource(R.string.read), style = MaterialTheme.typography.labelSmall, modifier = Modifier.padding(start = 8.dp))
                }
            }
        }
        item {
            TextButton(onClick = bookmarks, modifier = Modifier.fillMaxWidth()) {
                Icon(Icons.Rounded.Bookmarks, null)
                Text(stringResource(R.string.bookmark_history_count, book.bookmarks.size), Modifier.padding(start = 8.dp))
            }
        }
    }
}

@Composable
internal fun bookmarkTimestamp(createdAt: Long?): String = createdAt?.let {
    DateTimeFormatter.ofLocalizedDateTime(FormatStyle.MEDIUM, FormatStyle.SHORT)
        .withLocale(LocalConfiguration.current.locales[0])
        .withZone(ZoneId.systemDefault()).format(Instant.ofEpochMilli(it))
} ?: stringResource(R.string.time_unknown)

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun BookmarkHistorySheet(book: Book, connected: Boolean, dismiss: () -> Unit,
    open: (Bookmark) -> Unit, remove: (Bookmark) -> Unit) {
    ModalBottomSheet(onDismissRequest = dismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        containerColor = MaterialTheme.colorScheme.surface) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(R.string.bookmark_history_count, book.bookmarks.size), Modifier.weight(1f), style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                IconButton(onClick = dismiss) { Icon(Icons.Rounded.Close, stringResource(R.string.bookmark_history_close)) }
            }
            Text(book.title, color = Muted, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(bottom = 12.dp))
            if (book.bookmarks.isEmpty()) {
                Text(stringResource(R.string.bookmarks_empty), color = Muted, modifier = Modifier.padding(vertical = 32.dp))
            } else LazyColumn(Modifier.fillMaxWidth().weight(1f, fill = false).testTag("bookmark-history"), contentPadding = PaddingValues(bottom = 24.dp)) {
                items(book.bookmarks.asReversed(), key = { it.id }) { mark ->
                    val chapter = book.chapters.find { it.id == mark.chapterId }
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f).clip(RoundedCornerShape(12.dp))
                            .clickable(enabled = mark.resolved && (chapter?.audio == null || connected)) { open(mark) }.testTag("bookmark-${mark.id}")
                            .padding(vertical = 16.dp, horizontal = 8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(bookmarkTimestamp(mark.createdAt), color = Muted, style = MaterialTheme.typography.bodySmall)
                            Text(chapter?.title ?: mark.label, fontWeight = FontWeight.SemiBold)
                            if (!mark.resolved) Text(stringResource(R.string.bookmark_unresolved), color = MaterialTheme.colorScheme.error)
                            else if (chapter?.audio != null) Text(formatTime(mark.positionMs), color = MaterialTheme.colorScheme.primary,
                                style = MaterialTheme.typography.bodyMedium)
                            else Text(chapter!!.segments.single { it.uid == mark.anchor.uid }.text,
                                maxLines = 2, overflow = TextOverflow.Ellipsis)
                        }
                        IconButton(onClick = { remove(mark) }, modifier = Modifier.testTag("remove-bookmark-${mark.id}")) {
                            Icon(Icons.Rounded.DeleteOutline, stringResource(R.string.bookmark_delete), tint = Muted)
                        }
                    }
                    HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun PlayerScreen(book: Book, state: PlaybackSnapshot, vm: BooksViewModel, connected: Boolean, bookmarks: () -> Unit) {
    val active = state.hasQueueFor(book.id)
    val chapter = book.chapters.find { it.id == if (active) state.chapterId else book.chapterId }
    val position = if (active) state.positionMs else book.positionMs
    val duration = chapter?.durationMs ?: 0
    var scrubbing by remember(book.id, chapter?.id) { mutableStateOf<Float?>(null) }
    var speedMenu by remember { mutableStateOf(false) }
    var timerMenu by remember { mutableStateOf(false) }
    var chapterMenu by remember { mutableStateOf(false) }
    val seekSeconds by vm.settings.seekSeconds.collectAsStateWithLifecycle()
    val textSize by vm.settings.textSize.collectAsStateWithLifecycle()
    val readerLayout by vm.settings.readerLayout.collectAsStateWithLifecycle()
    var selectedUid by remember(book.id, book.packageVersion, chapter?.id) { mutableStateOf<String?>(null) }
    var actionUid by remember(book.id, book.packageVersion, chapter?.id) { mutableStateOf<String?>(null) }
    val shownPosition = scrubbing?.toLong() ?: position
    Column(Modifier.fillMaxSize().padding(vertical = 4.dp), horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(4.dp)) {
        key(book.id, book.packageVersion, chapter?.id) {
            TranscriptPane(book.id, chapter?.id, shownPosition, vm.library, textSize, readerLayout,
                book.scraps.mapTo(HashSet()) { it.segmentUid }, { vm.library.packageAsset(book, it) }, Modifier.weight(1f).fillMaxWidth(),
                selectedUid = selectedUid, select = { selectedUid = it }, longPress = { selectedUid = it; actionUid = it })
        }
        Column(Modifier.padding(horizontal = 20.dp)) {
            HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            Slider(value = scrubbing ?: position.toFloat(), onValueChange = { scrubbing = it },
                onValueChangeFinished = { scrubbing?.let { vm.seek(it.toLong()) }; scrubbing = null },
                valueRange = 0f..duration.coerceAtLeast(1).toFloat(), enabled = active && connected,
                modifier = Modifier.testTag("seek"),
                thumb = { Box(Modifier.size(18.dp).background(MaterialTheme.colorScheme.primary, CircleShape).testTag("seek-thumb")) },
                track = {
                    Box(Modifier.fillMaxWidth().height(4.dp).background(MaterialTheme.colorScheme.surfaceVariant, CircleShape)) {
                        Box(Modifier.fillMaxWidth((shownPosition.toFloat() / duration.coerceAtLeast(1)).coerceIn(0f, 1f))
                            .fillMaxHeight().background(MaterialTheme.colorScheme.primary, CircleShape))
                    }
                })
            Row(Modifier.fillMaxWidth().testTag("playback-times"), horizontalArrangement = Arrangement.SpaceBetween) {
                Text("${formatTime(shownPosition)} / ${formatTime(duration)}", style = MaterialTheme.typography.labelMedium,
                    maxLines = 1, modifier = Modifier.testTag("position"))
                Text(if (chapter != null && book.positionError == null)
                    "-${formatTime(remainingListeningMs(book, chapter.id, shownPosition, if (active) state.speed else book.speed))}" else "—",
                    color = Muted, style = MaterialTheme.typography.labelMedium, maxLines = 1, modifier = Modifier.testTag("book-remaining"))
            }
        }
        book.positionError?.let { Text(stringResource(it), modifier = Modifier.padding(horizontal = 20.dp), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
        if (active && state.repeatingUid != null) Text(stringResource(R.string.repeating), color = MaterialTheme.colorScheme.primary,
            style = MaterialTheme.typography.labelMedium, modifier = Modifier.testTag("sentence-repeat"))
        Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp), horizontalArrangement = Arrangement.SpaceEvenly, verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { vm.stepSentence(book, false) }, enabled = active && connected) { Icon(Icons.Rounded.SkipPrevious, stringResource(R.string.sentence_previous)) }
            SeekButton(seekSeconds, false, active && connected, vm::back)
            FilledIconButton(onClick = { if (active) vm.toggle() else vm.open(book) }, enabled = connected && book.positionError == null,
                shape = RoundedCornerShape(18.dp), modifier = Modifier.size(56.dp)) {
                Icon(if (active && state.isPlaying && state.repeatingUid == null) Icons.Rounded.Pause else Icons.Rounded.PlayArrow,
                    if (active && state.repeatingUid != null) stringResource(R.string.resume_normal) else if (active && state.isPlaying) stringResource(R.string.pause) else stringResource(R.string.play), Modifier.size(30.dp))
            }
            SeekButton(seekSeconds, true, active && connected, vm::forward)
            IconButton(onClick = { vm.stepSentence(book, true) }, enabled = active && connected) { Icon(Icons.Rounded.SkipNext, stringResource(R.string.sentence_next)) }
        }
        Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp), horizontalArrangement = Arrangement.spacedBy(4.dp, Alignment.CenterHorizontally)) {
            PlayerAction(Icons.Rounded.FormatListBulleted, stringResource(R.string.contents), true) { chapterMenu = true }
            PlayerAction(Icons.Rounded.Speed, stringResource(R.string.speed), active, value = "${if (active) state.speed else book.speed}×") { speedMenu = true }
            PlayerAction(Icons.Rounded.Bedtime, stringResource(R.string.timer), active) { timerMenu = true }
            PlayerAction(Icons.Rounded.BookmarkAdd, stringResource(R.string.bookmark), active, onClick = vm::bookmark)
            PlayerAction(Icons.Rounded.Bookmarks, stringResource(R.string.bookmark_history), true, onClick = bookmarks)
        }
    }
    actionUid?.let { uid ->
        SentenceActions(book, chapter!!.segments.single { it.uid == uid }, vm,
            dismiss = { actionUid = null; selectedUid = null }, played = {})
    }
    if (speedMenu) SpeedSheet(state.speed, vm::speed) { speedMenu = false }
    if (timerMenu) SleepSheet(state, vm::sleep) { timerMenu = false }
    if (chapterMenu) ChapterSheet(book, chapter?.id, if (active && state.isPlaying) stringResource(R.string.listening) else stringResource(R.string.listened_here), { chapterMenu = false }) {
        vm.open(book, it, 0)
    }
}

@Composable
private fun SeekButton(seconds: Int, forward: Boolean, enabled: Boolean, onClick: () -> Unit) {
    val description = pluralStringResource(if (forward) R.plurals.seek_forward else R.plurals.seek_back, seconds, seconds)
    IconButton(onClick = onClick, enabled = enabled, modifier = Modifier.size(56.dp).clearAndSetSemantics {
        contentDescription = description
    }) {
        Box(contentAlignment = Alignment.Center) {
            Icon(Icons.Rounded.Replay, null, Modifier.size(48.dp).graphicsLayer { scaleX = if (forward) -1f else 1f })
            Text("$seconds", fontSize = 11.sp, fontWeight = FontWeight.Bold, modifier = Modifier.padding(top = 6.dp))
        }
    }
}

private data class ScriptContent(val script: ChapterScript = ChapterScript(emptyList(), emptyList()), val loading: Boolean = true, val error: String? = null) {
    val cues get() = script.cues
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun TranscriptPane(bookId: String, chapterId: String?, positionMs: Long?, library: LibraryRepository, textSize: Int, layout: ReaderLayoutSettings,
    scrapped: Set<String>, assetFile: (String) -> File, modifier: Modifier,
    selectedUid: String? = null, select: ((String?) -> Unit)? = null,
    readingUid: String? = null, onReading: ((String) -> Unit)? = null, longPress: (String) -> Unit) {
    val context = LocalContext.current
    val content by produceState(ScriptContent(), bookId, chapterId, layout.illustrations) {
        value = try {
            requireNotNull(chapterId) { context.getString(R.string.script_chapter_missing) }
            ScriptContent(library.chapterScript(bookId, chapterId, layout.illustrations), loading = false)
        } catch (e: CancellationException) { throw e }
        catch (e: Exception) { ScriptContent(loading = false, error = context.getString(R.string.script_error, e.displayMessage(context))) }
    }
    val listState = rememberLazyListState()
    val initialReadingUid = remember(bookId, chapterId) { readingUid }
    LaunchedEffect(content.script, initialReadingUid) {
        if (content.loading || content.error != null || onReading == null) return@LaunchedEffect
        val cue = content.cues.indexOfFirst { it.segmentUid == initialReadingUid }
        if (cue >= 0) listState.scrollToItem(content.script.itemIndexOfCue[cue])
        // Near the end the list may clamp the scroll, leaving an earlier sentence at the top.
        snapshotFlow {
            content.script.items.asSequence().drop(listState.firstVisibleItemIndex).filterIsInstance<ScriptItem.Sentence>()
                .firstOrNull()?.let { content.cues[it.cue].segmentUid }
        }.filterNotNull().distinctUntilChanged().drop(if (cue >= 0) 1 else 0).collect { onReading(it) }
    }
    // The sentence stays marked through the pause after it until the next one starts.
    val activeIndex = positionMs?.let { scriptAnchor(content.cues, it) } ?: -1
    var placed by remember(content.cues) { mutableStateOf(false) }
    LaunchedEffect(activeIndex, content.cues, selectedUid) {
        if (positionMs == null || selectedUid != null || content.cues.isEmpty()) return@LaunchedEffect
        val target = content.script.itemIndexOfCue[activeIndex.coerceAtLeast(0)]
        // Offset 0 is the follow line (the top content padding), so every sentence starts on the same line.
        val visible = listState.layoutInfo.visibleItemsInfo.find { it.index == target }
        if (placed && visible != null && layout.smoothFollow) listState.animateScrollBy(visible.offset.toFloat(), tween(600, easing = FastOutSlowInEasing))
        else listState.scrollToItem(target)
        placed = true
    }
    val palette = if (positionMs == null) layout.theme.palette(isSystemInDarkTheme()) else null
    val accent = palette?.accent ?: MaterialTheme.colorScheme.primary
    val selection = palette?.accent?.copy(alpha = 0.14f) ?: MaterialTheme.colorScheme.primaryContainer
    val scrapLine = accent.copy(alpha = 0.55f)
    var gallery by remember { mutableStateOf<ScriptIllustration?>(null) }
    gallery?.let { start -> IllustrationGallery(bookId, library, assetFile, start) { gallery = null } }
    Surface(modifier, color = palette?.background ?: Paper) { BoxWithConstraints {
        val following = positionMs != null && layout.followCenter
        val top = if (following) maxHeight * 0.4f else 20.dp
        val bottom = if (following) maxHeight * 0.6f else 20.dp
        when {
            content.loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
            content.error != null -> Box(Modifier.fillMaxSize().padding(20.dp), contentAlignment = Alignment.Center) { Text(content.error!!, color = MaterialTheme.colorScheme.error) }
            content.script.items.isEmpty() -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { Text(stringResource(R.string.no_text), color = palette?.muted ?: Muted) }
            else -> LazyColumn(Modifier.fillMaxSize().testTag("transcript"), state = listState,
                contentPadding = PaddingValues(top = top, bottom = bottom), verticalArrangement = Arrangement.spacedBy(layout.segmentSpacing.dp)) {
                itemsIndexed(content.script.items, key = { position, item ->
                    if (item is ScriptItem.Sentence) content.cues[item.cue].segmentUid else "illustration-$position" }) { _, item ->
                    if (item is ScriptItem.Illustration) {
                        IllustrationItem(item.image, assetFile(item.image.file), Modifier.padding(horizontal = layout.horizontalMargin.dp)) { gallery = item.image }
                        return@itemsIndexed
                    }
                    val index = (item as ScriptItem.Sentence).cue
                    val cue = content.cues[index]
                    Box(Modifier.testTag("sentence-${cue.segmentUid}")) {
                    // Color only: a bolder weight would rewrap the sentence and make the list jump.
                    ReaderText(cue.text, cue.ruby, textSize, layout.font.family,
                        color = palette?.ink ?: if (index == activeIndex) Ink else Muted,
                        underline = if (cue.segmentUid in scrapped) scrapLine else null,
                        modifier = Modifier.fillMaxWidth()
                            .combinedClickable(onLongClickLabel = stringResource(R.string.sentence_menu), onLongClick = { longPress(cue.segmentUid) },
                                onClick = { select?.invoke(if (cue.segmentUid == selectedUid) null else cue.segmentUid) })
                            .semantics { selected = cue.segmentUid == selectedUid }
                            .background(if (cue.segmentUid == selectedUid) selection else Color.Transparent)
                            .then(if (index == activeIndex) Modifier.testTag("active-script") else Modifier)
                            .drawBehind { if (index == activeIndex) drawRect(accent, size = Size(layout.horizontalMargin.coerceAtMost(3).dp.toPx(), size.height)) }
                            .padding(horizontal = layout.horizontalMargin.dp))
                    }
                }
            }
        }
    } }
}

@Composable
private fun RowScope.PlayerAction(icon: ImageVector, label: String, enabled: Boolean, value: String? = null, onClick: () -> Unit) {
    TextButton(onClick = onClick, enabled = enabled, modifier = Modifier.weight(1f).heightIn(min = 56.dp),
        shape = RoundedCornerShape(12.dp), contentPadding = PaddingValues(horizontal = 2.dp, vertical = 6.dp),
        colors = ButtonDefaults.textButtonColors(contentColor = Muted)) {
        Icon(icon, label, Modifier.size(22.dp))
        if (value != null) Text(value, fontSize = 14.sp, maxLines = 1, modifier = Modifier.padding(start = 6.dp))
    }
}


@Composable
private fun ReaderScreen(book: Book, chapterId: String, vm: BooksViewModel, select: (String) -> Unit, played: () -> Unit) {
    val index = book.chapters.indexOfFirst { it.id == chapterId }
    val size by vm.settings.textSize.collectAsStateWithLifecycle()
    val readerLayout by vm.settings.readerLayout.collectAsStateWithLifecycle()
    var actionUid by remember(book.id, book.packageVersion, chapterId) { mutableStateOf<String?>(null) }
    var chapterMenu by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxSize().padding(vertical = 4.dp)) {
        key(book.id, book.packageVersion, chapterId) {
            TranscriptPane(book.id, chapterId, null, vm.library, size, readerLayout,
                book.scraps.mapTo(HashSet()) { it.segmentUid }, { vm.library.packageAsset(book, it) }, Modifier.weight(1f).fillMaxWidth(),
                selectedUid = actionUid, readingUid = book.readingUid, onReading = { vm.readPosition(book, it) }, longPress = { actionUid = it })
        }
        Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp), horizontalArrangement = Arrangement.SpaceBetween) {
            TextButton(onClick = { select(book.chapters[index - 1].id) }, enabled = index > 0) { Text(stringResource(R.string.chapter_previous)) }
            TextButton(onClick = { chapterMenu = true }) {
                Icon(Icons.Rounded.FormatListBulleted, null, Modifier.size(18.dp)); Text(stringResource(R.string.contents), Modifier.padding(start = 6.dp))
            }
            TextButton(onClick = { select(book.chapters[index + 1].id) }, enabled = index < book.chapters.lastIndex) { Text(stringResource(R.string.chapter_next)) }
        }
    }
    if (chapterMenu) ChapterSheet(book, chapterId, stringResource(R.string.reading), { chapterMenu = false }, select)
    actionUid?.let { uid ->
        SentenceActions(book, book.chapters[index].segments.single { it.uid == uid }, vm,
            dismiss = { actionUid = null }, played = played)
    }
}
