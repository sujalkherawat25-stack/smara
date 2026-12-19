package com.syntarus.smara.data

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.ImageDecoder
import android.net.Uri
import android.os.Build
import android.provider.OpenableColumns
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.io.IOException
import java.util.UUID
import kotlin.math.max

const val MAX_FILES = 10
const val MAX_FILE_BYTES = 20L * 1024 * 1024       // the same on every channel
private const val BIG_PHOTO = 4L * 1024 * 1024     // above this a photo is made smaller before it is sent
private const val PHOTO_SIDE = 4096

/** A photo or file waiting to be sent. [file] is our own copy: the phone lets us read the picked one only for a moment. */
data class Outgoing(val id: String, val name: String, val mime: String, val file: File) {
    val sent get() = SentFile(name, mime, file.length())
}

/** Files the chat shows or sends live here, in a part of the phone only this app can read. */
fun chatFiles(context: Context) = File(context.cacheDir, "files")

/** Where file [n] of a message is kept on the phone. A message sent from here is found again by the id we gave it. */
fun keptFile(context: Context, m: Message, n: Int): File =
    File(chatFiles(context), "${m.key}/$n/${safeName(m.attached.getOrNull(n)?.name.orEmpty())}")

fun safeName(name: String) = name.replace(Regex("[^\\p{L}\\p{M}\\p{N}._ -]"), "_").trimStart('.').takeLast(80).ifBlank { "file" }

/** Copies what the person picked. [ApiError.message] says what is wrong when it cannot be sent. */
suspend fun take(context: Context, uri: Uri): Outgoing = withContext(Dispatchers.IO) {
    val id = UUID.randomUUID().toString()
    val folder = File(chatFiles(context), "draft/$id")
    try {
        var name = ""
        var size = -1L
        context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { row ->
            if (row.moveToFirst()) {
                name = row.getString(0).orEmpty()
                if (!row.isNull(1)) size = row.getLong(1)
            }
        }
        val mime = (context.contentResolver.getType(uri) ?: "application/octet-stream").substringBefore(';').trim()
        val photo = mime.startsWith("image/")
        if (size > MAX_FILE_BYTES && !photo) throw ApiError(413, TOO_BIG)
        folder.mkdirs()
        if (photo && name.substringBeforeLast('.').all { it.isDigit() }) name = "photo_" + name.takeLast(12)      // the picker gives only a number
        name = safeName(name.ifBlank { if (photo) "photo.jpg" else "file" })
        val file = File(folder, name)
        val input = context.contentResolver.openInputStream(uri) ?: throw IOException()
        input.use { from -> file.outputStream().use { to -> copy(from, to, if (photo) MAX_FILE_BYTES * 4 else MAX_FILE_BYTES) } }
        if (file.length() == 0L) throw ApiError(400, "That file is empty.")
        if (photo && (file.length() > BIG_PHOTO || mime !in SIMPLE_PHOTOS)) smaller(file)?.let { return@withContext Outgoing(id, it.name, "image/jpeg", it) }
        if (file.length() > MAX_FILE_BYTES) throw ApiError(413, TOO_BIG)
        Outgoing(id, name, mime, file)
    } catch (error: ApiError) {
        folder.deleteRecursively()
        throw error
    } catch (_: Exception) {                 // the other app took the file back, or there is no space
        folder.deleteRecursively()
        throw ApiError(400, "That file could not be read. Please try another one.")
    }
}

const val TOO_BIG = "That file is over 20 MB. Please choose a smaller one."
private val SIMPLE_PHOTOS = setOf("image/jpeg", "image/png", "image/webp")

private fun copy(from: java.io.InputStream, to: java.io.OutputStream, limit: Long) {
    val buffer = ByteArray(64 * 1024)
    var total = 0L
    while (true) {
        val n = from.read(buffer)
        if (n < 0) return
        total += n
        if (total > limit) throw ApiError(413, TOO_BIG)
        to.write(buffer, 0, n)
    }
}

/** A large photo, or one in a format few programs open, as a JPEG that is still sharp enough to read and print. */
private fun smaller(file: File): File? {
    val picture = decode(file, PHOTO_SIDE) ?: return null
    val made = File(file.parentFile, file.nameWithoutExtension + ".jpg")
    val draft = File(file.parentFile, "new")
    draft.outputStream().use { picture.compress(Bitmap.CompressFormat.JPEG, 90, it) }
    picture.recycle()
    file.delete()
    return if (draft.renameTo(made)) made else null
}

/** The picture the right way up, no side longer than [side]. null when this is not a picture the phone can show. */
fun decode(file: File, side: Int): Bitmap? = try {
    if (Build.VERSION.SDK_INT >= 28) {
        ImageDecoder.decodeBitmap(ImageDecoder.createSource(file)) { d, info, _ ->
            d.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
            val long = max(info.size.width, info.size.height)
            if (long > side) d.setTargetSize(max(1, info.size.width * side / long), max(1, info.size.height * side / long))
        }
    } else {
        val size = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(file.path, size)
        var step = 1
        while (max(size.outWidth, size.outHeight) / step > side) step *= 2
        BitmapFactory.decodeFile(file.path, BitmapFactory.Options().apply { inSampleSize = step })
    }
} catch (_: Exception) {
    null
} catch (_: OutOfMemoryError) {
    null
}
