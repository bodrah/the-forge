package org.theforge.app

import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

private const val DEFAULT_NEG = "loli, child, young, childlike, teenage, young girl, young boy, underage, minor, shota, aged down, lolita, teen"

/**
 * The Mountain (same as the web / desktop): a locked master prompt → Qwen transmutes it into one scene per
 * job card (per round tab) → the run renders jobs × images. Everything happens on the Forge; the phone only
 * collects the settings and presses buttons.
 */
@Composable
fun MountainScreen(modifier: Modifier = Modifier) {
    val ms = remember { ModelState("sm") }
    fun f(k: String, d: String = "") = Settings.str("sm_$k", d)
    var family by remember { mutableStateOf(f("family")) }
    var families by remember { mutableStateOf<List<Pair<String, String>>>(emptyList()) }
    var runId by remember { mutableStateOf("") }
    var batchName by remember { mutableStateOf(f("batch")) }
    var startRound by remember { mutableStateOf("0") }
    var rounds by remember { mutableStateOf(f("rounds", "1")) }
    var dry by remember { mutableStateOf(false) }
    var jobs by remember { mutableStateOf(f("jobs", "10")) }
    var images by remember { mutableStateOf(f("images", "4")) }
    var multi by remember { mutableStateOf(f("multi") == "1") }
    var size by remember { mutableStateOf(f("size", "832x1216")) }
    var steps by remember { mutableStateOf(f("steps", "30")) }
    var cfg by remember { mutableStateOf(f("cfg", "4")) }
    var balance by remember { mutableStateOf(f("balance") == "1") }
    var rating by remember { mutableStateOf("sfw") }
    var outfit by remember { mutableStateOf("25") }
    var guidance by remember { mutableStateOf<JsonObject>(JsonObject(emptyMap())) }
    var master by remember { mutableStateOf("") }
    var extra by remember { mutableStateOf("") }
    var about by remember { mutableStateOf("") }
    var tags by remember { mutableStateOf("") }
    var negative by remember { mutableStateOf("") }
    var round by remember { mutableIntStateOf(0) }
    var cards by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    val pos = remember { mutableStateMapOf<Int, String>() }
    val neg = remember { mutableStateMapOf<Int, String>() }
    var cardsNote by remember { mutableStateOf("") }
    var txBusy by remember { mutableStateOf(false) }
    var txNote by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var loaded by remember { mutableStateOf(false) }
    var note by remember { mutableStateOf<String?>(null) }
    var bad by remember { mutableStateOf(false) }
    val ask = remember { Ask() }
    val scope = rememberCoroutineScope()

    fun save() {
        listOf("family" to family, "batch" to batchName, "rounds" to rounds, "jobs" to jobs, "images" to images,
            "multi" to if (multi) "1" else "0", "size" to size, "steps" to steps, "cfg" to cfg, "balance" to if (balance) "1" else "0")
            .forEach { (k, v) -> Settings.putStr("sm_$k", v) }
    }
    fun profile(): String? = family.ifBlank { null } ?: ms.profile()
    fun nRounds() = (rounds.toIntOrNull() ?: 1).coerceIn(1, 50)
    fun nJobs() = (jobs.toIntOrNull() ?: 10).coerceIn(1, 64)
    fun perJob() = (images.toIntOrNull() ?: 4).let { if (multi) it.coerceIn(1, 10) else it.coerceIn(1, 32) }
    fun negValue() = negative.trim().ifBlank { DEFAULT_NEG }

    suspend fun loadCards() {
        runCatching { Forge.get("/api/jobs?count=${nJobs()}&round=$round") }.onSuccess { o ->
            cards = o["jobs"].objs(); pos.clear(); neg.clear()
            cards.forEachIndexed { i, j -> pos[i] = j["positive"].sOrNull() ?: j["positive_stitched"].s(); neg[i] = j["negative"].sOrNull() ?: j["negative_stitched"].s() }
            cardsNote = "${cards.size} cards" + (if (nRounds() > 1) " · round ${round + 1}" else "") +
                if (round > 0) (if (o["tab_exists"].sOrNull() != "false") " · transmuted ✓" else " · not transmuted yet (shows round 1)") else ""
        }
    }
    suspend fun saveCards(): Boolean {
        if (cards.isEmpty()) return true
        val list = cards.mapIndexed { i, j ->
            val m = j.toMutableMap()
            listOf("positive_stitched", "negative_stitched", "stitch_error").forEach { m.remove(it) }
            m["positive"] = JsonPrimitive(pos[i].orEmpty()); m["negative"] = JsonPrimitive(neg[i].orEmpty())
            JsonObject(m)
        }
        return runCatching { Forge.put("/api/jobs", mapOf("jobs" to list, "round" to round)) }.isSuccess
    }
    suspend fun saveGuidance(): Boolean {
        val m = guidance.toMutableMap()
        m["rating"] = JsonPrimitive(rating)
        m["default_outfit_pct"] = JsonPrimitive((outfit.toIntOrNull() ?: 25).coerceIn(0, 100))
        if ("selected_categories" !in m) m["selected_categories"] = toJson(emptyList<String>())
        if ("selected_subcategories" !in m) m["selected_subcategories"] = toJson(emptyMap<String, Any>())
        if ("force_nsfw_level" !in m) m["force_nsfw_level"] = JsonPrimitive(true)
        return runCatching { Forge.put("/api/scene-guidance", m) }.onSuccess { guidance = JsonObject(m) }.isSuccess
    }
    suspend fun watchTransmute(total: Int) {
        txBusy = true
        while (true) {
            delay(2500)
            val s = runCatching { Forge.get("/api/rounds/evolve-all/status") }.getOrNull() ?: continue
            val t = if (total > 0) total else s["total"].i(1)
            if (s["running"].b()) { txNote = "⏳ round ${minOf(s["current"].i() + 1, t)}/$t… ${s["elapsed"].i()}s"; continue }
            txNote = s["error"].sOrNull()?.let { "✗ " + it.take(80) } ?: "✓ $t round tab(s) ready"
            break
        }
        txBusy = false; loadCards()
    }

    LaunchedEffect(Unit) {
        runCatching { Forge.get("/api/master-prompt") }.onSuccess { o ->
            master = o["text"].s(); extra = o["extra"].s(); negative = o["negative"].s().ifBlank { DEFAULT_NEG }
        }.onFailure { note = Forge.friendly(it); bad = true }
        val gotAbout = runCatching { Forge.get("/api/evolve-about") }.onSuccess { about = it["about"].s() }.isSuccess
        val gotTags = runCatching { Forge.get("/api/required-tags") }.onSuccess { tags = it["tags"].s() }.isSuccess
        delay(1200)          // let the loaded values settle before edits start saving
        loaded = gotAbout && gotTags
        runCatching { Forge.get("/api/scene-guidance") }.onSuccess { o ->
            guidance = o["state"].obj(); rating = guidance["rating"].s("sfw").lowercase()
            guidance["default_outfit_pct"].sOrNull()?.let { outfit = it.substringBefore('.') }
        }
        runCatching { Forge.get("/api/profiles") }.onSuccess { o ->
            families = o["image"].objs().map { it["id"].s() to (it["label"].s(it["name"].s(it["id"].s())) + if (it["available"].sOrNull() == "false") " (not enough VRAM)" else "") }
        }
        loadCards()
        runCatching { Forge.get("/api/rounds/evolve-all/status") }.onSuccess { if (it["running"].b()) watchTransmute(it["total"].i()) }
    }
    // Auto-save ONLY after the saved values arrived and you changed them: saving the empty start value would
    // wipe what is on the Forge.
    LaunchedEffect(about) { delay(900); if (loaded) runCatching { Forge.put("/api/evolve-about", mapOf("about" to about)) } }
    LaunchedEffect(tags) { delay(900); if (loaded) runCatching { Forge.put("/api/required-tags", mapOf("tags" to tags)) } }

    Page(Screen.MOUNTAIN, modifier) {
        PromptStylePicker("still")
        Section("Model") {
            ModelPicker(ms, onModel = { p -> cfg = cfgForFamily(family.ifBlank { null } ?: p).toString(); save() })
            Choice("Image profile", listOf("" to "auto (from the model)") + families, family, { family = it; cfg = cfgForFamily(profile()).toString(); save() })
            Buttons {
                OutlinedButton(onClick = {
                    scope.launch {
                        runCatching { Forge.put("/api/generation", mapOf("checkpoint" to ms.model, "image_profile" to profile(), "persist" to true)) }
                            .onSuccess { note = "Saved default · ${profile()} → ${shortModel(ms.model)}"; bad = false }.onFailure { note = Forge.friendly(it); bad = true }
                    }
                }, enabled = ms.model.isNotBlank()) { Text("💾 Save as default") }
                CheckRow("⚖ Load balance", balance) { balance = it; save() }
            }
        }
        Section("Batch") {
            NumGrid(listOf(
                Num("Jobs", jobs, { jobs = it; save(); scope.launch { loadCards() } }),
                Num("Images / job", images, { images = it; save() }),
                Num("# Rounds", rounds, { rounds = it; save(); if (round >= nRounds()) round = 0 }),
                Num("Start round", startRound, { startRound = it }),
                Num("Steps", steps, { steps = it; save() }),
                Num("CFG", cfg, { cfg = it; save() }),
            ))
            CheckRow("Multi-gen (≤10 per prompt, one pass per job)", multi) { multi = it; save() }
            Choice("Size", IMG_SIZES, size, { size = it; save() })
            Field("Batch name (optional)", batchName, { batchName = it; save() }, placeholder = "e.g. Lucy → Lucy_action-01.webp")
            Field("Run id (optional)", runId, { runId = it }, placeholder = "auto")
            CheckRow("Dry-run", dry) { dry = it }
            Hint("= ${nJobs() * perJob()} images / round" + if (nRounds() > 1) " · ${nJobs() * perJob() * nRounds()} in all" else "")
            Choice("Rating", listOf("sfw" to "SFW", "nsfw" to "NSFW", "both" to "Both"), rating, { rating = it; scope.launch { saveGuidance() } })
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Box(Modifier.weight(1f)) { NumGrid(listOf(Num("Keep my Master outfit on (% of jobs)", outfit, { outfit = it })), perRow = 1) }
                OutlinedButton(onClick = { scope.launch { if (saveGuidance()) { note = "Saved: $outfit% of jobs keep the Master outfit."; bad = false } } }) { Text("Save") }
            }
        }
        Section("Master prompt (locked — Qwen never edits this)") {
            Field("Master prompt", master, { master = it }, minLines = 5)
            Field("Extra direction (Transmute only)", extra, { extra = it })
            Field("About her (personality and vibe; saves by itself)", about, { about = it }, minLines = 2)
            Field("Required tags (always added at the end; saves by itself)", tags, { tags = it })
            Field("Negative (applied to all jobs)", negative, { negative = it }, minLines = 2)
            OutlinedButton(onClick = {
                if (negative.isBlank()) negative = DEFAULT_NEG
                scope.launch {
                    runCatching { Forge.put("/api/master-prompt", mapOf("text" to master, "negative" to negValue(), "extra" to extra.trim())) }
                        .onSuccess { note = "Master saved."; bad = false }.onFailure { note = Forge.friendly(it); bad = true }
                }
            }) { Text("💾 Save master") }
        }
        Section("⚗ Transmute") {
            Hint(if (nRounds() > 1) "Qwen writes every round tab in one chained pass." else "Qwen writes one scene per job card from the master.")
            Button(onClick = {
                txBusy = true
                scope.launch {
                    if (nRounds() < 2) {
                        saveGuidance()
                        txNote = "Working… Qwen is writing ${nJobs()} job card(s)."
                        runCatching {
                            Forge.postLong("/api/evolve", mapOf("master_prompt" to master.ifBlank { null }, "master_negative" to negValue(),
                                "jobs_count" to nJobs(), "extra" to extra.trim(), "round" to round))
                        }.onSuccess { txNote = "Done. The master is unchanged."; loadCards() }.onFailure { txNote = "Failed: " + Forge.friendly(it) }
                        txBusy = false
                    } else {
                        runCatching {
                            Forge.postMap("/api/rounds/evolve-all", mapOf("rounds" to nRounds(), "jobs_count" to nJobs(),
                                "master_prompt" to master.ifBlank { null }, "master_negative" to negValue(), "extra" to extra.trim()))
                        }.onSuccess { txNote = "⏳ transmuting…"; watchTransmute(nRounds()) }.onFailure { txNote = "✗ " + Forge.friendly(it); txBusy = false }
                    }
                }
            }, enabled = !txBusy, modifier = Modifier.fillMaxWidth()) {
                Text(if (txBusy) "Transmuting…" else if (nRounds() > 1) "⚗ Transmute all ${nRounds()} rounds" else "⚗ Transmute scenes")
            }
            StatusLine(txNote)
        }
        QueueActions(
            enabled = !busy,
            canAdd = true,
            addLabel = if (busy) "Adding…" else "Add ${nJobs()}×${perJob()}" + (if (nRounds() > 1) " ×${nRounds()}" else "") + " to queue",
            onAdd = {
                busy = true; note = null
                scope.launch {
                    val notes = mutableListOf<String>()
                    if (!saveCards()) notes += "prompt edits not saved"
                    val (w, h) = size.split("x").map { it.toInt() }
                    if (!dry) runCatching { Forge.postLong("/api/preflight", mapOf("profile" to (profile() ?: "illustrious"), "checkpoint" to ms.model.ifBlank { null }, "self_heal" to true)) }
                        .onSuccess { pf -> if (pf["ready"].sOrNull() == "false") notes += "Missing files: " + pf["messages"].strings().joinToString("; ") }
                    saveGuidance()
                    runCatching {
                        Forge.postLong("/api/run-round?background=true", mapOf(
                            "instance" to ms.box.ifBlank { null }, "balance" to balance, "hold" to true,
                            "round" to (startRound.toIntOrNull() ?: 0), "rounds" to nRounds(), "run_id" to runId.trim().ifBlank { null },
                            "dry_run" to dry, "evolve_between" to true, "image_profile" to profile(), "checkpoint" to ms.model.ifBlank { null },
                            "batch_name" to batchName.trim().ifBlank { null }, "extra_lora_names" to ms.loraNames(),
                            "jobs_per_round" to nJobs(), "images_per_job" to perJob(), "multi_gen" to multi,
                            "width" to w, "height" to h, "steps" to (steps.toIntOrNull() ?: 30), "cfg" to (cfg.toFloatOrNull() ?: 4f),
                            "persist_settings" to true, "face_redraw" to false,
                        ))
                    }.onSuccess { o ->
                        note = "Added as ${o["job_id"].s("?")} · ${o["total_images"].s("?")} images." +
                            (if (o["position"].i() > 0) " ${o["position"].i()} job(s) ahead." else "") +
                            (if (notes.isNotEmpty()) "\n" + notes.joinToString("\n") else "")
                        bad = notes.isNotEmpty()
                    }.onFailure { note = Forge.friendly(it); bad = true }
                    busy = false
                }
            },
        )
        OutlinedButton(onClick = {
            ask.show("⚖ Rebalance the line?", "Every WAITING job is unpinned from its box and put on the shared lane, so whichever box frees up first takes it. The running job is left alone. Video jobs stay pinned.", "Rebalance") {
                scope.launch {
                    runCatching { Forge.postLong("/api/video/queue/rebalance", emptyMap()) }
                        .onSuccess { note = "${it["count"].i()} job(s) now on the shared line."; bad = false }.onFailure { note = Forge.friendly(it); bad = true }
                }
            }
        }) { Text("⚖ Rebalance") }
        StatusLine(note, bad)
        Section("Jobs — full AI prompts (editable)") {
            if (nRounds() > 1) Buttons {
                (0 until nRounds()).forEach { i ->
                    FilterChip(selected = i == round, onClick = { round = i; scope.launch { loadCards() } }, label = { Text("${i + 1}") })
                }
            }
            Hint(cardsNote)
            Buttons {
                TextButton(onClick = { scope.launch { loadCards() } }) { Text("↻ Refresh prompts") }
                TextButton(onClick = { scope.launch { note = if (saveCards()) "Saved prompt edits for ${cards.size} job(s)." else "Saving the edits failed."; bad = note?.startsWith("Saving") == true; loadCards() } }) { Text("💾 Save prompt edits") }
            }
            cards.forEachIndexed { i, j ->
                val mut = j["mutable"].obj()
                OutlinedCard(Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(j["id"].s("j%02d".format(i + 1)), style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.primary)
                            Spacer(Modifier.width(8.dp))
                            Hint("seed ${j["seed_base"].s("?")} · ${mut["nsfw_level"].s("sfw").uppercase()}")
                        }
                        Hint("${mut["action"].s(mut["pose"].s("—"))} · ${mut["outfit"].s()} @ ${mut["setting"].s()}")
                        j["stitch_error"].sOrNull()?.let { StatusLine("stitch: $it", true) }
                        Field("Positive", pos[i].orEmpty(), { pos[i] = it }, minLines = 3, maxLines = 6)
                        Field("Negative", neg[i].orEmpty(), { neg[i] = it }, minLines = 1)
                    }
                }
            }
        }
    }
    AskDialog(ask)
}
