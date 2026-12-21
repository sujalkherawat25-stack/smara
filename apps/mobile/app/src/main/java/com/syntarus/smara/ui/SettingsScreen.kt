package com.syntarus.smara.ui

import android.content.Intent
import android.provider.Settings
import android.text.format.DateUtils
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import com.syntarus.smara.BuildConfig
import com.syntarus.smara.R
import com.syntarus.smara.SmaraApplication
import com.syntarus.smara.data.Account
import com.syntarus.smara.data.ApiError
import com.syntarus.smara.data.Pc
import com.syntarus.smara.data.PcState
import com.syntarus.smara.voice.VOICE_LANGUAGES
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

private const val DELETE_WORDS = "DELETE MY ACCOUNT"

private enum class Open { NONE, DISCONNECT, STOP, CONNECT, LANGUAGE, SIGN_OUT, DELETE }

/** ABCD-EFGH from whatever way it was typed; null when it is not a code. */
fun pcCode(typed: String): String? {
    val letters = typed.uppercase().trim().removePrefix("LOGIN ").filter { it in 'A'..'Z' || it in '0'..'9' }
    return if (letters.length == 8) letters.take(4) + "-" + letters.drop(4) else null
}

@Composable
fun SettingsScreen(app: SmaraApplication, onBack: () -> Unit) {
    val context = LocalContext.current
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    var account by remember { mutableStateOf<Account?>(null) }
    var pc by remember { mutableStateOf<PcState?>(null) }
    var problem by remember { mutableStateOf("") }
    var language by remember { mutableStateOf(app.session.language) }
    var open by remember { mutableStateOf(Open.NONE) }
    var leaving by remember { mutableStateOf<Pc?>(null) }
    var round by remember { mutableIntStateOf(0) }
    val scope = rememberCoroutineScope()

    fun attempt(done: String, work: suspend () -> Unit) {
        scope.launch {
            try {
                work()
                context.toast(done)
                round++
            } catch (error: ApiError) {
                if (error.signedOut) app.session.signOut() else context.toast(error.message)
            }
        }
    }

    LaunchedEffect(round) {
        lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            while (true) {
                try {
                    if (account == null) account = app.api.me()
                    pc = app.api.pc()
                    problem = ""
                } catch (error: ApiError) {
                    if (error.signedOut) { app.session.signOut(); return@repeatOnLifecycle }
                    problem = error.message
                }
                delay(5_000)
            }
        }
    }

    Column(Modifier.fillMaxSize().safeDrawingPadding()) {
        Row(Modifier.fillMaxWidth().padding(4.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) { Icon(painterResource(R.drawable.ic_back), "Back") }
            Text("Settings", style = MaterialTheme.typography.titleLarge, modifier = Modifier.semantics { heading() })
        }
        Column(Modifier.verticalScroll(rememberScrollState()).padding(horizontal = 16.dp)) {
            if (problem.isNotEmpty()) Text(problem, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(8.dp))
            Group("Your PC") {
                val seen = pc
                when {
                    seen == null -> Item("Looking…")
                    seen.pcs.isEmpty() -> Item("No PC connected", "Install Smara for Windows, then connect it with the code it shows.")
                    else -> seen.pcs.forEach { p ->
                        val last = p.lastSeen?.let { ", last seen " + DateUtils.getRelativeTimeSpanString(it.toEpochMilli()) }.orEmpty()
                        Item(
                            p.name, if (p.online) "Online" else "Offline$last",
                            dot = if (p.online) Color(0xFF2FA866) else MaterialTheme.colorScheme.outline, action = "Disconnect",
                        ) { leaving = p; open = Open.DISCONNECT }
                    }
                }
                seen?.tasks?.forEach { t ->
                    val asks = t.asking != null
                    Item(
                        t.task, if (asks) "Waiting for your yes: ${t.asking}" else if (t.status == "queued") "Waiting for your PC" else "Working on it",
                        action = if (asks) "Answer in chat" else null, onClick = if (asks) onBack else null,
                    )
                }
                if (!seen?.tasks.isNullOrEmpty()) Item("Stop what the PC is doing", danger = true) { open = Open.STOP }
                Item("Connect a PC", "Type the code Smara for Windows shows") { open = Open.CONNECT }
            }
            Group("Voice and alerts") {
                Item("Voice language", VOICE_LANGUAGES.first { it.first == language }.second) { open = Open.LANGUAGE }
                Item(
                    "Notifications",
                    if (account?.push == true) "Choose sounds in phone settings" else "When the app is closed, they can come 15 minutes late or more",
                ) { context.open(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName)) }
            }
            app.update.collectAsStateWithLifecycle().value?.let { release ->
                Group("Update") { Item("Get Smara ${release.version}", "A newer version is out. Your chat stays.") { context.open(release.page) } }
            }
            Group("Account") {
                account?.let { Item(it.name.ifBlank { "Your account" }, "This phone: ${it.phone}") }
                Item("Privacy") { context.open(PRIVACY) }
                Item("Sign out") { open = Open.SIGN_OUT }
                Item("Delete my account", danger = true) { open = Open.DELETE }
            }
            Quiet(
                "Smara is an AI and can make mistakes. Press and hold an answer to report it.\nVersion ${BuildConfig.VERSION_NAME}",
                Modifier.fillMaxWidth().padding(20.dp),
            )
        }
    }

    val close = { open = Open.NONE }
    when (open) {
        Open.NONE -> Unit
        Open.DISCONNECT -> leaving?.let { p ->
            Ask("Disconnect ${p.name}?", "Smara will no longer be able to work on that PC. You can connect it again later.", "Disconnect", true, close) {
                close()
                attempt("${p.name} is disconnected.") { app.api.disconnectPc(p.id) }
            }
        }
        Open.STOP -> Ask("Stop the PC?", "Smara stops the work it is doing on your PC now. What is already done stays done.", "Stop", true, close) {
            close()
            attempt("Stopping.") { app.api.stopPc() }
        }
        Open.SIGN_OUT -> Ask("Sign out?", "Your chat stays with Smara. You can sign in again at any time.", "Sign out", false, close) {
            close()
            attempt("Signed out.") { app.api.logout(); app.session.signOut() }
        }
        Open.LANGUAGE -> AlertDialog(
            onDismissRequest = close, title = { Text("Voice language") },
            confirmButton = { TextButton(onClick = close) { Text("Close") } },
            text = {
                Column(Modifier.heightIn(max = 400.dp).verticalScroll(rememberScrollState())) {
                    VOICE_LANGUAGES.forEach { (code, name) ->
                        val pick = { app.session.language = code; language = code; close() }
                        Row(Modifier.fillMaxWidth().clickable(onClick = pick), verticalAlignment = Alignment.CenterVertically) {
                            RadioButton(selected = code == language, onClick = pick)
                            Text(name)
                        }
                    }
                }
            },
        )
        Open.CONNECT -> Typed(
            "Connect a PC", "On your PC, open Smara for Windows and choose Sign in. Type the code it shows. Only use a code from your own PC.",
            "ABCD-EFGH", "Connect", ready = { pcCode(it) != null }, onClose = close,
        ) { typed ->
            close()
            app.chat.send("login ${pcCode(typed)}")           // Smara asks Yes or No in the chat, the same as everywhere else
            onBack()
        }
        Open.DELETE -> Typed(
            "Delete your account?",
            "This deletes your chats, memory, files and reminders from Smara, in every app. It cannot be undone. Type $DELETE_WORDS to go on.",
            DELETE_WORDS, "Delete for ever", danger = true, ready = { it.trim() == DELETE_WORDS }, onClose = close,
        ) {
            close()
            attempt("Your account is deleted.") { app.api.deleteAccount(DELETE_WORDS); app.session.signOut() }
        }
    }
}

@Composable
private fun Group(title: String, content: @Composable ColumnScope.() -> Unit) {
    Text(
        title, Modifier.padding(start = 8.dp, top = 18.dp, bottom = 8.dp).semantics { heading() },
        style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary,
    )
    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(18.dp)).background(MaterialTheme.colorScheme.surfaceContainer), content = content)
}

/** With [action], only that word can be tapped; without it, the whole row. */
@Composable
private fun Item(title: String, detail: String = "", dot: Color? = null, action: String? = null, danger: Boolean = false, onClick: (() -> Unit)? = null) {
    Row(
        Modifier.fillMaxWidth().then(if (onClick != null && action == null) Modifier.clickable(onClick = onClick) else Modifier)
            .heightIn(min = 56.dp).padding(start = 16.dp, end = if (action != null) 4.dp else 16.dp, top = 8.dp, bottom = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (dot != null) Box(Modifier.padding(end = 12.dp).size(10.dp).clip(CircleShape).background(dot))
        Column(Modifier.weight(1f)) {
            Text(title, fontWeight = FontWeight.Medium, color = if (danger) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
            if (detail.isNotEmpty()) Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        if (action != null && onClick != null) TextButton(onClick = onClick) { Text(action) }
    }
}

@Composable
private fun Typed(
    title: String, text: String, hint: String, yes: String, danger: Boolean = false, ready: (String) -> Boolean, onClose: () -> Unit, onYes: (String) -> Unit,
) {
    var typed by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(title) },
        text = {
            Column {
                Text(text)
                Spacer(Modifier.height(12.dp))
                OutlinedTextField(
                    typed, { typed = it.take(40) }, singleLine = true, placeholder = { Text(hint) },
                    keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Characters, autoCorrectEnabled = false),
                )
            }
        },
        confirmButton = {
            TextButton(onClick = { onYes(typed) }, enabled = ready(typed)) {
                Text(yes, color = if (danger && ready(typed)) MaterialTheme.colorScheme.error else Color.Unspecified)
            }
        },
        dismissButton = { TextButton(onClick = onClose) { Text("Cancel") } },
    )
}
