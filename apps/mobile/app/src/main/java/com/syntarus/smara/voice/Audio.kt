package com.syntarus.smara.voice

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaPlayer
import android.media.MediaRecorder
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.coroutines.coroutineContext
import kotlin.coroutines.resume

class Audio(private val context: Context) {
    private val manager = context.getSystemService(AudioManager::class.java)

    /**
     * Records until the person stops talking, [finish] says so, or the clip is full. Returns a WAV, or null when nothing was
     * said. The recording lives only in memory. The caller must hold the microphone permission.
     */
    @SuppressLint("MissingPermission")
    suspend fun listen(onLevel: (Float) -> Unit, waitForPause: Boolean, finish: () -> Boolean): ByteArray? = withContext(Dispatchers.IO) {
        val piece = SAMPLE_RATE / 20                                   // 50 ms
        val least = AudioRecord.getMinBufferSize(SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val recorder = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT, maxOf(least, piece * 8))
        try {
            if (recorder.state != AudioRecord.STATE_INITIALIZED) throw IOException("The microphone is being used by another app.")
            recorder.startRecording()
            val samples = ShortArray(piece)
            val out = ByteArrayOutputStream()
            val end = EndOfSpeech()
            while (!finish()) {
                coroutineContext.ensureActive()
                val n = recorder.read(samples, 0, piece)
                if (n < 0) throw IOException("The microphone stopped working. Please try again.")
                val bytes = ByteBuffer.allocate(n * 2).order(ByteOrder.LITTLE_ENDIAN)
                for (i in 0 until n) bytes.putShort(samples[i])
                out.write(bytes.array())
                val level = loudness(samples, n)
                onLevel(level)
                val heard = end.next(level, n * 1000 / SAMPLE_RATE)
                if (waitForPause && (heard == EndOfSpeech.Heard.DONE || heard == EndOfSpeech.Heard.NOTHING)) break
                if (out.size() >= MAX_CLIP_S * SAMPLE_RATE * 2) break
            }
            if (end.talked || (finish() && out.size() > SAMPLE_RATE)) wav(out.toByteArray()) else null
        } finally {
            runCatching { recorder.stop() }
            recorder.release()
            onLevel(0f)
        }
    }

    /** Plays a WAV to its end; cancelling stops it at once. Music on the phone is lowered meanwhile. */
    suspend fun play(wav: ByteArray) {
        val file = withContext(Dispatchers.IO) { File.createTempFile("say", ".wav", context.cacheDir).apply { writeBytes(wav) } }
        val attributes = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()
        val focus = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK).setAudioAttributes(attributes).build()
        val player = MediaPlayer()
        manager.requestAudioFocus(focus)
        try {
            player.setAudioAttributes(attributes)
            player.setDataSource(file.path)
            withContext(Dispatchers.IO) { player.prepare() }
            suspendCancellableCoroutine { done ->
                player.setOnCompletionListener { if (done.isActive) done.resume(Unit) }
                player.setOnErrorListener { _, _, _ -> if (done.isActive) done.resume(Unit); true }
                player.start()
            }
        } finally {
            player.release()
            manager.abandonAudioFocusRequest(focus)
            file.delete()
        }
    }
}
