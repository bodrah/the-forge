package org.theforge.app

import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject

private val LTX_SIZES = listOf("384x576" to "384×576 — portrait 2:3", "512x320" to "512×320 — landscape 16:10", "576x384" to "576×384 — landscape 3:2")
private val T2V_SIZES = listOf("384x576" to "384×576 (portrait)", "576x384" to "576×384 (landscape)", "512x320" to "512×320 (wide)")

/** Videos picked to grow in Monster Lab (from a video history row). */
object LabVideos {
    val items = mutableStateListOf<JsonObject>()
    fun add(it: JsonObject) { if (items.none { x -> x["prompt_id"].s() == it["prompt_id"].s() && x["path"].s() == it["path"].s() }) items.add(it) }
}

/** The LTX progress bar (shared by LTX Anim and Text to Video). */
@Composable
fun LtxProgress(kind: String? = null) {
    var p by remember { mutableStateOf<JsonObject?>(null) }
    LaunchedEffect(Unit) { while (true) { p = runCatching { Forge.get("/api/ltx/progress") }.getOrNull(); delay(3000) } }
    val d = p ?: return
    if (!d["active"].b() || (kind != null && d["kind"].s() != kind && kind == "t2v")) return
    val seg = d["segments"].objs().firstOrNull { it["state"].s() == "active" }?.get("label").s(d["segment"].s())
    val el = d["elapsed"].i()
    Column {
        Text("${d["label"].s("Rendering")} · $seg · ${d["overall_pct"].i()}% · ${el / 60}:${"%02d".format(el % 60)}", style = MaterialTheme.typography.bodySmall)
        LinearProgressIndicator(progress = { (d["overall_pct"].d() / 100.0).toFloat() }, modifier = Modifier.fillMaxWidth())
    }
}

/** Every video, newest first (shared by LTX Anim and Text to Video, same list as the web). */
@Composable
fun VideoHistory(onNavigate: (Screen) -> Unit) {
    var rows by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var webp by remember { mutableStateOf(false) }
    var shown by remember { mutableIntStateOf(10) }
    var reload by remember { mutableIntStateOf(0) }
    var playing by remember { mutableStateOf<String?>(null) }
    var note by remember { mutableStateOf<String?>(null) }
    val ask = remember { Ask() }
    val clip = LocalClipboardManager.current
    val scope = rememberCoroutineScope()
    LaunchedEffect(reload, webp) {
        runCatching {
            var list = Forge.get("/api/ltx/history?limit=200")["items"].objs()
            if (webp) list = (list + Forge.get("/api/video/webp?limit=200&webp=1&video=0")["items"].objs()).sortedByDescending { it["finished_ts"].d() }
            list
        }.onSuccess { rows = it }.onFailure { note = Forge.friendly(it) }
    }
    Section("History") {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Hint("${rows.size} video(s). ▶ plays it here.", Modifier.weight(1f))
            CheckRow("webp", webp) { webp = it }
            TextButton(onClick = { reload++ }) { Text("↻ Refresh") }
        }
        StatusLine(note, true)
        rows.take(shown).forEach { it ->
            val src = it["src"].sOrNull()
            val isWebp = it["webp"].b()
            OutlinedCard(Modifier.fillMaxWidth()) {
                Column(Modifier.padding(8.dp)) {
                    Text("🎞 " + it["file"].s("video"), maxLines = 1, overflow = TextOverflow.Ellipsis)
                    val rs = it["render_s"].i()
                    Hint(listOfNotNull(it["size"].sOrNull(), it["fps"].sOrNull()?.let { f -> "${f.substringBefore('.')}fps" },
                        it["frames"].sOrNull()?.let { f -> "${f.substringBefore('.')}f" }, if (rs > 0) "⏱${rs / 60}:${"%02d".format(rs % 60)}" else null).joinToString(" · ") +
                        if (src == null) " · file missing" else "")
                    it["prompt"].sOrNull()?.takeIf { p -> p.isNotBlank() }?.let { p -> Text(p.take(200), style = MaterialTheme.typography.bodySmall, maxLines = 3, overflow = TextOverflow.Ellipsis) }
                    // One tidy line of actions (they used to wrap, leaving 🗑 alone on a second line).
                    val pad = PaddingValues(horizontal = 6.dp)
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        TextButton(onClick = { playing = src }, enabled = src != null, contentPadding = pad) { Text("▶ Play") }
                        TextButton(onClick = {
                            scope.launch {
                                val t = runCatching { Forge.get("/api/gallery/prompt-fields?path=${enc(it["path"].s())}")["positive"].s() }.getOrDefault("").ifBlank { it["prompt"].s() }
                                if (t.isNotBlank()) { clip.setText(AnnotatedString(t)); note = null } else note = "No prompt saved for that clip."
                            }
                        }, contentPadding = pad) { Text("📋") }
                        if (!isWebp) TextButton(onClick = { LabVideos.add(it); onNavigate(Screen.LAB) }, enabled = src != null, contentPadding = pad) { Text("🐉") }
                        Spacer(Modifier.weight(1f))
                        if (!isWebp) TextButton(onClick = {
                            scope.launch { runCatching { Forge.post("/api/ltx/history/remove", "prompt_id" to it["prompt_id"].s()) }; reload++ }
                        }, contentPadding = pad) { Text("Remove") }
                        TextButton(contentPadding = pad, onClick = {
                            ask.show("Destroy this video?", it["file"].s() + "\nIt goes to the Spawning Pool. You can bring it back from the Vault.", "Destroy", true) {
                                scope.launch {
                                    runCatching {
                                        if (isWebp) Forge.post("/api/video/webp/delete", "path" to it["path"].s())
                                        else Forge.post("/api/ltx/history/delete", "prompt_id" to it["prompt_id"].s())
                                    }.onFailure { e -> note = Forge.friendly(e) }
                                    reload++
                                }
                            }
                        }) { Text("🗑", color = MaterialTheme.colorScheme.error) }
                    }
                }
            }
        }
        if (rows.size > shown) OutlinedButton(onClick = { shown += 10 }, modifier = Modifier.fillMaxWidth()) { Text("Show more (${rows.size - shown} left)") }
    }
    playing?.let { VideoDialog(it) { playing = null } }
    AskDialog(ask)
}

/** Text to Video: words in, clip out. Uses the same LTX model and settings as LTX Anim. */
@Composable
fun TextToVideoScreen(modifier: Modifier = Modifier, onNavigate: (Screen) -> Unit = {}) {
    var prompt by remember { mutableStateOf(Settings.str("t2v_prompt")) }
    var size by remember { mutableStateOf(Settings.str("t2v_size", "384x576")) }
    var seconds by remember { mutableStateOf(Settings.str("t2v_seconds", "6")) }
    var seed by remember { mutableStateOf("") }
    var smooth by remember { mutableStateOf(Settings.str("t2v_smooth") == "1") }
    var nsfw by remember { mutableStateOf(Settings.str("t2v_nsfw", "1") == "1") }
    var status by remember { mutableStateOf<JsonObject?>(null) }
    var result by remember { mutableStateOf<String?>(null) }
    var playing by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var note by remember { mutableStateOf<String?>(null) }
    var bad by remember { mutableStateOf(false) }
    val ask = remember { Ask() }
    val scope = rememberCoroutineScope()
    fun save() {
        Settings.putStr("t2v_prompt", prompt); Settings.putStr("t2v_size", size); Settings.putStr("t2v_seconds", seconds)
        Settings.putStr("t2v_smooth", if (smooth) "1" else "0"); Settings.putStr("t2v_nsfw", if (nsfw) "1" else "0")
    }
    LaunchedEffect(Unit) {
        while (true) {
            runCatching { Forge.get("/api/ltx/t2v/status") }.onSuccess { s ->
                status = s
                s["result"].obj()["src"].sOrNull()?.let { result = it }
            }
            delay(4000)
        }
    }
    Page(Screen.T2V, modifier) {
        PromptStylePicker("vision")
        Hint("A clip from words alone, no start picture. Same LTX model and settings as LTX Anim. Finished clips land in History.")
        Field("Prompt", prompt, { prompt = it; save() }, minLines = 4, placeholder = "e.g. a red vintage sports car speeding down a coastal highway at sunset…")
        TransmuteRow(text = prompt, kind = "video", enabled = !busy) { prompt = it; save() }
        Choice("Size", T2V_SIZES, size, { size = it; save() })
        NumGrid(listOf(Num("Seconds (1–10)", seconds, { seconds = it; save() }), Num("Seed", seed, { seed = it }, "random")), perRow = 2)
        CheckRow("Smooth (2× fps)", smooth) { smooth = it; save() }
        CheckRow("NSFW model (off = SFW distilled base)", nsfw) { nsfw = it; save() }
        QueueActions(enabled = !busy, canAdd = prompt.isNotBlank(), addLabel = if (busy) "Adding…" else "Add video to queue", onAdd = {
            busy = true
            scope.launch {
                runCatching {
                    Forge.postMap("/api/ltx/t2v", mapOf("prompt" to prompt.trim(), "size" to size, "seconds" to (seconds.toIntOrNull() ?: 6).coerceIn(1, 10),
                        "seed" to seed.trim().toLongOrNull(), "smooth" to smooth, "nsfw" to nsfw, "hold" to true))
                }.onSuccess { o -> note = "Queued · seed ${o["seed"].s()} · ${o["size"].s()} · ${o["seconds"].s()}s" + if (o["position"].i() > 0) " · ${o["position"].i()} ahead" else ""; bad = false }
                    .onFailure { note = Forge.friendly(it); bad = true }
                busy = false
            }
        })
        val s = status
        if (s?.get("running").b()) {
            Hint("${s?.get("phase").s("Working")} · ${s?.get("elapsed").i()}s")
            LtxProgress()
            OutlinedButton(onClick = {
                ask.show("🛑 Cancel the video?", "Stop the video that is rendering now. Your waiting line stays.", "Cancel it", true) {
                    scope.launch { runCatching { Forge.post("/api/ltx/cancel") }.onSuccess { note = "Cancelling…" } }
                }
            }) { Text("🛑 Cancel") }
        }
        StatusLine(note, bad)
        result?.let { r -> Button(onClick = { playing = r }) { Text("▶ Play the last result") } }
        VideoHistory(onNavigate)
    }
    playing?.let { VideoDialog(it) { playing = null } }
    AskDialog(ask)
}

/**
 * LTX Anim: stills → LTX 2.3 → video. The stills come from the Gallery (long-press ▸ Send to Anim), an upload,
 * or a saved folder on the Forge PC. Qwen writes a motion prompt per still (or you write it).
 */
@Composable
fun LtxAnimScreen(modifier: Modifier = Modifier, onNavigate: (Screen) -> Unit = {}) {
    val prompts = remember { mutableStateMapOf<String, String>() }
    var direction by remember { mutableStateOf(Settings.str("ltx_direction")) }
    var length by remember { mutableStateOf(Settings.str("ltx_len", "6")) }
    var fps by remember { mutableStateOf(Settings.str("ltx_fps", "30")) }
    var size by remember { mutableStateOf(Settings.str("ltx_size", "384x576")) }
    var runId by remember { mutableStateOf("") }
    var dry by remember { mutableStateOf(false) }
    var nsfw by remember { mutableStateOf(Settings.str("ltx_nsfw", "1") == "1") }
    var logOn by remember { mutableStateOf<Boolean?>(null) }
    var folders by remember { mutableStateOf<List<String>>(emptyList()) }
    var stack by remember { mutableStateOf("") }
    var visNote by remember { mutableStateOf<String?>(null) }
    var jobId by remember { mutableStateOf("") }
    var outputs by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var bigId by remember { mutableStateOf("") }
    var bigSize by remember { mutableStateOf("832x1216") }
    var playing by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var note by remember { mutableStateOf<String?>(null) }
    var bad by remember { mutableStateOf(false) }
    val ask = remember { Ask() }
    val askPath = remember { AskText() }
    val scope = rememberCoroutineScope()
    fun save() {
        Settings.putStr("ltx_direction", direction); Settings.putStr("ltx_len", length); Settings.putStr("ltx_fps", fps)
        Settings.putStr("ltx_size", size); Settings.putStr("ltx_nsfw", if (nsfw) "1" else "0")
    }
    fun addRows(o: JsonObject) {
        o["items"].objs().forEach {
            val p = it["path"].s()
            val rel = it["src_url"].sOrNull() ?: it["rel_path"].s(p)
            AnimPicks.add(GalleryItem(id = p, relPath = rel, absPath = p, displayName = it["display_name"].s(p.substringAfterLast('/').substringAfterLast('\\')), bucket = "import", instance = "local"))
        }
    }
    val pick = rememberFilePicker { files ->
        if (files.isEmpty()) return@rememberFilePicker
        scope.launch { runCatching { Forge.upload("/api/ltx/import-upload", files) }.onSuccess { addRows(it); note = "Uploaded ${it["count"].i()} still(s)."; bad = false }.onFailure { note = Forge.friendly(it); bad = true } }
    }
    suspend fun vision(refresh: Boolean): Boolean {
        val paths = AnimPicks.items.map { it.absPath }
        if (paths.isEmpty()) { visNote = "Pick stills first."; return false }
        val prev = paths.filter { !prompts[it].isNullOrBlank() }.associateWith { prompts[it]!! }
        return runCatching {
            val o = Forge.postMap("/api/ltx/vision-prompt", mapOf("paths" to paths, "dry_run" to dry, "refresh" to refresh, "previous_prompts" to prev, "guidance" to direction.trim()))
            visNote = if (o["position"].i() > 0) "✍ Prompt queued (jumped ahead of ${o["position"].i()} job(s))…" else "✍ Writing the prompt…"
            val j = Forge.waitJob(o["job_id"].s()) { st, _ -> visNote = if (st == "running") "✍ Qwen is writing the prompt…" else "✍ Prompt waiting for the GPU…" }
            if (j["status"].s() != "done") throw ForgeError("Prompt ${j["status"].s()}: ${j["error"].s()}")
            var n = 0
            j["result"].obj()["prompts"].objs().forEach { r ->
                val vp = r["vision_prompt"].s()
                val src = r["source"].s().replace('\\', '/')
                if (vp.isNotBlank()) paths.filter { it.replace('\\', '/') == src }.forEach { prompts[it] = vp; n++ }
            }
            visNote = "${if (refresh) "New prompt" else "Prompt"} ready ($n still(s))"
            n > 0
        }.getOrElse { visNote = Forge.friendly(it); false }
    }
    LaunchedEffect(Unit) {
        runCatching { Forge.get("/api/ltx/logger") }.onSuccess { logOn = it["enabled"].sOrNull() != "false" }
        runCatching { Forge.get("/api/ltx/folders") }.onSuccess { o -> folders = o["folders"].objs().map { it["path"].s() } }
        runCatching { Forge.get("/api/ltx/stack") }.onSuccess { d ->
            stack = "UNET: ${d["model"].obj()["comfy_name"].s(d["model"].obj()["name"].s("?"))} · VAE: ${d["vae"].obj()["name"].s("?")}"
        }
    }
    LaunchedEffect(jobId) {
        if (jobId.isBlank()) return@LaunchedEffect
        val j = Forge.waitJob(jobId, 7 * 24 * 3600_000L) { st, place -> note = if (st == "running") "Rendering…" else "Waiting in the line" + if (place > 0) " (#$place)" else "…" }
        if (j["status"].s() == "done") {
            val rows = j["result"].obj()["results"].objs()
            outputs = rows.filter { it["out"].s().isNotBlank() && it["error"].sOrNull() == null }
            note = "Done: ${outputs.size} clip(s)" + if (rows.size > outputs.size) " · ${rows.size - outputs.size} failed" else ""
            bad = rows.size > outputs.size
            if (outputs.isNotEmpty()) bigId = jobId
        } else { note = if (j["status"].s() == "gone") "Finished — see History." else "Job ${j["status"].s()}: ${j["error"].s()}"; bad = j["status"].s() != "gone" }
        jobId = ""
    }
    Page(Screen.LTX, modifier) {
        PromptStylePicker("vision")
        Hint("Still → LTX 2.3 → video. Long-press pictures in the Gallery ▸ Send to Anim, or upload here. Qwen writes the motion prompt, or you write it.")
        if (stack.isNotBlank()) Hint(stack + " · LoRAs baked in: DaSiWa Bodyphysics 0.8 + Multi-step reasoning 0.6")
        Buttons {
            OutlinedButton(onClick = { pick(arrayOf("image/*")) }) { Text("📤 Upload stills") }
            OutlinedButton(onClick = {
                askPath.show("Path on the Forge PC (a picture or a folder)", "D:\\pictures\\set1") { p ->
                    if (p.isNotBlank()) scope.launch {
                        runCatching { Forge.postLong("/api/ltx/import-local", mapOf("path" to p, "recursive" to true, "stage_copy" to true)) }
                            .onSuccess { addRows(it); note = "Loaded ${it["count"].i()} still(s)."; bad = false }.onFailure { note = Forge.friendly(it); bad = true }
                    }
                }
            }) { Text("📂 From path…") }
            TextButton(onClick = { AnimPicks.clear(); prompts.clear() }, enabled = AnimPicks.items.isNotEmpty()) { Text("✖ Clear") }
        }
        if (folders.isNotEmpty()) Choice("Saved folders (adds its stills)", listOf("" to "—") + folders.map { it to it }, "", { f ->
            if (f.isNotBlank()) scope.launch { runCatching { Forge.get("/api/ltx/folder-images?path=${enc(f)}") }.onSuccess { addRows(it); note = "Added ${it["count"].i()} still(s)."; bad = false }.onFailure { note = Forge.friendly(it); bad = true } }
        })
        Hint(if (AnimPicks.items.isEmpty()) "No stills picked." else "${AnimPicks.items.size} still(s). The motion prompt box is for the first one.")
        PickStrip(AnimPicks.items.map { it.relPath }, onRemove = { i -> AnimPicks.items.getOrNull(i)?.let { prompts.remove(it.absPath); AnimPicks.remove(it) } })
        Section("Vision / motion prompt") {
            Field("🎯 Direction (optional): what you want to happen", direction, { direction = it; save() }, minLines = 2)
            Buttons {
                Button(onClick = { scope.launch { vision(true) } }, enabled = AnimPicks.items.isNotEmpty()) { Text("Refresh prompt") }
                OutlinedButton(onClick = { scope.launch { vision(false) } }, enabled = AnimPicks.items.isNotEmpty()) { Text("From still meta") }
            }
            StatusLine(visNote)
            val first = AnimPicks.items.firstOrNull()?.absPath
            if (first != null) Field("Motion prompt (first still)", prompts[first].orEmpty(), { prompts[first] = it }, minLines = 4)
        }
        ChipChoice("Video length", listOf("6" to "6 s", "8" to "8 s", "10" to "10 s"), length, { length = it; save() })
        ChipChoice("Frame rate", listOf("30" to "30 fps", "60" to "60 fps (smooth)"), fps, { fps = it; save() })
        Choice("Size", LTX_SIZES, size, { size = it; save() })
        Field("Run id (blank = new)", runId, { runId = it })
        CheckRow("Dry-run", dry) { dry = it }
        CheckRow("NSFW model (off = SFW distilled base)", nsfw) { nsfw = it; save() }
        logOn?.let { on ->
            CheckRow("Log history", on) { v ->
                scope.launch { runCatching { Forge.post("/api/ltx/logger", "enabled" to v) }.onSuccess { logOn = v } }
            }
        }
        QueueActions(enabled = !busy, canAdd = AnimPicks.items.isNotEmpty(), addLabel = if (busy) "Adding…" else if (AnimPicks.items.isEmpty()) "Add to queue" else "Add ${AnimPicks.items.size} to queue", onAdd = {
            busy = true
            scope.launch {
                val paths = AnimPicks.items.map { it.absPath }
                if (paths.any { prompts[it].isNullOrBlank() }) { note = "Writing motion prompts first…"; bad = false; vision(false) }
                runCatching {
                    Forge.postMap("/api/ltx/run", mapOf("paths" to paths, "run_id" to runId.trim().ifBlank { null }, "dry_run" to dry, "extra_lora_names" to emptyList<String>(),
                        "vision_prompts" to paths.filter { !prompts[it].isNullOrBlank() }.associateWith { prompts[it]!!.trim() },
                        "seconds" to (length.toIntOrNull() ?: 6), "size" to size, "smooth" to (fps == "60"), "nsfw" to nsfw, "hold" to true))
                }.onSuccess { o -> jobId = o["job_id"].s(); note = if (o["position"].i() > 0) "Queued (${o["position"].i()} ahead)." else "Started."; bad = false }
                    .onFailure { note = Forge.friendly(it); bad = true }
                busy = false
            }
        })
        LtxProgress()
        OutlinedButton(onClick = {
            ask.show("🛑 Cancel the video?", "Stop the video that is rendering now. Your waiting line stays.", "Cancel it", true) {
                scope.launch { runCatching { Forge.post("/api/ltx/cancel") }.onSuccess { note = "Cancelling…" } }
            }
        }) { Text("🛑 Cancel the running video") }
        StatusLine(note, bad)
        if (outputs.isNotEmpty()) Section("Outputs of your last run") {
            outputs.forEach { o ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("🎞 " + o["pretty"].s(o["out"].s().substringAfterLast('\\').substringAfterLast('/')), Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                    TextButton(onClick = { playing = o["out"].s() }) { Text("▶ Play") }
                }
            }
            if (bigId.isNotBlank()) {
                Hint("🎬 Like it? Re-run the same clip at full size (about 35–45 min).")
                Choice("Full size", listOf("832x1216" to "Tall 832×1216 (2:3)", "1216x832" to "Wide 1216×832 (3:2)", "960x960" to "Square 960×960"), bigSize, { bigSize = it })
                Buttons {
                    Button(onClick = {
                        scope.launch {
                            runCatching { Forge.post("/api/video/queue/${enc(bigId)}/rerun-size", "size" to bigSize) }
                                .onSuccess { o -> note = "Full-size rerun queued (${o["job_id"].s()} · $bigSize)."; bad = false; bigId = "" }.onFailure { note = Forge.friendly(it); bad = true }
                        }
                    }) { Text("🧪 Grow") }
                    TextButton(onClick = { bigId = "" }) { Text("Spare it") }
                }
            }
        }
        VideoHistory(onNavigate)
    }
    playing?.let { VideoDialog(it) { playing = null } }
    AskDialog(ask)
    AskTextDialog(askPath)
}
