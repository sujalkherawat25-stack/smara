package com.syntarus.smara.voice

import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.sqrt

const val SAMPLE_RATE = 16_000
const val MAX_CLIP_S = 25              // the speech service's own limit for one clip
private const val SPOKEN_LIMIT = 560   // the server speaks at most 600 characters in one go

val VOICE_LANGUAGES = listOf(
    "auto" to "Automatic", "en-IN" to "English", "hi-IN" to "Hindi", "gu-IN" to "Gujarati", "mr-IN" to "Marathi", "bn-IN" to "Bengali",
    "ta-IN" to "Tamil", "te-IN" to "Telugu", "kn-IN" to "Kannada", "ml-IN" to "Malayalam", "pa-IN" to "Punjabi", "od-IN" to "Odia",
)

/** Loudness of a piece of recording, 0..1. */
fun loudness(samples: ShortArray, count: Int): Float {
    if (count <= 0) return 0f
    var sum = 0.0
    for (i in 0 until count) sum += samples[i].toDouble() * samples[i]
    return (sqrt(sum / count) / Short.MAX_VALUE).toFloat()
}

/**
 * Decides when the person has finished talking. It learns how loud the room is, hears speech when it is clearly louder than
 * that, and ends after [PAUSE_MS] of quiet, so a short breath does not cut a sentence.
 */
class EndOfSpeech {
    enum class Heard { WAITING, TALKING, DONE, NOTHING }

    private var room = 0.01f
    private var talkedMs = 0
    private var quietMs = 0
    private var totalMs = 0

    val talked get() = talkedMs >= MIN_TALK_MS

    fun next(level: Float, ms: Int): Heard {
        totalMs += ms
        val speaking = level > (room * 2.5f).coerceIn(0.008f, 0.12f)
        // The quiet between words shows how loud the room is; a steady noise such as a fan is learned within two seconds.
        room += (level - room) * if (level < room) 0.5f else 0.005f
        if (speaking) {
            talkedMs += ms
            quietMs = 0
        } else {
            quietMs += ms
            if (!talked && quietMs > 600) talkedMs = 0        // a knock or a cough is not the start of a sentence
        }
        return when {
            totalMs >= MAX_CLIP_S * 1000 -> if (talked) Heard.DONE else Heard.NOTHING
            talked && quietMs >= PAUSE_MS -> Heard.DONE
            !talked && totalMs >= NOTHING_MS -> Heard.NOTHING
            talked -> Heard.TALKING
            else -> Heard.WAITING
        }
    }

    companion object {
        const val PAUSE_MS = 1_300
        const val MIN_TALK_MS = 250
        const val NOTHING_MS = 9_000
    }
}

/** The recording as a WAV file (mono, 16-bit). */
fun wav(pcm: ByteArray, rate: Int = SAMPLE_RATE): ByteArray = ByteBuffer.allocate(44 + pcm.size).order(ByteOrder.LITTLE_ENDIAN).apply {
    put("RIFF".toByteArray()); putInt(36 + pcm.size); put("WAVEfmt ".toByteArray())
    putInt(16); putShort(1); putShort(1); putInt(rate); putInt(rate * 2); putShort(2); putShort(16)
    put("data".toByteArray()); putInt(pcm.size); put(pcm)
}.array()

/**
 * What is said out loud: the start of the answer as a person would say it. Links, tables, marks and emoji are left out, and it
 * stops at the end of a sentence. The whole answer stays in the chat.
 */
fun spoken(text: String, limit: Int = SPOKEN_LIMIT): String {
    val plain = text
        .replace(Regex("```[\\s\\S]*?```"), " ")
        .replace(Regex("\\[([^\\]]+)]\\([^)]*\\)"), "$1")
        .replace(Regex("https?://\\S+"), "")
        .replace(Regex("(?m)^\\s*\\|.*\\|\\s*$"), "")
        .replace(Regex("(?m)^\\s{0,3}(#{1,6}|[-*•]|\\d+[.)])\\s+"), "")
        .replace(Regex("[*_~>#`]+"), "")
        .replace(Regex("[\\x{1F000}-\\x{1FAFF}\\x{2600}-\\x{27BF}\\x{FE0F}\\x{200D}\\x{2190}-\\x{21FF}]"), "")
        .replace(Regex("[ \\t]*\\n+[ \\t]*"), "\n")
        .replace(Regex("([^.?!।:,;\\n])\\n"), "$1. ")         // a list is read with a stop after each line
        .replace(Regex("\\s+"), " ")
        .trim()
    if (plain.length <= limit) return plain
    val cut = plain.take(limit)
    val end = listOf(". ", "? ", "! ", "। ").maxOf { cut.lastIndexOf(it) }
    if (end > limit / 3) return cut.take(end + 1).trim()
    return cut.substringBeforeLast(' ', cut).trim() + "…"
}

/** The voice that fits the script the answer is written in; Latin letters (English and Hinglish) get the Indian English voice. */
fun languageOf(text: String): String {
    val scripts = listOf(
        'ऀ'..'ॿ' to "hi-IN", 'ঀ'..'৿' to "bn-IN", '਀'..'੿' to "pa-IN", '઀'..'૿' to "gu-IN",
        '଀'..'୿' to "od-IN", '஀'..'௿' to "ta-IN", 'ఀ'..'౿' to "te-IN", 'ಀ'..'೿' to "kn-IN",
        'ഀ'..'ൿ' to "ml-IN",
    )
    val letters = text.count { it.isLetter() }
    if (letters == 0) return "en-IN"
    val (count, language) = scripts.map { (range, name) -> text.count { it in range } to name }.maxBy { it.first }
    return if (count > letters * 0.3) language else "en-IN"
}
