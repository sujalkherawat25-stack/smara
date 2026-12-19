package com.syntarus.smara.ui

import android.os.Build
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import com.syntarus.smara.SmaraApplication
import com.syntarus.smara.data.ApiError
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

const val PRIVACY = "https://ai.syntarus.com/privacy"

/** Only a WhatsApp or Telegram address is ever opened from here. */
fun chatLink(link: String?): String? = link?.takeIf { it.startsWith("https://wa.me/") || it.startsWith("https://t.me/") }

@Composable
fun SignInScreen(app: SmaraApplication) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    // kept while the person is in the other app, also when Android closes this one meanwhile
    var secret by rememberSaveable { mutableStateOf("") }
    var words by rememberSaveable { mutableStateOf("") }
    var link by rememberSaveable { mutableStateOf<String?>(null) }
    var place by rememberSaveable { mutableStateOf("") }
    var asked by rememberSaveable { mutableStateOf(false) }
    var note by rememberSaveable { mutableStateOf("") }
    var starting by remember { mutableStateOf(false) }

    fun begin(telegram: Boolean) {
        starting = true
        note = ""
        scope.launch {
            try {
                val login = app.api.loginStart(phoneName())
                place = if (telegram) "Telegram" else "WhatsApp"
                words = login.message
                link = chatLink(if (telegram) login.telegram else login.whatsapp)
                asked = false
                secret = login.secret
                link?.let { context.open(it) }
            } catch (error: ApiError) {
                note = error.message
            } finally {
                starting = false
            }
        }
    }

    LaunchedEffect(secret) {
        if (secret.isEmpty()) return@LaunchedEffect
        lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            while (secret.isNotEmpty()) {
                try {
                    val got = app.api.loginPoll(secret)
                    when (got.status) {
                        "approved" -> { got.token?.let(app.session::signIn); secret = "" }
                        "asked" -> asked = true
                        "denied" -> { secret = ""; note = "You tapped No, so this phone was not connected." }
                        "expired" -> { secret = ""; note = "That code ran out. Please start again." }
                    }
                } catch (error: ApiError) {
                    if (!error.offline && error.status < 500 && error.status != 429) { secret = ""; note = error.message }
                }
                delay(2_500)
            }
        }
    }

    Column(
        Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(28.dp),
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center,
    ) {
        Mark(76.dp)
        Spacer(Modifier.height(22.dp))
        if (secret.isEmpty()) {
            Text("Smara", style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.SemiBold)
            Spacer(Modifier.height(8.dp))
            Quiet("Your AI assistant. The same Smara you chat with on WhatsApp or Telegram.")
            Spacer(Modifier.height(34.dp))
            Button(onClick = { begin(false) }, enabled = !starting, modifier = wide) { Text("Continue with WhatsApp") }
            Spacer(Modifier.height(10.dp))
            OutlinedButton(onClick = { begin(true) }, enabled = !starting, modifier = wide) { Text("Continue with Telegram") }
        } else {
            Text(
                if (asked) "Tap Yes in $place" else "Send the message in $place",
                style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.SemiBold, textAlign = TextAlign.Center,
            )
            Spacer(Modifier.height(8.dp))
            Quiet(
                if (asked) "Smara asked you there whether this is your phone. Then come back here."
                else "Smara then asks if this is your phone. Tap Yes and come back here.",
            )
            Spacer(Modifier.height(24.dp))
            SelectionContainer { Text(words, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Medium) }
            Spacer(Modifier.height(24.dp))
            val to = link
            if (to != null) Button(onClick = { context.open(to) }, modifier = wide) { Text("Open $place") }
            else Quiet("Send these words to Smara in $place.")
            TextButton(onClick = { secret = ""; note = "" }) { Text("Start again") }
        }
        if (note.isNotEmpty()) {
            Spacer(Modifier.height(16.dp))
            Text(note, color = MaterialTheme.colorScheme.error, textAlign = TextAlign.Center, style = MaterialTheme.typography.bodyMedium)
        }
        Spacer(Modifier.height(28.dp))
        Quiet("Smara is an AI and can make mistakes.")
        TextButton(onClick = { context.open(PRIVACY) }) { Text("Privacy") }
    }
}

private val wide = Modifier.widthIn(max = 420.dp).fillMaxWidth().heightIn(min = 52.dp)

@Composable
fun Quiet(text: String, modifier: Modifier = Modifier) = Text(
    text, modifier, color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = TextAlign.Center, style = MaterialTheme.typography.bodyMedium,
)

private fun phoneName(): String {
    val maker = Build.MANUFACTURER.replaceFirstChar { it.uppercase() }
    return (if (Build.MODEL.startsWith(maker, ignoreCase = true)) Build.MODEL else "$maker ${Build.MODEL}").take(60)
}
