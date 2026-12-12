package com.audiobookmaker.player

import java.io.File

/** Inert remote boundary: never reads saved Drive grants or cached cloud catalogs. */
internal object DisabledDrive : SyncFiles, CloudLibrarySource {
    override fun configured() = false
    override fun readPeers(): List<String> = error("Drive is disabled")
    override fun peersMerged() = Unit
    override fun writeOwn(text: String): Unit = error("Drive is disabled")
    override fun catalog(): String? = error("Drive is disabled")
    override fun download(path: String, destination: File, progress: (Long) -> Unit): Boolean = error("Drive is disabled")
}
