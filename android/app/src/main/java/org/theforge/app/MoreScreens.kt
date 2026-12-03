package org.theforge.app

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.Base64
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import java.io.ByteArrayOutputStream

// ── 🔒 Jail: jobs held out of the line ───────────────────────────────────

@Composable
fun JailScreen(modifier: Modifier = Modifier) {
    var page by remember { mutableStateOf<JsonObject?>(null) }
    // One long list: the app reads the window of LONG_WINDOW rows that starts here (LongList.kt).
    var want by remember { mutableIntStateOf(0) }
    var rowPx by remember { mutableIntStateOf(0) }
    val ticked = remember { mutableStateMapOf<String, Boolean>() }
    var ticking by remember { mutableStateOf(false) }
    var minutes by remember { mutableStateOf("") }
    var note by remember { mutableStateOf<String?>(null) }
    var bad by remember { mutableStateOf(false) }
    var reload by remember { mutableIntStateOf(0) }
    val ask = remember { Ask() }
    val scope = rememberCoroutineScope()
    val list = rememberLazyListState()
    LaunchedEffect(want, reload) {
        if (page != null) delay(150)   // a fast scroll asks once, not for every window it passes
        while (true) {
            try {
                val it = Forge.queuePage("jailed", want, LONG_WINDOW, force = reload > 0)
                page = it
                if (minutes.isBlank()) it["meta"].obj()["jail_minutes"].sOrNull()?.let { m -> minutes = m.substringBefore('.') }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                note = Forge.friendly(e); bad = true
            }
            delay(30_000)
        }
    }
    fun run(done: String, block: suspend () -> Unit) = scope.launch {
        runCatching { block() }.onSuccess { note = done; bad = false; ticked.clear(); reload++ }.onFailure { note = Forge.friendly(it); bad = true }
    }
    // Tick every jailed job, not only the ones on screen: read their ids in big pages.
    fun tickAll(total: Int) = scope.launch {
        ticking = true
        runCatching {
            val ids = mutableListOf<String>()
            var at = 0
            while (at < total) {
                val js = Forge.queuePage("jailed", at, 500)["jobs"].objs()
                if (js.isEmpty()) break
                js.forEach { ids += it["id"].s() }
                at += js.size
            }
            ids
        }.onSuccess { ids -> ids.filter { it.isNotBlank() }.forEach { ticked[it] = true } }
            .onFailure { note = Forge.friendly(it); bad = true }
        ticking = false
    }
    val p = page
    val rows = p?.get("jobs").objs()
    val total = p?.get("total").i(0)
    val winAt = p?.get("offset").i(0)
    FollowWindow(list, 1, total, winAt, rows.size) { want = it }
    Column(modifier.fillMaxSize()) {
        ForgeHeader(screen = Screen.JAIL)
        // ⏮ Start · Row [N] of M · ⏭ End. Item 0 of the list is the controls, so rows start at 1.
        RowJumpBar(list, 1, total)
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.TopCenter) {
            LazyColumn(
                state = list,
                contentPadding = PaddingValues(14.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
                modifier = Modifier.widthIn(max = 760.dp).fillMaxWidth(),
            ) {
                item {
                    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Hint("Jobs in jail do not run. When the queue has been empty for the minutes below, they go back in the line by themselves.")
                        val meta = p?.get("meta").obj()
                        meta["jail_release_in"].sOrNull()?.let { Hint("Opens in about ${it.substringBefore('.').toIntOrNull()?.let { s -> "${s / 60}:${"%02d".format(s % 60)}" } ?: it}.") }
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            NumField("Minutes", minutes, { minutes = it }, 120)
                            OutlinedButton(onClick = { run("Saved.") { Forge.post("/api/video/jail/settings", "minutes" to (minutes.toIntOrNull() ?: 30)) } }) { Text("Save") }
                        }
                        if (total > 0) Buttons {
                            Button(onClick = { run("Released.") { Forge.post("/api/video/queue/jail/release", "ids" to ticked.keys.toList()) } }, enabled = ticked.isNotEmpty()) { Text("Release ticked (${ticked.size})") }
                            OutlinedButton(onClick = { run("Released all.") { Forge.post("/api/video/queue/jail/release", "all" to true) } }, enabled = total > 0) { Text("Release all") }
                            OutlinedButton(onClick = {
                                ask.show("Cancel jailed jobs?", "Cancel ${ticked.size} jailed job(s)? They can be put back from the Queue's cancelled list.", "Cancel them", true) {
                                    run("Cancelled.") { ticked.keys.toList().forEach { Forge.post("/api/video/queue/${enc(it)}/remove") } }
                                }
                            }, enabled = ticked.isNotEmpty()) { Text("Cancel ticked") }
                            TextButton(onClick = { if (ticked.size >= total) ticked.clear() else tickAll(total) }, enabled = !ticking) { Text("Tick all") }
                        }
                        StatusLine(note, bad)
                        if (total == 0) Text("Jail is empty.", style = MaterialTheme.typography.labelMedium)
                    }
                }
                items(count = total) { i ->
                    val j = rows.getOrNull(i - winAt)
                    if (j == null) {
                        LoadingRow(i, rowPx, 48.dp)
                        return@items
                    }
                    val id = j["id"].s()
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.onSizeChanged { if (it.height > rowPx) rowPx = it.height },
                    ) {
                        Checkbox(checked = ticked[id] == true, onCheckedChange = { if (it) ticked[id] = true else ticked.remove(id) })
                        Text(j["label"].s(id), maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                        TextButton(onClick = { run("Released.") { Forge.post("/api/video/queue/jail/release", "ids" to listOf(id)) } }) { Text("Release") }
                    }
                }
            }
        }
    }
    AskDialog(ask)
}

// ── 🤝 Shared: pictures people sent you, and the ones you sent ───────────

@Composable
fun SharedScreen(modifier: Modifier = Modifier) {
    var inbox by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var mine by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var note by remember { mutableStateOf<String?>(null) }
    var bad by remember { mutableStateOf(false) }
    var reload by remember { mutableIntStateOf(0) }
    var open by remember { mutableStateOf<JsonObject?>(null) }
    var video by remember { mutableStateOf<String?>(null) }
    val ask = remember { Ask() }
    val scope = rememberCoroutineScope()
    LaunchedEffect(reload) {
        runCatching { Forge.get("/api/shared/inbox") }.onSuccess { inbox = it["items"].objs(); note = null }.onFailure { note = Forge.friendly(it); bad = true }
        runCatching { Forge.get("/api/shared/mine") }.onSuccess { mine = it["items"].objs() }
    }
    @Composable
    fun card(it: JsonObject) {
        val isVideo = it["name"].s().lowercase().let { n -> n.endsWith(".mp4") || n.endsWith(".webm") || n.endsWith(".mkv") || n.endsWith(".mov") }
        OutlinedCard(Modifier.fillMaxWidth()) {
            Row(Modifier.padding(8.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                val missing = it["exists"].sOrNull() == "false"
                Box(Modifier.size(84.dp).clip(RoundedCornerShape(8.dp)), contentAlignment = Alignment.Center) {
                    Surface(color = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.35f), modifier = Modifier.fillMaxSize()) {}
                    when {
                        missing -> Text("🚫", style = MaterialTheme.typography.headlineSmall)
                        isVideo -> Text("🎬", style = MaterialTheme.typography.headlineMedium)
                        else -> Thumb(it["url"].s(), 84) { open = it }
                    }
                }
                Column(Modifier.weight(1f)) {
                    Text(it["name"].s("picture"), style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Hint((if (it["mine"].b()) "to " + it["to_names"].strings().joinToString(", ").ifBlank { "everyone" } else "from " + it["from"].s()) +
                        (it["created"].sOrNull()?.toDoubleOrNull()?.let { t -> " · " + java.text.SimpleDateFormat("yyyy-MM-dd", java.util.Locale.US).format(java.util.Date((t * 1000).toLong())) } ?: "") +
                        if (missing) " · file missing" else "")
                    if (it["note"].s().isNotBlank()) Hint("“${it["note"].s().take(140)}”")
                    Buttons {
                        if (isVideo) TextButton(onClick = { video = it["url"].s() }, enabled = !missing) { Text("▶ Play") }
                        else TextButton(onClick = { open = it }, enabled = !missing) { Text("Open") }
                        if (it["mine"].b()) TextButton(onClick = {
                            ask.show("Stop sharing?", "It disappears for them right away.", "Stop sharing", true) {
                                scope.launch { runCatching { Forge.post("/api/shared/revoke", "id" to it["id"].s()) }.onSuccess { reload++ }.onFailure { e -> note = Forge.friendly(e); bad = true } }
                            }
                        }) { Text("Stop sharing", color = MaterialTheme.colorScheme.error) }
                    }
                }
            }
        }
    }
    Page(Screen.SHARED, modifier) {
        Buttons { OutlinedButton(onClick = { reload++ }) { Text("↻ Refresh") } }
        StatusLine(note, bad)
        Text("Shared with me (${inbox.size})", style = MaterialTheme.typography.titleMedium)
        if (inbox.isEmpty()) Hint("Nothing has been shared with you yet.")
        inbox.forEach { card(it) }
        Text("I shared (${mine.size})", style = MaterialTheme.typography.titleMedium)
        if (mine.isEmpty()) Hint("You have not shared anything. In the Gallery, long-press pictures and choose Share.")
        mine.forEach { card(it) }
    }
    open?.let { SharedViewer(it, onClose = { open = null }, onNote = { t, e -> note = t; bad = e }) }
    video?.let { VideoDialog(it) { video = null } }
    AskDialog(ask)
}

@Composable
private fun SharedViewer(it: JsonObject, onClose: () -> Unit, onNote: (String, Boolean) -> Unit) {
    var meta by remember { mutableStateOf("…") }
    val scope = rememberCoroutineScope()
    LaunchedEffect(it) {
        meta = runCatching { Forge.get("/api/shared/meta/${enc(it["id"].s())}") }.map { m ->
            if (m["hidden"].b()) "The sender hid the prompt and settings."
            else listOf("Prompt" to "positive", "Negative" to "negative", "Seed" to "seed", "Model" to "checkpoint", "Steps" to "steps", "CFG" to "cfg")
                .mapNotNull { (l, k) -> m[k].sOrNull()?.takeIf { v -> v.isNotBlank() }?.let { v -> "$l: $v" } }
                .joinToString("\n").ifBlank { "No settings saved for this picture." }
        }.getOrElse { e -> Forge.friendly(e) }
    }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(it["name"].s("Shared picture"), maxLines = 1, overflow = TextOverflow.Ellipsis) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                coil.compose.AsyncImage(model = Session.url(it["url"].s()), contentDescription = null, contentScale = ContentScale.Fit,
                    modifier = Modifier.fillMaxWidth().heightIn(max = 380.dp).clip(RoundedCornerShape(8.dp)))
                Text(meta, style = MaterialTheme.typography.bodySmall)
            }
        },
        confirmButton = {
            if (!it["mine"].b() && it["can_copy"].b()) TextButton(onClick = {
                scope.launch { runCatching { Forge.post("/api/shared/copy", "id" to it["id"].s()) }
                    .onSuccess { r -> onNote("Saved to your gallery as ${r["saved_as"].s()}", false) }.onFailure { e -> onNote(Forge.friendly(e), true) } }
            }) { Text("💾 Save a copy") }
        },
        dismissButton = { TextButton(onClick = onClose) { Text("Close") } },
    )
}

/** The Share window (Gallery long-press ▸ Share). paths = gallery rel paths. */
@Composable
fun ShareDialog(paths: List<String>, onClose: (String?) -> Unit) {
    var people by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var mode by remember { mutableStateOf("pick") }
    val ticks = remember { mutableStateMapOf<String, Boolean>() }
    var note by remember { mutableStateOf("") }
    var showPrompt by remember { mutableStateOf(true) }
    var canCopy by remember { mutableStateOf(true) }
    var err by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(Unit) { runCatching { Forge.get("/api/shared/people") }.onSuccess { people = it["people"].objs() }.onFailure { err = Forge.friendly(it) } }
    AlertDialog(
        onDismissRequest = { onClose(null) },
        title = { Text("🤝 Share ${paths.size} picture(s)") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Choice("Who", listOf("pick" to "Pick people", "users" to "All users", "everyone" to "Everyone"), mode, { mode = it })
                if (mode == "pick") people.forEach { pp ->
                    val id = pp["id"].s(pp["username"].s())
                    CheckRow(pp["name"].s(pp["username"].s(id)), ticks[id] == true) { on -> if (on) ticks[id] = true else ticks.remove(id) }
                }
                Field("Note (optional)", note, { note = it })
                CheckRow("Let them see the prompt and settings", showPrompt) { showPrompt = it }
                CheckRow("Let them save a copy", canCopy) { canCopy = it }
                StatusLine(err, true)
            }
        },
        confirmButton = {
            TextButton(onClick = {
                val to: Any = if (mode == "pick") ticks.keys.toList() else mode
                if (mode == "pick" && ticks.isEmpty()) { err = "Pick at least one person."; return@TextButton }
                scope.launch {
                    runCatching { Forge.postMap("/api/shared/create", mapOf("paths" to paths, "to" to to, "note" to note, "show_prompt" to showPrompt, "can_copy" to canCopy)) }
                        .onSuccess { onClose("Shared ${it["shared"].i()} picture(s).") }.onFailure { err = Forge.friendly(it) }
                }
            }) { Text("Share") }
        },
        dismissButton = { TextButton(onClick = { onClose(null) }) { Text("Cancel") } },
    )
}

// ── 👁 Vision: a picture in, a generation prompt out ────────────────────

@Composable
fun VisionScreen(modifier: Modifier = Modifier, onNavigate: (Screen) -> Unit = {}) {
    var bmp by remember { mutableStateOf<Bitmap?>(null) }
    var jpeg by remember { mutableStateOf<ByteArray?>(null) }
    var label by remember { mutableStateOf("") }
    var style by remember { mutableStateOf(Settings.str("vision_style", "sd_tags")) }
    var styles by remember { mutableStateOf(listOf("sd_tags" to "Danbooru / SD tags", "natural" to "Natural language", "anima" to "Anima / photoreal prose")) }
    var extra by remember { mutableStateOf(Settings.str("vision_extra")) }
    var out by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var note by remember { mutableStateOf<String?>(null) }
    var bad by remember { mutableStateOf(false) }
    val clip = LocalClipboardManager.current
    val scope = rememberCoroutineScope()

    fun setBytes(bytes: ByteArray, name: String) {
        val b = BitmapFactory.decodeByteArray(bytes, 0, bytes.size) ?: run { note = "That is not a picture."; bad = true; return }
        val k = minOf(1f, 1536f / maxOf(b.width, b.height))
        val small = if (k < 1f) Bitmap.createScaledBitmap(b, (b.width * k).toInt(), (b.height * k).toInt(), true) else b
        val os = ByteArrayOutputStream(); small.compress(Bitmap.CompressFormat.JPEG, 92, os)
        jpeg = os.toByteArray(); bmp = small; label = "$name · ${small.width}×${small.height}"; note = null
    }
    val pick = rememberFilePicker { files -> files.firstOrNull()?.let { setBytes(it.bytes, it.name) } }
    LaunchedEffect(Unit) {
        runCatching { Forge.get("/api/vision/styles") }.onSuccess { o ->
            o["styles"].objs().map { it["id"].s() to it["label"].s(it["id"].s()) }.takeIf { it.isNotEmpty() }?.let { styles = it }
        }
    }
    LaunchedEffect(Picks.vision) {
        val g = Picks.vision ?: return@LaunchedEffect
        Picks.vision = null
        runCatching { Forge.bytes("/api/file?path=${enc(g.relPath)}") }.onSuccess { setBytes(it, g.displayName) }.onFailure { note = Forge.friendly(it); bad = true }
    }
    Page(Screen.VISION, modifier) {
        Hint("Pick a picture (or long-press one in the Gallery ▸ To Vision). The Forge's vision LLM writes a generation prompt from it.")
        bmp?.let { Image(it.asImageBitmap(), null, Modifier.fillMaxWidth().heightIn(max = 320.dp).clip(RoundedCornerShape(10.dp)), contentScale = ContentScale.Fit) }
        if (label.isNotBlank()) Hint(label)
        Buttons {
            OutlinedButton(onClick = { pick(arrayOf("image/*")) }) { Text("📤 Pick a picture") }
            OutlinedButton(onClick = { bmp = null; jpeg = null; label = "" }, enabled = bmp != null) { Text("✖ Clear") }
        }
        Choice("Style", styles, style, { style = it; Settings.putStr("vision_style", it) })
        Field("Extra direction (optional)", extra, { extra = it; Settings.putStr("vision_extra", it) }, placeholder = "e.g. emphasize lighting, keep outfit tags…")
        Button(onClick = {
            val bytes = jpeg ?: return@Button
            busy = true; note = "Running the vision LLM…"; bad = false
            scope.launch {
                runCatching {
                    Forge.post("/api/vision/caption", "image_base64" to Base64.encodeToString(bytes, Base64.NO_WRAP), "mime" to "image/jpeg", "style" to style, "extra" to extra.trim(), "ensure_server" to true)
                }.onSuccess { out = it["prompt"].s(); note = "Done · ${it["model"].s()}" }.onFailure { note = Forge.friendly(it); bad = true }
                busy = false
            }
        }, enabled = jpeg != null && !busy, modifier = Modifier.fillMaxWidth()) { Text(if (busy) "Looking…" else "👁 Generate prompt from image") }
        StatusLine(note, bad)
        Field("Prompt", out, { out = it }, minLines = 6)
        Buttons {
            OutlinedButton(onClick = { clip.setText(AnnotatedString(out)) }, enabled = out.isNotBlank()) { Text("📋 Copy") }
            OutlinedButton(onClick = { QuickPrefill.pending = Recipe(out, "", "", null, null, null, null, null, emptyList()); onNavigate(Screen.QUICK) }, enabled = out.isNotBlank()) { Text("✨ To Quick Conjure") }
            OutlinedButton(onClick = {
                scope.launch {
                    runCatching {
                        val cur = Forge.get("/api/master-prompt")
                        Forge.put("/api/master-prompt", mapOf("text" to out, "negative" to cur["negative"].s(), "extra" to cur["extra"].s()))
                    }.onSuccess { note = "Saved as the The Mountain master prompt."; bad = false; onNavigate(Screen.MOUNTAIN) }.onFailure { note = Forge.friendly(it); bad = true }
                }
            }, enabled = out.isNotBlank()) { Text("🐍 To master prompt") }
            OutlinedButton(onClick = {
                scope.launch {
                    runCatching {
                        // ALL cards go back: the server saves exactly the list it is given.
                        val jobs = Forge.get("/api/jobs?round=0")["jobs"].objs()
                        if (jobs.isEmpty()) throw ForgeError("No job card found. Set Jobs to 1 or more on The Mountain.")
                        val clean = jobs.mapIndexed { i, j ->
                            val m = j.toMutableMap()
                            listOf("positive_stitched", "negative_stitched", "stitch_error").forEach { m.remove(it) }
                            if (i == 0) m["positive"] = kotlinx.serialization.json.JsonPrimitive(out)
                            JsonObject(m)
                        }
                        Forge.put("/api/jobs", mapOf("jobs" to clean, "round" to 0))
                    }.onSuccess { note = "Sent to job j01."; bad = false }.onFailure { note = Forge.friendly(it); bad = true }
                }
            }, enabled = out.isNotBlank()) { Text("🐍 To job j01") }
        }
    }
}
