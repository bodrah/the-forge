package org.theforge.app

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch

/** The CFG a model family wants (same table as the desktop app). */
fun cfgForFamily(profile: String?): Float = when (profile?.lowercase()?.trim()) {
    "krea2", "k2", "kroma", "chimera" -> 1f
    else -> 4f
}

/** "illustrious\\foo.safetensors" → "foo". */
fun shortModel(ref: String): String = ref.substringAfterLast('\\').substringAfterLast('/').substringBeforeLast('.')

/**
 * Box + model + LoRAs for one screen, remembered under `prefix`.
 * `firstLabel` (e.g. "— box default —") adds a blank first choice for the model.
 */
class ModelState(private val prefix: String, private val firstLabel: String? = null) {
    var boxes by mutableStateOf<List<ForgeInstance>>(emptyList())
    var box by mutableStateOf(Settings.str("${prefix}_box"))
    var lists by mutableStateOf<CheckpointList?>(null)
    var model by mutableStateOf(Settings.str("${prefix}_model"))
    val loras = mutableStateListOf<Pair<String, Float>>()
    var choices by mutableStateOf<List<LoraChoice>>(emptyList())
    var error by mutableStateOf<String?>(null)

    init {
        Settings.str("${prefix}_loras").split('|').forEach {
            val p = it.split("::")
            if (p.size == 2 && p[0].isNotBlank()) loras.add(p[0] to (p[1].toFloatOrNull() ?: 1f))
        }
    }

    fun profile(): String? = lists?.familyOf(model.ifBlank { lists?.current.orEmpty() })
    fun loraNames(): List<String> = loras.map { "${it.first}::${it.second}" }
    fun save() {
        Settings.putStr("${prefix}_box", box)
        Settings.putStr("${prefix}_model", model)
        Settings.putStr("${prefix}_loras", loraNames().joinToString("|"))
    }

    suspend fun load() {
        try {
            boxes = ForgeApi.instances().filter { it.enabled }
            lists = ForgeApi.checkpoints(box.ifBlank { null })
            if (model.isBlank() && firstLabel == null) model = lists?.current.orEmpty()
            choices = ForgeApi.loras(profile(), box.ifBlank { null }).items
            error = null
        } catch (e: Exception) {
            error = Forge.friendly(e)
        }
    }

    suspend fun reloadLoras() {
        runCatching { ForgeApi.loras(profile(), box.ifBlank { null }).items }.onSuccess { choices = it }
    }
}

/** Box, model and LoRA chips, as one block. onModel fires after a model change (e.g. to set CFG). */
@Composable
fun ModelPicker(state: ModelState, showBox: Boolean = true, firstLabel: String? = null, onModel: (String?) -> Unit = {}) {
    val scope = rememberCoroutineScope()
    var adding by remember { mutableStateOf(false) }
    LaunchedEffect(state) { if (state.lists == null) state.load() }
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        if (showBox && state.boxes.size > 1) {
            Choice("Render box", listOf("" to "default box") + state.boxes.map { it.id to it.name }, state.box, { b ->
                state.box = b; state.save()
                scope.launch { state.load() }
            })
        }
        val names = state.lists?.names.orEmpty()
        Choice("Model", (if (firstLabel != null) listOf("" to firstLabel) else emptyList()) + names.map { it to shortModel(it) },
            state.model, { m ->
                state.model = m; state.save()
                onModel(state.profile())
                scope.launch { state.reloadLoras() }
            })
        state.loras.forEachIndexed { i, (file, w) ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("🧩 " + shortModel(file), Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                OutlinedTextField(value = w.toString(), onValueChange = { v -> v.toFloatOrNull()?.let { state.loras[i] = file to it; state.save() } },
                    singleLine = true, modifier = Modifier.width(90.dp))
                TextButton(onClick = { state.loras.removeAt(i); state.save() }) { Text("✕") }
            }
        }
        OutlinedButton(onClick = { adding = true }) { Text("➕ Add LoRA") }
        StatusLine(state.error, true)
    }
    if (adding) LoraPickDialog(state.choices, state.loras.map { it.first }.toSet(), onPick = { c ->
        state.loras.add(c.filename to 1f); state.save(); adding = false
    }, onClose = { adding = false })
}

@Composable
fun LoraPickDialog(all: List<LoraChoice>, taken: Set<String>, onPick: (LoraChoice) -> Unit, onClose: () -> Unit) {
    var q by remember { mutableStateOf("") }
    val shown = remember(all, q, taken) {
        val t = q.lowercase().split(' ').filter { it.isNotBlank() }
        all.filter { it.filename !in taken && (t.isEmpty() || t.all { w -> it.filename.lowercase().contains(w) }) }
            .sortedWith(compareBy({ !it.compatible }, { shortModel(it.filename).lowercase() }))
    }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("Add a LoRA") },
        text = {
            Column {
                OutlinedTextField(value = q, onValueChange = { q = it }, singleLine = true, placeholder = { Text("Search") }, modifier = Modifier.fillMaxWidth())
                LazyColumn(Modifier.heightIn(max = 380.dp)) {
                    items(shown.take(200), key = { it.filename }) { c ->
                        TextButton(onClick = { onPick(c) }, modifier = Modifier.fillMaxWidth()) {
                            Text(shortModel(c.filename) + if (c.compatible) "" else "  (may not fit)", maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.fillMaxWidth())
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onClose) { Text("Close") } },
    )
}
