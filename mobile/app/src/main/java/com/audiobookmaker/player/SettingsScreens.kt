package com.audiobookmaker.player

import androidx.compose.ui.res.stringResource
import android.app.Activity
import android.app.LocaleManager
import android.os.LocaleList
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.ui.semantics.Role
import android.os.StatFs
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.IntentSenderRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlin.math.roundToInt

@Composable
private fun LanguageSetting() {
    val context = LocalContext.current
    val manager = context.getSystemService(LocaleManager::class.java)
    val current = manager.applicationLocales[0]
    val system = stringResource(R.string.language_system)
    // Keep these choices in the same order as res/xml/locales_config.xml.
    val languages = remember { listOf(null, java.util.Locale.KOREAN, java.util.Locale.JAPANESE,
        java.util.Locale.SIMPLIFIED_CHINESE, java.util.Locale.ENGLISH) }
    var choosing by remember { mutableStateOf(false) }
    SettingCard {
        ListItem(headlineContent = { Text(stringResource(R.string.language)) },
            supportingContent = { Text(current?.getDisplayName(current) ?: system) },
            leadingContent = { Icon(Icons.Rounded.Language, null) },
            trailingContent = { Icon(Icons.Rounded.ChevronRight, null) },
            modifier = Modifier.clickable { choosing = true })
    }
    if (choosing) AlertDialog(onDismissRequest = { choosing = false },
        title = { Text(stringResource(R.string.language)) },
        text = {
            Column(Modifier.selectableGroup().verticalScroll(rememberScrollState())) {
                languages.forEach { locale ->
                    val selected = current?.language == locale?.language
                    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).selectable(
                        selected = selected, role = Role.RadioButton, onClick = {
                            choosing = false
                            manager.applicationLocales = if (locale == null) LocaleList.getEmptyLocaleList() else LocaleList(locale)
                        }), verticalAlignment = Alignment.CenterVertically) {
                        RadioButton(selected = selected, onClick = null)
                        Text(locale?.getDisplayName(locale) ?: system, Modifier.padding(start = 12.dp))
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = { choosing = false }) { Text(stringResource(R.string.cancel)) } })
}

/** Settings pages opened by navigation, not dialogs. App settings reach the player settings too. */
enum class SettingsPage(@androidx.annotation.StringRes val title: Int) { APP(R.string.settings), PLAYER(R.string.player_settings) }

@Composable
private fun SectionTitle(text: String) {
    Text(text, Modifier.padding(start = 20.dp, end = 20.dp, top = 24.dp, bottom = 8.dp),
        style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.primary)
}

@Composable
private fun SettingCard(content: @Composable ColumnScope.() -> Unit) {
    Surface(Modifier.fillMaxWidth().padding(horizontal = 16.dp), shape = RoundedCornerShape(16.dp),
        color = MaterialTheme.colorScheme.surface) {
        Column(Modifier.padding(vertical = 4.dp), content = content)
    }
}

@Composable
@OptIn(ExperimentalLayoutApi::class)
internal fun AppSettingsScreen(vm: BooksViewModel, openPlayer: () -> Unit) {
    val limit by vm.cloud.limit.collectAsStateWithLifecycle()
    val signedIn by vm.googleDriveSignedIn.collectAsStateWithLifecycle()
    val status by vm.sync.status.collectAsStateWithLifecycle()
    val consent = rememberLauncherForActivityResult(ActivityResultContracts.StartIntentSenderForResult()) { result ->
        if (result.resultCode == Activity.RESULT_OK) vm.finishGoogleDriveSignIn(result.data)
    }
    val context = LocalContext.current
    val books by vm.library.books.collectAsStateWithLifecycle()
    val packages = remember(books) { books.map { it.id to it.packageVersion } }
    val storage by produceState<Pair<Long, Long>?>(null, packages, limit) {
        val used = vm.library.packageSizes().values.sum()
        value = used to withContext(Dispatchers.IO) { StatFs(context.filesDir.path).availableBytes }
    }
    val version = remember { requireNotNull(context.packageManager.getPackageInfo(context.packageName, 0).versionName) }
    var notices by remember { mutableStateOf<String?>(null) }
    if (notices != null) {
        AlertDialog(onDismissRequest = { notices = null }, title = { Text(stringResource(R.string.licenses)) },
            text = { Text(notices!!, Modifier.heightIn(max = 400.dp).verticalScroll(rememberScrollState()),
                style = MaterialTheme.typography.bodySmall) },
            confirmButton = { TextButton(onClick = { notices = null }) { Text(stringResource(R.string.close)) } })
    }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(bottom = 32.dp)) {
        LanguageSetting()
        SectionTitle(stringResource(R.string.settings_media))
        SettingCard {
            ListItem(headlineContent = { Text(stringResource(R.string.player_settings)) },
                supportingContent = { Text(stringResource(R.string.settings_summary)) },
                leadingContent = { Icon(Icons.Rounded.Tune, null) },
                trailingContent = { Icon(Icons.Rounded.ChevronRight, null) },
                colors = ListItemDefaults.colors(containerColor = MaterialTheme.colorScheme.surface),
                modifier = Modifier.clickable(onClick = openPlayer).testTag("open-player-settings"))
        }
        SectionTitle(stringResource(R.string.storage))
        storage?.let { (used, free) ->
            Text(stringResource(R.string.storage_usage, byteLabel(used), byteLabel(free)),
                Modifier.padding(horizontal = 20.dp, vertical = 8.dp))
        }
        if (vm.driveEnabled) {
            SettingCard {
                Text(stringResource(R.string.storage_limit), Modifier.padding(horizontal = 16.dp, vertical = 8.dp))
                storage?.first?.takeIf { limit > 0 && it > limit }?.let { used ->
                    Text(stringResource(R.string.storage_excess, byteLabel(used - limit)), Modifier.padding(horizontal = 16.dp),
                        color = MaterialTheme.colorScheme.error)
                }
                FlowRow(Modifier.padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOf(1L, 2L, 4L, 8L, 0L).forEach { gb ->
                        val bytes = gb * 1024 * 1024 * 1024
                        FilterChip(selected = limit == bytes, onClick = { vm.storageLimit(bytes) },
                            label = { Text(if (gb == 0L) stringResource(R.string.storage_unlimited) else "${gb}GB") })
                    }
                }
                Text(stringResource(R.string.storage_policy),
                    Modifier.padding(16.dp), style = MaterialTheme.typography.bodySmall)
            }
            SectionTitle(stringResource(R.string.sync_pc))
            SettingCard {
                ListItem(headlineContent = { Text(stringResource(R.string.google_drive)) },
                    supportingContent = {
                        Text(if (signedIn) stringResource(R.string.sync_connected) else stringResource(R.string.sync_info),
                            modifier = Modifier.testTag("google-drive-state"))
                    },
                    leadingContent = { Icon(if (signedIn) Icons.Rounded.CloudDone else Icons.Rounded.CloudOff, null) },
                    colors = ListItemDefaults.colors(containerColor = MaterialTheme.colorScheme.surface))
                if (signedIn) {
                    val (label, error) = when (val current = status) {
                        SyncStatus.Disconnected -> stringResource(R.string.sync_reconnect) to true
                        SyncStatus.Off -> stringResource(R.string.off) to false
                        SyncStatus.Syncing -> stringResource(R.string.syncing) to false
                        is SyncStatus.Done -> (if (current.at == 0L) stringResource(R.string.sync_never) else stringResource(R.string.sync_last, bookmarkTimestamp(current.at))) to false
                        is SyncStatus.Failed -> stringResource(R.string.sync_error, current.message) to true
                    }
                    Text(label, Modifier.padding(horizontal = 16.dp).testTag("sync-status"), style = MaterialTheme.typography.bodySmall,
                        color = if (error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant)
                }
                Row(Modifier.fillMaxWidth().padding(16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                    if (signedIn) {
                        TextButton(onClick = vm::signOutGoogleDrive) { Text(stringResource(R.string.sign_out)) }
                        Button(onClick = { vm.syncNow() }, enabled = status != SyncStatus.Syncing) {
                            Icon(Icons.Rounded.Sync, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp)); Text(stringResource(R.string.sync_now))
                        }
                    } else Button(onClick = {
                        vm.signInGoogleDrive { consent.launch(IntentSenderRequest.Builder(it.intentSender).build()) }
                    }) { Text(stringResource(R.string.sign_in)) }
                }
            }
        }
        SectionTitle(stringResource(R.string.about))
        SettingCard {
            ListItem(headlineContent = { Text(stringResource(R.string.app_name)) }, supportingContent = { Text(stringResource(R.string.app_version, version)) },
                leadingContent = { Icon(Icons.Rounded.Info, null) },
                colors = ListItemDefaults.colors(containerColor = MaterialTheme.colorScheme.surface))
        }
        TextButton(onClick = {
            notices = context.assets.open("THIRD_PARTY_NOTICES.txt").bufferedReader().use { it.readText() }
        }, modifier = Modifier.padding(horizontal = 16.dp)) { Text(stringResource(R.string.licenses)) }
    }
}

/** Every change is saved at once; sliders save when released and preview while dragging. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun PlayerSettingsScreen(vm: BooksViewModel) {
    // Local copies keep rapid taps and drags ahead of the saved values; every change writes all of them.
    var seek by remember { mutableIntStateOf(vm.settings.seekSeconds.value) }
    var size by remember { mutableIntStateOf(vm.settings.textSize.value) }
    var spacing by remember { mutableIntStateOf(vm.settings.readerLayout.value.segmentSpacing) }
    var margin by remember { mutableIntStateOf(vm.settings.readerLayout.value.horizontalMargin) }
    var font by remember { mutableStateOf(vm.settings.readerLayout.value.font) }
    var followCenter by remember { mutableStateOf(vm.settings.readerLayout.value.followCenter) }
    var smoothFollow by remember { mutableStateOf(vm.settings.readerLayout.value.smoothFollow) }
    var illustrations by remember { mutableStateOf(vm.settings.readerLayout.value.illustrations) }
    var pageMode by remember { mutableStateOf(vm.settings.readerLayout.value.pageMode) }
    var volumeKeys by remember { mutableStateOf(vm.settings.readerLayout.value.volumeKeys) }
    var theme by remember { mutableStateOf(vm.settings.readerLayout.value.theme) }
    fun save() = vm.applySettings(seek, size, ReaderLayoutSettings(spacing, margin, font, followCenter, smoothFollow, illustrations,
        pageMode, volumeKeys, theme))
    val palette = theme.palette(isSystemInDarkTheme())
    Column(Modifier.fillMaxSize()) {
        Surface(color = palette.background, shadowElevation = 2.dp) {
            Column(Modifier.fillMaxWidth().padding(horizontal = margin.dp, vertical = 16.dp).testTag("reader-preview"),
                verticalArrangement = Arrangement.spacedBy((if (pageMode) spacing / 2 else spacing).dp)) {
                ReaderText(stringResource(R.string.ruby_sample),
                    listOf(RubyAnnotation(5, 6, stringResource(R.string.ruby_reading))), size, font.family,
                    palette.ink, fontWeight = if (pageMode) FontWeight.Normal else FontWeight.SemiBold)
                ReaderText(stringResource(R.string.reader_preview), emptyList(), size, font.family, if (pageMode) palette.ink else palette.muted)
            }
        }
        Column(Modifier.fillMaxWidth().weight(1f).verticalScroll(rememberScrollState()).padding(bottom = 32.dp)) {
            SectionTitle(stringResource(R.string.reader_screen))
            SettingCard {
                Column(Modifier.padding(horizontal = 16.dp, vertical = 12.dp)) {
                    Text(stringResource(R.string.reader_navigation), style = MaterialTheme.typography.bodyLarge)
                    Row(Modifier.padding(top = 8.dp).testTag("page-mode-setting"), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(selected = pageMode, onClick = { pageMode = true; save() }, label = { Text(stringResource(R.string.reader_pages)) })
                        FilterChip(selected = !pageMode, onClick = { pageMode = false; save() }, label = { Text(stringResource(R.string.reader_scroll)) })
                    }
                }
                HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.outlineVariant)
                Column(Modifier.padding(horizontal = 16.dp, vertical = 12.dp)) {
                    Text(stringResource(R.string.reader_background), style = MaterialTheme.typography.bodyLarge)
                    Row(Modifier.padding(top = 8.dp).testTag("reader-theme-setting"), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        val dark = isSystemInDarkTheme()
                        ReaderTheme.entries.forEach { option ->
                            val colors = option.palette(dark)
                            val description = stringResource(R.string.reader_background_name, stringResource(option.label))
                            Column(horizontalAlignment = Alignment.CenterHorizontally,
                                modifier = Modifier.clip(RoundedCornerShape(12.dp)).clickable { theme = option; save() }.padding(4.dp)
                                    .semantics { contentDescription = description; selected = theme == option }) {
                                Box(Modifier.size(52.dp, 40.dp).background(colors.background, RoundedCornerShape(10.dp))
                                    .border(if (theme == option) 2.dp else 1.dp,
                                        if (theme == option) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outlineVariant,
                                        RoundedCornerShape(10.dp)), contentAlignment = Alignment.Center) {
                                    Text(stringResource(R.string.theme_sample), color = colors.ink, fontFamily = font.family)
                                }
                                Text(stringResource(option.label), Modifier.padding(top = 4.dp), style = MaterialTheme.typography.labelMedium)
                            }
                        }
                    }
                }
                HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.outlineVariant)
                Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(R.string.reader_volume), style = MaterialTheme.typography.bodyLarge)
                        Text(stringResource(R.string.reader_volume_hint), style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    Switch(checked = volumeKeys, onCheckedChange = { volumeKeys = it; save() }, enabled = pageMode,
                        modifier = Modifier.testTag("volume-keys-setting"))
                }
            }
            SectionTitle(stringResource(R.string.reader_text))
            SettingCard {
                Text(stringResource(R.string.reader_font), Modifier.padding(start = 16.dp, top = 12.dp), style = MaterialTheme.typography.bodyLarge)
                FlowRow(Modifier.padding(horizontal = 16.dp, vertical = 8.dp).testTag("reader-font-setting"),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    ReaderFont.entries.forEach { option ->
                        FilterChip(selected = font == option, onClick = { font = option; save() },
                            label = { Text(stringResource(option.label), fontFamily = option.family) })
                    }
                }
                HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.outlineVariant)
                Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 8.dp, top = 4.dp, bottom = 4.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    Text(stringResource(R.string.reader_size), Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge)
                    FilledTonalIconButton(onClick = { size -= 1; save() }, enabled = size > 16) { Icon(Icons.Rounded.Remove, stringResource(R.string.reader_smaller)) }
                    Text("$size", Modifier.width(44.dp).testTag("text-size-value"), style = MaterialTheme.typography.titleMedium,
                        textAlign = TextAlign.Center)
                    FilledTonalIconButton(onClick = { size += 1; save() }, enabled = size < 30) { Icon(Icons.Rounded.Add, stringResource(R.string.reader_larger)) }
                }
                HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.outlineVariant)
                SliderRow(if (pageMode) stringResource(R.string.reader_paragraph) else stringResource(R.string.reader_sentence), spacing, "segment-spacing-setting", { spacing = it }) { save() }
                SliderRow(stringResource(R.string.reader_margins), margin, "horizontal-margin-setting", { margin = it }) { save() }
                HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.outlineVariant)
                Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(R.string.reader_images), style = MaterialTheme.typography.bodyLarge)
                        Text(stringResource(R.string.reader_images_hint), style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    Switch(checked = illustrations, onCheckedChange = { illustrations = it; save() }, modifier = Modifier.testTag("illustrations-setting"))
                }
            }
            SectionTitle(stringResource(R.string.play))
            SettingCard {
                SeekChoice(stringResource(R.string.seek), seek, "seek-setting") { seek = it; save() }
                HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.outlineVariant)
                Column(Modifier.padding(horizontal = 16.dp, vertical = 12.dp)) {
                    Text(stringResource(R.string.player_line), style = MaterialTheme.typography.bodyLarge)
                    Row(Modifier.padding(top = 8.dp).testTag("follow-setting"), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(selected = !followCenter, onClick = { followCenter = false; save() }, label = { Text(stringResource(R.string.player_top)) })
                        FilterChip(selected = followCenter, onClick = { followCenter = true; save() }, label = { Text(stringResource(R.string.player_center)) })
                    }
                }
                HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.outlineVariant)
                Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(R.string.player_smooth), style = MaterialTheme.typography.bodyLarge)
                        Text(stringResource(R.string.player_smooth_hint), style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    Switch(checked = smoothFollow, onCheckedChange = { smoothFollow = it; save() }, modifier = Modifier.testTag("smooth-follow-setting"))
                }
            }
        }
    }
}

@Composable
private fun SliderRow(label: String, value: Int, tag: String, change: (Int) -> Unit, done: () -> Unit) {
    Column(Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) {
        Row {
            Text(label, Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge)
            Text("$value", color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Slider(value = value.toFloat(), onValueChange = { change(it.roundToInt()) }, onValueChangeFinished = done,
            valueRange = 0f..48f, steps = 23, modifier = Modifier.testTag(tag).semantics { contentDescription = label })
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun SeekChoice(label: String, seconds: Int, tag: String, choose: (Int) -> Unit) {
    Column(Modifier.padding(horizontal = 16.dp, vertical = 12.dp)) {
        Text(label, style = MaterialTheme.typography.bodyLarge)
        FlowRow(Modifier.padding(top = 8.dp).testTag(tag), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            (listOf(5, 10, 15, 30, 60) + seconds).distinct().sorted().forEach { option ->
                FilterChip(selected = seconds == option, onClick = { choose(option) }, label = { Text(stringResource(R.string.seek_seconds, option)) })
            }
        }
    }
}
