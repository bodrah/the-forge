package org.theforge.app

import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject

/**
 * Quick Conjure file import, the same rules as the web and desktop app:
 * .json (a list of prompts, or {"defaults": {...}, "jobs": [...]}), .txt (blocks
 * split by a line of --- or a blank line, "field: value" lines at the top of a
 * block, the rest is the prompt) and .csv (a header row of field names).
 * Every prompt becomes its own job. A field a prompt leaves out uses this
 * page's setting. The Forge's /api/quickgen/import does the queueing.
 */
object QcImport {
    private val ALIASES = mapOf(
        "prompt" to listOf("prompt", "positive", "text"), "negative" to listOf("negative", "negative_prompt"),
        "count" to listOf("count", "images", "image_count"), "seed" to listOf("seed"),
        "checkpoint" to listOf("checkpoint", "model", "ckpt"), "loras" to listOf("loras", "lora"),
        "character" to listOf("character", "character_name", "folder"), "width" to listOf("width"),
        "height" to listOf("height"), "size" to listOf("size", "resolution"), "steps" to listOf("steps"),
        "cfg" to listOf("cfg"), "box" to listOf("box", "machine", "render_box", "gpu_box"),
        "civitai" to listOf("civitai", "civitai_mode", "civitai_rating", "buzz"),
    )

    fun canon(key: String): String {
        val k = key.trim().lowercase().replace(Regex("[\\s-]+"), "_")
        return ALIASES.entries.firstOrNull { k in it.value }?.key ?: ""
    }

    private fun csvRows(text: String): List<List<String>> {
        val rows = mutableListOf<List<String>>(); var row = mutableListOf<String>(); val cell = StringBuilder()
        var quoted = false; var i = 0
        while (i < text.length) {
            val c = text[i]
            if (quoted) {
                if (c == '"' && i + 1 < text.length && text[i + 1] == '"') { cell.append('"'); i++ }
                else if (c == '"') quoted = false else cell.append(c)
            } else when (c) {
                '"' -> quoted = true
                ',' -> { row.add(cell.toString()); cell.clear() }
                '\n' -> { row.add(cell.toString()); rows.add(row); row = mutableListOf(); cell.clear() }
                '\r' -> {}
                else -> cell.append(c)
            }
            i++
        }
        if (cell.isNotEmpty() || row.isNotEmpty()) { row.add(cell.toString()); rows.add(row) }
        return rows.filter { r -> r.any { it.isNotBlank() } }
    }

    /** Any import file → {"defaults": {...}, "jobs": [...]} (raw values; the Forge normalises them). */
    fun toPayload(fileName: String, raw: String): JsonObject {
        val text = raw.removePrefix("﻿").replace("\r\n", "\n").replace("\r", "\n")
        val name = fileName.lowercase()
        if (name.endsWith(".json")) {
            val el = ForgeApi.json.parseToJsonElement(text)
            return (el as? JsonObject) ?: toJson(mapOf("jobs" to el)).obj()
        }
        val defaults = mutableMapOf<String, Any?>()
        val jobs = mutableListOf<Map<String, Any?>>()
        if (name.endsWith(".csv")) {
            val rows = csvRows(text)
            if (rows.isEmpty()) throw ForgeError("The CSV is empty.")
            val head = rows[0].map { canon(it) }
            val hasHead = "prompt" in head
            for (r in rows.drop(if (hasHead) 1 else 0)) {
                if (hasHead) jobs.add(head.indices.filter { head[it].isNotBlank() && it < r.size }.associate { head[it] to r[it] })
                else jobs.add(mapOf("prompt" to r[0]))
            }
        } else {
            val body = text.split("\n").filterNot { it.trimStart().startsWith("#") }.joinToString("\n")
            val rule = Regex("(?m)^[ \\t]*(?:-{3,}|={3,})[ \\t]*$")
            val blocks = when {
                rule.containsMatchIn(body) -> body.split(rule)
                Regex("\\n\\s*\\n").containsMatchIn(body.trim()) -> body.trim().split(Regex("\\n\\s*\\n"))
                else -> body.split("\n")
            }
            val field = Regex("^\\s*([A-Za-z_ -]+?)\\s*[:=]\\s*(.*)$")
            for (blk in blocks) {
                val o = mutableMapOf<String, Any?>(); val rest = mutableListOf<String>(); var isDefaults = false
                for (ln in blk.split("\n")) {
                    val m = field.find(ln)
                    val started = rest.any { it.isNotBlank() }
                    val key = m?.groupValues?.get(1)?.trim()?.lowercase().orEmpty()
                    val c = if (m != null) canon(m.groupValues[1]) else ""
                    when {
                        m != null && !started && key == "defaults" -> isDefaults = true
                        m != null && !started && c.isNotBlank() -> if (c == "prompt") rest.add(m.groupValues[2]) else o[c] = m.groupValues[2]
                        else -> rest.add(ln)
                    }
                }
                val prompt = rest.joinToString(" ").replace(Regex("\\s+"), " ").trim()
                if (isDefaults) { defaults.putAll(o); continue }
                if (prompt.isNotBlank()) { o["prompt"] = prompt; jobs.add(o) }
            }
        }
        return toJson(mapOf("defaults" to defaults, "jobs" to jobs)).obj()
    }

    /** The page's settings under the file's own defaults: a field the file leaves out uses the page. */
    fun withPage(payload: JsonObject, page: Map<String, Any?>): JsonObject {
        val fileDefaults = payload["defaults"].obj()
        val merged = page.filterValues { it != null && it != "" }.mapValues { toJson(it.value) } + fileDefaults
        return JsonObject(payload + ("defaults" to JsonObject(merged)))
    }
}

/**
 * The three import buttons: 📥 Queue a file · ⚡ Rush a file (front of the line, in file order) · 🔒 File to jail.
 * `page()` gives this page's settings for the fields a prompt leaves out.
 */
@Composable
fun ImportButtons(page: () -> Map<String, Any?>) {
    val scope = rememberCoroutineScope()
    var mode by remember { mutableStateOf("queue") }
    var note by remember { mutableStateOf<String?>(null) }
    var bad by remember { mutableStateOf(false) }
    var plan by remember { mutableStateOf<Pair<JsonObject, String>?>(null) }
    val pick = rememberFilePicker { files ->
        val f = files.firstOrNull() ?: return@rememberFilePicker
        scope.launch {
            runCatching {
                val payload = QcImport.withPage(QcImport.toPayload(f.name, f.bytes.toString(Charsets.UTF_8)), page())
                val dry = Forge.postLongRaw("/api/quickgen/import?dry_run=1", payload.toString())
                val ok = dry["results"].objs().count { it["ok"].b() }
                val skipped = dry["results"].objs().filter { it["skipped"].sOrNull() != null }
                val summary = buildString {
                    append("${f.name}: ${dry["prompts"].i()} prompt(s). ")
                    append("$ok will be ")
                    append(when (mode) { "rush" -> "rushed to the FRONT of the line"; "jail" -> "put in jail"; else -> "queued" })
                    append(".")
                    if (skipped.isNotEmpty()) append(" ${skipped.size} skipped (e.g. ${skipped.first()["skipped"].s()}).")
                }
                plan = payload to summary
            }.onFailure { note = Forge.friendly(it); bad = true }
        }
    }
    Section("📥 Import prompts from a file") {
        Hint("A .json, .txt or .csv file. Every prompt becomes its own job. A field a prompt leaves out uses this page's setting.")
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            val pad = PaddingValues(horizontal = 6.dp)
            OutlinedButton(onClick = { mode = "queue"; pick(arrayOf("*/*")) }, modifier = Modifier.weight(1f), contentPadding = pad) { Text("📥 Queue", maxLines = 1) }
            OutlinedButton(onClick = { mode = "rush"; pick(arrayOf("*/*")) }, modifier = Modifier.weight(1f), contentPadding = pad) { Text("⚡ Rush", maxLines = 1) }
            OutlinedButton(onClick = { mode = "jail"; pick(arrayOf("*/*")) }, modifier = Modifier.weight(1f), contentPadding = pad) { Text("🔒 Jail", maxLines = 1) }
        }
        Hint("Queue = the end of the line · Rush = the front, in file order · Jail = held until released.")
        StatusLine(note, bad)
    }
    plan?.let { (payload, summary) ->
        AlertDialog(
            onDismissRequest = { plan = null },
            title = { Text("Import") },
            text = { Text(summary) },
            confirmButton = {
                TextButton(onClick = {
                    plan = null
                    scope.launch {
                        runCatching {
                            val q = when (mode) { "rush" -> "?front=1"; "jail" -> "?jail=1"; else -> "" }
                            val r = Forge.postLongRaw("/api/quickgen/import$q", payload.toString())
                            var moveErr = ""
                            // An older Forge ignores ?front=1: move the jobs up now, in file order.
                            if (mode == "rush" && !r["front"].b()) {
                                val ids = r["results"].objs().sortedBy { it["n"].i() }.flatMap { it["job_ids"].strings() }.filter { it.isNotBlank() }
                                moveErr = Forge.bringToFront(ids)
                            }
                            "${when (mode) { "rush" -> "⚡ Rushed to the front:"; "jail" -> "Put in jail:"; else -> "Queued" }} ${r["queued"].i()} prompt(s) = ${r["images"].i()} image(s)" +
                                (if (r["skipped"].i() > 0) " · ${r["skipped"].i()} skipped" else "") +
                                (if (r["failed"].i() > 0) " · ${r["failed"].i()} failed" else "") +
                                (if (moveErr.isNotBlank()) " · could not move all to the front ($moveErr)" else "")
                        }.onSuccess { note = it; bad = false }.onFailure { note = Forge.friendly(it); bad = true }
                    }
                }) { Text(when (mode) { "rush" -> "⚡ Rush"; "jail" -> "🔒 Jail"; else -> "Queue" }) }
            },
            dismissButton = { TextButton(onClick = { plan = null }) { Text("Back") } },
        )
    }
}
