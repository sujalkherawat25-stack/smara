package com.syntarus.smara.ui

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.widget.Toast
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.requiredSize
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.unit.Dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.syntarus.smara.R
import com.syntarus.smara.SmaraApplication

enum class Screen { CHAT, VOICE, SETTINGS }

@Composable
fun SmaraApp(app: SmaraApplication) {
    val token by app.session.token.collectAsStateWithLifecycle()
    var screen by rememberSaveable { mutableStateOf(Screen.CHAT) }
    LaunchedEffect(token) { if (token == null) screen = Screen.CHAT }
    BackHandler(enabled = token != null && screen != Screen.CHAT) { screen = Screen.CHAT }
    Surface(color = MaterialTheme.colorScheme.background) {
        when {
            token == null -> SignInScreen(app)
            screen == Screen.VOICE -> VoiceScreen(app) { screen = Screen.CHAT }
            screen == Screen.SETTINGS -> SettingsScreen(app) { screen = Screen.CHAT }
            else -> ChatScreen(app, onVoice = { screen = Screen.VOICE }, onSettings = { screen = Screen.SETTINGS })
        }
    }
}

@Composable
fun Mark(size: Dp, modifier: Modifier = Modifier) {
    Box(
        modifier.size(size).clip(RoundedCornerShape(size / 4)).background(Brush.linearGradient(listOf(Color(0xFF8EF0B4), Color(0xFF3CCF7E)))),
        contentAlignment = Alignment.Center,
    ) { Icon(painterResource(R.drawable.ic_mark), contentDescription = null, tint = Color.White, modifier = Modifier.requiredSize(size * 1.45f)) }
}

/** One question with a clear yes and a way out. */
@Composable
fun Ask(title: String, text: String, yes: String, danger: Boolean = false, onNo: () -> Unit, onYes: () -> Unit) = AlertDialog(
    onDismissRequest = onNo,
    title = { Text(title) },
    text = { Text(text) },
    confirmButton = { TextButton(onClick = onYes) { Text(yes, color = if (danger) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary) } },
    dismissButton = { TextButton(onClick = onNo) { Text("Cancel") } },
)

fun Context.open(url: String): Boolean = open(Intent(Intent.ACTION_VIEW, Uri.parse(url)))

fun Context.open(intent: Intent): Boolean = try {
    startActivity(intent)
    true
} catch (error: ActivityNotFoundException) {
    toast("No app on this phone can open this.")
    false
}

fun Context.toast(text: String) = Toast.makeText(this, text, Toast.LENGTH_LONG).show()
