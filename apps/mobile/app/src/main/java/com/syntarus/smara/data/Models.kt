package com.syntarus.smara.data

import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.time.OffsetDateTime

data class Choice(val id: String, val title: String)

data class SentFile(val name: String, val mime: String, val bytes: Long)

/** One line of the conversation. [id] is the server's; a line still on its way has [id] 0 and a [clientId]. */
data class Message(
    val id: Long,
    val mine: Boolean,
    val text: String,
    val at: Instant,
    val channel: String = "app",
    val clientId: String? = null,
    val choices: List<Choice> = emptyList(),
    val tapped: String? = null,
    val file: SentFile? = null,         // a file Smara sent
    val files: List<SentFile> = emptyList(),       // files the person sent
    val outgoing: List<Outgoing> = emptyList(),    // the same files while they are on their way
    val place: Place? = null,
    val failed: Boolean = false,
    val why: String? = null,            // what went wrong, when it is something the person can do something about
    val voice: Boolean = false,
    val delivered: Boolean = false,     // Smara has it. Some lines never come back (a one-time code is used and not kept)
    val after: Long = 0,                // the newest line when this one was written: its place while it has no id
) {
    val sending get() = id == 0L && !failed && !delivered
    val attached get() = listOfNotNull(file) + files
    val key get() = clientId ?: "m$id"
}

/** What the PC is stopped at until the person answers. [line] carries its buttons; a code is typed as a message instead. */
data class Waiting(val text: String, val code: Boolean, val line: Message?)

data class Page(val messages: List<Message>, val more: Boolean, val busy: Boolean, val waiting: Waiting? = null)

data class Login(val secret: String, val code: String, val message: String, val whatsapp: String?, val telegram: String?, val intervalS: Long)

data class LoginResult(val status: String, val token: String?, val name: String)

/** A newer Smara for Android on the download page. Outside the Play Store nothing else would tell the person. */
data class Release(val version: String, val code: Int, val notes: String, val page: String)

/** The release, when it is newer than the app that asked ([mine] is its versionCode); else null. */
fun release(o: JSONObject, mine: Int): Release? {
    val code = o.optInt("code")
    val page = o.optString("page")
    if (code <= mine || o.optString("version").isBlank() || !page.startsWith("https://")) return null
    return Release(o.optString("version"), code, o.optString("notes"), page)
}

data class Account(val name: String, val phone: String, val push: Boolean, val voice: Boolean)

data class Pc(val id: String, val name: String, val online: Boolean, val lastSeen: Instant?)

data class PcTask(val task: String, val status: String, val asking: String?)

data class PcState(val pcs: List<Pc>, val tasks: List<PcTask>)

private fun JSONObject.textOrNull(name: String): String? = if (isNull(name)) null else optString(name).ifBlank { null }

private fun time(value: String?): Instant? = value?.let { runCatching { OffsetDateTime.parse(it).toInstant() }.getOrNull() }

fun <T> JSONArray?.map(read: (JSONObject) -> T): List<T> = if (this == null) emptyList() else (0 until length()).map { read(getJSONObject(it)) }

fun message(o: JSONObject): Message = Message(
    id = o.getLong("id"),
    mine = o.optString("from") == "owner",
    text = o.optString("text"),
    at = time(o.textOrNull("at")) ?: Instant.now(),
    channel = o.optString("channel", "app"),
    clientId = o.textOrNull("client_id"),
    choices = o.optJSONArray("buttons").map { Choice(it.getString("id"), it.getString("title")) },
    tapped = o.textOrNull("tapped"),
    file = o.optJSONObject("file")?.let { SentFile(it.optString("name", "file"), it.optString("mime", "application/octet-stream"), it.optLong("bytes")) },
    files = o.optJSONArray("files").map { SentFile(it.optString("name", "file"), it.optString("mime", "application/octet-stream"), it.optLong("bytes")) },
)

fun page(o: JSONObject) = Page(o.optJSONArray("messages").map(::message), o.optBoolean("more"), o.optBoolean("busy"), o.optJSONObject("waiting")?.let(::waiting))

private fun waiting(o: JSONObject): Waiting {
    val choices = o.optJSONArray("buttons").map { Choice(it.getString("id"), it.getString("title")) }
    val line = if (o.isNull("message") || choices.isEmpty()) null else Message(o.getLong("message"), false, "", Instant.now(), choices = choices)
    return Waiting(o.optString("text"), o.optBoolean("code"), line)
}

fun pcState(o: JSONObject) = PcState(
    pcs = o.optJSONArray("pcs").map { Pc(it.getString("id"), it.optString("name", "PC"), it.optBoolean("online"), time(it.textOrNull("last_seen"))) },
    tasks = o.optJSONArray("tasks").map { PcTask(it.optString("task"), it.optString("status"), it.textOrNull("asking")) },
)

/**
 * The conversation on screen after new lines came in: the server's copy replaces the one still shown as "sending" (same
 * clientId), a line seen twice is kept once, and everything stays in the server's order. A line Smara has but never sends back
 * stays where it was written; lines still on their way are last.
 */
fun merge(shown: List<Message>, fresh: List<Message>): List<Message> {
    val byId = LinkedHashMap<Long, Message>()
    shown.filter { it.id != 0L }.forEach { byId[it.id] = it }
    fresh.forEach { byId[it.id] = it }
    val arrived = byId.values.mapNotNull { if (it.mine) it.clientId else null }.toSet()
    val lines = byId.values.sortedBy { it.id }.toMutableList()
    val own = shown.filter { it.id == 0L && it.clientId !in arrived }
    own.filter { it.delivered }.asReversed().forEach { line -> lines.add(lines.indexOfLast { it.id != 0L && it.id <= line.after } + 1, line) }
    return lines + own.filter { !it.delivered }
}
