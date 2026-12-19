package com.syntarus.smara.ui

import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle

private const val OPEN = "(?<![\\p{L}\\p{N}])"
private const val CLOSE = "(?![\\p{L}\\p{N}])"

// The marks Smara writes with (the same as WhatsApp's): code, *bold*, _italic_, ~struck~, and web addresses
private val MARKS = Regex(
    "```([\\s\\S]+?)```|$OPEN\\*{1,2}(?=\\S)([^*\\n]+?)(?<=\\S)\\*{1,2}$CLOSE|$OPEN" +
        "_(?=\\S)([^_\\n]+?)(?<=\\S)_$CLOSE|$OPEN" + "~(?=\\S)([^~\\n]+?)(?<=\\S)~$CLOSE|(https?://[^\\s<>]+)",
)

private fun address(found: String) = found.trimEnd('.', ',', ';', ':', '!', '?', ')', ']', '*', '_', '"', '\'')

fun rich(text: String, link: SpanStyle): AnnotatedString = buildAnnotatedString { write(text, link) }

private fun AnnotatedString.Builder.write(text: String, link: SpanStyle) {
    var at = 0
    for (m in MARKS.findAll(text)) {
        append(text.substring(at, m.range.first))
        at = m.range.last + 1
        val (code, bold, italic, struck, web) = m.destructured
        when {
            code.isNotEmpty() -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace)) { append(code.trim('\n')) }
            bold.isNotEmpty() -> withStyle(SpanStyle(fontWeight = FontWeight.SemiBold)) { write(bold, link) }
            italic.isNotEmpty() -> withStyle(SpanStyle(fontStyle = FontStyle.Italic)) { write(italic, link) }
            struck.isNotEmpty() -> withStyle(SpanStyle(textDecoration = TextDecoration.LineThrough)) { write(struck, link) }
            else -> {
                val url = address(web)
                withLink(LinkAnnotation.Url(url, TextLinkStyles(link))) { append(url) }
                append(web.drop(url.length))
            }
        }
    }
    append(text.substring(at))
}

/** The same words without the marks, for a notification or the clipboard. */
fun plain(text: String): String = rich(text, SpanStyle()).text
