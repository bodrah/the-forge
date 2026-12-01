package org.theforge.app

import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch

/**
 * The title bar every screen uses.
 *
 * The screen's artwork sits directly after the title text, so the name and the
 * picture read as one thing. Parked on the far right it looked like another
 * button rather than part of the heading.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ForgeHeader(
    screen: Screen,
    title: String = screen.label,
    actions: @Composable RowScope.() -> Unit = {},
) {
    TopAppBar(
        title = {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(title, maxLines = 1)
                Spacer(Modifier.width(10.dp))
                TabArt(screen, selected = true, size = 34)
            }
        },
        actions = actions,
        colors = TopAppBarDefaults.topAppBarColors(
            containerColor = MaterialTheme.colorScheme.surface,
            titleContentColor = MaterialTheme.colorScheme.secondary,
        ),
    )
}

/**
 * The pair of buttons that sit beside Transmute on every generation tab.
 *
 *   Add to queue - lines this tab's work up WITHOUT starting it, so you can go
 *                  straight back to writing the next one. The GPU stays free,
 *                  which is what makes transmuting between batches possible.
 *   Run queue    - releases the line and lets everything rip.
 *
 * Both are always live. Nothing here is ever greyed out while you are working.
 */
@Composable
fun QueueActions(
    enabled: Boolean,
    canAdd: Boolean,
    addLabel: String,
    onAdd: () -> Unit,
    modifier: Modifier = Modifier,
) {
    var running by remember { mutableStateOf(false) }
    var note by remember { mutableStateOf<String?>(null) }
    var failed by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    Column(modifier.fillMaxWidth()) {
        Row(
            Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Button(
                onClick = onAdd,
                enabled = enabled && canAdd,
                modifier = Modifier.weight(1f).height(50.dp),
            ) { Text(addLabel) }

            RunQueueButton(
                modifier = Modifier.weight(1f).height(50.dp),
                onNote = { msg, bad -> note = msg; failed = bad },
            )
        }
        note?.let {
            Spacer(Modifier.height(6.dp))
            Text(
                it,
                style = MaterialTheme.typography.labelSmall,
                color = if (failed) MaterialTheme.colorScheme.error
                        else MaterialTheme.colorScheme.secondary,
            )
        }
    }
}

/**
 * ▶ Run queue, with the Hermes gate in front of it — same rule as the desktop.
 *
 * Releasing the queue is the moment the GPU gets used, so this is where the
 * check belongs: if Hermes is squatting on VRAM you get the choice to spare it
 * (run anyway) or destroy it (shut it down first, then run). If the status
 * cannot be read at all, the queue runs — the gate must never block a render
 * over its own failure.
 */
@Composable
fun RunQueueButton(
    modifier: Modifier = Modifier,
    onNote: (String, Boolean) -> Unit = { _, _ -> },
) {
    var running by remember { mutableStateOf(false) }
    var hermes by remember { mutableStateOf<HermesStatus?>(null) }
    val scope = rememberCoroutineScope()

    fun release(afterDestroy: Boolean) {
        running = true
        scope.launch {
            try {
                if (afterDestroy) {
                    ForgeApi.hermesDestroy()
                    onNote("Hermes destroyed. Queue released.", false)
                } else {
                    onNote("Queue released.", false)
                }
                ForgeApi.runQueue()
            } catch (e: Exception) {
                onNote((e as? ForgeError)?.friendly ?: e.message ?: "Could not start it.", true)
            } finally { running = false }
        }
    }

    OutlinedButton(
        onClick = {
            running = true
            scope.launch {
                val status = runCatching { ForgeApi.hermesStatus() }.getOrNull()
                running = false
                if (status?.running == true) {
                    hermes = status       // ask first — the dialog releases
                } else {
                    release(afterDestroy = false)
                }
            }
        },
        enabled = !running,
        modifier = modifier,
    ) { Text(if (running) "Starting…" else "▶  Run queue") }

    hermes?.let { h ->
        val holding = buildString {
            if (h.gatewayUp) append("Gateway alive on :${h.port}. ")
            if (!h.model.isNullOrBlank()) {
                append("${h.model} holding ${"%.1f".format(h.vramGb)} GiB of VRAM.")
            } else {
                append("No model loaded right now.")
            }
        }
        AlertDialog(
            onDismissRequest = { hermes = null },
            title = { Text("Hermes lives") },
            text = { Text("$holding\n\nRenders want that VRAM. Spare him, or destroy him?") },
            confirmButton = {
                TextButton(onClick = { hermes = null; release(afterDestroy = true) }) {
                    Text("Destroy", color = MaterialTheme.colorScheme.error)
                }
            },
            dismissButton = {
                TextButton(onClick = { hermes = null; release(afterDestroy = false) }) {
                    Text("Spare — run anyway")
                }
            },
        )
    }
}

/**
 * Pictures picked in the Gallery, waiting to be animated.
 *
 * LTX Anim used to browse the gallery all over again, which meant two different
 * gallery screens to keep in step. Now the Gallery is the only place you choose
 * pictures, and Anim just works on whatever is sitting here.
 */
object AnimPicks {
    val items = mutableStateListOf<GalleryItem>()

    fun add(item: GalleryItem) {
        if (items.none { it.absPath == item.absPath }) items.add(item)
    }

    fun remove(item: GalleryItem) {
        items.removeAll { it.absPath == item.absPath }
    }

    fun clear() = items.clear()
}
