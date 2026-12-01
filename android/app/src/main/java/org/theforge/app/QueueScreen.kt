package org.theforge.app

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Replay
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/** The words for each kind of job, so a row says what it is rather than a code. */
private fun kindLabel(kind: String): String = when (kind) {
    "img" -> "IMAGE"
    "edit" -> "EDIT"
    "merge" -> "MIX"
    "grow" -> "GROW VIDEO"
    "pgrow" -> "GROW PICTURE"
    "t2v" -> "TEXT TO VIDEO"
    "i2v", "ltx" -> "ANIMATE"
    "vprompt" -> "PROMPT"
    "story" -> "STORYBOARD"
    else -> kind.uppercase()
}

/**
 * The queue. Refreshes itself every few seconds so a running job visibly moves.
 *
 * Rows are a plain vertical list with wrapping text, which is the one layout
 * that cannot overflow sideways — the requirement is no horizontal scrolling of
 * the page body, in either orientation.
 *
 * Jobs you cancel are not thrown away: the Forge saves them by day, and the panel at the bottom puts them back.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun QueueScreen(modifier: Modifier = Modifier) {
    var state by remember { mutableStateOf<QueueState?>(null) }
    var loading by remember { mutableStateOf(true) }
    var error by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var showDone by remember { mutableStateOf(false) }
    // Show only one box's jobs ("" = all boxes). Kept on the phone.
    var boxFilter by remember { mutableStateOf(Settings.str("q_box_filter")) }
    // One page of 100 rows at a time: the line can hold 18,000 jobs.
    var offset by remember { mutableIntStateOf(0) }
    val scope = rememberCoroutineScope()

    suspend fun refresh() {
        try {
            state = ForgeApi.queue(offset, showDone)
            // The line got shorter than this page: go back to a page that exists.
            state?.let { s -> if (s.offset >= s.total && s.total > 0 && offset > 0) offset = ((s.total - 1) / 100) * 100 }
            error = null
        } catch (e: Exception) {
            error = (e as? ForgeError)?.friendly ?: e.message ?: "Could not read the queue."
        } finally {
            loading = false
        }
    }

    // Poll while this screen is on show. Leaving it stops the polling.
    LaunchedEffect(offset, showDone) {
        while (true) {
            refresh()
            delay(4000)
        }
    }

    val all = state?.jobs.orEmpty()
    val live = all.count { it.status == "queued" || it.status == "running" }

    Column(modifier.fillMaxSize()) {
        QueueBar(
            count = (state?.waiting ?: 0) + (state?.running ?: 0) + (state?.failed ?: 0),
            busy = busy || loading,
            canHold = state?.paused == false && live > 0,
            onRefresh = { scope.launch { refresh() } },
            onHold = {
                busy = true
                scope.launch {
                    try { ForgeApi.queuePause(); refresh() }
                    catch (e: Exception) { error = (e as? ForgeError)?.friendly ?: e.message }
                    finally { busy = false }
                }
            },
            onCancelAll = {
                busy = true
                scope.launch {
                    try { ForgeApi.cancelAll(); refresh() }
                    catch (e: Exception) {
                        error = (e as? ForgeError)?.friendly ?: e.message
                    } finally { busy = false }
                }
            },
        )

        // The queue holds after a restart, and whenever you or the Forge decide to line work up rather than
        // start it. Nothing new runs until this is pressed.
        if (state?.paused == true) {
            Card(
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.secondary.copy(alpha = 0.18f)
                ),
                modifier = Modifier.fillMaxWidth().padding(12.dp),
            ) {
                Column(Modifier.padding(16.dp)) {
                    Text(
                        "Queue is held",
                        style = MaterialTheme.typography.titleSmall,
                        color = MaterialTheme.colorScheme.secondary,
                    )
                    val why = state?.pauseReason.orEmpty()
                    if (why.isNotBlank()) {
                        Spacer(Modifier.height(4.dp))
                        Text(
                            why,
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    Spacer(Modifier.height(12.dp))
                    // Shares the Hermes gate with every tab's Run queue button.
                    // The 4-second poll picks up the released state on its own.
                    RunQueueButton(
                        modifier = Modifier.fillMaxWidth().height(48.dp),
                        onNote = { msg, bad -> if (bad) error = msg },
                    )
                }
            }
        }

        error?.let {
            Card(
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.error.copy(alpha = 0.15f)
                ),
                modifier = Modifier.fillMaxWidth().padding(12.dp),
            ) {
                Text(
                    it,
                    Modifier.padding(16.dp),
                    color = MaterialTheme.colorScheme.error,
                    textAlign = TextAlign.Center,
                )
            }
        }

        // The queue endpoint keeps finished jobs around as history. This screen is about what is still
        // happening, so done ones are hidden, and cancelled ones live in the panel below. Failures stay:
        // those need a decision from you.
        val lanes = state?.lanes.orEmpty()
        val defaultLane = lanes.keys.firstOrNull().orEmpty()
        val laneOf = { j: QueueJob -> j.instance ?: defaultLane }
        val activeFilter = if (boxFilter.isNotBlank() && lanes.containsKey(boxFilter)) boxFilter else ""
        val jobs = all.filterNot { it.status == "cancelled" || (!showDone && it.status == "done") }
            .filter { activeFilter.isBlank() || laneOf(it) == activeFilter }
        val doneCount = all.count { it.status == "done" }

        // One chip per box, each with how many jobs are still to run on it.
        if (state?.multi == true) {
            Row(
                Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp, vertical = 4.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                val toRun = all.filter { it.status == "queued" || it.status == "running" }
                FilterChip(
                    selected = activeFilter.isBlank(),
                    onClick = { boxFilter = ""; Settings.putStr("q_box_filter", "") },
                    label = { Text("All boxes") },
                )
                lanes.forEach { (id, name) ->
                    FilterChip(
                        selected = activeFilter == id,
                        onClick = { boxFilter = id; Settings.putStr("q_box_filter", id) },
                        label = { Text(name) },
                    )
                }
            }
        }

        LazyColumn(
            contentPadding = PaddingValues(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
            modifier = Modifier.fillMaxSize(),
        ) {
            if (loading && jobs.isEmpty()) {
                item {
                    Box(Modifier.fillMaxWidth().padding(24.dp), Alignment.Center) {
                        CircularProgressIndicator(color = MaterialTheme.colorScheme.secondary)
                    }
                }
            } else if (jobs.isEmpty()) {
                item {
                    Column(Modifier.fillMaxWidth().padding(16.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                        Text("Nothing running.", color = MaterialTheme.colorScheme.onSurfaceVariant)
                        if (doneCount > 0) {
                            Spacer(Modifier.height(8.dp))
                            TextButton(onClick = { showDone = true }) { Text("Show $doneCount finished") }
                        }
                    }
                }
            }

            items(jobs, key = { it.id }) { job ->
                JobRow(
                    job = job,
                    showLane = state?.multi == true,
                    laneName = job.instance?.let { state?.lanes?.get(it) },
                    enabled = !busy,
                    onRemove = {
                        busy = true
                        scope.launch {
                            try { ForgeApi.queueRemove(job.id); refresh() }
                            catch (e: Exception) {
                                error = (e as? ForgeError)?.friendly ?: e.message
                            } finally { busy = false }
                        }
                    },
                    onRetry = {
                        busy = true
                        scope.launch {
                            try { ForgeApi.queueRetry(job.id); refresh() }
                            catch (e: Exception) {
                                error = (e as? ForgeError)?.friendly ?: e.message
                            } finally { busy = false }
                        }
                    },
                    onMove = { place ->
                        busy = true
                        scope.launch {
                            try { ForgeApi.queueMove(job.id, place); refresh() }
                            catch (e: Exception) {
                                error = (e as? ForgeError)?.friendly ?: e.message
                            } finally { busy = false }
                        }
                    },
                )
            }

            item {
                val total = state?.total ?: 0
                if (total > 0) Column {
                    Text("Rows ${offset + 1}–${minOf(total, offset + 100)} of $total", style = MaterialTheme.typography.labelMedium)
                    Pager(offset, 100, total) { offset = it }
                }
            }

            item {
                CancelledPanel(
                    onChanged = { scope.launch { refresh() } },
                    cancelledNow = all.count { it.status == "cancelled" },
                )
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun QueueBar(
    count: Int,
    busy: Boolean,
    canHold: Boolean,
    onRefresh: () -> Unit,
    onHold: () -> Unit,
    onCancelAll: () -> Unit,
) {
    var confirm by remember { mutableStateOf(false) }

    ForgeHeader(
        screen = Screen.QUEUE,
        title = if (count > 0) "Queue · $count" else "Queue",
    ) {
        IconButton(onClick = onRefresh, enabled = !busy) {
            Icon(Icons.Default.Refresh, contentDescription = "Refresh")
        }
        TextButton(onClick = onHold, enabled = !busy && canHold) { Text("Hold") }
        TextButton(onClick = { confirm = true }, enabled = !busy && count > 0) {
            Text("Stop all", color = MaterialTheme.colorScheme.error)
        }
    }

    // Cancelling everything throws away work in progress, so it asks first. The jobs are saved, though.
    if (confirm) {
        AlertDialog(
            onDismissRequest = { confirm = false },
            title = { Text("Stop everything?") },
            text = {
                Text("This cancels every running and waiting job. Work already done is kept, and the cancelled " +
                    "jobs are saved, so you can put them back from the list at the bottom of this screen.")
            },
            confirmButton = {
                TextButton(onClick = { confirm = false; onCancelAll() }) {
                    Text("Stop all", color = MaterialTheme.colorScheme.error)
                }
            },
            dismissButton = { TextButton(onClick = { confirm = false }) { Text("Keep going") } },
        )
    }
}

/**
 * The jobs you cancelled, by day. Tick some and put them back at the END of the line, or put a whole day back.
 * Putting them back never starts the queue.
 */
@Composable
private fun CancelledPanel(onChanged: () -> Unit, cancelledNow: Int) {
    var open by remember { mutableStateOf(false) }
    var days by remember { mutableStateOf<List<CancelledDay>>(emptyList()) }
    var loading by remember { mutableStateOf(false) }
    var msg by remember { mutableStateOf<String?>(null) }
    var bad by remember { mutableStateOf(false) }
    val picked = remember { mutableStateListOf<String>() }
    val scope = rememberCoroutineScope()

    suspend fun load() {
        loading = true
        try {
            days = ForgeApi.cancelledJobs()
        } catch (e: Exception) {
            msg = (e as? ForgeError)?.friendly ?: e.message
            bad = true
        } finally { loading = false }
    }

    // Reload when the panel opens, and whenever the number of cancelled jobs changes.
    LaunchedEffect(open, cancelledNow) { if (open) load() }

    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)) {
        Column(Modifier.padding(12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Cancelled jobs", style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
                TextButton(onClick = { open = !open }) { Text(if (open) "Hide" else "Show") }
            }
            if (!open) {
                Text(
                    "Jobs you cancel are saved here, so you can put them back.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                return@Column
            }
            if (loading) LinearProgressIndicator(Modifier.fillMaxWidth())
            if (!loading && days.isEmpty()) {
                Text("Nothing cancelled.", style = MaterialTheme.typography.bodySmall)
            }
            days.forEach { day ->
                Spacer(Modifier.height(10.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        "${day.date}  ·  ${day.items.size}",
                        style = MaterialTheme.typography.labelLarge,
                        color = MaterialTheme.colorScheme.secondary,
                        modifier = Modifier.weight(1f),
                    )
                    TextButton(onClick = {
                        scope.launch {
                            try {
                                val (ok, skipped) = ForgeApi.requeueCancelled(emptyList(), date = day.date)
                                msg = "$ok put back at the end of the line" +
                                    (if (skipped > 0) ", $skipped skipped" else "") + ". The queue was not started."
                                bad = false
                                load(); onChanged()
                            } catch (e: Exception) {
                                msg = (e as? ForgeError)?.friendly ?: e.message; bad = true
                            }
                        }
                    }) { Text("Put the whole day back") }
                }
                day.items.forEach { item ->
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Checkbox(
                            checked = item.id in picked,
                            enabled = item.restorable && item.requeuedAs == null,
                            onCheckedChange = { on -> if (on) picked.add(item.id) else picked.remove(item.id) },
                        )
                        Column(Modifier.weight(1f)) {
                            Text(
                                item.prompt.ifBlank { item.label.ifBlank { item.id } },
                                maxLines = 2, overflow = TextOverflow.Ellipsis,
                                style = MaterialTheme.typography.bodySmall,
                            )
                            val tag = when {
                                item.requeuedAs != null -> "already put back"
                                !item.restorable -> "cannot be put back"
                                item.loras.isNotEmpty() -> kindLabel(item.kind) + " · " + item.loras.size + " LoRA"
                                else -> kindLabel(item.kind)
                            }
                            Text(tag, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                }
            }
            if (days.isNotEmpty()) {
                Spacer(Modifier.height(8.dp))
                Button(
                    enabled = picked.isNotEmpty(),
                    modifier = Modifier.fillMaxWidth(),
                    onClick = {
                        val ids = picked.toList()
                        scope.launch {
                            try {
                                val (ok, skipped) = ForgeApi.requeueCancelled(ids)
                                msg = "$ok put back at the end of the line" +
                                    (if (skipped > 0) ", $skipped skipped" else "") + ". The queue was not started."
                                bad = false
                                picked.clear()
                                load(); onChanged()
                            } catch (e: Exception) {
                                msg = (e as? ForgeError)?.friendly ?: e.message; bad = true
                            }
                        }
                    },
                ) { Text("Put ${picked.size} selected back") }
            }
            msg?.let {
                Spacer(Modifier.height(8.dp))
                Text(
                    it, style = MaterialTheme.typography.bodySmall,
                    color = if (bad) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.secondary,
                )
            }
        }
    }
}

@Composable
private fun JobRow(
    job: QueueJob,
    showLane: Boolean,
    laneName: String?,
    enabled: Boolean,
    onRemove: () -> Unit,
    onRetry: () -> Unit,
    onMove: (Int) -> Unit = {},
) {
    var moveTo by remember(job.id) { mutableStateOf("") }
    var asking by remember(job.id) { mutableStateOf(false) }
    val statusColor = when (job.status) {
        "running" -> MaterialTheme.colorScheme.secondary
        "done" -> MaterialTheme.colorScheme.onSurfaceVariant
        "error", "failed" -> MaterialTheme.colorScheme.error
        else -> MaterialTheme.colorScheme.onSurfaceVariant
    }

    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)) {
        Column(Modifier.padding(12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    job.status.uppercase().ifBlank { "—" },
                    style = MaterialTheme.typography.labelSmall,
                    color = statusColor,
                )
                Spacer(Modifier.width(8.dp))
                Text(
                    kindLabel(job.kind),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                if (job.place > 0) {
                    Spacer(Modifier.width(8.dp))
                    Text("#${job.place}", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary)
                }
                // The lane name takes the room that is left and shortens with "…", so the buttons never fall off.
                Spacer(Modifier.width(8.dp))
                Text(
                    if (showLane) laneName.orEmpty() else "",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.primary,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
                if (job.status == "error" || job.status == "failed") {
                    IconButton(onClick = onRetry, enabled = enabled) {
                        Icon(Icons.Default.Replay, contentDescription = "Retry")
                    }
                }
                IconButton(onClick = onRemove, enabled = enabled) {
                    Icon(
                        Icons.Default.Delete,
                        contentDescription = "Remove",
                        tint = MaterialTheme.colorScheme.error.copy(alpha = 0.8f),
                    )
                }
            }

            if (job.status == "running") {
                Spacer(Modifier.height(6.dp))
                LinearProgressIndicator(
                    modifier = Modifier.fillMaxWidth(),
                    color = MaterialTheme.colorScheme.secondary,
                    trackColor = Color.Transparent,
                )
            }

            Spacer(Modifier.height(6.dp))
            Text(
                job.label.ifBlank { job.id },
                style = MaterialTheme.typography.bodyMedium,
                maxLines = 3,
                overflow = TextOverflow.Ellipsis,
            )

            // Waiting rows: "To the top" makes it the next to run; "Move to…" asks for a place in the line.
            if (job.status == "queued") {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(top = 4.dp)) {
                    OutlinedButton(onClick = { onMove(1) }, enabled = enabled && job.place != 1,
                        contentPadding = PaddingValues(horizontal = 12.dp), modifier = Modifier.height(36.dp)) { Text("⤒ To the top") }
                    OutlinedButton(onClick = { asking = true }, enabled = enabled,
                        contentPadding = PaddingValues(horizontal = 12.dp), modifier = Modifier.height(36.dp)) { Text("Move to…") }
                }
            }

            if (asking) {
                AlertDialog(
                    onDismissRequest = { asking = false },
                    title = { Text("Move to place…") },
                    text = {
                        OutlinedTextField(
                            value = moveTo, onValueChange = { moveTo = it.filter(Char::isDigit) }, singleLine = true,
                            label = { Text("Place in the line (1 = next)") },
                            keyboardOptions = androidx.compose.foundation.text.KeyboardOptions(keyboardType = androidx.compose.ui.text.input.KeyboardType.Number),
                        )
                    },
                    confirmButton = {
                        TextButton(onClick = { moveTo.toIntOrNull()?.let { if (it > 0) onMove(it) }; moveTo = ""; asking = false },
                            enabled = moveTo.isNotBlank()) { Text("Move") }
                    },
                    dismissButton = { TextButton(onClick = { asking = false }) { Text("Back") } },
                )
            }

            job.error?.let {
                Spacer(Modifier.height(6.dp))
                Text(
                    it,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error,
                    maxLines = 3,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}
