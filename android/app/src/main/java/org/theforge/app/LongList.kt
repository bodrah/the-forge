package org.theforge.app

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.filterNotNull
import kotlinx.coroutines.launch

// One long list for the Queue and the Jail, like the web page and the desktop app.
// The line can hold 24,000 jobs. The list has a place for every row, but the app
// holds only one window of rows from the Forge: the rows around what is on screen.
// Rows outside the window show "Row N · loading…" until their window comes.

/** Rows per read: one window around what is on screen. */
const val LONG_WINDOW = 200

/**
 * Where the next window starts, so rows [first, end) are covered: a third of a
 * window above the view, the rest below (same as the desktop app).
 * Null when the window we have, [have, have + size), already covers them.
 */
fun windowStart(first: Int, end: Int, total: Int, have: Int, size: Int): Int? {
    if (total <= 0 || end <= first) return null
    if (first >= have && end <= have + size) return null
    return (first - LONG_WINDOW / 3).coerceIn(0, maxOf(0, total - LONG_WINDOW))
}

/**
 * Watches the list. When rows on screen are not in the window we have, calls
 * onWant(start) with the window to read. `lead` = list items above row 0.
 */
@Composable
fun FollowWindow(list: LazyListState, lead: Int, total: Int, have: Int, size: Int, onWant: (Int) -> Unit) {
    val want by rememberUpdatedState(onWant)
    LaunchedEffect(list, lead, total, have, size) {
        snapshotFlow {
            val rows = list.layoutInfo.visibleItemsInfo.filter { it.index >= lead && it.index < lead + total }
            if (rows.isEmpty()) null
            else windowStart(rows.first().index - lead, rows.last().index - lead + 1, total, have, size)
        }.filterNotNull().distinctUntilChanged().collect { want(it) }
    }
}

/** 23675 → "23,675". */
fun commas(n: Int): String = "%,d".format(n)

/**
 * ⏮ Start · Row [N] of M · ⏭ End, above a long list. The box shows the row at
 * the top of the screen. Type a number and press Done to jump there.
 * Hidden while the whole list fits on the screen.
 */
@Composable
fun RowJumpBar(list: LazyListState, lead: Int, total: Int, modifier: Modifier = Modifier) {
    val shown by remember(list, lead, total) {
        derivedStateOf { list.layoutInfo.visibleItemsInfo.count { it.index >= lead && it.index < lead + total } }
    }
    if (total <= 0 || total <= shown) return
    val scope = rememberCoroutineScope()
    val focus = LocalFocusManager.current
    val top by remember(list, lead, total) {
        derivedStateOf { (list.firstVisibleItemIndex - lead).coerceIn(0, maxOf(0, total - 1)) + 1 }
    }
    var typing by remember { mutableStateOf(false) }
    var box by remember { mutableStateOf(TextFieldValue("")) }
    fun go(item: Int) { scope.launch { list.scrollToItem(item) } }
    fun jump() {
        box.text.toIntOrNull()?.let { n -> go(lead + (n - 1).coerceIn(0, total - 1)) }
        // Let go of the box a moment later: the "up" of a keyboard's Enter key must land on
        // the box, not on the first button (Start), which it would press.
        scope.launch { delay(150); focus.clearFocus() }
    }
    Row(
        modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 2.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp, Alignment.CenterHorizontally),
    ) {
        TextButton(onClick = { go(0) }) { Text("⏮ Start") }
        Text("Row", style = MaterialTheme.typography.labelLarge)
        val shape = RoundedCornerShape(6.dp)
        BasicTextField(
            value = if (typing) box else TextFieldValue(top.toString()),
            onValueChange = { v -> box = v.copy(text = v.text.filter(Char::isDigit).take(7)) },
            singleLine = true,
            textStyle = MaterialTheme.typography.bodyLarge.copy(
                color = MaterialTheme.colorScheme.onSurface, textAlign = TextAlign.Center,
            ),
            cursorBrush = SolidColor(MaterialTheme.colorScheme.secondary),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number, imeAction = ImeAction.Done),
            keyboardActions = KeyboardActions(onDone = { jump() }),
            // A tap selects the number, so the number typed replaces it. The tap also places the
            // cursor, after this runs: select it again once that is done.
            modifier = Modifier.width(84.dp).onFocusChanged { f ->
                if (f.isFocused && !typing) {
                    val t = top.toString()
                    box = TextFieldValue(t, TextRange(0, t.length))
                    scope.launch {
                        delay(120)
                        if (box.text == t) box = TextFieldValue(t, TextRange(0, t.length))
                    }
                }
                typing = f.isFocused
            },
            decorationBox = { inner ->
                Surface(
                    shape = shape,
                    color = MaterialTheme.colorScheme.surface,
                    border = BorderStroke(1.dp, if (typing) MaterialTheme.colorScheme.secondary else MaterialTheme.colorScheme.outlineVariant),
                ) {
                    Box(Modifier.padding(horizontal = 6.dp, vertical = 8.dp), contentAlignment = Alignment.Center) { inner() }
                }
            },
        )
        Text("of ${commas(total)}", style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant)
        TextButton(onClick = { go(lead + total - 1) }) { Text("⏭ End") }
    }
}

/**
 * A row whose job has not come from the Forge yet (you scrolled or jumped far).
 * `heightPx` = a real row's height, so the list does not jump when it fills in.
 */
@Composable
fun LoadingRow(index: Int, heightPx: Int, minHeight: androidx.compose.ui.unit.Dp) {
    val h = with(LocalDensity.current) { heightPx.toDp() }
    Card(
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface.copy(alpha = 0.55f)),
        modifier = Modifier.fillMaxWidth().heightIn(min = maxOf(h, minHeight)),
    ) {
        Box(Modifier.fillMaxWidth().heightIn(min = maxOf(h, minHeight)).padding(horizontal = 12.dp), contentAlignment = Alignment.CenterStart) {
            Text(
                "Row ${commas(index + 1)} · loading…",
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}
