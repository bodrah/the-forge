package org.theforge.app

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

// The Forge palette: bone, bruise purple, and acid green.
private val Bone = Color(0xFFE8E2D0)
private val Bruise = Color(0xFF6B3FA0)
private val BruiseDim = Color(0xFF3A2258)
private val StaffGreen = Color(0xFF7FE07F)
private val Night = Color(0xFF0B0710)
private val NightCard = Color(0xFF161020)
private val Danger = Color(0xFFE0555F)

private val ForgeColors = darkColorScheme(
    primary = Bruise,
    onPrimary = Bone,
    primaryContainer = BruiseDim,
    onPrimaryContainer = Bone,
    secondary = StaffGreen,
    onSecondary = Night,
    background = Night,
    onBackground = Bone,
    surface = NightCard,
    onSurface = Bone,
    surfaceVariant = Color(0xFF241A33),
    onSurfaceVariant = Color(0xFFB9AFC9),
    error = Danger,
    onError = Bone,
    outline = Color(0xFF4A3B60),
)

@Composable
fun ForgeTheme(content: @Composable () -> Unit) {
    // The Forge is a dark thing. It stays dark whatever the tablet prefers.
    @Suppress("UNUSED_EXPRESSION")
    isSystemInDarkTheme()
    MaterialTheme(colorScheme = ForgeColors, content = content)
}
