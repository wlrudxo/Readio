package com.audiobookmaker.releasesmoke

import android.content.ContentValues
import android.content.Intent
import android.os.SystemClock
import android.provider.MediaStore
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.uiautomator.By
import androidx.test.uiautomator.BySelector
import androidx.test.uiautomator.UiDevice
import androidx.test.uiautomator.UiObject2
import androidx.test.uiautomator.Until
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream

/** Operates the installed release APK only through Android intents and visible UI. */
@RunWith(AndroidJUnit4::class)
class ReleaseSmokeTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val context get() = instrumentation.targetContext
    private val device = UiDevice.getInstance(instrumentation)
    private val appPackage = "com.audiobookmaker.player"
    private fun node(selector: BySelector): UiObject2 =
        device.wait(Until.findObject(selector), 15_000) ?: error("Missing UI: $selector")
    private fun text(value: String) = node(By.text(value))
    private fun desc(value: String) = node(By.desc(value))
    private fun start(intent: Intent = Intent().setClassName(appPackage, "$appPackage.MainActivity")) {
        context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }
    private fun openBook(title: String) {
        node(By.clazz("android.widget.EditText")).text = title
        val deadline = SystemClock.elapsedRealtime() + 15_000
        while (true) {
            device.findObjects(By.text(title)).firstOrNull { it.className != "android.widget.EditText" }?.let { it.click(); return }
            check(SystemClock.elapsedRealtime() < deadline) { "Book not shown: $title" }
            SystemClock.sleep(100)
        }
    }
    private fun position() = node(By.text(java.util.regex.Pattern.compile("0:[0-5][0-9] / 0:40"))).text

    @Test fun optimizedApkImportReaderRepeatSaveAndProcessRestart() {
        val id = "release-fixture-${System.currentTimeMillis()}"
        val title = "최적화 검사 ${System.currentTimeMillis()}"
        val sentence = "「可能性を一つ消すことができました。もう少し手掛かりがあると良いんですが──」本を読む。"
        val resolver = context.contentResolver
        val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, "$id.abk")
            put(MediaStore.MediaColumns.MIME_TYPE, "application/octet-stream")
        })!!
        try {
            resolver.openOutputStream(uri)!!.use { output ->
                ZipOutputStream(output).use { zip ->
                    ZipInputStream(instrumentation.context.assets.open("readio-v1.abk")).use { input ->
                        while (true) {
                            val entry = input.nextEntry ?: break
                            val bytes = input.readBytes()
                            zip.putNextEntry(ZipEntry(entry.name))
                            when (entry.name) {
                                "manifest.json" -> {
                                    val manifest = JSONObject(String(bytes))
                                    manifest.put("book_id", id)
                                    manifest.getJSONObject("book").put("id", id).put("title", title)
                                    val items = manifest.getJSONArray("chapters").getJSONObject(0).getJSONArray("items")
                                    items.getJSONObject(0).put("text", sentence).put("text_end", sentence.length).put("end_ms", 2_000)
                                    zip.write(manifest.toString().toByteArray())
                                }
                                "reader.json" -> {
                                    val reader = JSONObject(String(bytes))
                                    val section = reader.getJSONArray("sections").getJSONObject(0)
                                    section.put("html", section.getString("html").replace("문장 1", sentence.replace("本", "<ruby>本<rt>ほん</rt></ruby>")))
                                    zip.write(reader.toString().toByteArray())
                                }
                                else -> zip.write(bytes)
                            }
                            zip.closeEntry()
                        }
                    }
                }
            }
            start(Intent(Intent.ACTION_VIEW).setPackage(appPackage).setDataAndType(uri, "application/octet-stream")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
            openBook(title)
            text("본문 읽기").click()
            text(sentence)
            // The page reader shows its menu after a tap in the middle of the page.
            device.click(device.displayWidth / 2, device.displayHeight / 2)
            desc("읽기 설정").click()
            text("명조").click()
            desc("뒤로").click()
            text(sentence)
            device.waitForIdle()
            device.takeScreenshot(File(context.getExternalFilesDir(null), "readio-release-system-serif.png"))
            text(sentence).longClick()
            text("스크랩").click()
            text("음성 오류").click()
            node(By.clazz("android.widget.EditText")).text = "release 보존 확인"
            text("저장").click()
            text(sentence).longClick()
            text("문장 반복").click()
            desc("반복 해제하고 계속 재생")
            SystemClock.sleep(5_000)
            assertTrue(position().substring(2, 4).toInt() <= 2)
            assertTrue(device.hasObject(By.desc("반복 해제하고 계속 재생")))
            desc("반복 해제하고 계속 재생").click()
            desc("일시 정지")
            SystemClock.sleep(3_000)
            assertTrue(position().substring(2, 4).toInt() > 2)
            desc("일시 정지").click()
            desc("재생")
            SystemClock.sleep(500)
            val savedPosition = position()
            desc("북마크").click()
            desc("북마크 기록").click()
            text("북마크 기록 · 1")
            device.pressBack()
            device.waitForIdle()
            device.takeScreenshot(File(context.getExternalFilesDir(null), "readio-release-toolbar.png"))
            // The harness lives in another process, so this really restarts the release app.
            device.executeShellCommand("am force-stop $appPackage")
            start()
            openBook(title)
            assertEquals(savedPosition, position())
            desc("재생").click()
            desc("일시 정지").click()
            desc("북마크 기록").click()
            text("북마크 기록 · 1")
            device.pressBack()
            desc("책 관리").click()
            text("스크랩").click()
            text("release 보존 확인")
            text(sentence)
            desc("스크랩 닫기").click()
            desc("책 관리").click()
            text("이 기기에서 지우기").click()
            text("삭제").click()
        } finally { resolver.delete(uri, null, null) }
    }
}
