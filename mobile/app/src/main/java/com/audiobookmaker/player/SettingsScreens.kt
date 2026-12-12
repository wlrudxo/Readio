package com.audiobookmaker.player

import android.app.Activity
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

/** Settings pages opened by navigation, not dialogs. App settings reach the player settings too. */
enum class SettingsPage(val title: String) { APP("설정"), PLAYER("플레이어 설정") }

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
    val version = remember { context.packageManager.getPackageInfo(context.packageName, 0).versionName }
    var notices by remember { mutableStateOf<String?>(null) }
    if (notices != null) {
        AlertDialog(onDismissRequest = { notices = null }, title = { Text("오픈소스 라이선스") },
            text = { Text(notices!!, Modifier.heightIn(max = 400.dp).verticalScroll(rememberScrollState()),
                style = MaterialTheme.typography.bodySmall) },
            confirmButton = { TextButton(onClick = { notices = null }) { Text("닫기") } })
    }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(bottom = 32.dp)) {
        SectionTitle("듣기와 읽기")
        SettingCard {
            ListItem(headlineContent = { Text("플레이어 설정") },
                supportingContent = { Text("글꼴 · 본문 크기 · 간격 · 건너뛰기") },
                leadingContent = { Icon(Icons.Rounded.Tune, null) },
                trailingContent = { Icon(Icons.Rounded.ChevronRight, null) },
                colors = ListItemDefaults.colors(containerColor = MaterialTheme.colorScheme.surface),
                modifier = Modifier.clickable(onClick = openPlayer).testTag("open-player-settings"))
        }
        SectionTitle("기기 저장 공간")
        storage?.let { (used, free) ->
            Text("설치한 책 ${byteLabel(used)}, 기기 여유 ${byteLabel(free)}",
                Modifier.padding(horizontal = 20.dp, vertical = 8.dp))
        }
        if (vm.driveEnabled) {
            SettingCard {
                Text("패키지 저장 한도", Modifier.padding(horizontal = 16.dp, vertical = 8.dp))
                storage?.first?.takeIf { limit > 0 && it > limit }?.let { used ->
                    Text("저장 한도를 ${byteLabel(used - limit)} 초과했어요.", Modifier.padding(horizontal = 16.dp),
                        color = MaterialTheme.colorScheme.error)
                }
                FlowRow(Modifier.padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOf(1L, 2L, 4L, 8L, 0L).forEach { gb ->
                        val bytes = gb * 1024 * 1024 * 1024
                        FilterChip(selected = limit == bytes, onClick = { vm.storageLimit(bytes) },
                            label = { Text(if (gb == 0L) "무제한" else "${gb}GB") })
                    }
                }
                Text("한도를 넘으면 오래 열지 않은 책부터 지웁니다. 수동으로 넣은 책도 버전과 오디오 장 수가 클라우드 목록과 같으면 정리 대상이에요. 목록과 다른 판, 기기에 보관한 책, 현재 연 책, 재생 중인 책은 유지합니다.",
                    Modifier.padding(16.dp), style = MaterialTheme.typography.bodySmall)
            }
            SectionTitle("PC 동기화")
            SettingCard {
                ListItem(headlineContent = { Text("Google Drive") },
                    supportingContent = {
                        Text(if (signedIn) "연결됨" else "로그인하면 앱을 열고 닫을 때 PC의 책장·읽기 위치·재생 위치·북마크·스크랩을 맞춥니다.",
                            modifier = Modifier.testTag("google-drive-state"))
                    },
                    leadingContent = { Icon(if (signedIn) Icons.Rounded.CloudDone else Icons.Rounded.CloudOff, null) },
                    colors = ListItemDefaults.colors(containerColor = MaterialTheme.colorScheme.surface))
                if (signedIn) {
                    val (label, error) = when (val current = status) {
                        SyncStatus.Disconnected -> "다시 로그인하세요" to true
                        SyncStatus.Off -> "꺼짐" to false
                        SyncStatus.Syncing -> "동기화 중…" to false
                        is SyncStatus.Done -> (if (current.at == 0L) "아직 동기화하지 않음" else "마지막 동기화 · ${bookmarkTimestamp(current.at)}") to false
                        is SyncStatus.Failed -> "실패 · ${current.message}" to true
                    }
                    Text(label, Modifier.padding(horizontal = 16.dp).testTag("sync-status"), style = MaterialTheme.typography.bodySmall,
                        color = if (error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant)
                }
                Row(Modifier.fillMaxWidth().padding(16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                    if (signedIn) {
                        TextButton(onClick = vm::signOutGoogleDrive) { Text("로그아웃") }
                        Button(onClick = { vm.syncNow() }, enabled = status != SyncStatus.Syncing) {
                            Icon(Icons.Rounded.Sync, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp)); Text("지금 동기화")
                        }
                    } else Button(onClick = {
                        vm.signInGoogleDrive { consent.launch(IntentSenderRequest.Builder(it.intentSender).build()) }
                    }) { Text("Google 로그인") }
                }
            }
        }
        SectionTitle("정보")
        SettingCard {
            ListItem(headlineContent = { Text("Readio") }, supportingContent = { Text("버전 $version") },
                leadingContent = { Icon(Icons.Rounded.Info, null) },
                colors = ListItemDefaults.colors(containerColor = MaterialTheme.colorScheme.surface))
        }
        TextButton(onClick = {
            notices = context.assets.open("THIRD_PARTY_NOTICES.txt").bufferedReader().use { it.readText() }
        }, modifier = Modifier.padding(horizontal = 16.dp)) { Text("오픈소스 라이선스") }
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
                ReaderText("静かな朝、本を開いた。", listOf(RubyAnnotation(5, 6, "ほん")), size, font.family,
                    palette.ink, fontWeight = if (pageMode) FontWeight.Normal else FontWeight.SemiBold)
                ReaderText("다음 문장이 이어집니다.", emptyList(), size, font.family, if (pageMode) palette.ink else palette.muted)
            }
        }
        Column(Modifier.fillMaxWidth().weight(1f).verticalScroll(rememberScrollState()).padding(bottom = 32.dp)) {
            SectionTitle("읽기 화면")
            SettingCard {
                Column(Modifier.padding(horizontal = 16.dp, vertical = 12.dp)) {
                    Text("넘김 방식", style = MaterialTheme.typography.bodyLarge)
                    Row(Modifier.padding(top = 8.dp).testTag("page-mode-setting"), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(selected = pageMode, onClick = { pageMode = true; save() }, label = { Text("쪽 넘김") })
                        FilterChip(selected = !pageMode, onClick = { pageMode = false; save() }, label = { Text("스크롤") })
                    }
                }
                HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.outlineVariant)
                Column(Modifier.padding(horizontal = 16.dp, vertical = 12.dp)) {
                    Text("배경", style = MaterialTheme.typography.bodyLarge)
                    Row(Modifier.padding(top = 8.dp).testTag("reader-theme-setting"), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        val dark = isSystemInDarkTheme()
                        ReaderTheme.entries.forEach { option ->
                            val colors = option.palette(dark)
                            Column(horizontalAlignment = Alignment.CenterHorizontally,
                                modifier = Modifier.clip(RoundedCornerShape(12.dp)).clickable { theme = option; save() }.padding(4.dp)
                                    .semantics { contentDescription = "배경 ${option.label}"; selected = theme == option }) {
                                Box(Modifier.size(52.dp, 40.dp).background(colors.background, RoundedCornerShape(10.dp))
                                    .border(if (theme == option) 2.dp else 1.dp,
                                        if (theme == option) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outlineVariant,
                                        RoundedCornerShape(10.dp)), contentAlignment = Alignment.Center) {
                                    Text("あ", color = colors.ink, fontFamily = font.family)
                                }
                                Text(option.label, Modifier.padding(top = 4.dp), style = MaterialTheme.typography.labelMedium)
                            }
                        }
                    }
                }
                HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.outlineVariant)
                Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text("볼륨 키로 넘기기", style = MaterialTheme.typography.bodyLarge)
                        Text("쪽 넘김에서 볼륨 아래 = 다음 쪽, 위 = 이전 쪽", style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    Switch(checked = volumeKeys, onCheckedChange = { volumeKeys = it; save() }, enabled = pageMode,
                        modifier = Modifier.testTag("volume-keys-setting"))
                }
            }
            SectionTitle("본문")
            SettingCard {
                Text("글꼴", Modifier.padding(start = 16.dp, top = 12.dp), style = MaterialTheme.typography.bodyLarge)
                FlowRow(Modifier.padding(horizontal = 16.dp, vertical = 8.dp).testTag("reader-font-setting"),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    ReaderFont.entries.forEach { option ->
                        FilterChip(selected = font == option, onClick = { font = option; save() },
                            label = { Text(option.label, fontFamily = option.family) })
                    }
                }
                HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.outlineVariant)
                Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 8.dp, top = 4.dp, bottom = 4.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    Text("본문 크기", Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge)
                    FilledTonalIconButton(onClick = { size -= 1; save() }, enabled = size > 16) { Icon(Icons.Rounded.Remove, "본문 작게") }
                    Text("$size", Modifier.width(44.dp).testTag("text-size-value"), style = MaterialTheme.typography.titleMedium,
                        textAlign = TextAlign.Center)
                    FilledTonalIconButton(onClick = { size += 1; save() }, enabled = size < 30) { Icon(Icons.Rounded.Add, "본문 크게") }
                }
                HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.outlineVariant)
                SliderRow(if (pageMode) "문단 간격" else "문장 간격", spacing, "segment-spacing-setting", { spacing = it }) { save() }
                SliderRow("좌우 여백", margin, "horizontal-margin-setting", { margin = it }) { save() }
                HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.outlineVariant)
                Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text("삽화 표시", style = MaterialTheme.typography.bodyLarge)
                        Text("본문 제자리에 보여 주고, 누르면 크게 봅니다", style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    Switch(checked = illustrations, onCheckedChange = { illustrations = it; save() }, modifier = Modifier.testTag("illustrations-setting"))
                }
            }
            SectionTitle("재생")
            SettingCard {
                SeekChoice("건너뛰기", seek, "seek-setting") { seek = it; save() }
                HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.outlineVariant)
                Column(Modifier.padding(horizontal = 16.dp, vertical = 12.dp)) {
                    Text("재생 문장 위치", style = MaterialTheme.typography.bodyLarge)
                    Row(Modifier.padding(top = 8.dp).testTag("follow-setting"), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(selected = !followCenter, onClick = { followCenter = false; save() }, label = { Text("위") })
                        FilterChip(selected = followCenter, onClick = { followCenter = true; save() }, label = { Text("가운데") })
                    }
                }
                HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.outlineVariant)
                Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text("부드럽게 따라가기", style = MaterialTheme.typography.bodyLarge)
                        Text("다음 문장으로 넘어갈 때 스크롤을 천천히 움직입니다", style = MaterialTheme.typography.bodySmall,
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
                FilterChip(selected = seconds == option, onClick = { choose(option) }, label = { Text("${option}초") })
            }
        }
    }
}
