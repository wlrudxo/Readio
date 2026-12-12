package com.audiobookmaker.player

import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp
import org.junit.Assert.*
import org.junit.Test

class BookNotesTest {
    @Test fun limitedMarkupPreservesUnclosedAndUnsupportedSyntax() {
        val lines = bookNoteLines("\uFEFF# 책\r\n## 인물\n- **민**과 **친구**\n\n### **열림\n<b>글자</b> [링크](url)")
        assertEquals(listOf("책", "인물", "• 민과 친구", "\n### **열림", "<b>글자</b> [링크](url)"),
            lines.map { it.text })
        assertEquals(20.sp, lines[0].spanStyles.single().item.fontSize)
        assertEquals(17.sp, lines[1].spanStyles.single().item.fontSize)
        assertEquals(listOf("민", "친구"), lines[2].spanStyles.map {
            assertEquals(FontWeight.Bold, it.item.fontWeight)
            lines[2].text.substring(it.start, it.end)
        })
        assertTrue(lines[3].spanStyles.isEmpty())
    }

    @Test fun emptyAndLongNotes() {
        assertTrue(bookNoteLines("").isEmpty())
        assertTrue(bookNoteLines(" \r\n").isEmpty())
        val lines = bookNoteLines("- **인물**\n".repeat(5000) + "끝")
        assertEquals(5001, lines.size)
        assertEquals("끝", lines.last().text)
    }
}
