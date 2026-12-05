package org.theforge.app

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject

/**
 * "Something The Forge needs is missing" — the same server routes the web page uses.
 *
 * Anima offers: a new Anima model whose VAE, text encoder or Turbo LoRA is missing.
 * "missing" offers: ComfyUI refused a job because a model file or a node pack is
 * missing. The server found where to get it. "Get them" puts each file in the right
 * folder under the right name, adds node packs, then puts the refused jobs back in
 * the queue. Owner only; each offer shows once per app run.
 */
private val shownOffers = mutableSetOf<String>()

@Composable
fun MissingOfferHost() {
    if (Session.role != "owner") return
    var offer by remember { mutableStateOf<JsonObject?>(null) }
    var civitaiKey by remember { mutableStateOf(false) }

    LaunchedEffect(Unit) {
        delay(5_000)
        while (true) {
            if (offer == null) {
                try {
                    val j = Forge.get("/api/requirements/offers")
                    val o = j["offers"].objs().firstOrNull { it["id"].s() !in shownOffers }
                    if (o != null) {
                        shownOffers += o["id"].s()
                        civitaiKey = j["civitai_key"].b()
                        offer = o
                    }
                } catch (e: ForgeError) {
                    if (e.rejected || e.friendly.contains("not allowed")) return@LaunchedEffect
                } catch (_: Exception) { /* offline: try again later */ }
            }
            delay(20_000)
        }
    }

    offer?.let { o -> MissingOfferDialog(o, civitaiKey, onClose = { offer = null }) }
}

@Composable
private fun MissingOfferDialog(start: JsonObject, civitaiKey: Boolean, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    val id = start["id"].s()
    val isMissing = start["kind"].s() == "missing"
    var o by remember { mutableStateOf(start) }
    var status by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var finished by remember { mutableStateOf(false) }
    var failed by remember { mutableStateOf(false) }
    var started by remember { mutableStateOf(false) }

    val title = if (isMissing) o["title"].s("Something is missing") else {
        val n = o["missing"].list().size
        "Your Anima model needs $n more file" + if (n == 1) "" else "s"
    }
    val intro = if (isMissing) o["intro"].s() else {
        val model = o["model"].s()
        (if (model.isNotBlank()) "“$model” " else "Anima models ") +
            "cannot make pictures without these. The Forge can download them for you now."
    }
    val rows = if (isMissing) o["items"].objs() else o["missing"].objs()
    val needKey = !civitaiKey && rows.any { it["needs_civitai"].b() }
    val canGet = if (isMissing) o["can_get"].b() else true

    suspend fun follow() {
        while (true) {
            delay(2_500)
            val s = try { Forge.get("/api/requirements/offers/$id") } catch (e: Exception) {
                status = "Lost contact with The Forge. It keeps working."
                busy = false
                return
            }
            o = s
            if (s["status"].s() == "working") { status = "Working…"; continue }
            status = s["result"].s()
            failed = s["status"].s() == "failed"
            finished = !failed
            busy = false
            return
        }
    }

    fun go() {
        busy = true
        failed = false
        status = "Starting…"
        scope.launch {
            try {
                val r = Forge.post("/api/requirements/offers/$id/download")
                if (isMissing) {
                    if (!r["ok"].b()) {
                        status = r["error"].s("Could not start.")
                        busy = false
                        return@launch
                    }
                    started = true
                    r["offer"].obj().takeIf { it.isNotEmpty() }?.let { o = it }
                    status = "Working…"
                    follow()
                } else {
                    val parts = mutableListOf<String>()
                    r["started"].strings().takeIf { it.isNotEmpty() }?.let { parts += "Downloading: " + it.joinToString(", ") }
                    r["needs_civitai_key"].strings().takeIf { it.isNotEmpty() }?.let { parts += "Still needs your CivitAI key: " + it.joinToString(", ") }
                    r["failed"].strings().takeIf { it.isNotEmpty() }?.let { parts += "Could not start: " + it.joinToString("; ") }
                    status = parts.joinToString(". ").ifBlank { "Nothing to download." }
                    finished = true
                    busy = false
                }
            } catch (e: ForgeError) {
                status = "Could not start: " + e.friendly
                busy = false
            } catch (e: Exception) {
                status = "Could not start: " + (e.message ?: "error")
                busy = false
            }
        }
    }

    AlertDialog(
        onDismissRequest = {},
        title = { Text(title) },
        text = {
            Column(Modifier.heightIn(max = 420.dp).verticalScroll(rememberScrollState())) {
                Text(intro, style = MaterialTheme.typography.bodyMedium)
                Spacer(Modifier.height(10.dp))
                rows.forEach { x ->
                    val mark = when (x["state"].s()) { "done" -> "✓ "; "error" -> "✗ "; else -> "" }
                    val size = x["size_mb"].sOrNull()?.let { " — $it MB" } ?: ""
                    Text(mark + x["display_name"].s("?") + size, fontWeight = FontWeight.SemiBold)
                    x["folder"].sOrNull()?.let { Text("goes in: models/$it", style = MaterialTheme.typography.bodySmall) }
                    if (x["action"].s() == "manual") {
                        x["note"].sOrNull()?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
                    } else {
                        x["where"].sOrNull()?.takeIf { it.isNotBlank() }?.let { Text("from $it", style = MaterialTheme.typography.bodySmall) }
                    }
                    if (x["action"].s() != "manual") {
                        x["warn"].sOrNull()?.takeIf { it.isNotBlank() }?.let {
                            Text("⚠ $it", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                        }
                    }
                    x["progress"].sOrNull()?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
                    if (x["state"].s() == "error") {
                        x["error"].sOrNull()?.takeIf { it.isNotBlank() }?.let {
                            Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                        }
                    }
                    Spacer(Modifier.height(8.dp))
                }
                if (needKey) {
                    Text(
                        "A file from CivitAI needs your free CivitAI key. Add it in The Vault > The Keyring. The other files come without it.",
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
                if (status.isNotBlank()) {
                    Spacer(Modifier.height(8.dp))
                    Text(status, style = MaterialTheme.typography.bodyMedium)
                }
            }
        },
        confirmButton = {
            if (canGet && !finished) {
                TextButton(onClick = { go() }, enabled = !busy) {
                    Text(if (failed) "↻ Try again" else if (isMissing) "⬇ Get them" else "⬇ Download them")
                }
            }
        },
        dismissButton = {
            TextButton(onClick = {
                if (!started && !finished && !busy) {
                    scope.launch { runCatching { Forge.post("/api/requirements/offers/$id/dismiss") } }
                }
                onClose()
            }) { Text(if (started || finished || busy) "Close" else "Not now") }
        },
    )
}
