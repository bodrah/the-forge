package org.theforge.app

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject

/**
 * Monster Lab ▸ Grow videos (same as the web): pick finished videos, choose how big, queue them. The picture
 * is grown with 4x-UltraSharp and the original sound is put back. Videos come from any video History
 * (🐉 Grow), from the list here, or from an upload.
 */
@Composable
fun GrowVideosSection(onQueued: () -> Unit) {
    var mode by remember { mutableStateOf("match") }
    var library by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var showLib by remember { mutableStateOf(false) }
    var note by remember { mutableStateOf<String?>(null) }
    var bad by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val pick = rememberFilePicker { files ->
        if (files.isEmpty()) return@rememberFilePicker
        scope.launch {
            note = "Uploading ${files.size} video(s)…"; bad = false
            runCatching { Forge.upload("/api/upscale/video/upload", files) }.onSuccess { o ->
                o["items"].objs().forEach { LabVideos.add(toJson(mapOf("path" to it["path"].s(), "file" to it["filename"].s(), "upload" to true)).obj()) }
                val errs = o["errors"].strings()
                note = "Uploaded ${o["items"].list().size}." + if (errs.isNotEmpty()) "\n" + errs.joinToString("\n") else ""
                bad = errs.isNotEmpty()
            }.onFailure { note = Forge.friendly(it); bad = true }
        }
    }
    LaunchedEffect(showLib) {
        if (showLib) runCatching { Forge.get("/api/ltx/history?limit=200") }.onSuccess { library = it["items"].objs().filter { r -> r["src"].sOrNull() != null } }
    }
    Section("Grow videos") {
        Hint("Pick finished videos, choose how big, and queue them. Long videos grow in passes.")
        ChipChoice("How big", listOf("match" to "Match (832×1216)", "2x" to "Double (2x)", "4x" to "Four times (4x)"), mode, { mode = it })
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = { showLib = !showLib }, modifier = Modifier.weight(1f)) { Text(if (showLib) "Hide the list" else "🎞 Pick videos", maxLines = 1) }
            OutlinedButton(onClick = { pick(arrayOf("video/*", "image/webp", "image/gif")) }, modifier = Modifier.weight(1f)) { Text("📤 Upload…", maxLines = 1) }
        }
        // The library list: a framed, scrolling box so it never pushes the rest of the page away.
        if (showLib) OutlinedCard(Modifier.fillMaxWidth()) {
            Column(Modifier.heightIn(max = 320.dp).verticalScroll(rememberScrollState()).padding(4.dp)) {
                if (library.isEmpty()) Hint("No finished videos yet.", Modifier.padding(8.dp))
                library.forEach { r ->
                    val on = LabVideos.items.any { it["prompt_id"].s() == r["prompt_id"].s() && r["prompt_id"].s().isNotBlank() }
                    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth().clickable {
                        if (!on) LabVideos.add(r) else LabVideos.items.removeAll { it["prompt_id"].s() == r["prompt_id"].s() }
                    }) {
                        Checkbox(checked = on, onCheckedChange = null, modifier = Modifier.padding(8.dp))
                        Column(Modifier.weight(1f)) {
                            Text(r["file"].s("video"), maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
                            Hint(listOfNotNull(r["size"].sOrNull(), r["frames"].sOrNull()?.let { f -> "${f.substringBefore('.')}f" }).joinToString(" · "))
                        }
                    }
                }
            }
        }
        if (LabVideos.items.isNotEmpty()) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("${LabVideos.items.size} picked", style = MaterialTheme.typography.labelLarge, modifier = Modifier.weight(1f))
                TextButton(onClick = { LabVideos.items.clear() }) { Text("✖ Clear") }
            }
            LabVideos.items.forEachIndexed { i, v ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text((if (v["upload"].b()) "📤 " else "🎞 ") + v["file"].s("video"), Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis,
                        style = MaterialTheme.typography.bodySmall)
                    TextButton(onClick = { LabVideos.items.removeAt(i) }) { Text("✕") }
                }
            }
        }
        Button(onClick = {
            busy = true
            scope.launch {
                val items = LabVideos.items.map { v ->
                    if (v["prompt_id"].s().isNotBlank() && !v["upload"].b()) mapOf("prompt_id" to v["prompt_id"].s(), "label" to v["file"].s())
                    else mapOf("path" to v["path"].s(), "label" to v["file"].s())
                }
                runCatching { Forge.postMap("/api/upscale/video/add", mapOf("items" to items, "mode" to mode)) }.onSuccess { o ->
                    val n = o["added"].list().size; val errs = o["errors"].strings()
                    if (n > 0) LabVideos.items.clear()
                    note = "$n video(s) queued to grow." + if (errs.isNotEmpty()) "\n" + errs.joinToString("\n") else ""
                    bad = errs.isNotEmpty() && n == 0
                    onQueued()
                }.onFailure { note = Forge.friendly(it); bad = true }
                busy = false
            }
        }, enabled = !busy && LabVideos.items.isNotEmpty(), modifier = Modifier.fillMaxWidth().height(50.dp)) {
            Text(if (LabVideos.items.isEmpty()) "🐉 Make My Monster Grow" else "🐉 Grow ${LabVideos.items.size} video(s)")
        }
        StatusLine(note, bad)
    }
}

/** Monster Lab ▸ Mix pictures: 2–5 pictures in, one picture out. Picture 1 sets the shape. */
@Composable
fun MixSection(onQueued: () -> Unit) {
    var instruction by remember { mutableStateOf(Settings.str("mix_text")) }
    var qty by remember { mutableStateOf("1") }
    var note by remember { mutableStateOf<String?>(null) }
    var bad by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val pick = rememberFilePicker { files ->
        if (files.isEmpty()) return@rememberFilePicker
        scope.launch { runCatching { Forge.upload("/api/edit/upload", files) }.onSuccess { Picks.addTo(Picks.mix, uploadedItems(it), 5) }.onFailure { note = Forge.friendly(it); bad = true } }
    }
    Section("Mix pictures — up to 5 into one") {
        Hint("Pick 2 to 5 pictures (long-press in the Gallery ▸ Mix, or upload). Refer to them by number: \"put the woman from picture 1 into the room from picture 2\". Picture 1 sets the shape.")
        Row(verticalAlignment = Alignment.CenterVertically) {
            OutlinedButton(onClick = { pick(arrayOf("image/*")) }, enabled = Picks.mix.size < 5) { Text("📤 Choose pictures…") }
            Spacer(Modifier.weight(1f))
            Text("${Picks.mix.size} of 5", style = MaterialTheme.typography.labelLarge)
            TextButton(onClick = { Picks.mix.clear() }, enabled = Picks.mix.isNotEmpty()) { Text("✖") }
        }
        if (Picks.mix.isNotEmpty()) PickStrip(Picks.mix.map { it.relPath }, onRemove = { Picks.mix.removeAt(it) })
        Field("What should it be?", instruction, { instruction = it; Settings.putStr("mix_text", it) }, minLines = 2)
        NumGrid(listOf(Num("How many tries", qty, { qty = it })), perRow = 2)
        MainButton(if (Picks.mix.size < 2) "✨ Mix them (pick 2 or more)" else "✨ Mix ${Picks.mix.size} pictures",
            enabled = Picks.mix.size >= 2 && instruction.isNotBlank()) {
            scope.launch {
                runCatching { Forge.postMap("/api/merge/run", mapOf("paths" to Picks.mix.map { it.absPath }, "instruction" to instruction.trim(), "qty" to (qty.toIntOrNull() ?: 1).coerceIn(1, 8))) }
                    .onSuccess { o -> note = "Queued (${o["job_id"].s()}): ${Picks.mix.size} in, 1 out."; bad = false; onQueued() }
                    .onFailure { note = Forge.friendly(it); bad = true }
            }
        }
        StatusLine(note, bad)
    }
}
