package com.syntarus.smara.data

import android.util.Base64
import com.syntarus.smara.BuildConfig
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.runInterruptible
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/** [status] 0: the phone could not reach Smara at all. [message] is always fit to show. */
class ApiError(val status: Int, override val message: String) : IOException(message) {
    val signedOut get() = status == 401
    val offline get() = status == 0
}

/** Every call the app makes. The token goes only to Smara's own address, and redirects are not followed. */
class Api(private val base: String = BuildConfig.SERVER, private val token: () -> String?) {

    suspend fun loginStart(phone: String): Login = post("/app/v1/login/start", JSONObject().put("name", phone)).let { o ->
        val links = o.optJSONObject("links") ?: JSONObject()
        Login(o.getString("secret"), o.getString("code"), o.getString("message"), links.optString("whatsapp").ifBlank { null },
            links.optString("telegram").ifBlank { null }, o.optLong("interval", 3))
    }

    suspend fun loginPoll(secret: String): LoginResult = post("/app/v1/login/poll", JSONObject().put("secret", secret)).let {
        LoginResult(it.optString("status"), it.optString("token").ifBlank { null }, it.optString("name"))
    }

    /** A newer app on the download page, or null (also when there is no release: the server answers 204). */
    suspend fun latest(): Release? = release(get("/android/latest"), BuildConfig.VERSION_CODE)

    suspend fun me(): Account = get("/app/v1/me").let { Account(it.optString("name"), it.optString("phone"), it.optBoolean("push"), it.optBoolean("voice")) }

    suspend fun messages(before: Long = 0): Page = page(get("/app/v1/messages?before=$before"))

    suspend fun updates(after: Long, busy: Boolean, waitS: Int): Page =
        page(get("/app/v1/updates?after=$after&busy=$busy&wait=$waitS", readS = waitS + 15))

    suspend fun send(line: Message) {
        val body = JSONObject().put("id", line.clientId).put("text", line.text).put("voice", line.voice)
        if (line.outgoing.isNotEmpty()) body.put("files", JSONArray(line.outgoing.map { JSONObject().put("id", it.id).put("name", it.name).put("mime", it.mime) }))
        line.place?.let { p ->
            val at = JSONObject().put("latitude", p.latitude).put("longitude", p.longitude).put("address", p.address)
            p.accuracy?.let { at.put("accuracy", it.toDouble()) }
            body.put("place", at)
        }
        post("/app/v1/messages", body)
    }

    /** One photo or file, before the message that names it. Sending the same one again is harmless. */
    suspend fun upload(file: Outgoing) { call("POST", "/app/v1/files/${file.id}", null, 90, ::body, file.file) }

    suspend fun tap(message: Long, button: String) { post("/app/v1/messages/$message/tap", JSONObject().put("button", button)) }

    suspend fun report(message: Long, reason: String) { post("/app/v1/messages/$message/report", JSONObject().put("reason", reason)) }

    suspend fun download(message: Long, n: Int, to: File) = call("GET", "/app/v1/messages/$message/file?n=$n", null, 60, { http ->
        to.parentFile?.mkdirs()
        val part = File(to.path + ".part")
        http.inputStream.use { input -> part.outputStream().use { input.copyTo(it) } }
        if (!part.renameTo(to)) throw IOException("not kept")
    })

    suspend fun pc(): PcState = pcState(get("/app/v1/pc"))

    suspend fun stopPc(): Int = post("/app/v1/pc/stop").optInt("stopped")

    suspend fun disconnectPc(id: String) { post("/app/v1/pc/$id/disconnect") }

    suspend fun push(address: String) { post("/app/v1/push", JSONObject().put("token", address)) }

    suspend fun logout() { post("/app/v1/logout") }

    suspend fun deleteAccount(confirm: String) { post("/app/v1/account/delete", JSONObject().put("confirm", confirm), readS = 90) }

    suspend fun speechToText(wav: ByteArray): String = post(
        "/bridge/stt", JSONObject().put("mime", "audio/wav").put("audio", Base64.encodeToString(wav, Base64.NO_WRAP)), readS = 60,
    ).optString("transcript").trim()

    suspend fun textToSpeech(text: String, language: String): ByteArray =
        Base64.decode(post("/bridge/tts", JSONObject().put("text", text).put("language", language), readS = 45).getString("audio"), Base64.DEFAULT)

    private suspend fun get(path: String, readS: Int = 30) = call("GET", path, null, readS, ::body)

    private suspend fun post(path: String, json: JSONObject = JSONObject(), readS: Int = 30) = call("POST", path, json, readS, ::body)

    private fun body(http: HttpURLConnection) = JSONObject(http.inputStream.bufferedReader().use { it.readText() }.ifBlank { "{}" })

    private suspend fun <T> call(method: String, path: String, json: JSONObject?, readS: Int, read: (HttpURLConnection) -> T, file: File? = null): T =
        runInterruptible(Dispatchers.IO) {
            val http = URL(base + path).openConnection() as HttpURLConnection
            try {
                http.requestMethod = method
                http.connectTimeout = 15_000
                http.readTimeout = readS * 1000
                http.instanceFollowRedirects = false
                http.setRequestProperty("Accept", "application/json")
                http.setRequestProperty("User-Agent", "Smara-Android/${BuildConfig.VERSION_NAME}")
                token()?.let { http.setRequestProperty("Authorization", "Bearer $it") }
                if (json != null) {
                    http.doOutput = true
                    http.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                    http.outputStream.use { it.write(json.toString().toByteArray()) }
                }
                if (file != null) {
                    http.doOutput = true
                    http.setFixedLengthStreamingMode(file.length())
                    http.setRequestProperty("Content-Type", "application/octet-stream")
                    http.outputStream.use { out -> file.inputStream().use { it.copyTo(out) } }
                }
                val status = http.responseCode
                if (status !in 200..299) throw ApiError(status, said(status, http.errorStream?.bufferedReader()?.use { it.readText() }.orEmpty()))
                read(http)
            } catch (error: ApiError) {
                throw error
            } catch (error: IOException) {
                throw ApiError(0, "No connection. Check your internet and try again.")
            } finally {
                http.disconnect()
            }
        }
}

/** A plain sentence for a refused call. The server's own sentence is used where it wrote one for people. */
fun said(status: Int, body: String): String {
    val json = runCatching { JSONObject(body) }.getOrNull()
    val theirs = json?.optJSONObject("error")?.optString("message").orEmpty().ifBlank { if (json?.opt("detail") is String) json.optString("detail") else "" }
    return when {
        status == 401 -> "You are signed out. Please sign in again."
        theirs.isNotBlank() && status in listOf(400, 403, 409, 410, 413, 429, 502, 503) -> theirs.replaceFirstChar { it.uppercase() }
        status >= 500 -> "Smara is not answering right now. Please try again in a minute."
        else -> "That did not work. Please try again."
    }
}
