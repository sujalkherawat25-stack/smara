package com.syntarus.smara.voice

import com.syntarus.smara.data.Api
import com.syntarus.smara.data.ApiError
import com.syntarus.smara.data.Chat
import com.syntarus.smara.data.ChatState
import com.syntarus.smara.data.Message
import com.syntarus.smara.data.Session
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import java.io.IOException

enum class Turn { PAUSED, LISTENING, THINKING, SPEAKING }

data class VoiceState(
    val turn: Turn = Turn.PAUSED,
    val level: Float = 0f,
    val you: String = "",
    val smara: String = "",
    val note: String = "",           // why it paused, in words for the person
    val card: Long = 0,              // a message that needs a tap before talking goes on
)

/** Talk, it is sent; Smara answers out loud; it listens again. One turn at a time, like a walkie-talkie. */
class VoiceMode(private val api: Api, private val chat: Chat, private val audio: Audio, private val session: Session, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(VoiceState())
    val state: StateFlow<VoiceState> = _state
    private var job: Job? = null
    @Volatile private var enough = false

    /** The big button: stop talking and send, cut Smara short and talk, or start again. */
    fun press() {
        when (_state.value.turn) {
            Turn.LISTENING -> enough = true
            Turn.PAUSED, Turn.SPEAKING -> start()
            Turn.THINKING -> Unit
        }
    }

    fun start() {
        job?.cancel()
        job = scope.launch { guarded { talk() } }
    }

    /** They tapped Yes or No under a card: say what Smara answers to that, then listen again. */
    fun goOn(after: Long) {
        job?.cancel()
        _state.update { it.copy(turn = Turn.THINKING, note = "", card = 0) }
        job = scope.launch { guarded { if (answer({ s -> s.messages.filter { !it.mine && it.id > after } }, { false })) talk() } }
    }

    fun stop(note: String = "") {
        job?.cancel()
        job = null
        _state.update { it.copy(turn = Turn.PAUSED, level = 0f, note = note) }
    }

    /** The voice screen closed: the next visit starts clean. */
    fun leave() {
        stop()
        _state.value = VoiceState()
    }

    private suspend fun talk() {
        while (true) {
            enough = false
            _state.update { it.copy(turn = Turn.LISTENING, note = "", card = 0) }
            val clip = audio.listen({ level -> _state.update { it.copy(level = level) } }, waitForPause = true) { enough }
                ?: return stop("I did not hear anything. Tap to talk.")
            _state.update { it.copy(turn = Turn.THINKING, level = 0f) }
            val said = api.speechToText(clip)
            if (said.isBlank()) return stop("I could not make out the words. Tap and say it again.")
            _state.update { it.copy(you = said, smara = "") }
            val id = chat.send(said, voice = true)
            if (!answer({ answers(it, id) }, { sendFailed(it, id) })) return
        }
    }

    private suspend fun guarded(work: suspend () -> Unit) {
        try {
            work()
        } catch (error: CancellationException) {
            throw error
        } catch (error: ApiError) {
            if (error.signedOut) session.signOut()
            stop(error.message)
        } catch (error: IOException) {
            stop(error.message ?: "Voice did not work this time. Tap to try again.")
        }
    }

    /** Says every new one of [lines] as it comes. False when talking should wait for the person. */
    private suspend fun answer(lines: (ChatState) -> List<Message>, failed: (ChatState) -> Boolean): Boolean {
        val told = mutableSetOf<Long>()
        while (true) {
            val next = withTimeoutOrNull(PATIENCE_MS) {
                chat.state.first { s -> failed(s) || lines(s).any { it.id !in told } || (told.isNotEmpty() && !s.busy) }
            } ?: run { stop("This is taking a while. The answer will come in the chat."); return false }
            if (failed(next)) { stop("That did not reach Smara. Check your internet and try again."); return false }
            val line = lines(next).firstOrNull { it.id !in told } ?: return true
            told += line.id
            val asks = line.choices.isNotEmpty() && line.tapped == null
            _state.update { it.copy(smara = line.text, card = if (asks) line.id else 0) }
            say(line.text)
            if (asks) {                                       // Yes or No is always a tap, never a guess from sound
                stop("Tap your answer to go on.")
                return false
            }
            _state.update { it.copy(turn = Turn.THINKING) }
        }
    }

    private suspend fun say(text: String) {
        val words = spoken(text)
        if (words.isBlank()) return
        val language = session.language.takeIf { it != Session.AUTO } ?: languageOf(words)
        val sound = api.textToSpeech(words, language)
        _state.update { it.copy(turn = Turn.SPEAKING) }
        audio.play(sound)
    }

    private companion object {
        const val PATIENCE_MS = 180_000L
    }
}

private fun sendFailed(state: ChatState, id: String) = state.messages.any { it.clientId == id && it.failed }

/** What Smara said after the person's line [id]. */
fun answers(state: ChatState, id: String): List<Message> {
    val at = state.messages.indexOfLast { it.mine && it.clientId == id }
    return if (at < 0) emptyList() else state.messages.drop(at + 1).filter { !it.mine }
}
