package com.syntarus.smara.ui

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.syntarus.smara.R
import com.syntarus.smara.SmaraApplication
import com.syntarus.smara.voice.Turn
import kotlinx.coroutines.launch

@Composable
fun VoiceScreen(app: SmaraApplication, onClose: () -> Unit) {
    val context = LocalContext.current
    val view = LocalView.current
    val scope = rememberCoroutineScope()
    val voice by app.voice.state.collectAsStateWithLifecycle()
    val chat by app.chat.state.collectAsStateWithLifecycle()
    var agreed by remember { mutableStateOf(app.session.voiceAgreed) }
    var refused by remember { mutableStateOf(false) }
    fun allowed() = context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
    val microphone = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        refused = !ok
        if (ok) app.voice.start()
    }
    fun begin() {
        if (allowed()) { refused = false; app.voice.start() } else microphone.launch(Manifest.permission.RECORD_AUDIO)
    }

    LaunchedEffect(agreed) { if (agreed) begin() }
    DisposableEffect(Unit) {
        view.keepScreenOn = true
        onDispose { view.keepScreenOn = false; app.voice.leave() }
    }

    Column(Modifier.fillMaxSize().safeDrawingPadding().padding(horizontal = 20.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Row(Modifier.fillMaxWidth().padding(top = 6.dp), horizontalArrangement = Arrangement.End) {
            IconButton(onClick = onClose) { Icon(painterResource(R.drawable.ic_close), "Back to the chat") }
        }
        if (!agreed) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
                Text("Talk to Smara", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.SemiBold)
                Spacer(Modifier.height(12.dp))
                Quiet(
                    "Your voice is sent to Smara and turned into text by Sarvam AI, an Indian speech service. Smara does not keep the recording. " +
                        "The words appear in your chat like any other message. It listens only while this screen is open.",
                )
                Spacer(Modifier.height(24.dp))
                Button(onClick = { app.session.voiceAgreed = true; agreed = true }) { Text("Start talking") }
                TextButton(onClick = onClose) { Text("Not now") }
            }
            return@Column
        }
        Column(
            Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState()),
            horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center,
        ) {
            if (voice.you.isNotBlank()) Quiet("“${voice.you}”", Modifier.padding(bottom = 16.dp))
            if (voice.smara.isNotBlank()) Text(
                rich(voice.smara, SpanStyle(color = MaterialTheme.colorScheme.primary)), textAlign = TextAlign.Center, style = MaterialTheme.typography.titleMedium,
            )
            chat.messages.firstOrNull { it.id == voice.card && voice.card != 0L }?.let { m ->
                Spacer(Modifier.height(12.dp))
                Choices(m) { choice ->
                    val after = app.chat.newest()
                    scope.launch {
                        val problem = app.chat.tap(m, choice)
                        if (problem == null) app.voice.goOn(after) else context.toast(problem)
                    }
                }
            }
        }
        val words = when {
            refused -> "Smara needs the microphone to hear you."
            voice.turn == Turn.LISTENING -> "Listening… tap when you are done"
            voice.turn == Turn.THINKING -> "Thinking…"
            voice.turn == Turn.SPEAKING -> "Speaking… tap to talk"
            else -> voice.note.ifBlank { "Tap to talk" }
        }
        Orb(voice.turn, voice.level, words) { if (allowed()) { refused = false; app.voice.press() } else begin() }
        Text(
            words, Modifier.padding(top = 18.dp, bottom = 8.dp).semantics { liveRegion = LiveRegionMode.Polite }, textAlign = TextAlign.Center,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        if (refused) TextButton(onClick = {
            context.open(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null)))
        }) { Text("Open phone settings") }
        Spacer(Modifier.height(22.dp))
    }
}

@Composable
private fun Orb(turn: Turn, level: Float, words: String, onPress: () -> Unit) {
    val target = when (turn) { Turn.LISTENING -> 1f + (level * 5f).coerceAtMost(0.45f); Turn.SPEAKING -> 1.15f; else -> 1f }
    val size by animateFloatAsState(target, label = "orb")
    Box(contentAlignment = Alignment.Center, modifier = Modifier.size(190.dp)) {
        Box(Modifier.size(128.dp).scale(size).clip(CircleShape).background(MaterialTheme.colorScheme.primary.copy(alpha = 0.18f)))
        Surface(onClick = onPress, shape = CircleShape, color = Color.Transparent, modifier = Modifier.size(116.dp).semantics { contentDescription = words }) {
            Box(
                Modifier.fillMaxSize().background(Brush.linearGradient(listOf(Color(0xFF4BC983), Color(0xFF1B7F46)))), contentAlignment = Alignment.Center,
            ) {
                when (turn) {
                    Turn.THINKING -> CircularProgressIndicator(Modifier.size(38.dp), color = Color.White)
                    Turn.LISTENING -> Icon(painterResource(R.drawable.ic_stop), null, Modifier.size(38.dp), tint = Color.White)
                    else -> Icon(painterResource(R.drawable.ic_mic), null, Modifier.size(42.dp), tint = Color.White)
                }
            }
        }
    }
}
