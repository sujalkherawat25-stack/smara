package com.syntarus.smara.data

import android.content.Context
import android.net.Uri
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.io.File
import java.time.Instant
import java.util.UUID

data class ChatState(
    val messages: List<Message> = emptyList(),
    val busy: Boolean = false,          // Smara is working on an answer
    val more: Boolean = false,          // older messages can be loaded
    val loaded: Boolean = false,
    val offline: Boolean = false,
    val waiting: Waiting? = null,       // the PC does nothing until this is answered
)

/** What is picked for the next message. */
data class Draft(val files: List<Outgoing> = emptyList(), val place: Place? = null, val working: Int = 0) {
    val empty get() = files.isEmpty() && place == null
}

/** The one conversation, kept up to date while the app is open. Shared by the chat and voice screens. */
class Chat(private val app: Context, private val api: Api, private val session: Session, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(ChatState())
    val state: StateFlow<ChatState> = _state
    val draft = MutableStateFlow(Draft())
    private val uploaded = mutableSetOf<String>()
    private val waiting = mutableSetOf<String>()       // not sent because there was no connection: sent by itself when it is back

    init {                                                     // picked long ago and never sent
        scope.launch(Dispatchers.IO) {
            listOf("draft", "camera").flatMap { File(chatFiles(app), it).listFiles().orEmpty().toList() }
                .filter { System.currentTimeMillis() - it.lastModified() > 86_400_000L }.forEach { it.deleteRecursively() }
        }
    }

    /** Runs while the app is on screen; cancelled when it is not. */
    suspend fun follow() {
        var pause = 1_000L
        var fresh = true
        while (true) {
            try {
                if (fresh) {                                  // after a break: the newest page, so nothing in between is missed
                    val page = api.messages()
                    _state.update { s ->
                        val gap = s.messages.none { it.id != 0L && it.id >= (page.messages.firstOrNull()?.id ?: 0) }
                        val keep = if (gap) s.messages.filter { it.id == 0L } else s.messages
                        s.copy(messages = merge(keep, page.messages), busy = page.busy, waiting = page.waiting, more = if (gap) page.more else s.more, loaded = true, offline = false)
                    }
                    fresh = false
                    _state.value.messages.filter { it.failed && it.clientId in waiting }.forEach(::retry)
                } else {
                    val now = _state.value
                    take(api.updates(newest(), now.busy, 25))
                }
                session.seen = newest()
                pause = 1_000
            } catch (error: CancellationException) {
                throw error
            } catch (error: ApiError) {
                if (error.signedOut) { session.signOut(); return }
                _state.update { it.copy(offline = true) }
                fresh = true
                delay(pause)
                pause = (pause * 2).coerceAtMost(15_000)
            }
        }
    }

    fun newest(): Long = _state.value.messages.maxOfOrNull { it.id } ?: 0

    private fun take(page: Page) = _state.update { it.copy(messages = merge(it.messages, page.messages), busy = page.busy, waiting = page.waiting, offline = false) }

    suspend fun older() {
        val first = _state.value.messages.firstOrNull { it.id != 0L }?.id ?: return
        val page = runCatching { api.messages(first) }.getOrNull() ?: return
        _state.update { it.copy(messages = merge(it.messages, page.messages), more = page.more) }
    }

    /** Shown at once; the server's copy takes its place when it arrives. Returns the id to follow it by. */
    fun send(text: String, voice: Boolean = false, with: Draft = Draft()): String {
        val id = UUID.randomUUID().toString()
        val files = with.files.mapIndexed { n, f ->           // kept under the message's id, where the chat looks for them
            val to = File(chatFiles(app), "$id/$n/${f.file.name}")
            to.parentFile?.mkdirs()
            if (f.file.renameTo(to)) f.copy(file = to) else f
        }
        val line = Message(0, true, text.trim(), Instant.now(), clientId = id, voice = voice, after = newest(),
            files = files.map { it.sent }, outgoing = files, place = with.place)
        _state.update { it.copy(messages = it.messages + line) }
        deliver(line)
        return line.clientId!!
    }

    /** Copies what was picked into the next message. Returns what to tell the person, or null when all went well. */
    suspend fun pick(uris: List<Uri>): String? {
        val room = MAX_FILES - draft.value.files.size
        var problem = if (uris.size > room) "You can send up to $MAX_FILES files at a time." else null
        for (uri in uris.take(room.coerceAtLeast(0))) {
            draft.update { it.copy(working = it.working + 1) }
            try {
                val file = take(app, uri)
                draft.update { it.copy(files = it.files + file) }
            } catch (error: ApiError) {
                problem = error.message
            } finally {
                draft.update { it.copy(working = it.working - 1) }
            }
        }
        return problem
    }

    suspend fun pickPlace(): String? {
        draft.update { it.copy(working = it.working + 1) }
        return try {
            val place = here(app)
            draft.update { it.copy(place = place) }
            null
        } catch (error: ApiError) {
            error.message
        } finally {
            draft.update { it.copy(working = it.working - 1) }
        }
    }

    fun drop(file: Outgoing) {
        draft.update { d -> d.copy(files = d.files.filter { it.id != file.id }) }
        file.file.parentFile?.deleteRecursively()
    }

    fun retry(line: Message) {
        waiting -= line.clientId.orEmpty()
        mark(line.clientId) { it.copy(failed = false, why = null) }
        deliver(line)
    }

    private fun mark(clientId: String?, change: (Message) -> Message) =
        _state.update { s -> s.copy(messages = s.messages.map { if (it.id == 0L && it.clientId == clientId) change(it) else it }) }

    private fun deliver(line: Message) {
        scope.launch {
            var reached = true
            repeat(3) { turn ->                               // the same id each time: the server reads it once
                try {
                    for (f in line.outgoing) if (f.id !in uploaded) {
                        if (!f.file.isFile) throw ApiError(410, "That file is no longer on the phone. Please pick it again.")
                        api.upload(f)
                        uploaded += f.id
                    }
                    api.send(line)
                    mark(line.clientId) { it.copy(delivered = true) }
                    working(line.after)
                    return@launch
                } catch (error: ApiError) {
                    if (error.signedOut) { session.signOut(); return@launch }
                    if (!error.offline && error.status < 500) {
                        uploaded -= line.outgoing.map { it.id }.toSet()          // the next try sends them again
                        mark(line.clientId) { it.copy(failed = true, why = if (line.outgoing.isEmpty()) null else error.message) }
                        return@launch
                    }
                    reached = !error.offline
                    delay(1_500L * (turn + 1))
                }
            }
            if (!reached) waiting += line.clientId!!
            mark(line.clientId) { it.copy(failed = true) }
        }
    }

    /** null when done, else what to tell the person. */
    suspend fun tap(line: Message, choice: Choice): String? = try {
        val before = newest()
        api.tap(line.id, choice.id)
        answered(line.id, choice.id)
        working(before)
        null
    } catch (error: ApiError) {
        if (error.status == 409) answered(line.id, "other")
        if (error.signedOut) session.signOut()
        error.message
    }

    /** Show that Smara is at work, unless the answer was quicker than the confirmation. The server's word follows. */
    private fun working(after: Long) =
        _state.update { s -> if (s.messages.any { !it.mine && it.id > after }) s else s.copy(busy = true) }

    private fun answered(id: Long, choice: String) =
        _state.update { s -> 
            s.copy(
                messages = s.messages.map { if (it.id == id) it.copy(tapped = choice) else it },
                waiting = s.waiting?.takeIf { it.line?.id != id },
            )
        }

    fun clear() {
        waiting.clear()
        uploaded.clear()
        draft.value = Draft()
        scope.launch(Dispatchers.IO) { chatFiles(app).deleteRecursively() }      // signed out: nothing of the chat stays on the phone
        _state.value = ChatState()
    }
}
