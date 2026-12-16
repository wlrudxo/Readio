package com.audiobookmaker.player

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.core.content.IntentCompat
import androidx.lifecycle.ViewModelProvider

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent { ReadioTheme { BooksApp() } }
        if (savedInstanceState == null) receivePackage(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        receivePackage(intent)
    }

    private fun receivePackage(intent: Intent) {
        val uri = when (intent.action) {
            Intent.ACTION_VIEW -> intent.data
            Intent.ACTION_SEND -> IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java)
            else -> return
        }
        val vm = ViewModelProvider(this)[BooksViewModel::class.java]
        if (uri == null || uri.scheme !in setOf("content", "file")) {
            vm.library.reportError(getString(R.string.intent_missing))
        } else vm.choosePackage(uri)
    }
}
