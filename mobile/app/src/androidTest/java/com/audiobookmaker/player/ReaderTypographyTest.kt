package com.audiobookmaker.player

import android.content.Context
import android.graphics.Bitmap
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.jsoup.Jsoup
import org.junit.Rule
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File

/** Isolated rendering fixture: no books, playback, or user settings are changed. */
@RunWith(AndroidJUnit4::class)
class ReaderTypographyTest {
    @get:Rule val compose = createComposeRule()

    @Test fun shortFirstLineMustNotBeStretched() {
        val samples = listOf("「可能性を一つ消すことができました。もう少し手掛かりがあると良いんですが──」",
            "クローゼットは高さが一メートル七十センチ、横幅が五十センチほど。")
        val report = StringBuilder()
        for (sample in samples) for (width in listOf(480, 809, 900)) {
            val paragraph = readerParagraph(sample, emptyList(), 52.5f, android.graphics.Typeface.SERIF,
                android.graphics.Color.BLACK, width, android.os.LocaleList(java.util.Locale.KOREA))
            val layout = paragraph.layout
            for (line in 0 until layout.lineCount) {
                val start = layout.getLineStart(line)
                val end = layout.getLineEnd(line)
                report.append("$line: ${sample.substring(start, end)} ($start..$end)\n")
                if (line < layout.lineCount - 1) {
                    val natural = layout.paint.measureText(sample, start, end)
                    assertTrue("line must be filled before stretching: $report", width - natural < 52.5f * 2)
                    assertTrue("line must stay inside margins: $report right=${layout.getLineRight(line)}",
                        layout.getLineRight(line) <= width + 1f)
                }
                assertTrue(layout.lines[line].native.paint.letterSpacing <= 0.12f)
            }
            assertEquals(sample, layout.lines.joinToString("") { sample.substring(it.range.start, it.range.end) })
            if (width == 900) assertTrue(report.toString(), layout.getLineEnd(0) >= 14)
        }
    }

    @Test fun explicitBreaksAndGraphemesKeepTheirSourceOffsets() {
        val text = "朝\n\n\uD83D\uDC69\u200D\uD83D\uDCBBか\u3099漢字夜\n"
        val ruby = listOf(RubyAnnotation(10, 12, "かんじ"))
        val widths = FloatArray(text.length) { 1f }
        val lines = readerLineRanges(text, widths, 3f, ruby)
        assertEquals(listOf("朝\n", "\n", "\uD83D\uDC69\u200D\uD83D\uDCBB", "か\u3099", "漢字夜\n", ""),
            lines.map { text.substring(it.start, it.end) })
        assertEquals(text, lines.joinToString("") { text.substring(it.start, it.end) })
        assertTrue(lines.filter { it.end > it.drawEnd || it.end == text.length }.none { it.justify })
        val short = readerParagraph("a ABCDEFGHIJKLMNOP", emptyList(), 40f, android.graphics.Typeface.SERIF,
            android.graphics.Color.BLACK, 240, android.os.LocaleList(java.util.Locale.US)).layout
        assertTrue(short.lines.first().native.paint.letterSpacing <= 0.12f)
        assertTrue(short.getLineRight(0) < 120f)
    }

    @Test fun phoneJapaneseWrappingWithKoreanLocale() {
        val previousLocales = android.os.LocaleList.getDefault()
        android.os.LocaleList.setDefault(android.os.LocaleList(java.util.Locale.KOREA))
        try {
            val samples = listOf(
                "ジョセフの答えはピーターと同じ、二人とも鍵を閉めていたというものだった。",
                "「わたしたちはニコルを帰らせると、武器庫からライフルを持ってきて、窓を叩き割りました。するとデントさんが血まみれで床に倒れています。鍵はシューズラックに置かれているのに、犯人の姿はどこにもありませんでした」",
                "静かな朝、本を開いた。",
                "다음 문장이 이어집니다.",
            )
            val results = mutableMapOf<Int, ReaderLayout>()
            compose.setContent {
                ReadioTheme(dark = false) {
                    Surface {
                        Column(Modifier.width(360.dp).padding(horizontal = 26.dp, vertical = 24.dp)) {
                            samples.forEachIndexed { index, sample ->
                                ReaderText(sample, if (index == 2) listOf(RubyAnnotation(5, 6, "ほん")) else emptyList(),
                                    20, ReaderFont.SERIF.family, MaterialTheme.colorScheme.onSurface,
                                    Modifier.width(if (index >= 2) 180.dp else 308.dp).padding(bottom = 6.dp), onTextLayout = { results[index] = it })
                            }
                        }
                    }
                }
            }
            compose.waitForIdle()
            val context = ApplicationProvider.getApplicationContext<Context>()
            File(context.getExternalFilesDir(null), "ruby-phone-wrapping.png").outputStream().use {
                compose.onRoot().captureToImage().asAndroidBitmap().compress(Bitmap.CompressFormat.PNG, 100, it)
            }
            for (index in 0..1) {
                val layout = results.getValue(index)
                val sample = samples[index]
                for (line in 0 until layout.lineCount - 1) {
                    val next = layout.getLineEnd(line)
                    val glyphWidth = layout.paint.measureText(sample.substring(next, next + 1))
                    val slots = if (sample.getOrNull(next + 1) in listOf('。', '、', '」', '』', '！', '？')) 2 else 1
                    assertTrue("line $line '${sample.substring(layout.getLineStart(line), next)}' unused=${layout.width - layout.getLineRight(line)} glyph=$glyphWidth",
                        layout.width - layout.getLineRight(line) < glyphWidth * slots + 1f)
                    // Inspect the actual rendered ink as well as measured line widths.
                    val bitmap = compose.onNodeWithText(sample).captureToImage().asAndroidBitmap()
                    val rightmostInk = (bitmap.width - 1 downTo 0).first { x ->
                        (layout.getLineTop(line) until layout.getLineBottom(line)).any { y ->
                            val pixel = bitmap.getPixel(x, y)
                            android.graphics.Color.alpha(pixel) > 200 && android.graphics.Color.red(pixel) < 150
                        }
                    }
                    assertTrue("rendered line $line must reach the right edge: $rightmostInk / ${bitmap.width}",
                        bitmap.width - rightmostInk < layout.paint.textSize * 0.2f)
                }
            }
            val korean = results.getValue(3)
            val firstSpace = samples[3].indexOf(' ')
            val spaceWidth = korean.getPrimaryHorizontal(firstSpace + 1) - korean.getPrimaryHorizontal(firstSpace)
            assertTrue("word space must not absorb the entire line remainder: $spaceWidth",
                spaceWidth < korean.paint.textSize)
        } finally { android.os.LocaleList.setDefault(previousLocales) }
    }

    @Test fun japaneseParagraphsFillAvailableWidth() {
        val sample = "言って、左右の手を振る。といっても実際に振れているのは左手だけだった。彼女には右手の肘から先がなかったのだ。"
        val results = mutableMapOf<ReaderFont, ReaderLayout>()
        compose.setContent {
            ReadioTheme(dark = false) {
                Column(Modifier.fillMaxSize().padding(horizontal = 18.dp, vertical = 24.dp)) {
                    ReaderFont.entries.forEach { font ->
                        Text(androidx.compose.ui.res.stringResource(font.label))
                        ReaderText(sample, emptyList(), 21, font.family, MaterialTheme.colorScheme.onSurface,
                            Modifier.fillMaxWidth(), onTextLayout = { results[font] = it })
                    }
                }
            }
        }
        compose.waitForIdle()
        val context = ApplicationProvider.getApplicationContext<Context>()
        File(context.getExternalFilesDir(null), "ruby-dense-wrapping.png").outputStream().use {
            compose.onRoot().captureToImage().asAndroidBitmap().compress(Bitmap.CompressFormat.PNG, 100, it)
        }
        results.forEach { (font, layout) ->
            // A wrapped line must not leave enough space for another full-width character.
            // Closing punctuation can move together with the preceding glyph.
            for (line in 0 until layout.lineCount - 1) {
                val glyphWidth = layout.paint.measureText(sample.substring(layout.getLineStart(line), layout.getLineStart(line) + 1))
                val next = layout.getLineEnd(line)
                val slots = if (sample.getOrNull(next + 1) in listOf('。', '、', '」', '』', '！', '？')) 2 else 1
                assertTrue("${font.name} line $line '${sample.substring(layout.getLineStart(line), layout.getLineEnd(line))}' right=${layout.getLineRight(line)} width=${layout.width} glyph=$glyphWidth",
                    layout.width - layout.getLineRight(line) < glyphWidth * slots + 1f)
            }
        }
    }

    @Test fun longRubyKeepsBaseCharacterSpacingAndWrapping() {
        val text = "探偵の大峙宗に、宮城県警本部の刑事部長はそう切り出した。"
        val results = mutableMapOf<Boolean, ReaderLayout>()
        compose.setContent {
            ReadioTheme(dark = false) {
                Column(Modifier.width(180.dp)) {
                    listOf(false, true).forEach { withRuby ->
                        ReaderText(text, if (withRuby) listOf(RubyAnnotation(5, 6, "たかし")) else emptyList(),
                            23, ReaderFont.SERIF.family, MaterialTheme.colorScheme.onSurface,
                            onTextLayout = { results[withRuby] = it })
                    }
                }
            }
        }
        compose.waitForIdle()
        val plain = results.getValue(false)
        val annotated = results.getValue(true)
        assertEquals(plain.lineCount, annotated.lineCount)
        for (line in 0 until plain.lineCount) assertEquals(plain.getLineEnd(line), annotated.getLineEnd(line))
        for (offset in text.indices) {
            assertEquals("character $offset moved", plain.getPrimaryHorizontal(offset), annotated.getPrimaryHorizontal(offset), 1f)
        }
    }

    @Test fun moonReaderSizeAndDensity() {
        val samples = listOf(
            "れは胸を撃ち抜かれた小さな死体だった。",
            "日付が変わった十月三十一日の午前一時過ぎ。東京都中野区の雑居ビルの三階。",
            "「<ruby>大峙<rt>おおとや</rt></ruby>さん、事件です」",
            "ぬるい缶ビールを片手に受話器を取った探偵の大峙<ruby>宗<rt>たかし</rt></ruby>に、宮城県警本部の<ruby>小<rt>こ</rt>牛<rt>ご</rt>田<rt>た</rt></ruby>刑事部長はそう切り出した。",
            "「石巻の民宿で二人が撃たれました。犯人は逃走中です。ぜひ手を貸してください」",
            "仕事終わりの冷えたビールを生きがいとする大峙がなぜぬるいビールを飲んでいたのかと言えば、長年連れ添った冷蔵庫のコンプレッサーが故障してしまったからだ。明日は万難を排して駅前のリサイクルショップへ行かねばならない。大峙は依頼を断ることにした。",
        ).map { readRubyBlock(Jsoup.parse("<p>$it</p>").selectFirst("p")!!) }
        compose.setContent {
            ReadioTheme(dark = false) {
                Surface(color = MaterialTheme.colorScheme.background) {
                    Column(Modifier.fillMaxSize().padding(horizontal = 14.dp, vertical = 40.dp)
                        .verticalScroll(rememberScrollState())) {
                        samples.forEach { sample ->
                            ReaderText(sample.text, sample.ruby, 23, ReaderFont.SERIF.family, MaterialTheme.colorScheme.onSurface)
                        }
                    }
                }
            }
        }
        compose.waitForIdle()
        val context = ApplicationProvider.getApplicationContext<Context>()
        File(context.getExternalFilesDir(null), "ruby-moon-density.png").outputStream().use {
            compose.onRoot().captureToImage().asAndroidBitmap().compress(Bitmap.CompressFormat.PNG, 100, it)
        }
    }

    @Test fun rubyAndFontsRenderWithoutOverlappingLines() {
        val selected = mutableStateOf(ReaderFont.DEFAULT)
        val large = mutableStateOf(false)
        val compact = mutableStateOf(false)
        val samples = listOf(
            "静かな朝、<ruby>図書館<rt>としょかん</rt></ruby>で本を開いた。窓の外では<ruby>小鳥<rt>ことり</rt></ruby>が鳴いている。",
            "<ruby>彼女<rt>かのじょ</rt></ruby>はゆっくりとページをめくり、<ruby>物語<rt>ものがたり</rt></ruby>の続きを読み始めた。次の行にも<ruby>漢字<rt>かんじ</rt></ruby>と読み仮名が並んでいる。",
            "「<ruby>明日<rt>あした</rt></ruby>もここで会いましょう」と、<ruby>少年<rt>しょうねん</rt></ruby>は言った。<ruby>約束<rt>やくそく</rt></ruby>を忘れないように。",
            "<ruby>一瞬<rt>いっしゅん</rt></ruby>、<ruby>不思議<rt>ふしぎ</rt></ruby>な光が見えた。<ruby>美<rt>うつく</rt></ruby>しい空だった。",
        ).map { readRubyBlock(Jsoup.parse("<p>$it</p>").selectFirst("p")!!) }
        compose.setContent {
            ReadioTheme(dark = false) {
                Surface(color = MaterialTheme.colorScheme.background) {
                    Column(Modifier.fillMaxSize().padding(horizontal = if (large.value) 48.dp else if (compact.value) 12.dp else 24.dp, vertical = 24.dp)
                        .verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(if (large.value || compact.value) 0.dp else 28.dp)) {
                        Text("루비 확인 · ${androidx.compose.ui.res.stringResource(selected.value.label)} · ${if (large.value) "30 / 여백 48 / 간격 0" else if (compact.value) "21 / 여백 12 / 간격 0" else "기본 21 / 여백 24 / 간격 28"}")
                        samples.forEachIndexed { index, sample ->
                            ReaderText(sample.text, sample.ruby, if (large.value) 30 else 21, selected.value.family,
                                MaterialTheme.colorScheme.onSurface, fontWeight = if (index == 1) FontWeight.SemiBold else FontWeight.Normal)
                        }
                    }
                }
            }
        }
        val context = ApplicationProvider.getApplicationContext<Context>()
        fun capture(name: String) {
            compose.waitForIdle()
            val screenshot = compose.onRoot().captureToImage().asAndroidBitmap()
            File(context.getExternalFilesDir(null), name).outputStream().use { screenshot.compress(Bitmap.CompressFormat.PNG, 100, it) }
        }
        ReaderFont.entries.forEach { font ->
            compose.runOnIdle { selected.value = font }
            compose.onNodeWithText(samples.first().text, substring = true).assertExists()
            capture("ruby-${font.name.lowercase()}.png")
        }
        compose.runOnIdle { selected.value = ReaderFont.SERIF; compact.value = true }
        capture("ruby-compact.png")
        compose.runOnIdle { large.value = true; compact.value = false }
        capture("ruby-large-dense.png")
    }
}
