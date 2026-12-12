package com.audiobookmaker.player

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp

/** Category and note for one sentence; opened from the sentence menu or the scrap list. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun ScrapEditorSheet(text: String, initialCategory: ScrapCategory, initialNote: String,
    dismiss: () -> Unit, save: (ScrapCategory, String) -> Unit) {
    var category by rememberSaveable { mutableStateOf(initialCategory) }
    var note by rememberSaveable { mutableStateOf(initialNote) }
    ModalBottomSheet(onDismissRequest = dismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp).padding(bottom = 20.dp).imePadding()
            .verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("스크랩", Modifier.weight(1f), style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                IconButton(onClick = dismiss) { Icon(Icons.Rounded.Close, "스크랩 편집 닫기") }
            }
            Surface(color = MaterialTheme.colorScheme.surfaceVariant, shape = MaterialTheme.shapes.medium) {
                Text(text, Modifier.fillMaxWidth().padding(16.dp).testTag("sentence-preview"))
            }
            Text("분류", style = MaterialTheme.typography.labelLarge)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                ScrapCategory.entries.forEach { value ->
                    FilterChip(selected = category == value, onClick = { category = value }, label = { Text(value.label) })
                }
            }
            OutlinedTextField(note, { note = it }, label = { Text("메모 (선택)") }, minLines = 2, maxLines = 5,
                modifier = Modifier.fillMaxWidth().testTag("sentence-note"))
            Button(onClick = { save(category, note) }, modifier = Modifier.fillMaxWidth().height(48.dp)) { Text("저장") }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun ScrapSheet(book: Book, vm: BooksViewModel, dismiss: () -> Unit, read: (Scrap) -> Unit, play: (Scrap) -> Unit) {
    var filter by rememberSaveable { mutableStateOf<ScrapCategory?>(null) }
    var editing by remember { mutableStateOf<Scrap?>(null) }
    val visible = book.scraps.asReversed().filter { filter == null || it.category == filter }
    ModalBottomSheet(onDismissRequest = dismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("스크랩 · ${book.scraps.size}", Modifier.weight(1f), style = MaterialTheme.typography.titleLarge)
                IconButton(onClick = dismiss) { Icon(Icons.Rounded.Close, "스크랩 닫기") }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FilterChip(selected = filter == null, onClick = { filter = null }, label = { Text("전체") })
                ScrapCategory.entries.forEach { category ->
                    FilterChip(selected = filter == category, onClick = { filter = category }, label = { Text(category.label) })
                }
            }
            if (visible.isEmpty()) Text("스크랩이 없습니다", Modifier.padding(vertical = 32.dp))
            LazyColumn(Modifier.weight(1f, fill = false).testTag("saved-sentences"), contentPadding = PaddingValues(bottom = 24.dp)) {
                items(visible, key = { it.id }) { sentence ->
                    Column(Modifier.fillMaxWidth().padding(vertical = 12.dp).testTag("saved-sentence-${sentence.id}"),
                        verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(sentence.category.label, Modifier.weight(1f), fontWeight = FontWeight.SemiBold,
                                color = MaterialTheme.colorScheme.primary)
                            IconButton(onClick = { vm.removeScrap(book, sentence) }) { Icon(Icons.Rounded.DeleteOutline, "스크랩 삭제") }
                        }
                        Text(sentence.text)
                        Text(sentence.chapterTitle, style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        if (sentence.note.isNotEmpty()) Text(sentence.note, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        Text(bookmarkTimestamp(sentence.createdAt), style = MaterialTheme.typography.labelSmall)
                        if (sentence.position == null) Text("이 버전에 없는 문장입니다. 스크랩한 원문과 메모는 남아 있습니다.", color = MaterialTheme.colorScheme.error)
                        Row {
                            TextButton(onClick = { editing = sentence }) { Text("편집") }
                            TextButton(onClick = { read(sentence) }, enabled = sentence.position != null) { Text("본문에서 보기") }
                            TextButton(onClick = { play(sentence) }, enabled = sentence.position?.let { position ->
                                book.chapters.single { it.id == position.chapterId }.audio != null
                            } == true) { Text("이 문장 듣기") }
                        }
                    }
                    HorizontalDivider()
                }
            }
        }
    }
    editing?.let { sentence ->
        key(sentence.id) {
            ScrapEditorSheet(sentence.text, sentence.category, sentence.note, { editing = null }) { category, note ->
                vm.editScrap(book, sentence, category, note); editing = null
            }
        }
    }
}
