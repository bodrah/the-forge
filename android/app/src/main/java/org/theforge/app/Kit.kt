package org.theforge.app

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import android.widget.MediaController
import android.widget.VideoView
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import coil.compose.AsyncImage
import kotlinx.coroutines.launch

/*
 * Small building blocks the newer screens share, so every page looks and acts
 * the same: a scrolling page with a header, boxed sections, labelled fields,
 * pick-lists, picture strips, a file picker and an in-app video player.
 */

/** A scrolling page under the screen's header, at most 760 dp wide. */
@Composable
fun Page(screen: Screen, modifier: Modifier = Modifier, title: String = screen.label, content: @Composable ColumnScope.() -> Unit) {
    Column(modifier.fillMaxSize()) {
        ForgeHeader(screen = screen, title = title)
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.TopCenter) {
            Column(
                Modifier.widthIn(max = 760.dp).fillMaxWidth().verticalScroll(rememberScrollState()).padding(14.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
                content = content,
            )
        }
    }
}

@Composable
fun Section(title: String, content: @Composable ColumnScope.() -> Unit) {
    OutlinedCard(Modifier.fillMaxWidth(), border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant)) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (title.isNotBlank()) Text(title, style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.secondary)
            content()
        }
    }
}

@Composable
fun Hint(text: String, modifier: Modifier = Modifier) {
    Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = modifier)
}

/** A status line: red when it is an error. */
@Composable
fun StatusLine(text: String?, error: Boolean = false) {
    if (text.isNullOrBlank()) return
    Text(text, style = MaterialTheme.typography.bodySmall,
        color = if (error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.secondary)
}

/**
 * A text box. A multi-line box grows to at most `maxLines` (8 by default) and then scrolls inside itself,
 * so a long prompt never turns the page into one giant box.
 */
@Composable
fun Field(label: String, value: String, onChange: (String) -> Unit, modifier: Modifier = Modifier.fillMaxWidth(),
          minLines: Int = 1, placeholder: String = "", enabled: Boolean = true, maxLines: Int = 8) {
    OutlinedTextField(
        value = value, onValueChange = onChange, label = { Text(label) }, modifier = modifier,
        minLines = minLines, singleLine = minLines == 1, enabled = enabled,
        maxLines = if (minLines == 1) 1 else maxOf(minLines, maxLines),
        placeholder = if (placeholder.isNotBlank()) ({ Text(placeholder) }) else null,
    )
}

/** One number box in a NumGrid: label, value, change, placeholder. */
data class Num(val label: String, val value: String, val onChange: (String) -> Unit, val placeholder: String = "")

/** Number boxes in even rows (3 per row by default), each the same width — no ragged gap on the right. */
@Composable
fun NumGrid(fields: List<Num>, perRow: Int = 3) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        fields.chunked(perRow).forEach { row ->
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                row.forEach { f ->
                    OutlinedTextField(
                        value = f.value, onValueChange = { v -> f.onChange(v.filter { it.isDigit() || it == '.' || it == '-' }) },
                        label = { Text(f.label, maxLines = 1, overflow = TextOverflow.Ellipsis) }, singleLine = true,
                        modifier = Modifier.weight(1f),
                        placeholder = if (f.placeholder.isNotBlank()) ({ Text(f.placeholder, maxLines = 1) }) else null,
                    )
                }
                repeat(perRow - row.size) { Spacer(Modifier.weight(1f)) }
            }
        }
    }
}

/** A small set of options as chips (e.g. 6 / 8 / 10 seconds). options = (value, label). */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ChipChoice(label: String, options: List<Pair<String, String>>, selected: String, onSelect: (String) -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        if (label.isNotBlank()) Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            options.forEach { (v, t) -> FilterChip(selected = v == selected, onClick = { onSelect(v) }, label = { Text(t) }) }
        }
    }
}

/** The page's main action: one big full-width button, like the older screens. */
@Composable
fun MainButton(text: String, enabled: Boolean = true, onClick: () -> Unit) {
    Button(onClick = onClick, enabled = enabled, modifier = Modifier.fillMaxWidth().height(50.dp)) { Text(text, maxLines = 1, overflow = TextOverflow.Ellipsis) }
}

/** Opens and shuts a block of extra settings ("▸ More settings"). */
@Composable
fun MoreBlock(title: String, content: @Composable ColumnScope.() -> Unit) {
    var open by remember { mutableStateOf(false) }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        TextButton(onClick = { open = !open }, contentPadding = PaddingValues(horizontal = 0.dp)) {
            Text((if (open) "▾ " else "▸ ") + title, style = MaterialTheme.typography.labelLarge)
        }
        if (open) content()
    }
}

/** A small number box (text, so it can be blank = "use the default"). */
@Composable
fun NumField(label: String, value: String, onChange: (String) -> Unit, width: Int = 110, placeholder: String = "") {
    OutlinedTextField(
        value = value, onValueChange = { v -> onChange(v.filter { it.isDigit() || it == '.' || it == '-' }) },
        label = { Text(label, maxLines = 1) }, singleLine = true, modifier = Modifier.width(width.dp),
        placeholder = if (placeholder.isNotBlank()) ({ Text(placeholder) }) else null,
    )
}

@Composable
fun CheckRow(label: String, checked: Boolean, onChange: (Boolean) -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.clickable { onChange(!checked) }) {
        Checkbox(checked = checked, onCheckedChange = onChange)
        Text(label, style = MaterialTheme.typography.bodyMedium)
    }
}

/** A pick-list. options = (value, label). */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun Choice(label: String, options: List<Pair<String, String>>, selected: String, onSelect: (String) -> Unit,
           modifier: Modifier = Modifier.fillMaxWidth(), enabled: Boolean = true) {
    var open by remember { mutableStateOf(false) }
    val shown = options.firstOrNull { it.first == selected }?.second ?: selected
    ExposedDropdownMenuBox(expanded = open, onExpandedChange = { if (enabled) open = it }, modifier = modifier) {
        OutlinedTextField(
            value = shown, onValueChange = {}, readOnly = true, label = { Text(label) }, enabled = enabled,
            trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(expanded = open) },
            modifier = Modifier.menuAnchor(MenuAnchorType.PrimaryNotEditable).fillMaxWidth(), singleLine = true,
        )
        ExposedDropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            options.forEach { (v, t) ->
                DropdownMenuItem(text = { Text(t, maxLines = 2, overflow = TextOverflow.Ellipsis) }, onClick = { onSelect(v); open = false })
            }
        }
    }
}

/** A row of buttons that wraps on a narrow phone. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun Buttons(content: @Composable () -> Unit) {
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) { content() }
}

/** A picture from the Forge (outputs path → small copy), framed; `on` draws a bright frame. */
@Composable
fun Thumb(path: String, size: Int = 96, on: Boolean = false, onClick: (() -> Unit)? = null) {
    val url = if (path.startsWith("/api/")) Session.url(path) else Session.url("/api/thumb?path=${enc(path)}&w=320")
    AsyncImage(
        model = url, contentDescription = null, contentScale = ContentScale.Crop,
        modifier = Modifier.size(size.dp).clip(RoundedCornerShape(8.dp))
            .then(if (on) Modifier.padding(0.dp) else Modifier)
            .then(if (onClick != null) Modifier.clickable { onClick() } else Modifier),
    )
}

/** A strip of picked pictures, each with ✕. */
@Composable
fun PickStrip(paths: List<String>, onRemove: (Int) -> Unit, selected: Int = -1, onClick: ((Int) -> Unit)? = null) {
    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        paths.forEachIndexed { i, p ->
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    border = if (i == selected) BorderStroke(3.dp, MaterialTheme.colorScheme.primary) else null,
                ) { Thumb(p, 96, i == selected) { onClick?.invoke(i) } }
                TextButton(onClick = { onRemove(i) }) { Text("✕") }
            }
        }
    }
}

/** Read a picked document: name, bytes, type. */
fun readPicked(ctx: Context, uri: Uri): PickedFile? = runCatching {
    var name = "file"
    ctx.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
        if (c.moveToFirst()) name = c.getString(0) ?: name
    }
    val bytes = ctx.contentResolver.openInputStream(uri)?.use { it.readBytes() } ?: return null
    PickedFile(name, bytes, ctx.contentResolver.getType(uri) ?: "application/octet-stream")
}.getOrNull()

/** A "pick files" launcher. Call the returned function with the MIME types to allow. */
@Composable
fun rememberFilePicker(onPicked: (List<PickedFile>) -> Unit): (Array<String>) -> Unit {
    val ctx = LocalContext.current
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        onPicked(uris.mapNotNull { readPicked(ctx, it) })
    }
    return { types -> launcher.launch(types) }
}

/**
 * Plays a Forge video inside the app. The Forge needs the login cookie, so the
 * player sends it (an outside player app could not).
 */
@Composable
fun VideoDialog(path: String, onClose: () -> Unit) {
    val url = if (path.startsWith("/api/")) Session.url(path) else Session.url("/api/file?path=${enc(path)}")
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(Modifier.fillMaxWidth(0.96f), shape = RoundedCornerShape(12.dp)) {
            Column(Modifier.padding(8.dp)) {
                AndroidView(
                    factory = { c ->
                        VideoView(c).apply {
                            val headers = mapOf("Cookie" to "forge_session=${Session.token.orEmpty()}")
                            setVideoURI(Uri.parse(url), headers)
                            setMediaController(MediaController(c).also { it.setAnchorView(this) })
                            setOnPreparedListener { mp -> mp.isLooping = true; start() }
                        }
                    },
                    modifier = Modifier.fillMaxWidth().heightIn(min = 220.dp, max = 560.dp),
                )
                TextButton(onClick = onClose, modifier = Modifier.align(Alignment.End)) { Text("Close") }
            }
        }
    }
}

/** A yes / no question. Shown while `state` holds a question. */
class Ask {
    var title by mutableStateOf("")
    var text by mutableStateOf("")
    var ok by mutableStateOf("OK")
    var danger by mutableStateOf(false)
    var action: (() -> Unit)? by mutableStateOf(null)
    fun show(t: String, body: String, okText: String = "OK", isDanger: Boolean = false, onOk: () -> Unit) {
        title = t; text = body; ok = okText; danger = isDanger; action = onOk
    }
}

@Composable
fun AskDialog(ask: Ask) {
    val act = ask.action ?: return
    AlertDialog(
        onDismissRequest = { ask.action = null },
        title = { Text(ask.title) },
        text = { Text(ask.text) },
        confirmButton = {
            TextButton(onClick = { ask.action = null; act() }) {
                Text(ask.ok, color = if (ask.danger) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary)
            }
        },
        dismissButton = { TextButton(onClick = { ask.action = null }) { Text("Back") } },
    )
}

/** A line of text to type (e.g. a name). Shown while `prompt` holds a question. */
class AskText {
    var title by mutableStateOf("")
    var hint by mutableStateOf("")
    var value by mutableStateOf("")
    var action: ((String) -> Unit)? by mutableStateOf(null)
    fun show(t: String, placeholder: String = "", start: String = "", onOk: (String) -> Unit) {
        title = t; hint = placeholder; value = start; action = onOk
    }
}

@Composable
fun AskTextDialog(a: AskText) {
    val act = a.action ?: return
    AlertDialog(
        onDismissRequest = { a.action = null },
        title = { Text(a.title) },
        text = { OutlinedTextField(value = a.value, onValueChange = { a.value = it }, placeholder = { Text(a.hint) }, singleLine = true) },
        confirmButton = { TextButton(onClick = { a.action = null; act(a.value.trim()) }) { Text("OK") } },
        dismissButton = { TextButton(onClick = { a.action = null }) { Text("Back") } },
    )
}

/** "✍ Prompt style": which Word Forge prompt the writer uses ("still" or "vision"). */
@Composable
fun PromptStylePicker(kind: String) {
    var options by remember { mutableStateOf<List<Pair<String, String>>>(emptyList()) }
    var active by remember { mutableStateOf("") }
    var note by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(kind) {
        runCatching { Forge.get("/api/prompts") }.onSuccess { o ->
            val sec = o[kind].obj()
            options = sec["presets"].objs().map { it["id"].s() to it["name"].s(it["id"].s()) }
            active = sec["active"].s()
        }
    }
    if (options.isEmpty()) return
    Column {
        Choice("✍ Prompt style (what the ${if (kind == "vision") "motion" else "scene"} writer is told)", options, active, onSelect = { id ->
            scope.launch {
                runCatching { Forge.post("/api/prompts/active", "kind" to kind, "id" to id) }
                    .onSuccess { active = id; note = "Used from the next prompt it writes." }
                    .onFailure { note = Forge.friendly(it) }
            }
        })
        StatusLine(note)
    }
}

/**
 * Pictures handed between screens (Gallery → Img2Img, Repair Bay, Storyboard,
 * Vision, Mix). AnimPicks (LTX) and LabPicks (grow) already exist.
 */
object Picks {
    val img2img = mutableStateListOf<GalleryItem>()
    val repair = mutableStateListOf<GalleryItem>()
    val mix = mutableStateListOf<GalleryItem>()
    var storyboardFrame by mutableStateOf<GalleryItem?>(null)
    var vision by mutableStateOf<GalleryItem?>(null)
    var conjureRecipe by mutableStateOf<Recipe?>(null)

    fun addTo(list: MutableList<GalleryItem>, items: List<GalleryItem>, max: Int = 999) {
        items.forEach { g -> if (list.size < max && list.none { it.absPath == g.absPath }) list.add(g) }
    }
}
