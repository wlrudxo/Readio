package com.audiobookmaker.player

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily

enum class ReaderFont(@androidx.annotation.StringRes val label: Int) {
    DEFAULT(R.string.reader_default),
    SANS(R.string.reader_sans),
    SERIF(R.string.reader_serif),
}

val ReaderFont.family: FontFamily
    get() = when (this) {
        ReaderFont.DEFAULT -> FontFamily.Default
        ReaderFont.SANS -> FontFamily.SansSerif
        ReaderFont.SERIF -> FontFamily.Serif
    }

/** Reading background. [DEFAULT] follows the system light/dark mode; the others are fixed. */
enum class ReaderTheme(@androidx.annotation.StringRes val label: Int) {
    DEFAULT(R.string.reader_default),
    PAPER(R.string.reader_paper),
    BLACK(R.string.reader_black),
}

/** [ink] body text, [muted] page chrome labels, [accent] scrap underline and controls. */
data class ReaderPalette(val background: Color, val ink: Color, val muted: Color, val accent: Color, val chrome: Color, val dark: Boolean)

fun ReaderTheme.palette(systemDark: Boolean): ReaderPalette = when (this) {
    ReaderTheme.DEFAULT -> if (systemDark)
        ReaderPalette(Color(0xFF16181C), Color(0xFFD8D5CE), Color(0xFF85827B), Color(0xFF9DB2EE), Color(0xFF202328), true)
    else ReaderPalette(Color(0xFFFBFAF7), Color(0xFF23211D), Color(0xFF8A867E), Color(0xFF3F63D9), Color(0xFFF2F0EB), false)
    ReaderTheme.PAPER -> ReaderPalette(Color(0xFFF3EBDA), Color(0xFF3A3126), Color(0xFF8E806B), Color(0xFFA8643A), Color(0xFFEAE0CB), false)
    ReaderTheme.BLACK -> ReaderPalette(Color(0xFF000000), Color(0xFFBDBAB4), Color(0xFF6D6A65), Color(0xFF8FA4DA), Color(0xFF141414), true)
}
