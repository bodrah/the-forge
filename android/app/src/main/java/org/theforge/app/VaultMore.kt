package org.theforge.app

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject

/*
 * The Vault parts the phone was missing (same as the desktop Settings):
 * The Engine Room, The Word Forge, The Spawning Pool, download keys,
 * Decrees + the Record, and Users. Each one folds shut, so the Vault stays
 * short on a phone. Restarting the Forge or the engine is left out ON PURPOSE:
 * the web's restart does not check for queued work first.
 */

/** A card whose body opens and shuts when you tap its title. */
@Composable
fun Fold(title: String, subtitle: String = "", startOpen: Boolean = false, content: @Composable ColumnScope.() -> Unit) {
    var open by rememberSaveable(title) { mutableStateOf(startOpen) }
    OutlinedCard(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(horizontal = 14.dp, vertical = 10.dp)) {
            Row(Modifier.fillMaxWidth().clickable { open = !open }.padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(title, style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.secondary)
                    if (subtitle.isNotBlank() && !open) Hint(subtitle)
                }
                Text(if (open) "▾" else "▸", style = MaterialTheme.typography.titleLarge, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            if (open) {
                Spacer(Modifier.height(6.dp))
                Column(verticalArrangement = Arrangement.spacedBy(10.dp), content = content)
            }
        }
    }
}

@Composable
fun VaultExtras() {
    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        EngineRoom()
        WordForge()
        SpawningPool()
        DownloadKeys()
        Decrees()
        if (Session.role == "owner") UsersPanel()
    }
}

private fun fmtBytes(b: Double): String = when {
    b >= 1e9 -> "%.1f GB".format(b / 1e9)
    b >= 1e6 -> "%.1f MB".format(b / 1e6)
    b >= 1e3 -> "%.0f KB".format(b / 1e3)
    else -> "%.0f B".format(b)
}

private fun fmtTime(ts: Double): String =
    if (ts <= 0) "" else java.text.SimpleDateFormat("yyyy-MM-dd HH:mm", java.util.Locale.US).format(java.util.Date((ts * 1000).toLong()))

// ── The Engine Room ─────────────────────────────────────────────────────

@Composable
private fun EngineRoom() {
    val scope = rememberCoroutineScope()
    val clip = LocalClipboardManager.current
    val ask = remember { Ask() }
    var keys by remember { mutableStateOf<List<JsonObject>?>(null) }
    var keysNote by remember { mutableStateOf<String?>(null) }
    var keyName by remember { mutableStateOf("") }
    var newKey by remember { mutableStateOf("") }
    var qwen by remember { mutableStateOf("…") }
    var qwenUp by remember { mutableStateOf(false) }
    var qwenNote by remember { mutableStateOf<String?>(null) }
    var qwenBusy by remember { mutableStateOf(false) }
    var profile by remember { mutableStateOf("illustrious") }
    var pf by remember { mutableStateOf("") }
    var res by remember { mutableStateOf("") }

    suspend fun loadKeys() {
        runCatching { Forge.get("/api/keys") }.onSuccess { keys = it["keys"].objs(); keysNote = null }
            .onFailure { keys = emptyList(); keysNote = if ("allowed" in Forge.friendly(it)) "Only the owner can see keys." else Forge.friendly(it) }
    }
    suspend fun loadQwen() {
        runCatching { Forge.get("/api/health") }.onSuccess { h ->
            qwenUp = h["llm"].b()
            val loaded = h["llm_loaded"].strings()
            qwen = "Qwen: ${if (qwenUp) "up" else "down"}" + (if (loaded.isNotEmpty()) " · loaded: ${loaded.joinToString(", ")}" else "") +
                " · engine: ${if (h["comfy"].b()) "up" else "down"}"
        }.onFailure { qwen = "Status unknown: " + Forge.friendly(it) }
    }
    suspend fun loadRes() {
        runCatching { Forge.get("/api/resources") }.onSuccess { d ->
            res = d.entries.mapNotNull { (k, v) ->
                val n = v.sOrNull()?.toDoubleOrNull()
                if (n != null) "${k.replace('_', ' ')}: ${"%.1f".format(n).removeSuffix(".0")}" else null
            }.sorted().joinToString("\n")
        }.onFailure { res = Forge.friendly(it) }
    }

    Fold("⚙ The Engine Room", "Forge API keys · Qwen · preflight · resources") {
        LaunchedEffect(Unit) { loadKeys(); loadQwen(); loadRes() }
        // Forge API keys
        Text("🔑 Forge API keys", style = MaterialTheme.typography.titleSmall)
        Hint("A secret key lets a program send prompts to the Forge without a browser (header: Authorization: Bearer fk_…). It can only queue Quick Conjure work, read the queue and remove a waiting job. The full key shows ONCE.")
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(keyName, { keyName = it.take(60) }, label = { Text("Name") }, singleLine = true, modifier = Modifier.weight(1f))
            Button(onClick = {
                scope.launch {
                    runCatching { Forge.post("/api/keys", "name" to keyName.trim()) }
                        .onSuccess { newKey = it["key"].s(); keyName = ""; loadKeys() }.onFailure { keysNote = Forge.friendly(it) }
                }
            }) { Text("Make") }
        }
        if (newKey.isNotBlank()) {
            OutlinedCard(Modifier.fillMaxWidth()) {
                Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("Copy this key now. The Forge cannot show it again.", color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                    Text(newKey, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(onClick = { clip.setText(AnnotatedString(newKey)) }) { Text("📋 Copy") }
                        TextButton(onClick = { newKey = "" }) { Text("Done") }
                    }
                }
            }
        }
        StatusLine(keysNote, true)
        keys?.forEach { k ->
            val revoked = k["revoked"].b()
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(k["name"].s("key") + "  " + k["hint"].s(), maxLines = 1, overflow = TextOverflow.Ellipsis,
                        color = if (revoked) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface)
                    Hint(if (revoked) "revoked" else "active" + (k["last_used"].sOrNull()?.toDoubleOrNull()?.let { " · last used " + fmtTime(it) } ?: ""))
                }
                if (!revoked) TextButton(onClick = {
                    ask.show("Revoke key?", "Revoke \"${k["name"].s()}\"? A program that uses it stops working at once.", "Revoke", true) {
                        scope.launch { runCatching { Forge.post("/api/keys/${enc(k["id"].s())}/revoke") }; loadKeys() }
                    }
                }) { Text("Revoke", color = MaterialTheme.colorScheme.error) }
            }
        }
        HorizontalDivider()
        // Qwen
        Text("🧠 Qwen (the Forge's prompt writer)", style = MaterialTheme.typography.titleSmall)
        Text(qwen, style = MaterialTheme.typography.bodySmall, color = if (qwenUp) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
        fun llm(path: String, doing: String) {
            qwenBusy = true; qwenNote = doing
            scope.launch {
                runCatching { Forge.postLong(path, emptyMap()) }.onSuccess { o ->
                    qwenNote = (o["messages"].strings().ifEmpty { o["log"].strings() }).joinToString("\n").ifBlank { "Done." }
                }.onFailure { qwenNote = "Failed: " + Forge.friendly(it) }
                loadQwen(); qwenBusy = false
            }
        }
        Buttons {
            OutlinedButton(onClick = { llm("/api/llm/start", "Starting Qwen…") }, enabled = !qwenBusy) { Text("▶ Start") }
            OutlinedButton(onClick = { llm("/api/llm/stop", "Stopping Qwen…") }, enabled = !qwenBusy) { Text("⏹ Stop") }
            OutlinedButton(onClick = { llm("/api/llm/unload", "Unloading every prompt model…") }, enabled = !qwenBusy) { Text("🧹 Free VRAM") }
            OutlinedButton(onClick = { llm("/api/llm/resurrect", "Bringing Ollama back…") }, enabled = !qwenBusy) { Text("✨ Resurrect") }
            TextButton(onClick = { scope.launch { loadQwen() } }) { Text("↻ Refresh") }
        }
        StatusLine(qwenNote)
        HorizontalDivider()
        // Preflight
        Text("🩺 Preflight", style = MaterialTheme.typography.titleSmall)
        Hint("Are the files a model family needs on the Forge? Self-heal copies files that are already on disk, and can queue public downloads.")
        Choice("Model family", listOf("illustrious" to "Illustrious", "anima" to "Anima", "fluxkrea2" to "Flux Krea 2", "krea2" to "Krea 2"), profile, { profile = it })
        fun preflight(heal: Boolean) {
            pf = "Checking…"
            scope.launch {
                runCatching { Forge.postLong("/api/preflight", mapOf("profile" to profile, "checkpoint" to null, "self_heal" to heal)) }.onSuccess { d ->
                    pf = buildList {
                        add((if (d["ready"].b()) "✅ Ready" else "⚠ Not ready") + if (d["self_healed"].b()) " (self-healed)" else "")
                        d["heal_log"].strings().forEach { add("⚕ $it") }
                        d["ok_assets"].objs().forEach { add("✓ ${it["display_name"].s()}: ${it["comfy_name"].s()}") }
                        d["messages"].strings().forEach { add("· $it") }
                    }.joinToString("\n")
                }.onFailure { pf = "ERROR: " + Forge.friendly(it) }
            }
        }
        Buttons {
            OutlinedButton(onClick = { preflight(false) }) { Text("🔎 Check") }
            OutlinedButton(onClick = { preflight(true) }) { Text("⚕ Self-heal") }
        }
        if (pf.isNotBlank()) Text(pf, style = MaterialTheme.typography.bodySmall)
        HorizontalDivider()
        // Resources
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("📈 Resources", style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
            TextButton(onClick = { scope.launch { loadRes() } }) { Text("↻ Refresh") }
        }
        if (res.isNotBlank()) Text(res, style = MaterialTheme.typography.bodySmall)
        Hint("Restarting the Forge or the engine is not here on purpose: work may be queued, and the restart does not check first.")
    }
    AskDialog(ask)
}

// ── The Word Forge ──────────────────────────────────────────────────────

@Composable
private fun WordForge() {
    val scope = rememberCoroutineScope()
    val ask = remember { Ask() }
    var data by remember { mutableStateOf<JsonObject?>(null) }
    var kind by remember { mutableStateOf("still") }
    var sel by remember { mutableStateOf("") }
    var name by remember { mutableStateOf("") }
    var body by remember { mutableStateOf("") }
    var note by remember { mutableStateOf<String?>(null) }
    var bad by remember { mutableStateOf(false) }

    fun presets(): List<JsonObject> = data?.get(kind).obj()["presets"].objs()
    fun pick(id: String) {
        sel = id
        presets().firstOrNull { it["id"].s() == id }?.let { name = it["name"].s(); body = it["body"].s() }
    }
    suspend fun load(keep: String = sel) {
        runCatching { Forge.get("/api/prompts") }.onSuccess { o ->
            data = o
            val active = o[kind].obj()["active"].s()
            pick(keep.takeIf { k -> presets().any { it["id"].s() == k } } ?: active.ifBlank { presets().firstOrNull()?.get("id").s() })
        }.onFailure { note = Forge.friendly(it); bad = true }
    }
    fun act(done: String, block: suspend () -> JsonObject) = scope.launch {
        runCatching { block() }.onSuccess { o -> note = done; bad = false; load(o["id"].sOrNull() ?: sel) }.onFailure { note = Forge.friendly(it); bad = true }
    }

    Fold("✍ The Word Forge", "the system prompts the prompt writers are given") {
        LaunchedEffect(kind) { load("") }
        Hint("The instructions handed to the models that WRITE prompts. Pick one to use it, or edit and save it.")
        Choice("Kind", listOf("still" to "Scene writer (pictures)", "vision" to "Motion writer (videos)"), kind, { kind = it })
        val active = data?.get(kind).obj()["active"].s()
        Choice("Prompt", presets().map { it["id"].s() to (it["name"].s(it["id"].s()) + if (it["id"].s() == active) "  ✓ in use" else "") }, sel, { pick(it) })
        Field("Name", name, { name = it })
        Field("Body", body, { body = it }, minLines = 8)
        Buttons {
            Button(onClick = { act("In use from the next prompt it writes.") { Forge.post("/api/prompts/active", "kind" to kind, "id" to sel) } },
                enabled = sel.isNotBlank() && sel != active) { Text("Use this") }
            OutlinedButton(onClick = { act("Saved.") { Forge.post("/api/prompts/save", "kind" to kind, "id" to sel, "name" to name, "body" to body) } },
                enabled = sel.isNotBlank()) { Text("💾 Save") }
            OutlinedButton(onClick = { act("Copied.") { Forge.post("/api/prompts/duplicate", "kind" to kind, "id" to sel) } },
                enabled = sel.isNotBlank()) { Text("Duplicate") }
            TextButton(onClick = {
                ask.show("Delete this prompt?", "\"$name\" is deleted for good.", "Delete", true) {
                    act("Deleted.") { Forge.post("/api/prompts/delete", "kind" to kind, "id" to sel).also { sel = "" } }
                }
            }, enabled = sel.isNotBlank() && sel != active) { Text("Delete", color = MaterialTheme.colorScheme.error) }
        }
        StatusLine(note, bad)
    }
    AskDialog(ask)
}

// ── The Spawning Pool (recycle bin) ─────────────────────────────────────

@Composable
private fun SpawningPool() {
    val scope = rememberCoroutineScope()
    val ask = remember { Ask() }
    var items by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var stats by remember { mutableStateOf<JsonObject?>(null) }
    var days by remember { mutableStateOf("") }
    val ticked = remember { mutableStateMapOf<String, Boolean>() }
    var note by remember { mutableStateOf<String?>(null) }
    var bad by remember { mutableStateOf(false) }
    var shown by remember { mutableIntStateOf(50) }

    suspend fun load() {
        runCatching { Forge.get("/api/recycle") }.onSuccess { o ->
            items = o["items"].objs(); stats = o["stats"].obj()
            if (days.isBlank()) days = stats?.get("keep_days").s().substringBefore('.')
            ticked.keys.toList().forEach { id -> if (items.none { it["id"].s() == id }) ticked.remove(id) }
        }.onFailure { note = Forge.friendly(it); bad = true }
    }
    fun act(done: String, block: suspend () -> Unit) = scope.launch {
        runCatching { block() }.onSuccess { note = done; bad = false; ticked.clear(); load() }.onFailure { note = Forge.friendly(it); bad = true }
    }

    Fold("🌀 The Spawning Pool", "destroyed files wait here before they are gone for good") {
        LaunchedEffect(Unit) { load() }
        stats?.let { s ->
            Hint("${s["count"].i()} file(s) · ${fmtBytes(s["bytes"].d())} · kept ${s["keep_days"].i()} days" +
                if (s["expiring_soon"].i() > 0) " · ${s["expiring_soon"].i()} go soon" else "")
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            NumField("Keep days", days, { days = it }, 130)
            OutlinedButton(onClick = { act("Saved.") { Forge.post("/api/recycle/keep-days", "days" to (days.toIntOrNull() ?: 30)) } }) { Text("Save") }
        }
        Buttons {
            Button(onClick = { act("Restored ${ticked.size}.") { Forge.post("/api/recycle/restore", "ids" to ticked.keys.toList()) } },
                enabled = ticked.isNotEmpty()) { Text("↩ Restore (${ticked.size})") }
            OutlinedButton(onClick = {
                ask.show("Destroy for good?", "${ticked.size} file(s) are deleted for good. This cannot be undone.", "Destroy", true) {
                    act("Destroyed.") { Forge.post("/api/recycle/purge", "ids" to ticked.keys.toList()) }
                }
            }, enabled = ticked.isNotEmpty()) { Text("Destroy (${ticked.size})", color = MaterialTheme.colorScheme.error) }
            TextButton(onClick = {
                ask.show("Empty the Spawning Pool?", "Every file in it (${items.size}) is deleted for good. This cannot be undone.", "Empty it", true) {
                    act("Emptied.") { Forge.post("/api/recycle/empty") }
                }
            }, enabled = items.isNotEmpty()) { Text("Empty", color = MaterialTheme.colorScheme.error) }
        }
        StatusLine(note, bad)
        if (items.isEmpty()) Hint("The pool is empty.")
        items.take(shown).forEach { it ->
            val id = it["id"].s()
            Row(verticalAlignment = Alignment.CenterVertically) {
                Checkbox(checked = ticked[id] == true, onCheckedChange = { on -> if (on) ticked[id] = true else ticked.remove(id) })
                Column(Modifier.weight(1f)) {
                    Text(it["filename"].s(id), maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
                    // Only the folder it came from (the file name is already on the line above).
                    val from = it["original_path"].s().replace('\\', '/').substringBeforeLast('/').substringAfterLast('/')
                    Hint(listOf(fmtBytes(it["size"].d()), "${it["days_left"].i()} day(s) left", if (from.isNotBlank()) "from $from" else "")
                        .filter { s -> s.isNotBlank() }.joinToString(" · "))
                }
            }
        }
        if (items.size > shown) TextButton(onClick = { shown += 50 }) { Text("Show more (${items.size - shown} left)") }
    }
    AskDialog(ask)
}

// ── Download keys (CivitAI, HuggingFace) ────────────────────────────────

@Composable
private fun DownloadKeys() {
    val scope = rememberCoroutineScope()
    var state by remember { mutableStateOf<JsonObject?>(null) }
    var civ by remember { mutableStateOf("") }
    var hf by remember { mutableStateOf("") }
    var note by remember { mutableStateOf<String?>(null) }
    var bad by remember { mutableStateOf(false) }
    suspend fun load() { runCatching { Forge.get("/api/downloads/keys") }.onSuccess { state = it }.onFailure { note = Forge.friendly(it); bad = true } }
    Fold("🗝 Download keys", "CivitAI and HuggingFace, for the model downloader") {
        LaunchedEffect(Unit) { load() }
        state?.let { k ->
            Hint((if (k["civitai_set"].b()) "CivitAI ${k["civitai_hint"].s()} (${k["civitai_source"].s()})" else "CivitAI missing") + " · " +
                (if (k["hf_set"].b()) "HuggingFace ${k["hf_hint"].s()} (${k["hf_source"].s()})" else "HuggingFace missing"))
        }
        OutlinedTextField(civ, { civ = it }, label = { Text(if (state?.get("civitai_set").b()) "CivitAI key (saved — type to replace)" else "CivitAI key") },
            singleLine = true, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
        OutlinedTextField(hf, { hf = it }, label = { Text(if (state?.get("hf_set").b()) "HuggingFace token (saved — type to replace)" else "HuggingFace token") },
            singleLine = true, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
        Button(onClick = {
            scope.launch {
                val body = buildMap<String, Any?> {
                    if (civ.isNotBlank()) put("civitai_api_key", civ.trim())
                    if (hf.isNotBlank()) put("hf_token", hf.trim())
                }
                runCatching { Forge.put("/api/downloads/keys", body) }.onSuccess { civ = ""; hf = ""; note = "Saved."; bad = false; load() }
                    .onFailure { note = Forge.friendly(it); bad = true }
            }
        }, enabled = civ.isNotBlank() || hf.isNotBlank()) { Text("💾 Save keys") }
        StatusLine(note, bad)
    }
}

// ── Decrees + the Record ────────────────────────────────────────────────

@Composable
private fun Decrees() {
    val scope = rememberCoroutineScope()
    val ask = remember { Ask() }
    var bounce by remember { mutableStateOf<Boolean?>(null) }
    var events by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var shown by remember { mutableIntStateOf(15) }
    var note by remember { mutableStateOf<String?>(null) }
    suspend fun load() {
        runCatching { Forge.get("/api/settings/system") }.onSuccess { o ->
            bounce = o["fields"].objs().firstOrNull { it["key"].s() == "vram.gpu_reset.enabled" }?.get("value").s().lowercase() == "true"
        }
        runCatching { Forge.get("/api/events?limit=250") }.onSuccess { events = it["items"].objs() }.onFailure { note = Forge.friendly(it) }
    }
    Fold("⚖ Decrees and the Record", "house rules, and what the Forge did") {
        LaunchedEffect(Unit) { load() }
        bounce?.let { on ->
            CheckRow("⚡ Bounce the GPU driver after every video (clears the rainbow-picture state; costs a model reload)", on) { v ->
                scope.launch {
                    runCatching { Forge.put("/api/settings/system", mapOf("values" to mapOf("vram.gpu_reset.enabled" to if (v) "true" else "false"))) }
                        .onSuccess { bounce = v; note = null }.onFailure { note = Forge.friendly(it) }
                }
            }
        }
        Hint("The phone always asks before the queue runs while Hermes holds the GPU.")
        HorizontalDivider()
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("📜 The Record (${events.size})", style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
            TextButton(onClick = { scope.launch { load() } }) { Text("↻ Refresh") }
            TextButton(onClick = {
                ask.show("Clear the Record?", "Every entry is deleted.", "Clear", true) {
                    scope.launch { runCatching { Forge.post("/api/events/clear") }; load() }
                }
            }, enabled = events.isNotEmpty()) { Text("Clear", color = MaterialTheme.colorScheme.error) }
        }
        StatusLine(note, true)
        events.take(shown).forEach { e ->
            Column {
                Hint("${fmtTime(e["ts"].d())} · ${e["kind"].s()}" + (e["job"].sOrNull()?.takeIf { it.isNotBlank() }?.let { " · $it" } ?: ""))
                Text(e["message"].s(), style = MaterialTheme.typography.bodySmall, maxLines = 3, overflow = TextOverflow.Ellipsis)
            }
        }
        if (events.size > shown) TextButton(onClick = { shown += 40 }) { Text("Show more") }
    }
    AskDialog(ask)
}

// ── Users (owner only) ──────────────────────────────────────────────────

@Composable
private fun UsersPanel() {
    val scope = rememberCoroutineScope()
    val ask = remember { Ask() }
    val askPw = remember { AskText() }
    var users by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var features by remember { mutableStateOf<JsonObject?>(null) }
    var newName by remember { mutableStateOf("") }
    var newPw by remember { mutableStateOf("") }
    var note by remember { mutableStateOf<String?>(null) }
    var bad by remember { mutableStateOf(false) }
    suspend fun load() {
        runCatching { Forge.get("/api/people") }.onSuccess { users = it["users"].objs(); features = it["features"].obj() }.onFailure { note = Forge.friendly(it); bad = true }
    }
    fun act(done: String, block: suspend () -> Unit) = scope.launch {
        runCatching { block() }.onSuccess { note = done; bad = false; load() }.onFailure { note = Forge.friendly(it); bad = true }
    }
    Fold("👥 Users", "accounts, and which tabs each one may use") {
        LaunchedEffect(Unit) { load() }
        users.forEach { u ->
            val uid = u["id"].s(); val owner = u["role"].s() == "owner"; val off = u["disabled"].b()
            OutlinedCard(Modifier.fillMaxWidth()) {
                Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("${u["username"].s()} · ${u["role"].s()}" + if (off) " · disabled" else "", style = MaterialTheme.typography.bodyMedium,
                        color = if (off) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface)
                    if (!owner) {
                        val mine = u["features"].strings().toSet()
                        features?.entries?.forEach { (key, f) ->
                            CheckRow(f.obj()["label"].s(key), key in mine) { on ->
                                act("Saved.") { Forge.put("/api/people/${enc(uid)}", mapOf("features" to (if (on) mine + key else mine - key).toList())) }
                            }
                        }
                        Buttons {
                            TextButton(onClick = { act(if (off) "Enabled." else "Disabled.") { Forge.put("/api/people/${enc(uid)}", mapOf("disabled" to !off)) } }) {
                                Text(if (off) "Enable" else "Disable")
                            }
                            TextButton(onClick = {
                                askPw.show("New password for ${u["username"].s()}", "at least 8 characters") { pw ->
                                    if (pw.isNotBlank()) act("Password changed.") { Forge.put("/api/people/${enc(uid)}", mapOf("password" to pw)) }
                                }
                            }) { Text("Set password") }
                            TextButton(onClick = {
                                ask.show("Delete ${u["username"].s()}?", "The account is deleted. Their pictures stay.", "Delete", true) {
                                    act("Deleted.") { Forge.delete("/api/people/${enc(uid)}") }
                                }
                            }) { Text("Delete", color = MaterialTheme.colorScheme.error) }
                        }
                    }
                }
            }
        }
        Text("Add a user", style = MaterialTheme.typography.titleSmall)
        OutlinedTextField(newName, { newName = it }, label = { Text("Username") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(newPw, { newPw = it }, label = { Text("Password") }, singleLine = true, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
        Button(onClick = {
            act("Added ${newName.trim()}.") { Forge.post("/api/people", "username" to newName.trim(), "password" to newPw); newName = ""; newPw = "" }
        }, enabled = newName.isNotBlank() && newPw.isNotBlank()) { Text("➕ Add user") }
        StatusLine(note, bad)
    }
    AskDialog(ask)
    AskTextDialog(askPw)
}
