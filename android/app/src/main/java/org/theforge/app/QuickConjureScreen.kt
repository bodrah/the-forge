package org.theforge.app

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

private val qcJson = Json { ignoreUnknownKeys = true }

/**
 * Model families a box must NOT be given (the same table as the web page). Empty: every box runs everything.
 * Example entry: "box2" to setOf("krea2"). The rule only applies when there is more than one box.
 */
private val BOX_BLOCK: Map<String, Set<String>> = mapOf()

/**
 * One field of one tab ("" = the All boxes tab). Every tab has its own prompts, model, size, steps, CFG, seed,
 * count and LoRAs. The single set of fields that existed before the tabs belongs to the box you were last on.
 */
private fun fieldFor(view: String, name: String, def: String = ""): String {
    val own = Settings.str("qc_${name}_${view.ifBlank { "all" }}", "\u0000")
    if (own != "\u0000") return own
    return if (view == Settings.str("qc_instance")) Settings.str("qc_$name", def) else def
}

/** The same size presets the web page offers, plus "Custom". Blank = whatever the Forge has saved. */
private val PRESETS = listOf(
    "" to "Saved size",
    "1024x1024" to "1:1 · 1024×1024",
    "832x1216" to "2:3 · 832×1216",
    "1216x832" to "3:2 · 1216×832",
    "896x1152" to "3:4 · 896×1152",
    "1152x896" to "4:3 · 1152×896",
    "768x1344" to "9:16 · 768×1344",
    "1344x768" to "16:9 · 1344×768",
    "custom" to "Custom…",
)

/** "illustrious\\foo.safetensors" -> "foo": the part a person reads. */
private fun shortName(ref: String): String =
    ref.substringAfterLast('\\').substringAfterLast('/').substringBeforeLast('.')

/** A LoRA you picked: the file name the Forge loads it by, and how strongly. */
private data class PickedLora(val file: String, val weight: Float)

private fun encodeLoras(l: List<PickedLora>) = l.joinToString("|") { "${it.file}::${it.weight}" }

private fun decodeLoras(s: String): List<PickedLora> = s.split('|').mapNotNull {
    val parts = it.split("::")
    if (parts.size == 2 && parts[0].isNotBlank()) PickedLora(parts[0], parts[1].toFloatOrNull() ?: 1f) else null
}

/**
 * Quick Conjure: a prompt goes in, a job comes out on the queue.
 *
 * It has the same controls as the web page now: model, LoRAs, size, steps, CFG and seed. Your choices are kept
 * between launches, and the lists (models, LoRAs, boxes) are kept on the phone, so the form is filled in even
 * when the Forge cannot be reached.
 *
 * The whole form sits in one scrolling column with a maximum width. In landscape the column stays put and
 * centres rather than stretching a text box across a whole tablet, and the scroll means the keyboard can never
 * trap the Conjure button off-screen.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun QuickConjureScreen(modifier: Modifier = Modifier) {
    // The tab you are on: "" = All boxes (the shared line), otherwise one box. Each tab keeps its own fields.
    var view by rememberSaveable { mutableStateOf(Settings.str("qc_view", Settings.str("qc_instance"))) }
    var positive by rememberSaveable { mutableStateOf(fieldFor(view, "positive")) }
    var negative by rememberSaveable { mutableStateOf(fieldFor(view, "negative")) }
    var count by rememberSaveable { mutableIntStateOf(fieldFor(view, "count", "1").toIntOrNull() ?: 1) }
    var checkpoint by rememberSaveable { mutableStateOf(fieldFor(view, "checkpoint")) }
    var instanceId by rememberSaveable { mutableStateOf(if (view.isNotBlank()) view else Settings.str("qc_instance")) }
    var preset by rememberSaveable { mutableStateOf(fieldFor(view, "preset")) }
    var customW by rememberSaveable { mutableStateOf(fieldFor(view, "w", "832")) }
    var customH by rememberSaveable { mutableStateOf(fieldFor(view, "h", "1216")) }
    var steps by rememberSaveable { mutableStateOf(fieldFor(view, "steps")) }
    var cfg by rememberSaveable { mutableStateOf(fieldFor(view, "cfg")) }
    var seed by rememberSaveable { mutableStateOf(fieldFor(view, "seed")) }
    val picked = remember { mutableStateListOf<PickedLora>().apply { addAll(decodeLoras(fieldFor(view, "loras"))) } }
    var matched by remember { mutableStateOf<List<MatchedModel>>(emptyList()) }
    var matchedLoaded by remember { mutableStateOf(false) }

    var lists by remember { mutableStateOf<CheckpointList?>(null) }
    var boxes by remember { mutableStateOf<List<ForgeInstance>>(emptyList()) }
    var loraList by remember { mutableStateOf<LoraList?>(null) }
    var showLoras by remember { mutableStateOf(false) }
    var showCivitai by remember { mutableStateOf(false) }
    // How CivitAI is paid for the jobs from this screen. One choice for all tabs: a job can move to another box later.
    var pay by rememberSaveable { mutableStateOf(Settings.str("qc_civitai", "sfw")) }
    var loading by remember { mutableStateOf(true) }
    var sending by remember { mutableStateOf(false) }
    var message by remember { mutableStateOf<String?>(null) }
    var isError by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    /** Save every field under the tab `v`. */
    fun saveView(v: String) {
        val s = v.ifBlank { "all" }
        Settings.putStr("qc_positive_$s", positive)
        Settings.putStr("qc_negative_$s", negative)
        Settings.putStr("qc_count_$s", count.toString())
        Settings.putStr("qc_checkpoint_$s", checkpoint)
        Settings.putStr("qc_preset_$s", preset)
        Settings.putStr("qc_w_$s", customW)
        Settings.putStr("qc_h_$s", customH)
        Settings.putStr("qc_steps_$s", steps)
        Settings.putStr("qc_cfg_$s", cfg)
        Settings.putStr("qc_seed_$s", seed)
        Settings.putStr("qc_loras_$s", encodeLoras(picked.toList()))
    }

    /** Go to another tab: keep this tab's fields, then show the other tab's own. */
    fun switchView(v: String) {
        if (v == view) return
        saveView(view)
        positive = fieldFor(v, "positive")
        negative = fieldFor(v, "negative")
        count = fieldFor(v, "count", "1").toIntOrNull() ?: 1
        checkpoint = fieldFor(v, "checkpoint")
        preset = fieldFor(v, "preset")
        customW = fieldFor(v, "w", "832")
        customH = fieldFor(v, "h", "1216")
        steps = fieldFor(v, "steps")
        cfg = fieldFor(v, "cfg")
        seed = fieldFor(v, "seed")
        picked.clear()
        picked.addAll(decodeLoras(fieldFor(v, "loras")))
        view = v
        // A box tab pins to that box. "All boxes" asks the first box for the lists and sends to the shared line.
        instanceId = if (v.isNotBlank()) v else (boxes.firstOrNull()?.id ?: instanceId)
        message = null
    }

    // Keep the form between launches, the way the web page does (a moment after the last change).
    LaunchedEffect(view, positive, negative, count, checkpoint, instanceId, preset, customW, customH, steps, cfg, seed, picked.toList()) {
        delay(400)
        saveView(view)
        Settings.putStr("qc_view", view)
        Settings.putStr("qc_instance", instanceId)
    }

    // "All boxes" (the shared line) can only use models that every box has.
    val sharedLine = view.isBlank() && boxes.size > 1
    LaunchedEffect(sharedLine) {
        if (!sharedLine) return@LaunchedEffect
        ForgeCache.getBlob("qc_matched")?.let { raw ->
            runCatching {
                qcJson.decodeFromString<Map<String, Map<String, String>>>(raw)
                    .map { (k, v) -> MatchedModel(k, v) }
            }.getOrNull()?.let { matched = it; matchedLoaded = true }
        }
        try {
            val fresh = ForgeApi.matchedModels()
            matched = fresh
            matchedLoaded = true
            val asMap: Map<String, Map<String, String>> = fresh.associate { it.key to it.perBox }
            ForgeCache.putBlob("qc_matched", qcJson.encodeToString(asMap))
        } catch (_: Exception) { /* the saved list stays */ }
    }

    // The models this tab may offer: the box's own list (minus what the box refuses), or the models every box has.
    val modelNames: List<String> = remember(lists, matched, matchedLoaded, view, boxes.size) {
        val lead = boxes.firstOrNull { it.id == "local" }?.id ?: boxes.firstOrNull()?.id ?: "local"
        val base = when {
            sharedLine && matchedLoaded -> matched.map { it.perBox[lead] ?: it.key }
            else -> lists?.names.orEmpty()
        }
        val blocked = if (boxes.size > 1) BOX_BLOCK[view].orEmpty() else emptySet()
        if (blocked.isEmpty()) base else base.filter { n ->
            val fam = lists?.familyOf(n)
            fam == null || fam !in blocked
        }
    }
    // Keep the chosen model valid for this tab.
    LaunchedEffect(modelNames) {
        if (modelNames.isNotEmpty() && checkpoint !in modelNames) checkpoint = modelNames.first()
    }

    suspend fun loadLists() {
        // 1. What the phone already has, so the form is never empty.
        ForgeCache.getBlob("qc_ckpt_$instanceId")?.let {
            runCatching { qcJson.decodeFromString<CheckpointList>(it) }.getOrNull()?.let { c ->
                lists = c
                if (checkpoint.isBlank()) checkpoint = c.current
            }
        }
        // 2. The Forge's answer.
        try {
            boxes = ForgeApi.instances().filter { it.enabled }
            if (instanceId.isBlank()) instanceId = boxes.firstOrNull()?.id.orEmpty()
            val cps = ForgeApi.checkpoints(instanceId.ifBlank { null })
            lists = cps
            ForgeCache.putBlob("qc_ckpt_$instanceId", qcJson.encodeToString(CheckpointList.serializer(), cps))
            if (checkpoint.isBlank()) checkpoint = cps.current
            isError = false
            message = null
        } catch (e: Exception) {
            // With saved lists on screen a failed refresh is not worth an error.
            if (lists == null) {
                isError = true
                message = (e as? ForgeError)?.friendly ?: e.message ?: "Could not reach the Forge."
            }
        } finally {
            loading = false
        }
    }

    suspend fun loadLoras() {
        val profile = lists?.familyOf(checkpoint)
        val key = "qc_loras_${profile.orEmpty()}_$instanceId"
        ForgeCache.getBlob(key)?.let {
            runCatching { qcJson.decodeFromString<LoraList>(it) }.getOrNull()?.let { l -> loraList = l }
        }
        try {
            val fresh = ForgeApi.loras(profile, instanceId.ifBlank { null })
            loraList = fresh
            ForgeCache.putBlob(key, qcJson.encodeToString(LoraList.serializer(), fresh))
        } catch (_: Exception) { /* the saved list stays */ }
    }

    LaunchedEffect(Unit) { loadLists() }
    // Changing box changes which models exist, so reload just that list.
    LaunchedEffect(instanceId) { if (!loading) loadLists() }
    // The right LoRAs depend on the model's family.
    LaunchedEffect(checkpoint, lists?.arch?.size, instanceId) { loadLoras() }

    // A picture sent here from the Gallery: load its whole recipe.
    val pending = QuickPrefill.pending
    LaunchedEffect(pending) {
        val r = pending ?: return@LaunchedEffect
        positive = r.positive
        negative = r.negative
        seed = r.seed?.toString().orEmpty()
        r.steps?.let { steps = it.toString() }
        r.cfg?.let { cfg = it.toString() }
        if (r.width != null && r.height != null) {
            val wh = "${r.width}x${r.height}"
            if (PRESETS.any { it.first == wh }) preset = wh
            else { preset = "custom"; customW = r.width.toString(); customH = r.height.toString() }
        }
        val names = lists?.names.orEmpty()
        val target = r.checkpoint.replace('\\', '/').substringAfterLast('/')
        names.firstOrNull { it == r.checkpoint }?.let { checkpoint = it }
            ?: names.firstOrNull { it.replace('\\', '/').substringAfterLast('/') == target }?.let { checkpoint = it }
        picked.clear()
        r.loras.forEach { (n, w) ->
            val bare = shortName(n)
            val match = loraList?.items?.firstOrNull {
                it.filename == n || it.name == n || shortName(it.filename).equals(bare, ignoreCase = true)
            }
            if (match != null && picked.none { it.file == match.filename }) picked.add(PickedLora(match.filename, w))
        }
        message = "Loaded from the Gallery. Change anything you like, then add it to the queue."
        isError = false
        QuickPrefill.pending = null
    }

    Column(modifier.fillMaxSize()) {
        ForgeHeader(screen = Screen.QUICK)

        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.TopCenter) {
            Column(
                Modifier
                    .widthIn(max = 620.dp)
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState())
                    .padding(16.dp),
            ) {
                // One tab per box. "All boxes" sends to the shared line; a box tab sends to that box only.
                if (boxes.size > 1) {
                    Row(
                        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        FilterChip(
                            selected = view.isBlank(),
                            onClick = { switchView("") },
                            enabled = !sending,
                            label = { Text("All boxes") },
                        )
                        boxes.forEach { b ->
                            FilterChip(
                                selected = view == b.id,
                                onClick = { switchView(b.id) },
                                enabled = !sending,
                                label = { Text(b.name) },
                            )
                        }
                    }
                    if (view.isNotBlank()) {
                        Spacer(Modifier.height(4.dp))
                        Text(
                            "Working view: " + (boxes.firstOrNull { it.id == view }?.name ?: view),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.secondary,
                        )
                    }
                    Spacer(Modifier.height(12.dp))
                }

                OutlinedTextField(
                    value = positive,
                    onValueChange = { positive = it },
                    label = { Text("Prompt") },
                    minLines = 4,
                    modifier = Modifier.fillMaxWidth(),
                    enabled = !sending,
                )
                TransmuteRow(text = positive, kind = "image", enabled = !sending) { positive = it }
                Spacer(Modifier.height(4.dp))

                OutlinedTextField(
                    value = negative,
                    onValueChange = { negative = it },
                    label = { Text("Negative (optional)") },
                    minLines = 2,
                    modifier = Modifier.fillMaxWidth(),
                    enabled = !sending,
                )
                Spacer(Modifier.height(16.dp))

                PickerField(
                    label = "Model",
                    value = checkpoint.ifBlank { if (loading) "loading…" else "—" },
                    options = modelNames.map { it to it },
                    enabled = !sending && modelNames.isNotEmpty(),
                ) { checkpoint = it }
                // The CivitAI box takes models by link: no file is needed.
                if (boxes.any { it.id == instanceId && it.paid } && !sharedLine) {
                    TextButton(onClick = { showCivitai = true }, enabled = !sending, modifier = Modifier.align(Alignment.End)) {
                        Text("Add model")
                    }
                }
                if (boxes.any { it.paid }) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        modifier = Modifier.padding(top = 8.dp),
                    ) {
                        Text("CivitAI", style = MaterialTheme.typography.bodyMedium)
                        listOf("sfw" to "SFW", "nsfw" to "NSFW").forEach { (v, t) ->
                            FilterChip(
                                selected = pay == v,
                                onClick = { pay = v; Settings.putStr("qc_civitai", v) },
                                enabled = !sending,
                                label = { Text(t) },
                            )
                        }
                    }
                }
                if (sharedLine && matchedLoaded && modelNames.isEmpty()) {
                    Text(
                        "No model exists on every box. Pick one box tab to queue to that box.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.error,
                    )
                }

                // ── LoRAs ─────────────────────────────────────────────────
                Spacer(Modifier.height(16.dp))
                val maxLoras = loraList?.max ?: 2
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("LoRAs (${picked.size} of $maxLoras)", style = MaterialTheme.typography.bodyMedium,
                        modifier = Modifier.weight(1f))
                    TextButton(
                        onClick = { showLoras = true },
                        enabled = !sending && picked.size < maxLoras && loraList != null,
                    ) { Text("Add LoRA") }
                }
                picked.forEachIndexed { i, l ->
                    Card(Modifier.fillMaxWidth().padding(vertical = 3.dp)) {
                        Column(Modifier.padding(horizontal = 12.dp, vertical = 6.dp)) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(
                                    shortName(l.file),
                                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                                    style = MaterialTheme.typography.bodySmall,
                                    modifier = Modifier.weight(1f),
                                )
                                Text(
                                    "×" + (Math.round(l.weight * 100) / 100f),
                                    style = MaterialTheme.typography.labelMedium,
                                    color = MaterialTheme.colorScheme.secondary,
                                )
                                IconButton(onClick = { picked.removeAt(i) }, enabled = !sending) {
                                    Icon(Icons.Default.Close, contentDescription = "Remove", tint = MaterialTheme.colorScheme.error)
                                }
                            }
                            Slider(
                                value = l.weight,
                                onValueChange = { picked[i] = l.copy(weight = Math.round(it * 20) / 20f) },
                                valueRange = 0.1f..1.5f,
                                enabled = !sending,
                            )
                        }
                    }
                }

                // ── size, steps, CFG, seed ────────────────────────────────
                Spacer(Modifier.height(12.dp))
                PickerField(
                    label = "Size",
                    value = PRESETS.firstOrNull { it.first == preset }?.second ?: "Saved size",
                    options = PRESETS,
                    enabled = !sending,
                ) { preset = it }
                if (preset == "custom") {
                    Spacer(Modifier.height(8.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedTextField(
                            value = customW, onValueChange = { customW = it.filter(Char::isDigit) },
                            label = { Text("Width") }, singleLine = true,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                            modifier = Modifier.weight(1f), enabled = !sending,
                        )
                        OutlinedTextField(
                            value = customH, onValueChange = { customH = it.filter(Char::isDigit) },
                            label = { Text("Height") }, singleLine = true,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                            modifier = Modifier.weight(1f), enabled = !sending,
                        )
                    }
                }
                Spacer(Modifier.height(8.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(
                        value = steps, onValueChange = { steps = it.filter(Char::isDigit) },
                        label = { Text("Steps") },
                        placeholder = { Text(lists?.steps?.takeIf { it > 0 }?.toString() ?: "saved") },
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                        modifier = Modifier.weight(1f), enabled = !sending,
                    )
                    OutlinedTextField(
                        value = cfg, onValueChange = { cfg = it.filter { c -> c.isDigit() || c == '.' } },
                        label = { Text("CFG") },
                        placeholder = { Text(lists?.cfg?.takeIf { it > 0f }?.toString() ?: "saved") },
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                        modifier = Modifier.weight(1f), enabled = !sending,
                    )
                    OutlinedTextField(
                        value = seed, onValueChange = { seed = it.filter(Char::isDigit) },
                        label = { Text("Seed") }, placeholder = { Text("random") },
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                        modifier = Modifier.weight(1.3f), enabled = !sending,
                    )
                }

                Spacer(Modifier.height(20.dp))
                Text("How many: $count", style = MaterialTheme.typography.bodyMedium)
                Slider(
                    value = count.toFloat(),
                    onValueChange = { count = it.toInt().coerceIn(1, 16) },
                    valueRange = 1f..16f,
                    steps = 14,
                    enabled = !sending,
                )

                Spacer(Modifier.height(20.dp))
                fun sizeNow(): Pair<Int, Int>? = when (preset) {
                    "" -> null
                    "custom" -> {
                        val w = customW.toIntOrNull(); val h = customH.toIntOrNull()
                        if (w != null && h != null && w in 256..4096 && h in 256..4096) w to h else null
                    }
                    else -> preset.split('x').let { it[0].toInt() to it[1].toInt() }
                }
                fun loraNow() = picked.map { "${it.file}::${Math.round(it.weight * 100) / 100f}" }
                // Add to queue / ⚡ Rush (front of the line) / 🔒 To jail.
                fun send(front: Boolean, jail: Boolean) {
                    sending = true
                    message = null
                    val size = sizeNow()
                    scope.launch {
                        try {
                            val r = ForgeApi.quickGen(
                                positive = positive.trim(),
                                negative = negative.trim(),
                                checkpoint = checkpoint.ifBlank { null },
                                count = count,
                                steps = steps.toIntOrNull(),
                                cfg = cfg.toFloatOrNull(),
                                instance = instanceId.ifBlank { null },
                                width = size?.first,
                                height = size?.second,
                                seed = seed.trim().toLongOrNull(),
                                loraNames = loraNow(),
                                balance = sharedLine,
                                hold = !front && !jail,
                                front = front,
                                jail = jail,
                                civitai = pay,
                            )
                            // An older Forge ignores "front": move the new jobs up, in order.
                            val moveErr = if (front && !r["front"].b()) Forge.bringToFront(Forge.queuedIds(r)) else ""
                            isError = moveErr.isNotBlank()
                            message = when {
                                jail -> "Put in jail. It runs when the jail opens or you release it."
                                front && moveErr.isBlank() -> "⚡ At the front of the line."
                                front -> "Queued, but could not move it to the front: $moveErr"
                                else -> "Added. Write another, or press Run queue."
                            }
                        } catch (e: Exception) {
                            isError = true
                            message = (e as? ForgeError)?.friendly ?: e.message ?: "Could not send it."
                        } finally {
                            sending = false
                        }
                    }
                }
                QueueActions(
                    enabled = !sending,
                    canAdd = positive.isNotBlank(),
                    addLabel = if (sending) "Adding…" else "Add to queue",
                    onAdd = { send(front = false, jail = false) },
                )
                Spacer(Modifier.height(8.dp))
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Button(onClick = { send(front = true, jail = false) }, enabled = !sending && positive.isNotBlank(),
                        modifier = Modifier.weight(1f).height(46.dp)) { Text("⚡ Rush") }
                    OutlinedButton(onClick = { send(front = false, jail = true) }, enabled = !sending && positive.isNotBlank(),
                        modifier = Modifier.weight(1f).height(46.dp)) { Text("🔒 To jail") }
                }
                Spacer(Modifier.height(12.dp))
                ImportButtons(page = {
                    val size = sizeNow()
                    mapOf(
                        "checkpoint" to checkpoint.ifBlank { null }, "negative" to negative.trim(),
                        "width" to size?.first, "height" to size?.second, "steps" to steps.toIntOrNull(),
                        "cfg" to cfg.toFloatOrNull(), "count" to count, "loras" to loraNow().ifEmpty { null },
                        "box" to if (sharedLine) null else instanceId.ifBlank { null }, "civitai" to pay,
                    )
                })

                message?.let {
                    Spacer(Modifier.height(16.dp))
                    Card(
                        colors = CardDefaults.cardColors(
                            containerColor = if (isError)
                                MaterialTheme.colorScheme.error.copy(alpha = 0.15f)
                            else
                                MaterialTheme.colorScheme.secondary.copy(alpha = 0.15f)
                        ),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text(
                            it,
                            Modifier.padding(16.dp),
                            color = if (isError) MaterialTheme.colorScheme.error
                            else MaterialTheme.colorScheme.secondary,
                        )
                    }
                }

                Spacer(Modifier.height(32.dp))
            }
        }
    }

    if (showLoras) {
        LoraDialog(
            all = loraList?.items.orEmpty(),
            taken = picked.map { it.file }.toSet(),
            onPick = { c ->
                if (picked.size < (loraList?.max ?: 2)) picked.add(PickedLora(c.filename, 1.0f))
                showLoras = false
            },
            onClose = { showLoras = false },
        )
    }
    if (showCivitai) {
        CivitaiModelsDialog(
            onChanged = { scope.launch { loadLists(); loadLoras() } },
            onClose = { showCivitai = false },
        )
    }
}

/** Search the LoRAs the box can load. The ones that do not fit the chosen model are marked, not hidden. */
@Composable
private fun LoraDialog(
    all: List<LoraChoice>,
    taken: Set<String>,
    onPick: (LoraChoice) -> Unit,
    onClose: () -> Unit,
) {
    var q by remember { mutableStateOf("") }
    val shown = remember(all, q, taken) {
        val t = q.lowercase().split(' ').filter { it.isNotBlank() }
        all.filter { it.filename !in taken && (t.isEmpty() || t.all { w -> it.filename.lowercase().contains(w) }) }
            .sortedWith(compareBy({ !it.compatible }, { shortName(it.filename).lowercase() }))
    }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("Add a LoRA") },
        text = {
            Column {
                OutlinedTextField(
                    value = q, onValueChange = { q = it }, singleLine = true,
                    placeholder = { Text("Search") }, modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(8.dp))
                LazyColumn(Modifier.heightIn(max = 380.dp)) {
                    items(shown.take(200), key = { it.filename }) { c ->
                        TextButton(onClick = { onPick(c) }, modifier = Modifier.fillMaxWidth()) {
                            Column(Modifier.fillMaxWidth()) {
                                Text(
                                    shortName(c.filename),
                                    maxLines = 2, overflow = TextOverflow.Ellipsis,
                                    color = if (c.compatible) MaterialTheme.colorScheme.onSurface
                                            else MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                                if (!c.compatible) {
                                    Text(
                                        "may not fit this model",
                                        style = MaterialTheme.typography.labelSmall,
                                        color = MaterialTheme.colorScheme.error,
                                    )
                                }
                            }
                        }
                    }
                    if (shown.size > 200) {
                        item { Text("…type to narrow the list (${shown.size} match)", style = MaterialTheme.typography.bodySmall) }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onClose) { Text("Close") } },
    )
}

/** Models on CivitAI, added with a link: no download. Only for the CivitAI box. */
@Composable
private fun CivitaiModelsDialog(onChanged: () -> Unit, onClose: () -> Unit) {
    var link by remember { mutableStateOf("") }
    var rows by remember { mutableStateOf<List<CivitaiModel>>(emptyList()) }
    var error by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val pages = LocalUriHandler.current

    fun run(work: suspend () -> Unit) {
        if (busy) return
        busy = true
        error = null
        scope.launch {
            try { work() }
            catch (e: CancellationException) { throw e }
            catch (e: Exception) { error = (e as? ForgeError)?.friendly ?: e.message }
            finally { busy = false }
        }
    }
    fun add() {
        if (link.isBlank()) return
        run {
            val (now, old) = ForgeApi.addCivitaiModel(link.trim())
            rows = now
            link = ""
            if (old != null) error = "Already in the list: $old"
            onChanged()
        }
    }
    LaunchedEffect(Unit) { run { rows = ForgeApi.civitaiModels() } }

    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("CivitAI models") },
        text = {
            Column {
                OutlinedTextField(
                    value = link, onValueChange = { link = it }, singleLine = true, enabled = !busy,
                    placeholder = { Text("https://civitai.com/models/…", maxLines = 1) },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Done),
                    keyboardActions = KeyboardActions(onDone = { defaultKeyboardAction(ImeAction.Done); add() }),
                    modifier = Modifier.fillMaxWidth(),
                )
                error?.let {
                    Spacer(Modifier.height(8.dp))
                    Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                }
                Spacer(Modifier.height(8.dp))
                LazyColumn(Modifier.heightIn(max = 380.dp)) {
                    items(rows, key = { it.kind + "/" + it.name }) { m ->
                        Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                            Column(
                                Modifier.weight(1f).clickable(enabled = m.page.startsWith("https://civitai.com/")) {
                                    runCatching { pages.openUri(m.page) }
                                },
                            ) {
                                Text(m.title, maxLines = 2, overflow = TextOverflow.Ellipsis)
                                Text(
                                    (listOf(if (m.kind == "loras") "LoRA" else "Model") + m.words.joinToString(", "))
                                        .filter { it.isNotBlank() }.joinToString(" · "),
                                    maxLines = 2, overflow = TextOverflow.Ellipsis,
                                    style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            }
                            IconButton(
                                onClick = { run { rows = ForgeApi.removeCivitaiModel(m); onChanged() } },
                                enabled = !busy,
                            ) { Icon(Icons.Default.Close, contentDescription = "Remove", tint = MaterialTheme.colorScheme.error) }
                        }
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = { add() }, enabled = !busy && link.isNotBlank()) { Text("Add") }
        },
        dismissButton = { TextButton(onClick = onClose) { Text("Close") } },
    )
}

/** A label plus a dropdown, sized so long model names never push the layout wide. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun PickerField(
    label: String,
    value: String,
    options: List<Pair<String, String>>,
    enabled: Boolean,
    onPick: (String) -> Unit,
) {
    var open by remember { mutableStateOf(false) }

    ExposedDropdownMenuBox(
        expanded = open && enabled,
        onExpandedChange = { if (enabled) open = !open },
    ) {
        OutlinedTextField(
            value = value,
            onValueChange = {},
            readOnly = true,
            enabled = enabled,
            label = { Text(label) },
            maxLines = 1,
            trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(expanded = open) },
            modifier = Modifier
                .menuAnchor(MenuAnchorType.PrimaryNotEditable)
                .fillMaxWidth(),
        )
        ExposedDropdownMenu(expanded = open && enabled, onDismissRequest = { open = false }) {
            options.forEach { (id, name) ->
                DropdownMenuItem(
                    text = { Text(name, maxLines = 2, overflow = TextOverflow.Ellipsis) },
                    onClick = { onPick(id); open = false },
                )
            }
        }
    }
}
