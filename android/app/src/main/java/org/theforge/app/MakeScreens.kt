package org.theforge.app

import android.graphics.BitmapFactory
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlin.math.roundToInt
import kotlin.math.sqrt

val IMG_SIZES = listOf(
    "1024x1024" to "1:1 · 1024×1024", "832x1216" to "2:3 · 832×1216", "1216x832" to "3:2 · 1216×832",
    "896x1152" to "3:4 · 896×1152", "1152x896" to "4:3 · 1152×896", "768x1344" to "9:16 · 768×1344",
    "1344x768" to "16:9 · 1344×768",
)

/** /api/edit/upload answer → gallery-style rows. */
fun uploadedItems(o: JsonObject): List<GalleryItem> = o["items"].objs().map {
    val rel = it["rel_path"].s(it["path"].s())
    GalleryItem(id = rel, relPath = rel, absPath = it["path"].s(), displayName = it["display_name"].s(rel.substringAfterLast('/')),
        bucket = "import", instance = "local", runId = "")
}

fun snap64(v: Double): Int = ((v / 64.0).roundToInt() * 64).coerceIn(256, 4096)

// ── 🖼 Img2Img: start from a picture, your prompt reshapes it ───────────

@Composable
fun Img2ImgScreen(modifier: Modifier = Modifier) {
    val ms = remember { ModelState("i2i") }
    var prompt by remember { mutableStateOf(Settings.str("i2i_prompt")) }
    var negative by remember { mutableStateOf(Settings.str("i2i_negative")) }
    var denoise by remember { mutableStateOf(Settings.str("i2i_denoise", "0.6")) }
    var count by remember { mutableStateOf(Settings.str("i2i_count", "1")) }
    var size by remember { mutableStateOf(Settings.str("i2i_size", "832x1216")) }
    var keep by remember { mutableStateOf(Settings.str("i2i_keep", "1") == "1") }
    var steps by remember { mutableStateOf(Settings.str("i2i_steps", "12")) }
    var cfg by remember { mutableStateOf(Settings.str("i2i_cfg", "4")) }
    var seed by remember { mutableStateOf("") }
    var character by remember { mutableStateOf(Settings.str("i2i_character")) }
    var lastIds by remember { mutableStateOf<List<String>>(emptyList()) }
    var busy by remember { mutableStateOf(false) }
    var note by remember { mutableStateOf<String?>(null) }
    var bad by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val pick = rememberFilePicker { files ->
        if (files.isEmpty()) return@rememberFilePicker
        scope.launch {
            note = "Uploading ${files.size} picture(s)…"; bad = false
            runCatching { Forge.upload("/api/edit/upload", files) }
                .onSuccess { Picks.addTo(Picks.img2img, uploadedItems(it)); note = "Uploaded." }
                .onFailure { note = Forge.friendly(it); bad = true }
        }
    }
    fun save() {
        listOf("prompt" to prompt, "negative" to negative, "denoise" to denoise, "count" to count, "size" to size,
            "keep" to if (keep) "1" else "0", "steps" to steps, "cfg" to cfg, "character" to character).forEach { (k, v) -> Settings.putStr("i2i_$k", v) }
    }
    Page(Screen.IMG2IMG, modifier) {
        Hint("Pick a picture, write a prompt, and the model redraws it. Denoise says how much changes: 0.3 = small touch-up, 0.6 = clear change, 0.9 = almost a new picture.")
        Buttons {
            OutlinedButton(onClick = { pick(arrayOf("image/*")) }) { Text("📤 Upload picture(s)") }
            TextButton(onClick = { Picks.img2img.clear() }, enabled = Picks.img2img.isNotEmpty()) { Text("✖ Clear") }
        }
        Hint(if (Picks.img2img.isEmpty()) "No start pictures. Upload, or long-press pictures in the Gallery ▸ To Img2Img." else "${Picks.img2img.size} picked")
        PickStrip(Picks.img2img.map { it.relPath }, onRemove = { Picks.img2img.removeAt(it) })
        Section("Model") { ModelPicker(ms, onModel = { p -> cfg = cfgForFamily(p).toString() }) }
        Field("Positive prompt", prompt, { prompt = it; save() }, minLines = 4, placeholder = "Describe the picture you want. The start picture gives the layout and colours.")
        Field("Negative prompt", negative, { negative = it; save() }, minLines = 2)
        NumGrid(listOf(
            Num("Images each", count, { count = it; save() }), Num("Denoise", denoise, { denoise = it; save() }),
            Num("Steps", steps, { steps = it; save() }), Num("CFG", cfg, { cfg = it; save() }),
            Num("Seed", seed, { seed = it }, "random"),
        ))
        Choice("Size", IMG_SIZES, size, { size = it; save() })
        CheckRow("Keep each picture's shape (the size only sets how big)", keep) { keep = it; save() }
        Field("Character folder (blank = today's date folder)", character, { character = it; save() })
        run {
            MainButton(if (busy) "Queueing…" else "🖼 Conjure", enabled = !busy) {
                if (Picks.img2img.isEmpty() || prompt.isBlank()) { note = "Pick a start picture and write a prompt."; bad = true; return@MainButton }
                busy = true
                scope.launch {
                    val ids = mutableListOf<String>(); var fails = 0
                    val (w0, h0) = size.split("x").map { it.toInt() }
                    for ((i, p) in Picks.img2img.toList().withIndex()) {
                        note = "Queueing picture ${i + 1} of ${Picks.img2img.size}…"; bad = false
                        var w = w0; var h = h0
                        if (keep) runCatching {
                            val b = Forge.bytes("/api/thumb?path=${enc(p.relPath)}&w=320")
                            val o = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                            BitmapFactory.decodeByteArray(b, 0, b.size, o)
                            if (o.outWidth > 0 && o.outHeight > 0) {
                                val area = (w0 * h0).toDouble(); val r = o.outWidth.toDouble() / o.outHeight
                                w = snap64(sqrt(area * r)); h = snap64(sqrt(area / r))
                            }
                        }
                        runCatching {
                            Forge.postMap("/api/quickgen", mapOf(
                                "instance" to ms.box.ifBlank { null }, "face_redraw" to false, "positive" to prompt.trim(),
                                "negative" to negative.trim(), "checkpoint" to ms.model.ifBlank { null }, "image_profile" to ms.profile(),
                                "cfg" to (cfg.toFloatOrNull() ?: 4f), "steps" to (steps.toIntOrNull() ?: 12), "width" to w, "height" to h,
                                "character_name" to character.trim(), "count" to (count.toIntOrNull() ?: 1), "lora_names" to ms.loraNames(),
                                "seed" to seed.toLongOrNull(), "init_image" to p.absPath, "denoise" to (denoise.toFloatOrNull() ?: 0.6f), "hold" to false,
                            ))
                        }.onSuccess { ids += Forge.queuedIds(it) }.onFailure { fails++; note = Forge.friendly(it); bad = true }
                    }
                    lastIds = ids; busy = false
                    if (fails == 0) { note = "Queued ${ids.size} job(s)."; bad = false }
                }
            }
            if (lastIds.isNotEmpty()) TextButton(onClick = {
                scope.launch {
                    var n = 0
                    lastIds.forEach { runCatching { Forge.post("/api/video/queue/${enc(it)}/remove") }.onSuccess { n++ } }
                    note = "Took $n job(s) out of the line."; bad = false; lastIds = emptyList()
                }
            }) { Text("🛑 Cancel the ${lastIds.size} job(s) just queued") }
        }
        StatusLine(note, bad)
    }
}

// ── 🛠 Repair Bay: edit with words, face / part repair, upscale ──────────

@Composable
fun RepairScreen(modifier: Modifier = Modifier) {
    var source by remember { mutableIntStateOf(0) }
    var run by remember { mutableStateOf(Settings.str("rb_run")) }
    var runs by remember { mutableStateOf<List<String>>(emptyList()) }
    var instruction by remember { mutableStateOf(Settings.str("rb_instruction")) }
    var eNeg by remember { mutableStateOf("") }
    var eSeed by remember { mutableStateOf("") }
    var eSteps by remember { mutableStateOf("") }
    var eCfg by remember { mutableStateOf("") }
    var eStrength by remember { mutableStateOf("") }
    var qty by remember { mutableStateOf("1") }
    var editReady by remember { mutableStateOf(true) }
    var editHint by remember { mutableStateOf("") }
    var editJob by remember { mutableStateOf("") }
    var editNote by remember { mutableStateOf<String?>(null) }
    var dets by remember { mutableStateOf<JsonObject?>(null) }
    var kind1 by remember { mutableStateOf("bbox") }
    var model1 by remember { mutableStateOf(Settings.str("rb_det1")) }
    var det2 by remember { mutableStateOf(false) }
    var kind2 by remember { mutableStateOf("segm") }
    var model2 by remember { mutableStateOf("") }
    val rb = remember { mutableStateMapOf<String, String>() }   // repaint overrides (blank = default)
    var upModels by remember { mutableStateOf<List<String>>(emptyList()) }
    var upModel by remember { mutableStateOf("") }
    var upScale by remember { mutableStateOf("2") }
    var temps by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var temp by remember { mutableStateOf("") }
    var log by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    val ask = remember { Ask() }
    val scope = rememberCoroutineScope()
    val pick = rememberFilePicker { files ->
        if (files.isEmpty()) return@rememberFilePicker
        scope.launch {
            log = "Uploading…"
            runCatching { Forge.upload("/api/edit/upload", files) }
                .onSuccess { Picks.addTo(Picks.repair, uploadedItems(it)); source = Picks.repair.size - 1; log = "Uploaded. Ready to repair." }
                .onFailure { log = Forge.friendly(it) }
        }
    }
    fun srcPath(): String? = Picks.repair.getOrNull(source)?.absPath
    fun detailers(): List<Map<String, String>> = buildList {
        if (model1.isNotBlank()) add(mapOf("kind" to kind1, "name" to model1))
        if (det2 && model2.isNotBlank()) add(mapOf("kind" to kind2, "name" to model2))
    }
    suspend fun loadTemps() {
        if (run.isBlank()) { temps = emptyList(); return }
        runCatching { Forge.get("/api/detail/temps?run_id=${enc(run)}") }.onSuccess { temps = it["temps"].objs(); if (temps.none { t -> t["temp_id"].s() == temp }) temp = "" }
    }
    fun job(label: String, block: suspend () -> String) {
        busy = true; log = label
        scope.launch { log = runCatching { block() }.getOrElse { "ERROR: " + Forge.friendly(it) }; busy = false }
    }
    LaunchedEffect(Unit) {
        runCatching { Forge.get("/api/detail/detectors") }.onSuccess { dets = it }
        runCatching { Forge.get("/api/runs") }.onSuccess { o ->
            // The Forge has 20,000+ folders, A→Z. Show the newest date folders first, then named folders,
            // then the rest, so the useful ones are at the top of the list.
            val all = o["runs"].objs().map { it["run_id"].s() }.filter { it.isNotBlank() && !it.startsWith("_") }
            val day = Regex("""^\d{4}-\d{2}-\d{2}$""")
            val dates = all.filter { day.matches(it) }.sortedDescending()
            val named = all.filter { !day.matches(it) && !it.startsWith("run_") }
            runs = (dates.take(30) + named + all.filter { it.startsWith("run_") }).distinct().take(120).let { l -> if (run.isNotBlank() && run !in l) listOf(run) + l else l }
            if (run.isBlank()) run = dates.firstOrNull() ?: runs.firstOrNull().orEmpty()
        }
        runCatching { Forge.get("/api/edit/defaults") }.onSuccess { d ->
            editReady = d["ready"].sOrNull() != "false"
            editHint = "Model ${d["unet_name"].s("?")} · defaults: steps ${d["steps"].s()}, CFG ${d["cfg"].s()}, strength ${d["denoise"].s()}" +
                if (!editReady) "\nThe edit model is not on this render box: " + d["missing"].strings().joinToString(", ") else ""
        }
        runCatching { Forge.get("/api/detail/upscale/models") }.onSuccess { o ->
            upModels = o["models"].strings(); if (upModel.isBlank()) upModel = o["default"].s(upModels.firstOrNull().orEmpty())
        }
        loadTemps()
    }
    LaunchedEffect(editJob) {
        if (editJob.isBlank()) return@LaunchedEffect
        val j = Forge.waitJob(editJob, 12 * 3600_000L) { st, place -> editNote = if (st == "running") "Editing…" else "Waiting in the line" + if (place > 0) " (#$place)" else "…" }
        editNote = when (j["status"].s()) {
            "done" -> "Done: ${j["result"].obj()["results"].objs().count { it["out"].s().isNotBlank() }} picture(s). They are in the Gallery."
            "gone" -> "Finished. The result is in the Gallery."
            else -> "Edit ${j["status"].s()}: ${j["error"].s()}"
        }
        editJob = ""
    }
    Page(Screen.REPAIR, modifier) {
        Hint("Fix a finished still: change it with words, repair faces and parts, or make it bigger.")
        Buttons {
            OutlinedButton(onClick = { pick(arrayOf("image/*")) }) { Text("📤 Upload picture(s)") }
            TextButton(onClick = { Picks.repair.clear(); source = 0 }, enabled = Picks.repair.isNotEmpty()) { Text("✖ Clear picks") }
        }
        Hint(if (Picks.repair.isEmpty()) "No pictures. Upload, or long-press in the Gallery ▸ To Repair Bay." else "Tap a picture: repair and upscale use it. Edit uses all of them.")
        PickStrip(Picks.repair.map { it.relPath }, onRemove = { Picks.repair.removeAt(it); source = 0 }, selected = source, onClick = { i ->
            source = i; Picks.repair.getOrNull(i)?.runId?.takeIf { it.isNotBlank() }?.let { run = it; Settings.putStr("rb_run", it); scope.launch { loadTemps() } }
        })
        Choice("Run folder (temp results live here)", runs.map { it to it }.ifEmpty { listOf(run to run) }, run, { run = it; Settings.putStr("rb_run", it); scope.launch { loadTemps() } })

        Section("✏️ Edit — say what to change") {
            Hint("No mask, no brush. It redraws every picked picture. e.g. remove the chair · make it night. The result goes to the Gallery.")
            if (editHint.isNotBlank()) Hint(editHint)
            Field("What to change", instruction, { instruction = it; Settings.putStr("rb_instruction", it) }, minLines = 2)
            NumGrid(listOf(Num("How many", qty, { qty = it })), perRow = 3)
            MoreBlock("More settings") {
                Field("Negative (blank = the safe default)", eNeg, { eNeg = it })
                NumGrid(listOf(
                    Num("Seed", eSeed, { eSeed = it }, "random"), Num("Steps", eSteps, { eSteps = it }, "default"),
                    Num("CFG", eCfg, { eCfg = it }, "default"), Num("Strength", eStrength, { eStrength = it }, "default"),
                ))
            }
            fun edit(rush: Boolean) {
                if (Picks.repair.isEmpty() || instruction.isBlank()) { editNote = "Pick a picture and say what to change."; return }
                scope.launch {
                    runCatching {
                        val o = Forge.postMap("/api/edit/run", mapOf(
                            "paths" to Picks.repair.map { it.absPath }, "instruction" to instruction.trim(), "negative" to eNeg.trim(),
                            "seed" to (eSeed.toLongOrNull() ?: 0), "qty" to (qty.toIntOrNull() ?: 1).coerceIn(1, 16),
                            "steps" to eSteps.toIntOrNull(), "cfg" to eCfg.toFloatOrNull(), "denoise" to eStrength.toFloatOrNull(),
                        ))
                        val id = o["job_id"].s()
                        val err = if (rush && id.isNotBlank()) Forge.bringToFront(listOf(id)) else ""
                        editJob = id
                        when {
                            rush && err.isBlank() -> "⚡ At the front of the line. The result goes to the Gallery."
                            rush -> "Queued, but could not move it to the front: $err"
                            else -> "Queued (${o["position"].i()} ahead). The result goes to the Gallery."
                        }
                    }.onSuccess { editNote = it }.onFailure { editNote = Forge.friendly(it) }
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = { edit(false) }, enabled = editReady, modifier = Modifier.weight(1f).height(48.dp)) { Text("✏️ Edit picks") }
                Button(onClick = { edit(true) }, enabled = editReady, modifier = Modifier.weight(1f).height(48.dp)) { Text("⚡ Rush edit") }
            }
            Buttons {
                TextButton(onClick = {
                    ask.show("🛑 Cancel edits?", "Stop every edit. Waiting edits leave the line. A running edit stops.", "Cancel edits", true) {
                        scope.launch { runCatching { Forge.post("/api/edit/cancel-all") }.onSuccess { o -> editNote = "Cancelled ${o["cancelled"].list().size + o["interrupted"].list().size} edit job(s)."; editJob = "" } }
                    }
                }) { Text("🛑 Cancel all edits", color = MaterialTheme.colorScheme.error) }
            }
            StatusLine(editNote)
        }

        Section("🩹 Face and part repair") {
            Hint("Max 2 detailers. Results go to temp until you Accept. Accept saves to detailed/ and REPLACES the original when the source was already a detailed still.")
            fun detOptions(kind: String) = listOf("" to "— none (no repair) —") + dets?.get(kind).objs().map { it["name"].s() to it["name"].s() }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Choice("Kind", listOf("bbox" to "bbox", "segm" to "segm"), kind1, { kind1 = it; model1 = "" }, Modifier.width(120.dp))
                Choice("Detailer 1", detOptions(kind1), model1, { model1 = it; Settings.putStr("rb_det1", it) }, Modifier.weight(1f))
            }
            CheckRow("Detailer 2", det2) { det2 = it }
            if (det2) Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Choice("Kind", listOf("bbox" to "bbox", "segm" to "segm"), kind2, { kind2 = it; model2 = "" }, Modifier.width(120.dp))
                Choice("Detailer 2", detOptions(kind2), model2, { model2 = it }, Modifier.weight(1f))
            }
            MoreBlock("Repaint settings (blank = the saved default)") {
                NumGrid(listOf("denoise" to "Strength", "steps" to "Steps", "cfg" to "CFG", "conf" to "Confidence", "max_detections" to "Max faces").map { (k, l) ->
                    Num(l, rb[k] ?: "", { rb[k] = it })
                })
                Field("Extra prompt for the repaint", rb["extra_prompt"] ?: "", { rb["extra_prompt"] = it })
                Field("Negative (replaces the default)", rb["negative"] ?: "", { rb["negative"] = it })
            }
            fun need(): String? = when {
                detailers().isEmpty() -> "Detailer is set to none. Pick a detailer, or use the Edit box."
                srcPath() == null -> "Pick a source picture first."
                run.isBlank() -> "Set the run folder first."
                else -> null
            }
            Buttons {
                OutlinedButton(onClick = {
                    need()?.let { log = it; return@OutlinedButton }
                    job("Looking for faces / parts…") {
                        val o = Forge.postLong("/api/detail/detect", mapOf("image_path" to srcPath(), "detailers" to detailers()))
                        "Found: ${o["count"].i()}"
                    }
                }, enabled = !busy) { Text("Detect only") }
                fun runDetail(dry: Boolean) {
                    need()?.let { log = it; return }
                    job(if (dry) "Dry run…" else "Repairing… this can take a minute.") {
                        val body = mutableMapOf<String, Any?>("run_id" to run, "image_path" to srcPath(), "detailers" to detailers(), "dry_run" to dry)
                        listOf("denoise", "cfg", "conf").forEach { body[it] = rb[it]?.toFloatOrNull() }
                        listOf("steps", "max_detections").forEach { body[it] = rb[it]?.toIntOrNull() }
                        listOf("extra_prompt", "negative").forEach { body[it] = rb[it]?.trim()?.ifBlank { null } }
                        val o = Forge.postLong("/api/detail/run", body)
                        temp = o["temp_id"].s(); loadTemps()
                        "Temp result: $temp · found ${o["boxes"].list().size}"
                    }
                }
                Button(onClick = { runDetail(false) }, enabled = !busy) { Text("Run detail → temp") }
                OutlinedButton(onClick = { runDetail(true) }, enabled = !busy) { Text("Dry-run") }
            }
        }

        Section("🔍 Upscale") {
            Hint("Make the source picture bigger. It goes to the run's detailed/ folder. When the line is busy, it waits until the line is idle.")
            Choice("Model", upModels.map { it to it }.ifEmpty { listOf("" to "no upscale models found") }, upModel, { upModel = it })
            Choice("How big", listOf("2" to "2×", "4" to "4×"), upScale, { upScale = it })
            Button(onClick = {
                if (srcPath() == null || run.isBlank()) { log = "Pick a source picture and a run folder."; return@Button }
                job("Upscaling ${upScale}×…") {
                    val o = Forge.postLong("/api/detail/upscale", mapOf("run_id" to run, "image_path" to srcPath(), "scale" to upScale.toDouble(), "model_name" to upModel.ifBlank { null }))
                    if (o["queued"].b()) "Waiting: ${o["message"].s()}" else "Done → ${o["out"].s()} (model ${o["model"].s()})"
                }
            }, enabled = !busy) { Text("Upscale") }
        }

        if (log.isNotBlank()) Text(log, style = MaterialTheme.typography.bodySmall)

        Section("Temp results") {
            if (temps.isEmpty()) Hint("No temp results in this run.")
            PickStrip(temps.map { it["path"].s() }, onRemove = { i ->
                temp = temps[i]["temp_id"].s()
                scope.launch { runCatching { Forge.post("/api/detail/reject", "run_id" to run, "temp_id" to temp) }; temp = ""; loadTemps() }
            }, selected = temps.indexOfFirst { it["temp_id"].s() == temp }, onClick = { temp = temps[it]["temp_id"].s() })
            Buttons {
                Button(onClick = {
                    ask.show("Accept this repair?", "It is saved to the run's detailed/ folder. If the source was already a detailed still, it REPLACES the original.", "Accept") {
                        job("Accepting…") {
                            val o = Forge.post("/api/detail/accept", "run_id" to run, "temp_id" to temp)
                            temp = ""; loadTemps()
                            "Accepted → ${o["library_path"].s()}" + (o["replaced_source"].sOrNull()?.let { "\nReplaced the original: $it" } ?: "")
                        }
                    }
                }, enabled = temp.isNotBlank() && !busy) { Text("Accept → detailed/") }
                OutlinedButton(onClick = {
                    job("Rejecting…") { Forge.post("/api/detail/reject", "run_id" to run, "temp_id" to temp); temp = ""; loadTemps(); "Rejected: the temp result is deleted. The source is not touched." }
                }, enabled = temp.isNotBlank() && !busy) { Text("Reject (delete temp)") }
                OutlinedButton(onClick = {
                    job("Re-run…") {
                        val o = Forge.postLong("/api/detail/rerun", mapOf("run_id" to run, "temp_id" to temp, "detailers" to detailers()))
                        temp = o["temp_id"].s(); loadTemps(); "New temp result: $temp"
                    }
                }, enabled = temp.isNotBlank() && !busy) { Text("Re-run") }
                TextButton(onClick = { scope.launch { loadTemps() } }) { Text("↻ Refresh") }
            }
            Hint("✕ under a temp result rejects it.")
        }
    }
    AskDialog(ask)
}

// ── 🎬 Storyboard: a short plot in, one movie out ───────────────────────

@Composable
fun StoryboardScreen(modifier: Modifier = Modifier) {
    val ms = remember { ModelState("sb", firstLabel = "— box default —") }
    var idea by remember { mutableStateOf(Settings.str("sb_idea")) }
    var scenes by remember { mutableStateOf(Settings.str("sb_scenes", "6")) }
    var seconds by remember { mutableStateOf(Settings.str("sb_seconds", "10")) }
    var nsfw by remember { mutableStateOf(Settings.str("sb_nsfw") == "1") }
    var plot by remember { mutableStateOf(Settings.str("sb_plot")) }
    var lastPlot by remember { mutableStateOf(Settings.str("sb_last_plot")) }
    val prompts = remember { mutableStateListOf<String>().apply { addAll(Settings.str("sb_prompts").split("\u0001").filter { it.isNotEmpty() }) } }
    var vidBox by remember { mutableStateOf(Settings.str("sb_vidbox")) }
    var writeNote by remember { mutableStateOf<String?>(null) }
    var startNote by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var stories by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var live by remember { mutableStateOf<JsonObject?>(null) }
    var liveId by remember { mutableStateOf("") }
    var video by remember { mutableStateOf<String?>(null) }
    var reload by remember { mutableIntStateOf(0) }
    val ask = remember { Ask() }
    val scope = rememberCoroutineScope()
    val frame = Picks.storyboardFrame
    val pick = rememberFilePicker { files ->
        val f = files.firstOrNull() ?: return@rememberFilePicker
        scope.launch { runCatching { Forge.upload("/api/edit/upload", listOf(f)) }.onSuccess { Picks.storyboardFrame = uploadedItems(it).firstOrNull() }.onFailure { writeNote = Forge.friendly(it) } }
    }
    fun save() {
        Settings.putStr("sb_idea", idea); Settings.putStr("sb_scenes", scenes); Settings.putStr("sb_seconds", seconds)
        Settings.putStr("sb_nsfw", if (nsfw) "1" else "0"); Settings.putStr("sb_plot", plot); Settings.putStr("sb_last_plot", lastPlot)
        Settings.putStr("sb_prompts", prompts.joinToString("\u0001")); Settings.putStr("sb_vidbox", vidBox)
    }
    fun fit(n: Int) { while (prompts.size < n) prompts.add(""); while (prompts.size > n) prompts.removeAt(prompts.size - 1) }
    LaunchedEffect(Unit) { fit(scenes.toIntOrNull()?.coerceIn(1, 12) ?: 6) }
    LaunchedEffect(reload) {
        runCatching { Forge.get("/api/storyboard/stories") }.onSuccess { o ->
            stories = o["stories"].objs()
            if (liveId.isBlank()) stories.firstOrNull { it["status"].s() in setOf("running", "queued") }?.let { liveId = it["id"].s() }
        }
    }
    LaunchedEffect(liveId) {
        while (liveId.isNotBlank()) {
            runCatching { Forge.get("/api/storyboard/progress?story_id=${enc(liveId)}") }.onSuccess { o ->
                live = o
                if (o["status"].s() in setOf("done", "cancelled")) { liveId = ""; reload++ }
            }.onFailure { live = null; liveId = "" }
            delay(5000)
        }
    }
    fun write(rewrite: Boolean) {
        if (idea.isBlank() && frame == null) { writeNote = "Give me an idea, a picture, or both."; return }
        busy = true; writeNote = "Qwen is writing… this takes a minute or two."
        scope.launch {
            runCatching {
                Forge.postLong("/api/storyboard/write", mapOf("idea" to idea.trim(), "image_path" to frame?.absPath, "scenes" to (scenes.toIntOrNull() ?: 6),
                    "seconds" to (seconds.toIntOrNull() ?: 10), "nsfw" to nsfw, "previous_plot" to if (rewrite && lastPlot.isNotBlank()) lastPlot else null))
            }.onSuccess { o ->
                plot = o["plot"].s(); lastPlot = plot
                val p = o["prompts"].strings(); prompts.clear(); prompts.addAll(p); scenes = p.size.coerceAtLeast(1).toString()
                save(); writeNote = "Review below. Edit anything."
            }.onFailure { writeNote = "✗ " + Forge.friendly(it) }
            busy = false
        }
    }
    Page(Screen.STORYBOARD, modifier) {
        PromptStylePicker("still")
        Section("1 · The idea") {
            Field("Idea", idea, { idea = it; save() }, minLines = 3, placeholder = "Three sentences of plot. Or leave it thin and let Qwen invent.")
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (frame != null) Thumb(frame.relPath, 72)
                Column(Modifier.weight(1f)) {
                    Hint(if (frame == null) "Starting image (optional): blank = the Forge renders scene 1." else "First frame: ${frame.displayName}")
                    Buttons {
                        OutlinedButton(onClick = { pick(arrayOf("image/*")) }) { Text("📤 Upload") }
                        if (frame != null) TextButton(onClick = { Picks.storyboardFrame = null }) { Text("✖ Clear") }
                    }
                }
            }
            Hint("Or long-press a picture in the Gallery ▸ To Storyboard.")
            NumGrid(listOf(
                Num("Scenes", scenes, { scenes = it; it.toIntOrNull()?.coerceIn(1, 12)?.let(::fit); save() }),
                Num("Seconds each", seconds, { seconds = it; save() }),
            ), perRow = 2)
            CheckRow("NSFW", nsfw) { nsfw = it; save() }
            Buttons {
                Button(onClick = { write(false) }, enabled = !busy) { Text("✍ Write it") }
                if (lastPlot.isNotBlank()) OutlinedButton(onClick = { write(true) }, enabled = !busy) { Text("↻ Different take") }
                TextButton(onClick = {
                    ask.show("🆕 New story", "Clear the idea, plot, all scene prompts and the picture?", "Clear it") {
                        idea = ""; plot = ""; lastPlot = ""; prompts.indices.forEach { prompts[it] = "" }; Picks.storyboardFrame = null; save(); writeNote = "Cleared."
                    }
                }) { Text("🆕 New story") }
            }
            StatusLine(writeNote)
        }
        Section("2 · Scenes — edit anything, nothing renders yet") {
            Field("The plot", plot, { plot = it; save() }, minLines = 3)
            prompts.forEachIndexed { i, p -> Field("Scene ${i + 1}", p, { prompts[i] = it; save() }, minLines = 2) }
            Hint("Scene 1 still — image box and model:")
            ModelPicker(ms, firstLabel = "— box default —")
            if (ms.boxes.size > 1) Choice("All clips — video box (the NSFW tick picks the model)", listOf("" to "default box") + ms.boxes.map { it.id to it.name }, vidBox, { vidBox = it; save() })
            Button(onClick = {
                val ps = prompts.map { it.trim() }.filter { it.isNotEmpty() }
                if (plot.isBlank() || ps.isEmpty()) { startNote = "Write the plot and the scene prompts first (✍ Write it)."; return@Button }
                busy = true
                scope.launch {
                    runCatching {
                        Forge.postMap("/api/storyboard/start", mapOf("plot" to plot.trim(), "prompts" to ps, "image_path" to frame?.absPath,
                            "image_instance" to ms.box.ifBlank { null }, "video_instance" to vidBox.ifBlank { null }, "seconds" to (seconds.toIntOrNull() ?: 10),
                            "nsfw" to nsfw, "upscale" to "", "hold" to false, "checkpoint" to ms.model.ifBlank { null }, "extra_lora_names" to ms.loraNames(), "face_redraw" to false))
                    }.onSuccess { o -> liveId = o["story_id"].s(); startNote = "Queued as $liveId (${o["position"].i()} job(s) ahead)."; reload++ }
                        .onFailure { startNote = "✗ " + Forge.friendly(it) }
                    busy = false
                }
            }, enabled = !busy, modifier = Modifier.fillMaxWidth()) { Text("▶ START — add the movie to the queue") }
            StatusLine(startNote)
        }
        live?.let { d ->
            Section("Making it now") {
                val sc = d["scenes"].objs()
                Hint("${d["id"].s()} · ${d["done_count"].i()}/${sc.size} clips · " + if (d["status"].s() == "done") "✔ finished" else "${d["status"].s()} — scene ${d["scene"].i()}, ${d["step"].s()}")
                d["still"].sOrNull()?.let { Thumb(it, 96) }
                sc.forEach { s ->
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text("Scene ${s["n"].i()} · " + if (s["done"].b()) "✔ done" else "waiting", Modifier.weight(1f))
                        s["clip"].sOrNull()?.let { c -> TextButton(onClick = { video = c }) { Text("▶ Play") } }
                    }
                }
                d["movie"].sOrNull()?.let { m -> Button(onClick = { video = m }) { Text("▶ Play the movie") } }
            }
        }
        Section("Stories") {
            TextButton(onClick = { reload++ }) { Text("↻ Refresh") }
            if (stories.isEmpty()) Hint("Nothing yet.")
            stories.forEach { s ->
                val sid = s["id"].s(); val st = s["status"].s(); val alive = st == "running" || st == "queued"
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("$sid · " + if (st == "done") "✔ done" else "$st — scene ${s["scene"].i()}/${s["prompts"].list().size}", Modifier.weight(1f), maxLines = 2, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodySmall)
                    s["movie"].sOrNull()?.let { m -> TextButton(onClick = { video = m }) { Text("▶") } }
                    TextButton(onClick = { liveId = sid }) { Text("👁") }
                    if (alive) TextButton(onClick = {
                        ask.show("🛑 Cancel $sid?", "Its queue jobs leave the line. Finished clips are kept.", "Cancel it", true) {
                            scope.launch { runCatching { Forge.post("/api/storyboard/cancel", "story_id" to sid) }; reload++ }
                        }
                    }) { Text("🛑") }
                    else TextButton(onClick = {
                        ask.show("Delete $sid?", "The story folder (prompts, stills, clips, movie) is deleted for good. The video engine's own copies go to the Spawning Pool.", "Delete", true) {
                            scope.launch { runCatching { Forge.post("/api/storyboard/delete", "story_id" to sid) }; reload++ }
                        }
                    }) { Text("🗑") }
                }
            }
        }
    }
    video?.let { VideoDialog(it) { video = null } }
    AskDialog(ask)
}
