package com.audiobookmaker.player

import androidx.compose.ui.res.stringResource
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp

/** Header shared by the player's bottom sheets. */
@Composable
private fun SheetHeader(title: String, closeLabel: String, dismiss: () -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(title, Modifier.weight(1f), style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
        IconButton(onClick = dismiss) { Icon(Icons.Rounded.Close, closeLabel) }
    }
}

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
internal fun SpeedSheet(current: Float, choose: (Float) -> Unit, dismiss: () -> Unit) {
    ModalBottomSheet(onDismissRequest = dismiss) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp).padding(bottom = 24.dp).testTag("speed-sheet")) {
            SheetHeader(stringResource(R.string.speed_title), stringResource(R.string.speed_close), dismiss)
            FlowRow(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp)) {
                playbackSpeeds.forEach { speed ->
                    FilterChip(selected = speed == current, onClick = { choose(speed); dismiss() }, label = { Text("${speed}×") })
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
internal fun SleepSheet(state: PlaybackSnapshot, choose: (Int) -> Unit, dismiss: () -> Unit) {
    var customMinutes by rememberSaveable { mutableStateOf("20") }
    val active = state.sleepRemainingMs != null || state.sleepAtChapterEnd
    ModalBottomSheet(onDismissRequest = dismiss) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp).padding(bottom = 24.dp).imePadding().testTag("sleep-sheet"),
            verticalArrangement = Arrangement.spacedBy(12.dp)) {
            SheetHeader(stringResource(R.string.sleep_title), stringResource(R.string.sleep_close), dismiss)
            Text(state.sleepRemainingMs?.let { stringResource(R.string.sleep_remaining, formatTime(((it + 999) / 1000) * 1000)) }
                ?: if (state.sleepAtChapterEnd) stringResource(R.string.sleep_end) else stringResource(R.string.off),
                color = if (active) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                listOf(15, 30, 45, 60).forEach { minutes ->
                    AssistChip(onClick = { choose(minutes); dismiss() }, label = { Text(stringResource(R.string.minutes, minutes)) })
                }
                AssistChip(onClick = { choose(-1); dismiss() }, label = { Text(stringResource(R.string.current_end)) })
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                OutlinedTextField(customMinutes, { customMinutes = it }, label = { Text(stringResource(R.string.sleep_custom)) }, singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), modifier = Modifier.weight(1f).testTag("custom-sleep-minutes"))
                TextButton(enabled = customMinutes.toIntOrNull() in 1..180, onClick = { choose(customMinutes.toInt()); dismiss() }) { Text(stringResource(R.string.start)) }
            }
            if (active) OutlinedButton(onClick = { choose(0); dismiss() }, modifier = Modifier.fillMaxWidth()) { Text(stringResource(R.string.sleep_off)) }
        }
    }
}

/** Chapters of the open book, scrolled to the current one; choosing one plays or reads it. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun ChapterSheet(book: Book, currentId: String?, currentLabel: String, dismiss: () -> Unit, choose: (String) -> Unit) {
    val currentIndex = book.chapters.indexOfFirst { it.id == currentId }
    val listState = rememberLazyListState((currentIndex - 2).coerceAtLeast(0))
    ModalBottomSheet(onDismissRequest = dismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp)) {
            SheetHeader(stringResource(R.string.contents), stringResource(R.string.contents_close), dismiss)
            Text(book.summary(" · "), color = MaterialTheme.colorScheme.onSurfaceVariant,
                style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(bottom = 8.dp))
            LazyColumn(Modifier.fillMaxWidth().weight(1f, fill = false).testTag("chapter-sheet"), state = listState,
                contentPadding = PaddingValues(bottom = 24.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                itemsIndexed(book.chapters, key = { _, it -> it.id }) { index, chapter ->
                    val current = index == currentIndex
                    Surface(onClick = { choose(chapter.id); dismiss() }, shape = RoundedCornerShape(12.dp),
                        color = if (current) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surface) {
                        Row(Modifier.fillMaxWidth().padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text("%02d".format(index + 1), color = MaterialTheme.colorScheme.primary, modifier = Modifier.width(36.dp))
                            Column(Modifier.weight(1f)) {
                                Text(chapter.title, maxLines = 2, overflow = TextOverflow.Ellipsis,
                                    fontWeight = if (current) FontWeight.SemiBold else FontWeight.Normal,
                                    color = if (currentIndex >= 0 && index < currentIndex) MaterialTheme.colorScheme.onSurfaceVariant
                                        else MaterialTheme.colorScheme.onSurface)
                                if (current) Text(currentLabel, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary)
                            }
                            Text(if (chapter.audio != null) formatTime(chapter.durationMs) else stringResource(R.string.read), style = MaterialTheme.typography.labelSmall, modifier = Modifier.padding(start = 8.dp))
                        }
                    }
                }
            }
        }
    }
}

@Composable
internal fun Book.summary(separator: String): String {
    val count = pluralStringResource(R.plurals.chapter_count, chapters.size, chapters.size)
    val length = if (hasAudio) formatTime(durationMs) else characterCount.let {
        pluralStringResource(R.plurals.character_count, it, it)
    }
    return count + separator + length
}
