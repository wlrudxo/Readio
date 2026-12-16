package com.audiobookmaker.player

import androidx.compose.ui.res.stringResource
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
                Text(stringResource(R.string.clips), Modifier.weight(1f), style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                IconButton(onClick = dismiss) { Icon(Icons.Rounded.Close, stringResource(R.string.clip_edit_close)) }
            }
            Surface(color = MaterialTheme.colorScheme.surfaceVariant, shape = MaterialTheme.shapes.medium) {
                Text(text, Modifier.fillMaxWidth().padding(16.dp).testTag("sentence-preview"))
            }
            Text(stringResource(R.string.clip_category), style = MaterialTheme.typography.labelLarge)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                ScrapCategory.entries.forEach { value ->
                    FilterChip(selected = category == value, onClick = { category = value }, label = { Text(stringResource(value.label)) })
                }
            }
            OutlinedTextField(note, { note = it }, label = { Text(stringResource(R.string.clip_note)) }, minLines = 2, maxLines = 5,
                modifier = Modifier.fillMaxWidth().testTag("sentence-note"))
            Button(onClick = { save(category, note) }, modifier = Modifier.fillMaxWidth().height(48.dp)) { Text(stringResource(R.string.save)) }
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
                Text(stringResource(R.string.clip_count, book.scraps.size), Modifier.weight(1f), style = MaterialTheme.typography.titleLarge)
                IconButton(onClick = dismiss) { Icon(Icons.Rounded.Close, stringResource(R.string.clip_close)) }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FilterChip(selected = filter == null, onClick = { filter = null }, label = { Text(stringResource(R.string.all)) })
                ScrapCategory.entries.forEach { category ->
                    FilterChip(selected = filter == category, onClick = { filter = category }, label = { Text(stringResource(category.label)) })
                }
            }
            if (visible.isEmpty()) Text(stringResource(R.string.clip_empty), Modifier.padding(vertical = 32.dp))
            LazyColumn(Modifier.weight(1f, fill = false).testTag("saved-sentences"), contentPadding = PaddingValues(bottom = 24.dp)) {
                items(visible, key = { it.id }) { sentence ->
                    Column(Modifier.fillMaxWidth().padding(vertical = 12.dp).testTag("saved-sentence-${sentence.id}"),
                        verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(stringResource(sentence.category.label), Modifier.weight(1f), fontWeight = FontWeight.SemiBold,
                                color = MaterialTheme.colorScheme.primary)
                            IconButton(onClick = { vm.removeScrap(book, sentence) }) { Icon(Icons.Rounded.DeleteOutline, stringResource(R.string.clip_delete)) }
                        }
                        Text(sentence.text)
                        Text(sentence.chapterTitle, style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        if (sentence.note.isNotEmpty()) Text(sentence.note, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        Text(bookmarkTimestamp(sentence.createdAt), style = MaterialTheme.typography.labelSmall)
                        if (sentence.position == null) Text(stringResource(R.string.clip_missing), color = MaterialTheme.colorScheme.error)
                        Row {
                            TextButton(onClick = { editing = sentence }) { Text(stringResource(R.string.edit)) }
                            TextButton(onClick = { read(sentence) }, enabled = sentence.position != null) { Text(stringResource(R.string.view_text)) }
                            TextButton(onClick = { play(sentence) }, enabled = sentence.position?.let { position ->
                                book.chapters.single { it.id == position.chapterId }.audio != null
                            } == true) { Text(stringResource(R.string.listen_sentence)) }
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
