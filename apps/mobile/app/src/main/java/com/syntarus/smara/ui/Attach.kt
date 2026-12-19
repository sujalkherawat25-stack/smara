package com.syntarus.smara.ui

import android.graphics.Bitmap
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import com.syntarus.smara.R
import com.syntarus.smara.SmaraApplication
import com.syntarus.smara.data.Draft
import com.syntarus.smara.data.MAX_FILES
import com.syntarus.smara.data.Message
import com.syntarus.smara.data.Outgoing
import com.syntarus.smara.data.PLACE_PERMISSIONS
import com.syntarus.smara.data.chatFiles
import com.syntarus.smara.data.decode
import com.syntarus.smara.data.keptFile
import com.syntarus.smara.data.mayLocate
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

/** The + beside the message box: photos, the camera, any file, and where the person is. Nothing is sent until they press Send. */
@Composable
fun AttachButton(app: SmaraApplication) {
    val context = LocalContext.current
    var open by remember { mutableStateOf(false) }
    var shot by rememberSaveable { mutableStateOf<String?>(null) }
    val pick: (List<Uri>) -> Unit = { uris -> if (uris.isNotEmpty()) app.scope.launch { app.chat.pick(uris)?.let(app::toast) } }
    val locate = { app.scope.launch { app.chat.pickPlace()?.let(app::toast) } }

    val photos = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(MAX_FILES), pick)
    val files = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments(), pick)
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { taken ->
        val path = shot
        shot = null
        if (path != null) app.scope.launch {
            if (taken) app.chat.pick(listOf(cameraUri(app, File(path))))?.let(app::toast)
            File(path).delete()
        }
    }
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { given ->
        if (given.values.any { it }) locate() else context.toast("Smara may not see your location. You can allow it in the phone's settings.")
    }

    Box {
        IconButton(onClick = { open = true }, modifier = Modifier.size(48.dp)) {
            Icon(painterResource(R.drawable.ic_add), "Add a photo, file or your location")
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            @Composable
            fun item(title: String, icon: Int, go: () -> Unit) = DropdownMenuItem(
                text = { Text(title) }, leadingIcon = { Icon(painterResource(icon), null) },
                onClick = { open = false; try { go() } catch (_: android.content.ActivityNotFoundException) { context.toast("No app on this phone can do this.") } },
            )
            item("Photos and videos", R.drawable.ic_photo) { photos.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageAndVideo)) }
            item("Take a photo", R.drawable.ic_camera) {
                val file = File(chatFiles(context), "camera/photo_${System.currentTimeMillis()}.jpg")
                file.parentFile?.mkdirs()
                shot = file.path
                camera.launch(cameraUri(context, file))
            }
            item("File", R.drawable.ic_file) { files.launch(arrayOf("*/*")) }
            item("My location", R.drawable.ic_place) { if (mayLocate(context)) locate() else permission.launch(PLACE_PERMISSIONS) }
        }
    }
}

private fun cameraUri(context: android.content.Context, file: File): Uri = FileProvider.getUriForFile(context, "${context.packageName}.files", file)

/** What goes with the next message. A tap on the cross takes it out again. */
@Composable
fun Picked(draft: Draft, onDrop: (Outgoing) -> Unit, onDropPlace: () -> Unit) {
    if (draft.empty && draft.working == 0) return
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically,
    ) {
        draft.place?.let { Chip(it.title, onDropPlace) { Icon(painterResource(R.drawable.ic_place), null, tint = MaterialTheme.colorScheme.primary) } }
        draft.files.forEach { f ->
            Chip(f.name, { onDrop(f) }) {
                val small = if (f.mime.startsWith("image/")) picture(f.file, 160) else null
                if (small != null) Image(small.asImageBitmap(), null, Modifier.size(40.dp).clip(RoundedCornerShape(8.dp)), contentScale = ContentScale.Crop)
                else Icon(painterResource(R.drawable.ic_file), null, tint = MaterialTheme.colorScheme.primary)
            }
        }
        if (draft.working > 0) CircularProgressIndicator(Modifier.padding(8.dp).size(24.dp), strokeWidth = 2.dp)
    }
}

@Composable
private fun Chip(title: String, onDrop: () -> Unit, picture: @Composable () -> Unit) = Row(
    Modifier.clip(RoundedCornerShape(14.dp)).background(MaterialTheme.colorScheme.surfaceVariant).padding(start = 8.dp),
    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
) {
    picture()
    Text(title, Modifier.widthIn(max = 150.dp), maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
    IconButton(onClick = onDrop) { Icon(painterResource(R.drawable.ic_close), "Remove $title", Modifier.size(18.dp)) }
}

@Composable
private fun picture(file: File, side: Int): Bitmap? {
    val shown by produceState<Bitmap?>(null, file.path) { value = withContext(Dispatchers.IO) { decode(file, side) } }
    return shown
}

private const val MAX_SHOWN = 6L * 1024 * 1024     // larger pictures are opened with a tap, not loaded by themselves

/** A photo in the chat: from the phone when it was sent from here, else fetched once. [otherwise] for every other kind of file. */
@Composable
fun Photo(app: SmaraApplication, m: Message, n: Int, small: Boolean, onOpen: () -> Unit, otherwise: @Composable () -> Unit) {
    val f = m.attached[n]
    if (!f.mime.startsWith("image/") || f.bytes > MAX_SHOWN) return otherwise()
    val shown by produceState<Bitmap?>(null, m.key, n, m.id != 0L) {
        if (value == null) value = withContext(Dispatchers.IO) {
            val file = keptFile(app, m, n)
            if (!file.isFile && m.id != 0L) runCatching { app.api.download(m.id, n, file) }
            decode(file, 900)
        }
    }
    val picture = shown ?: return otherwise()
    Image(
        picture.asImageBitmap(), f.name,
        (if (small) Modifier.padding(2.dp).size(96.dp) else Modifier.heightIn(max = 260.dp).padding(vertical = 4.dp)).clip(RoundedCornerShape(12.dp)).clickable(onClickLabel = "Open", onClick = onOpen),
        contentScale = if (small) ContentScale.Crop else ContentScale.Fit,
    )
}
