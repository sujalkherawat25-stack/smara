package com.syntarus.smara

import android.app.Application
import com.syntarus.smara.data.Api
import com.syntarus.smara.data.Chat
import com.syntarus.smara.data.Session
import com.syntarus.smara.notify.News
import com.syntarus.smara.voice.Audio
import com.syntarus.smara.voice.VoiceMode
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import com.syntarus.smara.data.Release
import kotlinx.coroutines.launch

class SmaraApplication : Application() {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    val session by lazy { Session(this) }
    val api by lazy { Api { session.token.value } }
    val chat by lazy { Chat(this, api, session, scope) }
    val voice by lazy { VoiceMode(api, chat, Audio(this), session, scope) }
    /** A newer version on the download page, looked for once each time the app starts. Never in the way if it fails. */
    val update = MutableStateFlow<Release?>(null)

    override fun onCreate() {
        super.onCreate()
        News.channel(this)
        News.pushReady(this)
        scope.launch { update.value = runCatching { api.latest() }.getOrNull() }
        scope.launch {
            session.token.collect { token ->
                if (token == null) {                          // signed out here, from the chat, or because the account was deleted
                    voice.stop()
                    chat.clear()
                    News.stop(this@SmaraApplication)
                } else {
                    News.watch(this@SmaraApplication)
                    News.registerPush(this@SmaraApplication)
                }
            }
        }
    }
}
