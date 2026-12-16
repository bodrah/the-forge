package org.theforge.app

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Replay
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CancellationException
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
 * One long list, like the web page and the desktop app: the line can hold
 * 24,000 jobs. The list has a place for every row; the app reads only the
 * window of rows around what is on screen (LongList.kt).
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
    // The window of rows to read: it starts here and holds LONG_WINDOW rows.
    var want by remember { mutableIntStateOf(0) }
    // A real row's height, so a row still loading takes the same room.
    var rowPx by remember { mutableIntStateOf(0) }
    val list = rememberLazyListState()
    val scope = rememberCoroutineScope()

    suspend fun refresh() {
        try {
            state = ForgeApi.queue(want, showDone, LONG_WINDOW)
            error = null
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            error = (e as? ForgeError)?.friendly ?: e.message ?: "Could not read the queue."
        } finally {
            loading = false
        }
    }

    // Poll while this screen is on show. Leaving it stops the polling.
    // A new window (you scrolled far) restarts it: wait a moment so a fast
    // scroll asks once, not for every window it passes.
    LaunchedEffect(want, showDone) {
        if (state != null) delay(150)
        while (true) {
            refresh()
            delay(4000)
        }
    }

    val win = state?.jobs.orEmpty()
    val winAt = state?.offset ?: 0
    val total = state?.total ?: 0
    val boxes = state?.boxes.orEmpty()
    val lead = if (boxes.isEmpty()) 0 else 1       // the boxes card sits above row 1
    FollowWindow(list, lead, total, winAt, win.size) { want = it }

    Column(modifier.fillMaxSize()) {
        QueueBar(
            count = (state?.waiting ?: 0) + (state?.running ?: 0) + (state?.failed ?: 0),
            busy = busy || loading,
            canHold = state?.paused == false && ((state?.waiting ?: 0) + (state?.running ?: 0)) > 0,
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
        val doneCount = state?.counts?.get("done") ?: 0

        // ⏮ Start · Row [N] of M · ⏭ End
        RowJumpBar(list, lead, total)

        LazyColumn(
            state = list,
            contentPadding = PaddingValues(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
            modifier = Modifier.fillMaxSize(),
        ) {
            if (boxes.isNotEmpty()) item(key = "boxes") {
                BoxesCard(boxes, onChanged = { scope.launch { refresh() } }, onError = { error = it })
            }
            if (loading && total == 0) {
                item {
                    Box(Modifier.fillMaxWidth().padding(24.dp), Alignment.Center) {
                        CircularProgressIndicator(color = MaterialTheme.colorScheme.secondary)
                    }
                }
            } else if (total == 0) {
                item {
                    Column(Modifier.fillMaxWidth().padding(16.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                        Text("Nothing running.", color = MaterialTheme.colorScheme.onSurfaceVariant)
                        if (doneCount > 0 && !showDone) {
                            Spacer(Modifier.height(8.dp))
                            TextButton(onClick = { showDone = true }) { Text("Show $doneCount finished") }
                        }
                    }
                }
            }

            items(count = total) { i ->
                val job = win.getOrNull(i - winAt)
                if (job == null) {
                    LoadingRow(i, rowPx, 96.dp)
                    return@items
                }
                Box(Modifier.onSizeChanged { if (job.status == "queued" && it.height > rowPx) rowPx = it.height }) {
                    JobRow(
                        job = job,
                        showLane = state?.multi == true,
                        laneName = job.instance?.let { lanes[it] },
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
            }

            item {
                CancelledPanel(
                    onChanged = { scope.launch { refresh() } },
                    cancelledNow = state?.counts?.get("cancelled") ?: 0,
                )
            }
        }
    }
}

/** Which boxes work: one tick per box. CivitAI also has SFW / NSFW (which Buzz pays), jobs at once, and its Buzz. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun BoxesCard(boxes: List<BoxRow>, onChanged: () -> Unit, onError: (String?) -> Unit) {
    val scope = rememberCoroutineScope()
    var buzz by remember { mutableStateOf<List<Int>>(emptyList()) }
    var busy by remember { mutableStateOf(false) }
    val paid = boxes.any { it.paid }

    LaunchedEffect(paid) {
        while (paid) {
            runCatching { ForgeApi.buzz() }.onSuccess { buzz = it }.onFailure { if (it is CancellationException) throw it }
            delay(60_000)
        }
    }

    fun set(id: String, field: String, value: Any) {
        busy = true
        scope.launch {
            try { ForgeApi.setBox(id, field, value); onError(null); onChanged() }
            catch (e: CancellationException) { throw e }
            catch (e: Exception) { onError((e as? ForgeError)?.friendly ?: e.message) }
            finally { busy = false }
        }
    }

    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp)) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                boxes.forEach { b ->
                    FilterChip(
                        selected = b.on, enabled = !busy,
                        onClick = { set(b.id, "on", !b.on) },
                        leadingIcon = if (b.on) ({ Icon(Icons.Default.Check, contentDescription = "on") }) else null,
                        label = { Text(b.name) },
                    )
                }
                OutlinedButton(
                    onClick = {
                        busy = true
                        scope.launch {
                            runCatching { Forge.postLong("/api/video/queue/rebalance", emptyMap()) }
                                .onSuccess { onChanged() }.onFailure { onError(Forge.friendly(it)) }
                            busy = false
                        }
                    },
                    enabled = !busy && boxes.size > 1,
                    contentPadding = PaddingValues(horizontal = 12.dp), modifier = Modifier.height(48.dp).padding(vertical = 8.dp),
                ) { Text("⚖ Rebalance") }
            }
            boxes.filter { it.paid }.forEach { b ->
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.Center) {
                    listOf("sfw" to "SFW", "nsfw" to "NSFW").forEach { (v, t) ->
                        FilterChip(selected = b.mode == v, enabled = !busy, onClick = { set(b.id, "mode", v) }, label = { Text(t) })
                    }
                    SlotsChip(b.slots, !busy) { set(b.id, "slots", it) }
                    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        listOf(Color(0xFF4DABF7), Color(0xFF51CF66), Color(0xFFFCC419)).forEachIndexed { i, c ->
                            buzz.getOrNull(i)?.let {
                                Text("⚡ ${commas(it)}", color = c, style = MaterialTheme.typography.labelLarge,
                                    modifier = Modifier.padding(vertical = 14.dp))
                            }
                        }
                    }
                }
            }
            boxes.filter { it.why.isNotBlank() }.forEach {
                Text("${it.name}: ${it.why}", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
            }
        }
    }
}

/** "4 at once": how many jobs the CivitAI box makes at the same time. */
@Composable
private fun SlotsChip(slots: Int, enabled: Boolean, onPick: (Int) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        FilterChip(selected = false, enabled = enabled, onClick = { open = true }, label = { Text("$slots at once") })
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            (1..20).forEach { n -> DropdownMenuItem(text = { Text("$n at once") }, onClick = { open = false; onPick(n) }) }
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
