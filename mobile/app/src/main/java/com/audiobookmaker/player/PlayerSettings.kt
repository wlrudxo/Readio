package com.audiobookmaker.player

import android.content.Context
import android.content.SharedPreferences
import android.os.SystemClock
import android.provider.Settings
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withContext

val playbackSpeeds = (8..15).map { it / 10f }

/** [followCenter] keeps the playing sentence's first line a little above the middle instead of at the top;
 *  [smoothFollow] animates the list to the next sentence instead of jumping; [illustrations] shows the book's images in the text.
 *  The reader turns pages unless [pageMode] is off (scrolling); [volumeKeys] turns pages with the volume buttons. */
data class ReaderLayoutSettings(val segmentSpacing: Int = 28, val horizontalMargin: Int = 24, val font: ReaderFont = ReaderFont.DEFAULT,
    val followCenter: Boolean = false, val smoothFollow: Boolean = true, val illustrations: Boolean = true,
    val pageMode: Boolean = true, val volumeKeys: Boolean = false, val theme: ReaderTheme = ReaderTheme.DEFAULT) {
    init {
        require(segmentSpacing in 0..48) { "세그먼트 간격은 0~48로 선택하세요." }
        require(horizontalMargin in 0..48) { "좌우 여백은 0~48로 선택하세요." }
    }
}

class PlayerSettings(private val resources: android.content.res.Resources, private val preferences: SharedPreferences) {
    constructor(context: Context) : this(context.resources, context.getSharedPreferences("player_settings", Context.MODE_PRIVATE))
    /** One skip time for both directions. */
    private val mutableSeekSeconds = MutableStateFlow(preferences.getInt("seekSeconds", 15).also { require(it in 1..120) })
    val seekSeconds = mutableSeekSeconds.asStateFlow()
    private val mutableTextSize = MutableStateFlow(preferences.getInt("textSize", 21).also { require(it in 16..30) })
    val textSize = mutableTextSize.asStateFlow()

    private val mutableReaderLayout = MutableStateFlow(ReaderLayoutSettings(
        preferences.getInt("segmentSpacing", 28), preferences.getInt("horizontalMargin", 24),
        ReaderFont.valueOf(preferences.getString("readerFont", ReaderFont.DEFAULT.name)!!),
        preferences.getBoolean("followCenter", false), preferences.getBoolean("smoothFollow", true),
        preferences.getBoolean("illustrations", true), preferences.getBoolean("pageMode", true),
        preferences.getBoolean("volumeKeys", false), ReaderTheme.valueOf(preferences.getString("readerTheme", ReaderTheme.DEFAULT.name)!!)))
    val readerLayout = mutableReaderLayout.asStateFlow()

    suspend fun saveAll(seekSeconds: Int, size: Int, layout: ReaderLayoutSettings) = withContext(Dispatchers.IO) {
        require(seekSeconds in 1..120) { "건너뛰기 시간은 1~120초로 선택하세요." }
        require(size in 16..30) { "자막 크기는 16~30으로 선택하세요." }
        check(preferences.edit().putInt("seekSeconds", seekSeconds).putInt("textSize", size)
            .putInt("segmentSpacing", layout.segmentSpacing).putInt("horizontalMargin", layout.horizontalMargin).putString("readerFont", layout.font.name).putBoolean("followCenter", layout.followCenter).putBoolean("smoothFollow", layout.smoothFollow).putBoolean("illustrations", layout.illustrations)
            .putBoolean("pageMode", layout.pageMode).putBoolean("volumeKeys", layout.volumeKeys).putString("readerTheme", layout.theme.name)
            .commit()) { resources.getString(R.string.settings_save) }
        mutableSeekSeconds.value = seekSeconds
        mutableTextSize.value = size
        mutableReaderLayout.value = layout
    }
}

/** A boot-scoped monotonic deadline, independent of playback or the service lifetime. */
internal class SleepTimer(
    private val resources: android.content.res.Resources,
    private val preferences: SharedPreferences,
    private val now: () -> Long,
    private val boot: () -> Int,
) {
    constructor(context: Context) : this(
        context.resources, context.getSharedPreferences("sleep_timer", Context.MODE_PRIVATE),
        SystemClock::elapsedRealtime,
        { Settings.Global.getInt(context.contentResolver, Settings.Global.BOOT_COUNT, 0) },
    )

    fun start(durationMs: Long) {
        require(durationMs in 1..10_800_000L) { "잘못된 타이머 시간" }
        check(preferences.edit().putLong("deadline", now() + durationMs).putInt("boot", boot()).putLong("duration", durationMs).commit()) {
            resources.getString(R.string.timer_save)
        }
    }

    /** Length of the last minutes timer, kept after it ends so a shake can restart it. */
    fun lastDurationMs(): Long? = preferences.getLong("duration", 0).takeIf { it > 0 }

    fun remainingMs(): Long? {
        if (!preferences.contains("deadline")) return null
        if (preferences.getInt("boot", -1) != boot()) { cancel(); return null }
        return (preferences.getLong("deadline", 0) - now()).coerceAtLeast(0)
    }

    fun consumeExpired(): Boolean {
        if (remainingMs() != 0L) return false
        cancel()
        return true
    }

    fun cancel() {
        check(preferences.edit().remove("deadline").remove("boot").commit()) { resources.getString(R.string.timer_cancel) }
    }
}

/** A deliberate shake: acceleration well above gravity, at most once per [cooldownMs]. */
internal class ShakeGesture(private val thresholdG: Float = 2.5f, private val cooldownMs: Long = 1_500) {
    private var lastShake = Long.MIN_VALUE / 2

    fun accept(x: Float, y: Float, z: Float, nowMs: Long): Boolean {
        val g = kotlin.math.sqrt(x * x + y * y + z * z) / android.hardware.SensorManager.GRAVITY_EARTH
        if (g < thresholdG || nowMs - lastShake < cooldownMs) return false
        lastShake = nowMs
        return true
    }
}
