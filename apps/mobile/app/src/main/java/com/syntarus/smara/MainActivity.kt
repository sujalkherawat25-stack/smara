package com.syntarus.smara

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import com.syntarus.smara.notify.News
import com.syntarus.smara.ui.SmaraApp
import com.syntarus.smara.ui.SmaraTheme
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val app = application as SmaraApplication
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                News.clear(app)
                app.session.token.collectLatest { if (it != null) app.chat.follow() }
            }
        }
        setContent { SmaraTheme { SmaraApp(app) } }
    }

    override fun onStop() {
        super.onStop()
        if (!isChangingConfigurations) (application as SmaraApplication).voice.stop()      // never listens when not on screen
    }
}
