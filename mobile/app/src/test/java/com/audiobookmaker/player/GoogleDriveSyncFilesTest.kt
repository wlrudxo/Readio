package com.audiobookmaker.player

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.IOException
import java.net.URLDecoder
import java.security.MessageDigest

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36])
class GoogleDriveSyncFilesTest {
    private data class Call(val url: String, val method: String, val body: String?, val type: String)
    private fun checksum(text: String) = MessageDigest.getInstance("MD5").digest(text.toByteArray())
        .joinToString("") { "%02x".format(it) }
    private fun rows(vararg files: JSONObject) = HttpResult(200, JSONObject().put("files", JSONArray(files.toList())).toString())
    private fun file(id: String, name: String, text: String) = JSONObject().put("id", id).put("name", name).put("md5Checksum", checksum(text))
    private val context get() = ApplicationProvider.getApplicationContext<Context>()

    private fun client(calls: MutableList<Call>, delays: MutableList<Long> = mutableListOf(),
        handler: (Call) -> HttpResult): GoogleDriveSyncFiles {
        val prefs = context
            .getSharedPreferences("drive-fixture-${java.util.UUID.randomUUID()}", Context.MODE_PRIVATE)
        return GoogleDriveSyncFiles(context.resources, { true }, { "fixture-token" }, prefs, { "own.json" }, { url, _, method, body, type ->
            val call = Call(URLDecoder.decode(url, "UTF-8"), method, body, type)
            calls += call
            if (call.url.contains("mimeType=")) rows(JSONObject().put("id", "folder")) else handler(call)
        }, { delays += it })
    }

    @Test fun `first upload contains metadata and content in one request and updates checksum`() {
        val calls = mutableListOf<Call>()
        val text = "{\"text\":\"합성 기록\"}"
        val client = client(calls) { call -> when {
            call.url.contains("generateIds") -> HttpResult(200, "{\"ids\":[\"generated\"]}")
            call.method == "POST" -> HttpResult(200, "{\"id\":\"generated\"}")
            else -> rows()
        } }
        client.readPeers()
        client.writeOwn(text)
        client.writeOwn(text)
        val uploads = calls.filter { it.method == "POST" }
        assertEquals(1, uploads.size)
        val upload = uploads.single()
        assertTrue(upload.url.contains("uploadType=multipart"))
        assertTrue(upload.type.startsWith("multipart/related; boundary="))
        assertTrue(upload.body!!.contains("\"id\":\"generated\""))
        assertTrue(upload.body.contains(text))
        assertFalse(calls.any { it.method == "PATCH" })
    }

    @Test fun `lost create reply retries same id and verifies already created content`() {
        val calls = mutableListOf<Call>()
        val delays = mutableListOf<Long>()
        val text = "{\"records\":[]}"
        var posts = 0
        val client = client(calls, delays) { call -> when {
            call.url.contains("generateIds") -> HttpResult(200, "{\"ids\":[\"stable-id\"]}")
            call.method == "POST" -> if (++posts == 1) throw IOException("lost reply") else HttpResult(409, "")
            call.url.contains("/stable-id?") -> HttpResult(200, file("stable-id", "own.json", text).toString())
            else -> rows()
        } }
        client.readPeers()
        client.writeOwn(text)
        assertEquals(listOf(1000L), delays)
        assertEquals(2, posts)
        assertEquals(1, calls.filter { it.method == "POST" }.map { it.body }.distinct().size)
        client.writeOwn(text)
        assertEquals(2, posts)
    }

    @Test fun `listing follows empty pages and detects duplicate names across pages`() {
        val calls = mutableListOf<Call>()
        var duplicates = false
        val client = client(calls) { call -> when {
            call.url.contains("alt=media") -> HttpResult(200, "peer snapshot")
            call.url.contains("pageToken=next") -> rows(file("second", "peer.json", "peer snapshot"))
            else -> HttpResult(200, JSONObject().put("nextPageToken", "next").put("files",
                if (duplicates) JSONArray().put(file("first", "peer.json", "old")) else JSONArray()).toString())
        } }
        assertEquals(listOf("peer snapshot"), client.readPeers())
        client.peersMerged()
        assertTrue(client.readPeers().isEmpty())
        duplicates = true
        assertTrue(runCatching { client.readPeers() }.exceptionOrNull()!!.message!!.contains(context.getString(R.string.drive_duplicate, "peer.json")))
    }

    @Test fun `transient responses retry but permissions fail immediately`() {
        val calls = mutableListOf<Call>()
        val delays = mutableListOf<Long>()
        var count = 0
        var denied = false
        val client = client(calls, delays) {
            if (denied) HttpResult(403, "") else when (++count) {
                1 -> HttpResult(503, "")
                2 -> HttpResult(429, "")
                else -> rows()
            }
        }
        assertTrue(client.readPeers().isEmpty())
        assertEquals(listOf(1000L, 2000L), delays)
        denied = true
        assertTrue(runCatching { client.readPeers() }.isFailure)
        assertEquals(2, delays.size)
    }

    @Test fun `failed update keeps old checksum so next sync retries content`() {
        val calls = mutableListOf<Call>()
        var fail = true
        val client = client(calls) { call ->
            if (call.method == "PATCH") HttpResult(if (fail) 503 else 200, "{}")
            else rows(file("existing", "own.json", "old"))
        }
        client.readPeers()
        assertTrue(runCatching { client.writeOwn("new") }.isFailure)
        assertEquals(3, calls.count { it.method == "PATCH" })
        fail = false
        client.writeOwn("new")
        client.writeOwn("new")
        assertEquals(4, calls.count { it.method == "PATCH" })
        assertFalse(calls.any { it.method == "POST" })
    }

    @Test fun `conflicting create content and exhausted network retries stay failures`() {
        val calls = mutableListOf<Call>()
        var networkFailure = false
        val client = client(calls) { call -> when {
            networkFailure -> throw IOException("offline fixture")
            call.url.contains("generateIds") -> HttpResult(200, "{\"ids\":[\"stable-id\"]}")
            call.method == "POST" -> HttpResult(409, "")
            call.url.contains("/stable-id?") -> HttpResult(200, file("stable-id", "own.json", "wrong").toString())
            else -> rows()
        } }
        client.readPeers()
        assertTrue(runCatching { client.writeOwn("new") }.isFailure)
        networkFailure = true
        val before = calls.size
        assertTrue(runCatching { client.writeOwn("new") }.exceptionOrNull() is IOException)
        assertEquals(3, calls.size - before)
    }
}
