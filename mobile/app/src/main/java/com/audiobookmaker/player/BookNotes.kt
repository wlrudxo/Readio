package com.audiobookmaker.player

import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.sp

private val bold = Regex("""(?<!\*)\*\*(?!\*)(.+?)(?<!\*)\*\*(?!\*)""")

/** Keep lines separate so the details list only lays out visible text. */
internal fun bookNoteLines(source: String): List<AnnotatedString> = buildList {
    var gap = false
    for (line in source.removePrefix("\uFEFF").lineSequence()) {
        if (line.isBlank()) {
            gap = isNotEmpty()
            continue
        }
        val heading = when {
            line.startsWith("# ") -> SpanStyle(fontSize = 20.sp, fontWeight = FontWeight.Bold)
            line.startsWith("## ") -> SpanStyle(fontSize = 17.sp, fontWeight = FontWeight.SemiBold)
            else -> null
        }
        val text = when {
            heading != null -> line.substringAfter(' ')
            line.startsWith("- ") -> "• " + line.drop(2)
            else -> line
        }
        add(buildAnnotatedString {
            if (gap) append('\n')
            var start = 0
            for (match in bold.findAll(text)) {
                append(text, start, match.range.first)
                withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(match.groupValues[1]) }
                start = match.range.last + 1
            }
            append(text, start, text.length)
            if (heading != null) addStyle(heading, 0, length)
        })
        gap = false
    }
}
