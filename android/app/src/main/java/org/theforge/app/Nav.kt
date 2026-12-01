package org.theforge.app

import androidx.annotation.DrawableRes
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.ui.Alignment
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.sp
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.DpSize

/**
 * Every screen, in the same order as the web's tab bar (and the desktop app's
 * sidebar). The older screens use the Forge's own artwork; the newer ones an
 * emoji (art = 0) until they get artwork of their own.
 */
enum class Screen(val label: String, val short: String, @DrawableRes val art: Int, val emoji: String = "") {
    MOUNTAIN("The Mountain", "Mountain", R.drawable.tab_mountain),
    STORYBOARD("Storyboard", "Story", 0, "🎬"),
    IMG2IMG("Img2Img", "Img2Img", 0, "🖼"),
    QUICK("Quick Conjure", "Conjure", R.drawable.tab_conjure),
    QUEUE("Queue", "Queue", R.drawable.tab_queue),
    GALLERY("Gallery", "Gallery", R.drawable.tab_gallery),
    SHARED("Shared", "Shared", 0, "🤝"),
    JAIL("Jail", "Jail", 0, "🔒"),
    LAB("Monster Lab", "Lab", R.drawable.tab_lab),
    VISION("Vision", "Vision", 0, "👁"),
    REPAIR("Repair Bay", "Repair", 0, "🛠"),
    LTX("LTX Anim", "Anim", R.drawable.tab_anim),
    T2V("Text to Video", "T2V", R.drawable.tab_t2v),
    VAULT("The Vault", "Vault", R.drawable.tab_vault),
}

/**
 * The Forge decides which tabs an account may use (/api/auth/me). The owner gets "*" (everything); a user
 * gets only what the owner ticked. The Vault is always there, because that is where you sign out.
 * Before the answer has ever arrived (first start), everything shows rather than nothing.
 */
fun visibleScreens(tabs: Set<String>): List<Screen> {
    if (tabs.isEmpty() || "*" in tabs) return Screen.entries.toList()
    val want = mapOf(
        Screen.GALLERY to "gallery", Screen.MOUNTAIN to "generate", Screen.QUICK to "quickgen",
        Screen.LTX to "ltx", Screen.T2V to "t2v", Screen.QUEUE to "queue", Screen.LAB to "grow",
        Screen.STORYBOARD to "storyboard", Screen.IMG2IMG to "img2img", Screen.SHARED to "shared",
        Screen.JAIL to "jail", Screen.VISION to "vision", Screen.REPAIR to "detail",
    )
    return Screen.entries.filter { it == Screen.VAULT || want[it] in tabs }
}

/**
 * Tab artwork. These are full-colour pictures, not flat glyphs, so "selected"
 * is shown by fading the others rather than by tinting — a tint would paint
 * over the art and lose the character.
 */
@Composable
fun TabArt(screen: Screen, selected: Boolean, size: Int = 30) {
    if (screen.art == 0) {
        Text(screen.emoji, fontSize = (size * 0.72f).sp, modifier = Modifier.alpha(if (selected) 1f else 0.6f))
        return
    }
    Image(
        painter = painterResource(screen.art),
        contentDescription = screen.label,
        modifier = Modifier
            .size(size.dp)
            .alpha(if (selected) 1f else 0.55f),
    )
}

/** One tab: picture + short name. A fixed width, so the bar can scroll. */
@Composable
private fun NavCell(screen: Screen, selected: Boolean, onClick: () -> Unit) {
    val ink = if (selected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant
    Column(
        horizontalAlignment = Alignment.CenterHorizontally,
        modifier = Modifier
            .width(74.dp)
            .clip(RoundedCornerShape(12.dp))
            .background(if (selected) MaterialTheme.colorScheme.secondaryContainer.copy(alpha = 0.55f) else Color.Transparent)
            .clickable(onClick = onClick)
            .padding(vertical = 6.dp),
    ) {
        Box(Modifier.height(32.dp), contentAlignment = Alignment.Center) { TabArt(screen, selected) }
        Text(screen.short, style = MaterialTheme.typography.labelSmall, color = ink, maxLines = 1)
    }
}

/**
 * Where the navigation lives depends on the shape of the window, not on the
 * device or the sensor.
 *
 * Short window (phone in landscape) or a wide one puts the tabs on the side;
 * everything else gets a bar at the bottom. With 15 screens neither fits on a
 * phone, so both scroll: every tab stays one tap away, in the web's order.
 */
@Composable
fun ForgeScaffold(
    size: DpSize,
    current: Screen,
    screens: List<Screen>,
    onSelect: (Screen) -> Unit,
    content: @Composable (Modifier) -> Unit,
) {
    val useRail = size.height < 500.dp || size.width >= 840.dp
    // Keep the tab you are on in view: the bar / rail scrolls to centre it.
    val barScroll = rememberScrollState()
    val railScroll = rememberScrollState()
    val density = androidx.compose.ui.platform.LocalDensity.current
    LaunchedEffect(current, useRail, screens.size) {
        val i = screens.indexOf(current).coerceAtLeast(0)
        if (useRail) {
            val cell = with(density) { 66.dp.toPx() }
            val view = with(density) { size.height.toPx() }
            railScroll.animateScrollTo((i * cell - view / 2 + cell / 2).toInt().coerceIn(0, railScroll.maxValue))
        } else {
            val cell = with(density) { 76.dp.toPx() }
            val view = with(density) { size.width.toPx() }
            barScroll.animateScrollTo((i * cell - view / 2 + cell / 2).toInt().coerceIn(0, barScroll.maxValue))
        }
    }

    if (useRail) {
        Row(Modifier.fillMaxSize()) {
            Surface(color = MaterialTheme.colorScheme.surface, modifier = Modifier.fillMaxHeight()) {
                Column(
                    Modifier.fillMaxHeight().verticalScroll(railScroll).padding(horizontal = 4.dp, vertical = 8.dp),
                    verticalArrangement = Arrangement.spacedBy(2.dp),
                ) {
                    screens.forEach { s -> NavCell(s, s == current) { onSelect(s) } }
                }
            }
            content(Modifier.weight(1f).fillMaxHeight())
        }
    } else {
        Column(Modifier.fillMaxSize()) {
            content(Modifier.weight(1f).fillMaxWidth())
            Surface(color = MaterialTheme.colorScheme.surface, tonalElevation = 3.dp, modifier = Modifier.fillMaxWidth()) {
                Row(
                    Modifier.horizontalScroll(barScroll).navigationBarsPadding().padding(horizontal = 4.dp, vertical = 4.dp),
                    horizontalArrangement = Arrangement.spacedBy(2.dp),
                ) {
                    screens.forEach { s -> NavCell(s, s == current) { onSelect(s) } }
                }
            }
        }
    }
}
