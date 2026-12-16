package com.audiobookmaker.player

import androidx.compose.ui.res.stringResource
import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle

/** AnkiDroid's public ACTION_SEND contract: subject = front, text = back.
 * Opens its editor; no database permission or automatic card creation.
 * https://github.com/ankidroid/Anki-Android/wiki/AnkiDroid-API#action_send-intent
 */
internal fun ankiSentenceIntent(text: String) = Intent(Intent.ACTION_SEND).apply {
    type = "text/plain"
    setPackage("com.ichi2.anki")
    putExtra(Intent.EXTRA_SUBJECT, text)
    putExtra(Intent.EXTRA_TEXT, "")
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun SentenceActions(book: Book, target: PackageSegment, vm: BooksViewModel,
    dismiss: () -> Unit, played: () -> Unit) {
    val context = LocalContext.current
    val connected by vm.connected.collectAsStateWithLifecycle()
    val playable = book.chapters.single { chapter -> chapter.segments.any { it.uid == target.uid } }.audio != null
    var editing by remember(target.uid) { mutableStateOf(false) }
    if (editing) {
        val saved = book.scraps.find { it.segmentUid == target.uid }
        ScrapEditorSheet(target.text, saved?.category ?: ScrapCategory.UNKNOWN, saved?.note ?: "", dismiss) { category, note ->
            vm.saveScrap(book, target.uid, category, note)
            dismiss()
        }
        return
    }
    ModalBottomSheet(onDismissRequest = dismiss) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp).padding(bottom = 20.dp).testTag("sentence-actions")) {
            Text(target.text, maxLines = 4, overflow = TextOverflow.Ellipsis,
                style = MaterialTheme.typography.bodyLarge, modifier = Modifier.padding(bottom = 12.dp))
            SentenceAction(Icons.Rounded.PlayArrow, stringResource(R.string.play_here), connected && playable) {
                vm.playSentence(book, target.uid, false); dismiss(); played()
            }
            SentenceAction(Icons.Rounded.RepeatOne, stringResource(R.string.repeat_sentence), connected && playable && target.endMs > target.startMs) {
                vm.playSentence(book, target.uid, true); dismiss(); played()
            }
            SentenceAction(Icons.Rounded.PlaylistAdd, stringResource(R.string.clips)) { editing = true }
            SentenceAction(Icons.Rounded.ContentCopy, stringResource(R.string.copy)) {
                context.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText(context.getString(R.string.sentence), target.text))
                vm.notice.value = context.getString(R.string.copied)
                dismiss()
            }
            SentenceAction(Icons.Rounded.OpenInNew, stringResource(R.string.send_anki)) {
                try { context.startActivity(ankiSentenceIntent(target.text)) }
                catch (_: ActivityNotFoundException) { vm.library.reportError(context.getString(R.string.install_anki)) }
                dismiss()
            }
        }
    }
}

@Composable
private fun SentenceAction(icon: ImageVector, label: String, enabled: Boolean = true, action: () -> Unit) {
    TextButton(onClick = action, enabled = enabled, modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp),
        contentPadding = PaddingValues(horizontal = 12.dp)) {
        Icon(icon, null)
        Text(label, Modifier.weight(1f).padding(start = 16.dp))
    }
}
