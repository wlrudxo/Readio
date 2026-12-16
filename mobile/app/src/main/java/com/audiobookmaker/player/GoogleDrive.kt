package com.audiobookmaker.player

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.res.Resources
import android.content.SharedPreferences
import com.google.android.gms.auth.api.identity.AuthorizationRequest
import com.google.android.gms.auth.api.identity.Identity
import com.google.android.gms.common.api.Scope
import com.google.android.gms.tasks.Tasks
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.util.UUID
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.security.MessageDigest

/** Full Drive access: the PC snapshots are uploaded by Google Drive for desktop, not by Readio, so the narrower
 *  `drive.file` scope cannot see them. The Android OAuth client is matched by package name and signing key. */
private const val DRIVE_SCOPE = "https://www.googleapis.com/auth/drive"
private val SYNC_FOLDER = listOf("AI_AudioBookMaker_Data", "listening_sync")
private const val FILES = "https://www.googleapis.com/drive/v3/files"
private const val UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
private const val FOLDER_TYPE = "application/vnd.google-apps.folder"

internal class HttpResult(val code: Int, val body: String) {
    fun json() = JSONObject(body)
}

/** HttpURLConnection has no PATCH; Google APIs accept it as a POST with a method override. */
private fun request(url: String, token: String, method: String = "GET", body: String? = null,
    contentType: String = "application/json; charset=UTF-8"): HttpResult {
    val connection = URL(url).openConnection() as HttpURLConnection
    try {
        connection.requestMethod = if (method == "PATCH") "POST" else method
        if (method == "PATCH") connection.setRequestProperty("X-HTTP-Method-Override", "PATCH")
        connection.connectTimeout = 15_000
        connection.readTimeout = 30_000
        connection.setRequestProperty("Authorization", "Bearer $token")
        if (body != null) {
            connection.doOutput = true
            connection.setRequestProperty("Content-Type", contentType)
            connection.outputStream.use { it.write(body.toByteArray()) }
        }
        val code = connection.responseCode
        val stream = if (code < 400) connection.inputStream else connection.errorStream
        return HttpResult(code, stream?.use { it.readBytes().decodeToString() }.orEmpty())
    } finally { connection.disconnect() }
}

private fun query(q: String) = URLEncoder.encode(q, "UTF-8")

private fun md5(text: String) = MessageDigest.getInstance("MD5").digest(text.toByteArray()).joinToString("") { "%02x".format(it) }

/** Google Play services keeps the grant and refreshes the access token; the flag only records that sync is on. */
class GoogleDriveAccount(context: Context) {
    internal val resources = context.resources
    private val preferences = context.getSharedPreferences("google_drive", Context.MODE_PRIVATE)
    private val client = Identity.getAuthorizationClient(context)

    private val driveRequest = AuthorizationRequest.builder().setRequestedScopes(listOf(Scope(DRIVE_SCOPE))).build()

    @Volatile private var authorizationRequired = false

    fun signedIn() = !authorizationRequired && preferences.getBoolean("signed_in", false)

    fun signOut() {
        check(preferences.edit().clear().commit()) { resources.getString(R.string.drive_clear) }
    }

    /** Returns the account choice and consent screen to show, or null when access is already granted. */
    suspend fun startLogin(): PendingIntent? = withContext(Dispatchers.IO) {
        val result = Tasks.await(client.authorize(driveRequest))
        if (result.hasResolution()) result.pendingIntent else { markSignedIn(); null }
    }

    /** Throws when the user cancelled or refused the consent screen. */
    fun completeLogin(data: Intent?) {
        client.getAuthorizationResultFromIntent(data)
        markSignedIn()
    }

    private fun markSignedIn() {
        authorizationRequired = false
        check(preferences.edit().putBoolean("signed_in", true).commit()) { resources.getString(R.string.drive_save) }
    }

    /** Blocking; call off the main thread. */
    fun token(): String {
        val result = Tasks.await(client.authorize(driveRequest))
        if (result.hasResolution()) {
            authorizationRequired = true
            throw DriveDisconnectedException(resources.getString(R.string.drive_permission))
        }
        return result.accessToken!!
    }
}

/** Reads the PCs' snapshots from and writes this phone's snapshot to `My Drive/AI_AudioBookMaker_Data/listening_sync`.
 *  One folder listing per sync: files whose checksum was already merged are not downloaded again, and an
 *  unchanged snapshot is not uploaded while the remote copy already has the same content. */
class GoogleDriveSyncFiles internal constructor(
    private val resources: Resources,
    private val signedIn: () -> Boolean,
    private val accessToken: () -> String,
    private val preferences: SharedPreferences,
    private val ownName: () -> String,
    private val send: (String, String, String, String?, String) -> HttpResult = ::request,
    private val pause: (Long) -> Unit = Thread::sleep,
) : SyncFiles {
    constructor(account: GoogleDriveAccount, preferences: SharedPreferences, ownName: () -> String) :
        this(account.resources, account::signedIn, account::token, preferences, ownName)

    private val api = DriveFiles(resources, send, pause)
    private fun call(url: String, token: String, method: String = "GET", body: String? = null,
        contentType: String = "application/json; charset=UTF-8") = api.call(url, token, method, body, contentType)

    private var folderId = ""
    private var listed = emptyMap<String, JSONObject>()

    override fun configured() = signedIn()

    override fun readPeers(): List<String> {
        val token = accessToken()
        folderId = api.resolveFolder(token, SYNC_FOLDER)
        val items = api.listFiles(token, "'$folderId' in parents and trashed=false", "id,name,md5Checksum")
            .filter { it.getString("name").endsWith(".json") }
        // Drive allows duplicate names; a snapshot must be one file per device.
        items.groupBy { it.getString("name") }.filterValues { it.size > 1 }.keys.firstOrNull()?.let { name ->
            error(resources.getString(R.string.drive_duplicate, name))
        }
        listed = items.associateBy { it.getString("name") }
        return items.filter { it.getString("name") != ownName() && preferences.getString("seen:${it.getString("name")}", null) != it.getString("md5Checksum") }
            .map { item ->
                val file = call("$FILES/${item.getString("id")}?alt=media", token)
                check(file.code == 200) { resources.getString(R.string.drive_read, item.getString("name"), file.code) }
                file.body
            }
    }

    override fun peersMerged() {
        val editor = preferences.edit()
        listed.filterKeys { it != ownName() }.forEach { (name, item) -> editor.putString("seen:$name", item.getString("md5Checksum")) }
        check(editor.commit()) { resources.getString(R.string.sync_save) }
    }

    override fun writeOwn(text: String) {
        val name = ownName()
        val existing = listed[name]
        if (existing?.getString("md5Checksum") == md5(text)) return
        val token = accessToken()
        if (existing != null) {
            val response = call("$UPLOAD/${existing.getString("id")}?uploadType=media", token, "PATCH", text)
            check(response.code == 200) { resources.getString(R.string.drive_upload, response.code) }
            listed = listed + (name to JSONObject(existing.toString()).put("md5Checksum", md5(text)))
            return
        }
        val generated = call("$FILES/generateIds?count=1&space=drive&type=files", token)
        check(generated.code == 200) { resources.getString(R.string.drive_file_id, generated.code) }
        val id = generated.json().getJSONArray("ids").getString(0)
        val metadata = JSONObject().put("id", id).put("name", name).put("parents", JSONArray().put(folderId))
            .put("mimeType", "application/json")
        val boundary = "readio-${UUID.randomUUID()}"
        val body = "--$boundary\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n$metadata\r\n" +
            "--$boundary\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n$text\r\n--$boundary--\r\n"
        val response = call("$UPLOAD?uploadType=multipart&fields=id", token, "POST", body, "multipart/related; boundary=$boundary")
        if (response.code == 409) {
            // A lost success response followed by a replay of the same generated ID.
            val created = call("$FILES/$id?fields=id,md5Checksum", token)
            check(created.code == 200 && created.json().getString("md5Checksum") == md5(text)) {
                resources.getString(R.string.drive_retry, id)
            }
        } else {
            check(response.code == 200) { resources.getString(R.string.drive_create, response.code) }
        }
        listed = listed + (name to JSONObject().put("id", id).put("name", name).put("md5Checksum", md5(text)))
    }
}

internal class DriveFiles(
    private val resources: Resources,
    private val send: (String, String, String, String?, String) -> HttpResult = ::request,
    private val pause: (Long) -> Unit = Thread::sleep,
) {
    // Creates use pre-generated IDs; replaying every request is therefore safe.
    fun call(url: String, token: String, method: String = "GET", body: String? = null,
        contentType: String = "application/json; charset=UTF-8"): HttpResult {
        for (attempt in 0..2) {
            try {
                val result = send(url, token, method, body, contentType)
                if (attempt == 2 || (result.code != 429 && result.code !in 500..599)) return result
            } catch (error: IOException) {
                if (attempt == 2) throw error
            }
            pause(1000L shl attempt)
        }
        error("Unreachable retry state")
    }

    fun listFiles(token: String, filter: String, fields: String): List<JSONObject> {
        val items = mutableListOf<JSONObject>()
        var pageToken = ""
        do {
            val response = call("$FILES?pageSize=1000&fields=" + query("nextPageToken,files($fields)") +
                "&q=" + query(filter) + if (pageToken.isEmpty()) "" else "&pageToken=" + query(pageToken), token)
            check(response.code == 200) { resources.getString(R.string.drive_list, response.code) }
            val page = response.json()
            val rows = page.getJSONArray("files")
            for (index in 0 until rows.length()) items += rows.getJSONObject(index)
            pageToken = page.optString("nextPageToken")
        } while (pageToken.isNotEmpty())
        return items
    }
    /** Drive addresses files by ID, so the folder path is resolved one name at a time from My Drive. */
    fun resolveFolder(token: String, path: List<String>): String = path.fold("root") { parent, name ->
        val folders = listFiles(token,
            "name='$name' and '$parent' in parents and mimeType='$FOLDER_TYPE' and trashed=false", "id")
        check(folders.size == 1) { resources.getString(R.string.drive_folders, path.joinToString("/"), name, folders.size) }
        folders.single().getString("id")
    }

}

/** Uses the same Drive v3 path resolver as listening sync; packages are streamed, never loaded into memory. */
class GoogleDriveLibrarySource(private val account: GoogleDriveAccount) : CloudLibrarySource {
    private val api = DriveFiles(account.resources)
    private val path = listOf("AI_AudioBookMaker_Data", "readio_library")
    private var files = emptyMap<String, JSONObject>()
    private var covers: Map<String, JSONObject>? = null
    override fun configured() = account.signedIn()
    private fun index(token: String) {
        val folder = api.resolveFolder(token, path)
        files = named(api.listFiles(token, "'$folder' in parents and trashed=false", "id,name,mimeType"))
        covers = null
    }
    private fun named(rows: List<JSONObject>): Map<String, JSONObject> {
        require(rows.map { it.getString("name") }.distinct().size == rows.size) { account.resources.getString(R.string.cloud_duplicate) }
        return rows.associateBy { it.getString("name") }
    }
    @Synchronized
    override fun catalog(): String? {
        val token = account.token()
        index(token)
        val item = files["catalog.json"] ?: return null
        val result = api.call("$FILES/${item.getString("id")}?alt=media", token)
        if (result.code == 404) return null
        check(result.code == 200) { account.resources.getString(R.string.cloud_read, result.code) }
        return result.body
    }
    @Synchronized
    override fun download(path: String, destination: java.io.File, progress: (Long) -> Unit): Boolean {
        val token = account.token()
        if (!path.startsWith("covers/") || files.isEmpty()) index(token)
        val item = if (path.startsWith("covers/")) {
            if (covers == null) {
                val folder = files["covers"] ?: return false
                covers = named(api.listFiles(token, "'${folder.getString("id")}' in parents and trashed=false", "id,name"))
            }
            covers!![path.removePrefix("covers/")]
        } else files[path]
        if (item == null) return false
        val connection = URL("$FILES/${item.getString("id")}?alt=media").openConnection() as HttpURLConnection
        try {
            connection.connectTimeout = 15_000
            connection.readTimeout = 30_000
            connection.setRequestProperty("Authorization", "Bearer $token")
            if (connection.responseCode == 404) return false
            check(connection.responseCode == 200) { account.resources.getString(R.string.cloud_download, connection.responseCode) }
            connection.inputStream.use { input -> destination.outputStream().use { output ->
                val buffer = ByteArray(64 * 1024)
                var bytes = 0L
                progress(0)
                while (true) {
                    val count = input.read(buffer)
                    if (count < 0) break
                    output.write(buffer, 0, count)
                    bytes += count
                    progress(bytes)
                }
                output.fd.sync()
            } }
            return true
        } finally { connection.disconnect() }
    }
}

internal class DriveDisconnectedException(message: String) : IllegalStateException(message)

internal class OncePerProcessNotice {
    private val shown = java.util.concurrent.atomic.AtomicBoolean(false)
    fun claim(): Boolean = shown.compareAndSet(false, true)
}

internal val CloudConnectionNotice = OncePerProcessNotice()
