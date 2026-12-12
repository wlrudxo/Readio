package com.audiobookmaker.player

data class ScriptCue(val startMs: Long, val endMs: Long, val text: String, val segmentUid: String, val ruby: List<RubyAnnotation> = emptyList())

internal fun scriptAnchor(cues: List<ScriptCue>, positionMs: Long): Int {
    var low = 0
    var high = cues.lastIndex
    var found = -1
    while (low <= high) {
        val middle = (low + high) ushr 1
        if (cues[middle].startMs <= positionMs) { found = middle; low = middle + 1 }
        else high = middle - 1
    }
    return found
}

/** Where the previous/next sentence buttons seek within [chapter]; null means past the last sentence.
 *  Going back more than [restartMs] into a sentence restarts it, like a music player's previous button. */
internal fun sentenceStep(chapter: Chapter, positionMs: Long, forward: Boolean, restartMs: Long = 1_500): Long? {
    val starts = chapter.segments.filter { it.endMs > it.startMs }.map { it.startMs }
    if (forward) return starts.firstOrNull { it > positionMs }
    val current = starts.lastOrNull { it <= positionMs } ?: return 0
    return if (positionMs - current > restartMs) current else starts.lastOrNull { it < current } ?: 0
}
