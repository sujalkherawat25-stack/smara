package com.syntarus.smara.ui

import android.Manifest
import android.content.ClipData
import android.content.Intent
import android.os.Build
import android.text.format.Formatter
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TextField
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.ClipEntry
import androidx.compose.ui.platform.LocalClipboard
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.syntarus.smara.R
import com.syntarus.smara.SmaraApplication
import com.syntarus.smara.data.ApiError
import com.syntarus.smara.data.Choice
import com.syntarus.smara.data.Draft
import com.syntarus.smara.data.Message
import com.syntarus.smara.data.Waiting
import com.syntarus.smara.data.keptFile
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle

private const val MAX_TEXT = 8_000

@Composable
fun ChatScreen(app: SmaraApplication, onVoice: () -> Unit, onSettings: () -> Unit) {
    val state by app.chat.state.collectAsStateWithLifecycle()
    val draft by app.chat.draft.collectAsStateWithLifecycle()
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val list = rememberLazyListState()
    val lines = remember(state.messages) { state.messages.asReversed() }
    var report by remember { mutableStateOf<Message?>(null) }
    val notifications = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }

    LaunchedEffect(Unit) {
        if (Build.VERSION.SDK_INT >= 33 && !app.session.askedNotifications) {
            app.session.askedNotifications = true
            notifications.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }
    LaunchedEffect(lines.firstOrNull()?.key, state.busy) {
        if (list.firstVisibleItemIndex <= 2 || lines.firstOrNull()?.mine == true) list.animateScrollToItem(0)
    }
    val atTop by remember {
        derivedStateOf { (list.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: 0) >= list.layoutInfo.totalItemsCount - 4 }
    }
    LaunchedEffect(atTop, state.more, state.messages.size) { if (atTop && state.more) app.chat.older() }

    Column(Modifier.fillMaxSize().safeDrawingPadding()) {
        Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 4.dp, top = 6.dp, bottom = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            Mark(34.dp)
            Column(Modifier.weight(1f).padding(start = 12.dp)) {
                Text("Smara", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold, modifier = Modifier.semantics { heading() })
                val status = when { state.offline -> "No connection. Trying again…"; state.busy -> "Working on it…"; else -> "AI assistant" }
                Text(
                    status, style = MaterialTheme.typography.bodySmall,
                    color = if (state.offline) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            IconButton(onClick = onSettings) { Icon(painterResource(R.drawable.ic_settings), "Settings") }
        }
        val update by app.update.collectAsStateWithLifecycle()
        var later by rememberSaveable { mutableStateOf(false) }
        update?.takeIf { !later }?.let { release ->
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp).clip(RoundedCornerShape(14.dp))
                    .background(MaterialTheme.colorScheme.secondaryContainer).padding(start = 14.dp, end = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    "A new version of Smara (${release.version}) is out.", style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSecondaryContainer, modifier = Modifier.weight(1f),
                )
                TextButton(onClick = { later = true }) { Text("Later") }
                TextButton(onClick = { context.open(release.page) }) { Text("Get it", fontWeight = FontWeight.SemiBold) }
            }
        }
        Box(Modifier.weight(1f).fillMaxWidth()) {
            when {
                !state.loaded && lines.isEmpty() && !state.offline -> CircularProgressIndicator(Modifier.align(Alignment.Center).size(28.dp))
                state.loaded && lines.isEmpty() -> Quiet("Ask Smara anything, or tap the voice button and talk.", Modifier.align(Alignment.Center).padding(40.dp))
            }
            LazyColumn(Modifier.fillMaxSize(), state = list, reverseLayout = true) {
                if (state.busy) item(key = "busy") { Dots() }
                itemsIndexed(lines, key = { _, m -> m.key }) { i, m ->
                    val before = lines.getOrNull(i + 1)
                    Column {
                        if (before == null || day(before.at) != day(m.at)) DayLine(day(m.at))
                        Line(
                            app, m,
                            onTap = { choice -> scope.launch { app.chat.tap(m, choice)?.let(context::toast) } },
                            onRetry = { app.chat.retry(m) },
                            onFile = { n -> scope.launch { openFile(app, m, n)?.let(context::toast) } },
                            onReport = { report = m },
                        )
                    }
                }
            }
        }
        state.waiting?.let { w ->
            PcWaiting(w) { line, choice -> scope.launch { app.chat.tap(line, choice)?.let(context::toast) } }
        }
        Picked(draft, app.chat::drop) { app.chat.draft.update { it.copy(place = null) } }
        Composer(app, draft, onSend = { app.chat.send(it, with = draft); app.chat.draft.value = Draft() }, onVoice = onVoice)
    }
    report?.let { m ->
        ReportDialog(onClose = { report = null }) { reason ->
            report = null
            scope.launch {
                context.toast(
                    try {
                        app.api.report(m.id, reason)
                        "Thank you. The people behind Smara will look at it."
                    } catch (error: ApiError) { error.message },
                )
            }
        }
    }
}

/** Stays above the message box until it is answered: the PC stands still meanwhile, and a card in the chat scrolls away. */
@Composable
private fun PcWaiting(w: Waiting, onTap: (Message, Choice) -> Unit) {
    val colors = MaterialTheme.colorScheme
    Column(
        Modifier.fillMaxWidth().padding(horizontal = 10.dp, vertical = 4.dp).clip(RoundedCornerShape(18.dp)).background(colors.secondaryContainer)
            .padding(horizontal = 14.dp, vertical = 10.dp),
    ) {
        Text(if (w.code) "Your PC needs a code" else "Your PC is waiting for you", fontWeight = FontWeight.SemiBold, color = colors.onSecondaryContainer)
        Text(w.text, color = colors.onSecondaryContainer, style = MaterialTheme.typography.bodyMedium, maxLines = 4, overflow = TextOverflow.Ellipsis)
        if (w.code) Text("Type just the code below and send it.", color = colors.onSecondaryContainer, style = MaterialTheme.typography.bodySmall)
        w.line?.let { line -> Choices(line) { onTap(line, it) } }
    }
}

@Composable
private fun Composer(app: SmaraApplication, draft: Draft, onSend: (String) -> Unit, onVoice: () -> Unit) {
    var text by rememberSaveable { mutableStateOf("") }
    Row(Modifier.fillMaxWidth().padding(start = 4.dp, end = 10.dp, top = 8.dp, bottom = 8.dp), verticalAlignment = Alignment.Bottom) {
        Box(Modifier.height(56.dp), contentAlignment = Alignment.Center) { AttachButton(app) }
        TextField(
            value = text, onValueChange = { text = it.take(MAX_TEXT) }, modifier = Modifier.weight(1f),
            placeholder = { Text("Message Smara") }, maxLines = 6, shape = RoundedCornerShape(26.dp),
            keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
            colors = TextFieldDefaults.colors(
                focusedContainerColor = MaterialTheme.colorScheme.surfaceVariant, unfocusedContainerColor = MaterialTheme.colorScheme.surfaceVariant,
                focusedIndicatorColor = Color.Transparent, unfocusedIndicatorColor = Color.Transparent,
            ),
        )
        Spacer(Modifier.width(8.dp))
        val writing = text.isNotBlank() || !draft.empty || draft.working > 0
        FilledIconButton(enabled = draft.working == 0, onClick = { if (writing) { onSend(text); text = "" } else onVoice() }, modifier = Modifier.size(54.dp)) {
            if (writing) Icon(painterResource(R.drawable.ic_send), "Send") else Icon(painterResource(R.drawable.ic_voice), "Talk to Smara")
        }
    }
}

@OptIn(ExperimentalFoundationApi::class, ExperimentalLayoutApi::class)
@Composable
private fun Line(app: SmaraApplication, m: Message, onTap: (Choice) -> Unit, onRetry: () -> Unit, onFile: (Int) -> Unit, onReport: () -> Unit) {
    val colors = MaterialTheme.colorScheme
    val clipboard = LocalClipboard.current
    val scope = rememberCoroutineScope()
    var menu by remember { mutableStateOf(false) }
    Column(
        Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 4.dp),
        horizontalAlignment = if (m.mine) Alignment.End else Alignment.Start,
    ) {
        Box {
            Column(
                Modifier.widthIn(max = 340.dp)
                    .clip(RoundedCornerShape(20.dp, 20.dp, if (m.mine) 6.dp else 20.dp, if (m.mine) 20.dp else 6.dp))
                    .background(if (m.mine) colors.primaryContainer else colors.surfaceVariant)
                    .combinedClickable(
                        onLongClickLabel = if (m.mine) "Copy" else "Copy or report", onLongClick = { menu = true }, onClick = { if (m.failed) onRetry() else if (m.attached.size == 1) onFile(0) },
                    )
                    .padding(horizontal = 14.dp, vertical = 10.dp),
            ) {
                FlowRow {
                    m.attached.forEachIndexed { n, f ->
                        Photo(app, m, n, m.attached.size > 1, { onFile(n) }) {
                            Row(
                                Modifier.clip(RoundedCornerShape(12.dp)).clickable(onClickLabel = "Open", onClick = { onFile(n) }).padding(vertical = 6.dp),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Icon(painterResource(R.drawable.ic_file), null, tint = colors.primary)
                                Column(Modifier.padding(start = 10.dp)) {
                                    Text(f.name, fontWeight = FontWeight.Medium)
                                    Text(
                                        "${Formatter.formatShortFileSize(LocalContext.current, f.bytes)} · tap to open",
                                        style = MaterialTheme.typography.bodySmall, color = colors.onSurfaceVariant,
                                    )
                                }
                            }
                        }
                    }
                }
                m.place?.let { Text("📍 ${it.title}\n${it.link}", color = colors.onPrimaryContainer) }
                if (m.text.isNotBlank()) {
                    val link = SpanStyle(color = colors.primary, textDecoration = TextDecoration.Underline)
                    Text(remember(m.text, link) { rich(m.text, link) }, color = if (m.mine) colors.onPrimaryContainer else colors.onSurface)
                }
            }
            DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                DropdownMenuItem(text = { Text("Copy") }, onClick = {
                    menu = false
                    scope.launch { clipboard.setClipEntry(ClipEntry(ClipData.newPlainText("Smara", plain(m.text)))) }
                })
                if (!m.mine) DropdownMenuItem(text = { Text("Report this answer") }, onClick = { menu = false; onReport() })
            }
        }
        Choices(m, onTap)
        val foot = when {
            m.failed -> "${m.why ?: "Not sent."} Tap to try again"
            m.sending -> "Sending…"
            else -> clock(m.at) + when (m.channel) { "whatsapp" -> " · WhatsApp"; "telegram" -> " · Telegram"; else -> "" }
        }
        Text(
            foot, (if (m.failed) Modifier.clickable(onClick = onRetry) else Modifier).padding(horizontal = 6.dp, vertical = 2.dp), style = MaterialTheme.typography.labelSmall,
            color = if (m.failed) colors.error else colors.onSurfaceVariant,
        )
    }
}

/** Yes / No and other choices. Once answered, here or in another chat, only the answer is shown. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun Choices(m: Message, onTap: (Choice) -> Unit) {
    if (m.choices.isEmpty()) return
    if (m.tapped != null) {
        Text(
            "✓ " + (m.choices.firstOrNull { it.id == m.tapped }?.title ?: "Answered"), Modifier.padding(horizontal = 6.dp, vertical = 4.dp),
            color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.labelLarge,
        )
        return
    }
    if (Duration.between(m.at, Instant.now()).toDays() >= 3) return        // long gone: the question is not waiting any more
    var going by remember(m.id) { mutableStateOf(false) }
    LaunchedEffect(going) { if (going) { delay(8_000); going = false } }    // the tap did not go through: they can try again
    FlowRow(Modifier.widthIn(max = 340.dp).padding(top = 6.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        m.choices.forEachIndexed { i, choice ->
            val tap = { if (!going) { going = true; onTap(choice) } }
            if (i == 0) Button(onClick = tap) { Text(choice.title) } else FilledTonalButton(onClick = tap) { Text(choice.title) }
        }
    }
}

@Composable
private fun Dots() {
    val turn = rememberInfiniteTransition(label = "working")
    Row(
        Modifier.padding(horizontal = 20.dp, vertical = 12.dp).semantics { contentDescription = "Smara is working on it" },
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        repeat(3) { i ->
            val alpha by turn.animateFloat(0.25f, 1f, infiniteRepeatable(tween(600, delayMillis = i * 180), RepeatMode.Reverse), label = "dot$i")
            Box(Modifier.size(8.dp).clip(CircleShape).background(MaterialTheme.colorScheme.primary.copy(alpha = alpha)))
        }
    }
}

@Composable
private fun DayLine(day: LocalDate) {
    val today = LocalDate.now()
    val name = when (day) {
        today -> "Today"
        today.minusDays(1) -> "Yesterday"
        else -> day.format(DateTimeFormatter.ofLocalizedDate(FormatStyle.MEDIUM))
    }
    Text(
        name, Modifier.fillMaxWidth().padding(vertical = 12.dp), textAlign = TextAlign.Center, style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
}

@Composable
private fun ReportDialog(onClose: () -> Unit, onReport: (String) -> Unit) = AlertDialog(
    onDismissRequest = onClose,
    title = { Text("Report this answer") },
    text = {
        Column {
            Text("What is the problem with it?")
            Spacer(Modifier.height(8.dp))
            listOf("wrong" to "It is wrong", "harmful" to "It is harmful or offensive", "other" to "Something else").forEach { (reason, title) ->
                FilledTonalButton(onClick = { onReport(reason) }, modifier = Modifier.fillMaxWidth().padding(vertical = 3.dp)) { Text(title) }
            }
        }
    },
    confirmButton = { },
    dismissButton = { TextButton(onClick = onClose) { Text("Cancel") } },
)

private fun day(at: Instant): LocalDate = at.atZone(ZoneId.systemDefault()).toLocalDate()

private fun clock(at: Instant): String = at.atZone(ZoneId.systemDefault()).format(DateTimeFormatter.ofLocalizedTime(FormatStyle.SHORT))

/** Downloads once, then hands the file to the app the person picks. null when it opened. */
private suspend fun openFile(app: SmaraApplication, m: Message, n: Int): String? {
    val sent = m.attached.getOrNull(n) ?: return null
    val file = keptFile(app, m, n)
    try {
        if (file.length() != sent.bytes) app.api.download(m.id, n, file)
    } catch (error: ApiError) {
        file.delete()
        return error.message
    }
    val uri = FileProvider.getUriForFile(app, "${app.packageName}.files", file)
    app.open(Intent(Intent.ACTION_VIEW).setDataAndType(uri, sent.mime).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK))
    return null
}
