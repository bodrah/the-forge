package org.theforge.app

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import coil.compose.AsyncImage
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * Pictures waiting to be grown. The Gallery's "Upscale…" puts them here, and you choose 2x or 4x on this
 * screen, the same as the desktop. (Before, the menu had "Upscale 2x/4x" that ran with no sign it had.)
 */
object LabPicks {
    val items = mutableStateListOf<GalleryItem>()

    fun add(item: GalleryItem) {
        if (items.none { it.absPath == item.absPath }) items.add(item)
    }

    fun remove(item: GalleryItem) {
        items.removeAll { it.absPath == item.absPath }
    }

    fun clear() = items.clear()
}

/**
 * Monster Lab: make pictures bigger.
 *
 * Every grow is a job in the same queue as the renders and waits its turn, so it can never run beside a render.
 * The list at the bottom shows them: what is growing now, what is waiting, and what finished.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MonsterLabScreen(modifier: Modifier = Modifier) {
    var scale by rememberSaveable { mutableIntStateOf(2) }
    var jobs by remember { mutableStateOf<List<LabJob>>(emptyList()) }
    var queuePaused by remember { mutableStateOf(false) }
    var sending by remember { mutableStateOf(false) }
    var message by remember { mutableStateOf<String?>(null) }
    var isError by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    suspend fun refresh() {
        try {
            jobs = ForgeApi.labQueue()
            queuePaused = runCatching { Forge.queueState()["paused"].b() }.getOrDefault(false)
        } catch (e: Exception) {
            // The list is a convenience: a failed refresh keeps what is on screen.
            if (jobs.isEmpty()) {
                message = (e as? ForgeError)?.friendly ?: e.message
                isError = true
            }
        }
    }

    LaunchedEffect(Unit) {
        while (true) {
            refresh()
            delay(4000)
        }
    }

    // Same order as the web: grow videos, grow pictures, mix, then the Lab's own queue. Every part is a box.
    Page(Screen.LAB, modifier) {
        GrowVideosSection(onQueued = { scope.launch { refresh() } })

        Section("Grow pictures") {
            Hint("Long-press a picture in the Gallery and choose Upscale…. It lands here. The bigger picture is saved next to the old one; the old one is not changed.")
            if (LabPicks.items.isEmpty()) Hint("No pictures picked.")
            else PickStrip(LabPicks.items.map { it.relPath }, onRemove = { i -> LabPicks.items.getOrNull(i)?.let { LabPicks.remove(it) } })
            ChipChoice("How big", listOf("2" to "Double (2x)", "4" to "Four times (4x)"), scale.toString(), { scale = it.toInt() })
            MainButton(
                when {
                    sending -> "Adding…"
                    LabPicks.items.isEmpty() -> "Grow these pictures"
                    else -> "Grow ${LabPicks.items.size} picture${if (LabPicks.items.size == 1) "" else "s"} ${scale}x"
                },
                enabled = !sending && LabPicks.items.isNotEmpty(),
            ) {
                sending = true
                message = null
                val picks = LabPicks.items.toList()
                scope.launch {
                    try {
                        val (added, errs) = ForgeApi.growPictures(picks, scale)
                        if (added > 0) LabPicks.clear()
                        isError = errs.isNotEmpty() && added == 0
                        message = buildString {
                            if (added > 0) append("$added added to the queue. They run in turn with your renders.")
                            if (errs.isNotEmpty()) append((if (isNotEmpty()) "\n" else "") + errs.joinToString("\n"))
                        }
                        refresh()
                    } catch (e: Exception) {
                        isError = true
                        message = (e as? ForgeError)?.friendly ?: e.message ?: "Could not queue it."
                    } finally {
                        sending = false
                    }
                }
            }
            StatusLine(message, isError)
        }

        MixSection(onQueued = { scope.launch { refresh() } })

        Section("Lab queue") {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Hint(if (jobs.isEmpty()) "Nothing queued." else "${jobs.count { it.status == "queued" }} waiting · ${jobs.count { it.status == "running" }} running",
                    Modifier.weight(1f))
                TextButton(
                    onClick = { scope.launch { runCatching { ForgeApi.labClearFinished() }; refresh() } },
                    enabled = jobs.any { it.status !in setOf("queued", "running") },
                ) { Text("Clear finished") }
            }
            if (queuePaused && jobs.any { it.status == "queued" }) {
                Text(
                    "The queue is held, so these are waiting. Press Run queue on the Queue screen.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.secondary,
                )
            }
            // Running first, then the waiting ones in line order, finished ones at the bottom (newest first).
            val rank = mapOf("running" to 0, "queued" to 1)
            val ordered = jobs.withIndex()
                .sortedWith(compareBy({ rank[it.value.status] ?: 2 }, { if ((rank[it.value.status] ?: 2) == 2) -it.index else it.index }))
                .map { it.value }
            ordered.take(40).forEach { j ->
                LabRow(j, onStop = { scope.launch { runCatching { ForgeApi.labCancel(j.id) }; refresh() } })
            }
        }
    }
}

@Composable
private fun LabRow(job: LabJob, onStop: () -> Unit) {
    val active = job.status == "queued" || job.status == "running"
    val color = when (job.status) {
        "running" -> MaterialTheme.colorScheme.secondary
        "failed", "error" -> MaterialTheme.colorScheme.error
        else -> MaterialTheme.colorScheme.onSurfaceVariant
    }
    Card(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
        Column(Modifier.padding(12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    when (job.status) {
                        "queued" -> "WAITING"
                        "running" -> "GROWING"
                        else -> job.status.uppercase()
                    },
                    style = MaterialTheme.typography.labelSmall,
                    color = color,
                )
                Spacer(Modifier.weight(1f))
                if (active) TextButton(onClick = onStop) { Text("Stop", color = MaterialTheme.colorScheme.error) }
            }
            Text(job.label.ifBlank { job.id }, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (!job.from.isNullOrBlank() && !job.to.isNullOrBlank()) {
                Text(
                    "${job.from} → ${job.to}",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            if (job.status == "running") {
                Spacer(Modifier.height(6.dp))
                LinearProgressIndicator(Modifier.fillMaxWidth(), color = MaterialTheme.colorScheme.secondary)
            }
            job.error?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error, maxLines = 3)
            }
        }
    }
}
