package com.syntarus.smara

import com.syntarus.smara.data.message
import com.syntarus.smara.data.safeName
import com.syntarus.smara.data.Place
import com.syntarus.smara.data.SentFile
import com.syntarus.smara.data.ChatState
import com.syntarus.smara.data.Message
import com.syntarus.smara.data.merge
import com.syntarus.smara.data.page
import com.syntarus.smara.data.release
import com.syntarus.smara.data.said
import com.syntarus.smara.ui.chatLink
import com.syntarus.smara.ui.pcCode
import com.syntarus.smara.ui.plain
import com.syntarus.smara.voice.EndOfSpeech
import com.syntarus.smara.voice.EndOfSpeech.Heard
import com.syntarus.smara.voice.answers
import com.syntarus.smara.voice.languageOf
import com.syntarus.smara.voice.spoken
import com.syntarus.smara.voice.wav
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant

class LogicTest {
    private val now = Instant.EPOCH
    private fun his(id: Long, client: String? = null, text: String = "q$id") = Message(id, true, text, now, clientId = client)
    private fun smaras(id: Long, text: String = "a$id") = Message(id, false, text, now)

    @Test fun `the server's copy replaces the line that was being sent`() {
        val sending = Message(0, true, "hi", now, clientId = "c1", after = 4)
        val got = merge(listOf(smaras(4), sending), listOf(his(5, "c1", "hi"), smaras(6)))
        assertEquals(listOf(4L, 5L, 6L), got.map { it.id })
        assertEquals("c1", got[1].key)                        // the same line on screen, so it does not jump
    }

    @Test fun `a line that never comes back keeps its place and an unsent one stays last`() {
        val code = Message(0, true, "login ABCD-EFGH", now, clientId = "c1", after = 4, delivered = true)
        val unsent = Message(0, true, "hello", now, clientId = "c2", after = 4)
        val got = merge(listOf(smaras(4), code, unsent), listOf(smaras(5), smaras(6)))
        assertEquals(listOf("m4", "c1", "m5", "m6", "c2"), got.map { it.key })
        assertEquals(got, merge(got, listOf(smaras(6))))
    }

    @Test fun `two delivered lines keep their order`() {
        val lines = listOf("c1", "c2").map { Message(0, true, it, now, clientId = it, after = 4, delivered = true) }
        assertEquals(listOf("m4", "c1", "c2", "m5"), merge(listOf(smaras(4)) + lines, listOf(smaras(5))).map { it.key })
    }

    @Test fun `older lines go on top`() = assertEquals(listOf(1L, 2L, 3L), merge(listOf(smaras(3)), listOf(his(1), smaras(2))).map { it.id })

    @Test fun `what the server sends is read`() {
        val got = page(JSONObject("""{"messages":[{"id":7,"from":"smara","channel":"whatsapp","text":"Open it?","at":"2026-12-19T10:00:00.5+00:00",
            "client_id":null,"buttons":[{"id":"pc_ok:1","title":"Allow"}],"tapped":null,"file":{"name":"a.pdf","mime":"application/pdf","bytes":9}}],"more":true,"busy":false}"""))
        val m = got.messages.single()
        assertTrue(got.more && !m.mine && m.clientId == null && m.tapped == null)
        assertEquals("Allow", m.choices.single().title)
        assertEquals(9L, m.file!!.bytes)
        assertEquals(Instant.parse("2026-12-19T10:00:00.5Z"), m.at)
    }

    @Test fun `the answers to one line are only those after it`() {
        val state = ChatState(listOf(smaras(1), his(2, "c"), smaras(3), smaras(4)))
        assertEquals(listOf(3L, 4L), answers(state, "c").map { it.id })
        assertEquals(emptyList<Message>(), answers(state, "other"))
    }

    @Test fun `a refused call is told in plain words`() {
        assertEquals("You are signed out. Please sign in again.", said(401, """{"detail":"signed out"}"""))
        assertEquals("Already answered", said(409, """{"detail":"already answered"}"""))
        assertEquals("That did not work. Please try again.", said(422, """{"detail":[{"loc":["body"]}]}"""))
        assertEquals("Smara is not answering right now. Please try again in a minute.", said(502, "<html>Bad gateway</html>"))
    }

    @Test fun `marks are taken away and other signs stay`() {
        assertEquals("Total is 5 kg", plain("*Total* is _5 kg_"))
        assertEquals("Total", plain("**Total**"))
        assertEquals("2*3*4 and snake_case_name", plain("2*3*4 and snake_case_name"))
        assertEquals("See https://a.in/x_y_z?b=1.", plain("See https://a.in/x_y_z?b=1."))
    }

    @Test fun `speech leaves out what cannot be said`() {
        assertEquals("Total is 5 kg.", spoken("*Total* is 5 kg. 😊 https://example.com/abc"))
        assertEquals("Two things: Milk. Bread", spoken("Two things:\n- Milk\n- Bread"))
        assertEquals("", spoken("| a | b |\n|---|---|\n| 1 | 2 |"))
        val long = spoken("This is a sentence. ".repeat(100))
        assertTrue(long.length <= 560 && long.endsWith("sentence."))
        assertTrue(spoken("word ".repeat(400)).length <= 561)
    }

    @Test fun `the voice fits the script`() {
        assertEquals("hi-IN", languageOf("नमस्ते, आप कैसे हैं?"))
        assertEquals("gu-IN", languageOf("કેમ છો? Smara અહીં છે"))
        assertEquals("ta-IN", languageOf("வணக்கம்"))
        assertEquals("en-IN", languageOf("Aap kaise ho"))
        assertEquals("en-IN", languageOf("123"))
    }

    /** Levels of 50 ms each; returns what was heard and after how many ms. */
    private fun hear(levels: List<Float>): Pair<Heard, Int> {
        val end = EndOfSpeech()
        levels.forEachIndexed { i, level ->
            val heard = end.next(level, 50)
            if (heard == Heard.DONE || heard == Heard.NOTHING) return heard to (i + 1) * 50
        }
        return Heard.TALKING to levels.size * 50
    }

    private fun quiet(ms: Int, level: Float = 0.003f) = List(ms / 50) { level }
    private fun talk(ms: Int, loud: Float = 0.08f, room: Float = 0.003f) = List(ms / 50) { if (it % 8 == 7) room else loud }

    @Test fun `it ends after a pause but not after a breath`() {
        val (heard, at) = hear(quiet(1000) + talk(2000) + quiet(700) + talk(2000) + quiet(3000))
        assertEquals(Heard.DONE, heard)
        assertTrue("$at", at in 6900..7150)
    }

    @Test fun `a soft voice, a long story and a noisy room work too`() {
        assertEquals(Heard.DONE, hear(quiet(500) + talk(2000, loud = 0.015f) + quiet(3000)).first)
        val story = hear(quiet(500) + talk(12_000) + quiet(3000))
        assertTrue("$story", story.first == Heard.DONE && story.second in 13_700..14_000)
        val fan = hear(quiet(2500, 0.03f) + talk(3000, 0.15f, 0.03f) + quiet(4000, 0.03f))
        assertTrue("$fan", fan.first == Heard.DONE && fan.second < 9000)
    }

    @Test fun `silence and a knock are not speech`() {
        assertEquals(Heard.NOTHING, hear(quiet(12_000)).first)
        assertEquals(Heard.NOTHING, hear(quiet(1000) + listOf(0.3f, 0.2f) + quiet(12_000)).first)
    }

    @Test fun `the recording has a right header`() {
        val file = wav(ByteArray(3200))
        assertEquals(3244, file.size)
        assertEquals("RIFF", String(file, 0, 4))
        assertEquals(16_000, (file[24].toInt() and 255) or ((file[25].toInt() and 255) shl 8))
    }

    @Test fun `a PC code is read however it was typed`() {
        listOf("ABCD-EFGH", "abcd efgh", "login ABCD-EFGH", " abcdefgh ").forEach { assertEquals("ABCD-EFGH", pcCode(it)) }
        listOf("", "ABCD", "ABCD-EFGH-1").forEach { assertNull(pcCode(it)) }
    }

    @Test fun `only chat links are opened to sign in`() {
        assertEquals("https://wa.me/1?text=a", chatLink("https://wa.me/1?text=a"))
        listOf(null, "https://wa.me.evil.in/x", "intent://x", "http://t.me/x").forEach { assertNull(chatLink(it)) }
    }

    @Test fun `files I sent come back with the message and take the place of the waiting one`() {
        val server = message(JSONObject("""{"id":7,"from":"owner","text":"save these","client_id":"c1","file":null,
            "files":[{"name":"a.jpg","mime":"image/jpeg","bytes":10},{"name":"b.pdf","mime":"application/pdf","bytes":20}]}"""))
        assertEquals(listOf("a.jpg", "b.pdf"), server.attached.map { it.name })
        val waiting = server.copy(id = 0, delivered = true)
        assertEquals(listOf(7L), merge(listOf(waiting), listOf(server)).map { it.id })
        assertEquals(waiting.key, server.key)                  // so the photo on the phone is found, not fetched again
        assertEquals(emptyList<SentFile>(), message(JSONObject("""{"id":8,"from":"smara","text":"hi"}""")).attached)
    }

    @Test fun `file names are safe and stay readable`() {
        assertEquals("बिल १२.pdf", safeName("बिल १२.pdf"))
        assertEquals("_.._etc_passwd", safeName("/../etc/passwd"))
        listOf("", "...", ".").forEach { assertEquals("file", safeName(it)) }
    }

    @Test fun `a place has a link that works everywhere`() {
        assertEquals("https://maps.google.com/?q=26.912400,75.787300", Place(26.9124, 75.7873, 12f, "").link)
        assertEquals("My location", Place(0.0, 0.0, null, "").title)
    }

    @Test fun `what the PC waits for is read with its buttons`() {
        val p = com.syntarus.smara.data.page(org.json.JSONObject("""{"messages":[],"busy":false,"waiting":{"message":7,"code":false,"text":"Press Pay",
            "buttons":[{"id":"pc_ok:1","title":"Allow"},{"id":"pc_no:1","title":"Deny"}]}}"""))
        org.junit.Assert.assertEquals(7L, p.waiting!!.line!!.id)
        org.junit.Assert.assertEquals(listOf("Allow", "Deny"), p.waiting!!.line!!.choices.map { it.title })
        val code = com.syntarus.smara.data.page(org.json.JSONObject("""{"messages":[],"waiting":{"message":null,"code":true,"text":"OTP?","buttons":[]}}"""))
        org.junit.Assert.assertTrue(code.waiting!!.code && code.waiting!!.line == null)
        org.junit.Assert.assertNull(com.syntarus.smara.data.page(org.json.JSONObject("""{"messages":[],"waiting":null}""")).waiting)
    }

    @Test fun aNewerReleaseIsOfferedAndNothingElse() {
        val latest = JSONObject().put("version", "0.3.0").put("code", 5).put("page", "https://ai.example.com/smara/android").put("notes", "x")
        assertEquals("0.3.0", release(latest, 4)?.version)
        assertNull(release(latest, 5))                      // this app is that version
        assertNull(release(latest, 6))                      // or newer
        assertNull(release(JSONObject(), 4))                // no release: the server answered 204
        assertNull(release(JSONObject(latest.toString()).put("page", "http://elsewhere.example/smara.apk"), 4))
    }
}
