package com.syntarus.smara.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

private val Light = lightColorScheme(
    primary = Color(0xFF1B7F46), onPrimary = Color.White,
    primaryContainer = Color(0xFFDDF4E6), onPrimaryContainer = Color(0xFF0B2E1A),
    secondaryContainer = Color(0xFFE6EDE8), onSecondaryContainer = Color(0xFF1A231E),
    background = Color(0xFFFBFCFB), onBackground = Color(0xFF171C19),
    surface = Color(0xFFFBFCFB), onSurface = Color(0xFF171C19),
    surfaceVariant = Color(0xFFEFF3F0), onSurfaceVariant = Color(0xFF56615A),
    surfaceContainer = Color(0xFFF2F5F3), surfaceContainerHigh = Color(0xFFECF0ED),
    outline = Color(0xFF7C8880), outlineVariant = Color(0xFFDCE3DE),
    error = Color(0xFFB3261E), onError = Color.White,
)

private val Dark = darkColorScheme(
    primary = Color(0xFF6FE0A0), onPrimary = Color(0xFF05301A),
    primaryContainer = Color(0xFF1D3B2A), onPrimaryContainer = Color(0xFFDDF4E6),
    secondaryContainer = Color(0xFF27302B), onSecondaryContainer = Color(0xFFE2E9E4),
    background = Color(0xFF111513), onBackground = Color(0xFFE8EDEA),
    surface = Color(0xFF111513), onSurface = Color(0xFFE8EDEA),
    surfaceVariant = Color(0xFF1E2421), onSurfaceVariant = Color(0xFFA3AFA8),
    surfaceContainer = Color(0xFF191E1B), surfaceContainerHigh = Color(0xFF222925),
    outline = Color(0xFF7C8880), outlineVariant = Color(0xFF2D3531),
    error = Color(0xFFF2B8B5), onError = Color(0xFF601410),
)

@Composable
fun SmaraTheme(content: @Composable () -> Unit) =
    MaterialTheme(colorScheme = if (isSystemInDarkTheme()) Dark else Light, content = content)
