package com.audiobookmaker.player

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import java.io.File

/** Deleting a book keeps its listening records by design; tests that need a first open start clean. */
internal fun forgetListening(context: Context, bookId: String) {
    SQLiteDatabase.openDatabase(File(context.filesDir, "readio/library.sqlite3").path, null, SQLiteDatabase.OPEN_READWRITE).use {
        it.delete("listening_records", "book_id=?", arrayOf(bookId))
    }
}
