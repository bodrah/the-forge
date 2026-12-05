package org.theforge.app

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items as rowItems
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import coil.compose.AsyncImage
import coil.request.ImageRequest
import kotlinx.coroutines.launch

/**
 * The gallery.
 *
 * It opens from the list saved on the phone, so there is no wait and it works with no connection. The server's
 * list is fetched in the background and swapped in when it arrives. Tiles use small thumbnails; the full picture
 * is fetched only when you open one (or was already copied ahead of time by the Preloader).
 *
 * Orientation is handled by GridCells.Adaptive: the grid fits as many columns as there is room for, so turning
 * the tablet re-runs the same layout rather than switching to a second one that could rot.
 */
private const val PAGE = 60

private enum class Source(val label: String, val bucket: String?) {
    ALL("All", null),
    PICTURES("Pictures", "generated"),
    DETAILED("Detailed", "detailed"),
    VIDEO("Video", "ltx"),
}

/** A recipe waiting to be loaded into Quick Conjure (set by the Gallery menu, read by Quick Conjure). */
object QuickPrefill {
    var pending by mutableStateOf<Recipe?>(null)
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun GalleryScreen(modifier: Modifier = Modifier, onNavigate: (Screen) -> Unit = {}) {
    val ctx = LocalContext.current
    var all by remember { mutableStateOf<List<GalleryItem>>(emptyList()) }
    var shown by remember { mutableIntStateOf(PAGE) }
    var loading by remember { mutableStateOf(true) }
    var refreshing by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var staleNote by remember { mutableStateOf<String?>(null) }
    var zoomed by remember { mutableStateOf<GalleryItem?>(null) }
    var menuFor by remember { mutableStateOf<GalleryItem?>(null) }
    var note by remember { mutableStateOf<String?>(null) }
    var noteBad by remember { mutableStateOf(false) }
    var source by rememberSaveable { mutableStateOf(Source.ALL) }
    var query by rememberSaveable { mutableStateOf("") }
    var newestFirst by rememberSaveable { mutableStateOf(true) }
    val scope = rememberCoroutineScope()
    val gridState = rememberLazyGridState()
    val askName = remember { AskText() }
    var uploaded by remember { mutableIntStateOf(0) }
    // ⬆ Upload: pictures and clips from the phone, filed under a character (blank = the date folder).
    val uploadPick = rememberFilePicker { files ->
        if (files.isEmpty()) return@rememberFilePicker
        askName.show("Upload ${files.size} file(s) into which character?", "blank = just the date folder") { who ->
            scope.launch {
                note = "Uploading ${files.size} file(s)…"; noteBad = false
                runCatching { Forge.upload("/api/gallery/upload", files, fields = mapOf("character" to who, "day" to "")) }
                    .onSuccess { o -> note = "Uploaded ${o["count"].i()} file(s)" + if (who.isNotBlank()) " into “$who”." else " into the date folder."; uploaded++ }
                    .onFailure { note = Forge.friendly(it); noteBad = true }
            }
        }
    }

    suspend fun refresh() {
        refreshing = true
        try {
            val fresh = ForgeApi.gallery()
            all = fresh
            error = null
            staleNote = null
            ForgeCache.saveGallery(fresh)
            Preloader.start(ctx, fresh)
        } catch (e: Exception) {
            val msg = (e as? ForgeError)?.friendly ?: e.message ?: "Could not load the gallery."
            // With a saved copy on screen, a failed refresh is a small note, not a blank error page.
            if (all.isEmpty()) error = msg else staleNote = msg
        } finally {
            refreshing = false
            loading = false
        }
    }

    LaunchedEffect(uploaded) { if (uploaded > 0) refresh() }

    LaunchedEffect(Unit) {
        ForgeCache.loadGallery()?.takeIf { it.isNotEmpty() }?.let {
            all = it
            loading = false
            Preloader.start(ctx, it)
        }
        refresh()
    }

    val filtered = remember(all, source, query, newestFirst) {
        val tokens = query.lowercase().split(' ').filter { it.isNotBlank() }
        val list = all.filter { g ->
            (source.bucket == null || g.bucket == source.bucket) &&
                (tokens.isEmpty() || tokens.all { t ->
                    g.displayName.lowercase().contains(t) || g.relPath.lowercase().contains(t)
                })
        }
        // The server sends newest first.
        if (newestFirst) list else list.asReversed()
    }

    LaunchedEffect(source, query, newestFirst) { shown = PAGE }

    // Grow the visible page as the user nears the end of what is rendered.
    LaunchedEffect(gridState, filtered.size) {
        snapshotFlow { gridState.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: 0 }
            .collect { last ->
                if (last >= shown - 12 && shown < filtered.size) {
                    shown = minOf(shown + PAGE, filtered.size)
                }
            }
    }

    Column(modifier.fillMaxSize()) {
        ForgeHeader(
            screen = Screen.GALLERY,
            title = if (all.isEmpty()) "Gallery"
                    else if (filtered.size == all.size) "Gallery · ${all.size}"
                    else "Gallery · ${filtered.size} of ${all.size}",
        ) {
            if (AnimPicks.items.isNotEmpty()) {
                Text(
                    "${AnimPicks.items.size} for Anim",
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.secondary,
                )
                Spacer(Modifier.width(8.dp))
            }
            if (refreshing) {
                CircularProgressIndicator(
                    modifier = Modifier.size(22.dp).padding(end = 2.dp),
                    strokeWidth = 2.dp,
                    color = MaterialTheme.colorScheme.secondary,
                )
                Spacer(Modifier.width(10.dp))
            }
            IconButton(onClick = { scope.launch { refresh() } }, enabled = !refreshing) {
                Icon(Icons.Default.Refresh, contentDescription = "Refresh")
            }
            // Upload and Fix file types live in the ⋮ menu: in the title bar they squeezed the title.
            var more by remember { mutableStateOf(false) }
            Box {
                IconButton(onClick = { more = true }) { Text("⋮", style = MaterialTheme.typography.titleLarge) }
                DropdownMenu(expanded = more, onDismissRequest = { more = false }) {
                    DropdownMenuItem(text = { Text("⬆ Upload pictures or clips…") }, onClick = { more = false; uploadPick(arrayOf("image/*", "video/*")) })
                    DropdownMenuItem(text = { Text("🩹 Fix file types") }, onClick = {
                more = false
                scope.launch {
                    runCatching { Forge.postLong("/api/gallery/repair-extensions", mapOf("apply" to true)) }.onSuccess { o ->
                        val n = o["renamed"].list().size
                        note = if (n > 0) "Fixed $n file name(s)." else "Checked ${o["checked"].i()} files — all names already correct."; noteBad = false
                        if (n > 0) refresh()
                    }.onFailure { note = Forge.friendly(it); noteBad = true }
                }
            })
                }
            }
        }

        // Search, sort and the kind filter. All of it works on the saved list, so it is instant.
        Column(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                OutlinedTextField(
                    value = query,
                    onValueChange = { query = it },
                    placeholder = { Text("Search names") },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                    trailingIcon = {
                        if (query.isNotEmpty()) {
                            IconButton(onClick = { query = "" }) { Icon(Icons.Default.Close, "Clear") }
                        }
                    },
                    modifier = Modifier.weight(1f),
                )
                Spacer(Modifier.width(8.dp))
                TextButton(onClick = { newestFirst = !newestFirst }) {
                    Text(if (newestFirst) "Newest" else "Oldest")
                }
            }
            LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                rowItems(Source.entries.toList()) { s ->
                    FilterChip(
                        selected = source == s,
                        onClick = { source = s },
                        label = { Text(s.label) },
                    )
                }
            }
        }

        staleNote?.let {
            Text(
                "Showing the saved gallery. $it",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.error,
                modifier = Modifier.padding(horizontal = 12.dp, vertical = 2.dp),
            )
        }

        Box(
            Modifier
                .fillMaxSize()
                .background(MaterialTheme.colorScheme.background)
        ) {
            when {
                loading && all.isEmpty() -> {
                    Column(
                        Modifier.fillMaxSize(),
                        verticalArrangement = Arrangement.Center,
                        horizontalAlignment = Alignment.CenterHorizontally,
                    ) {
                        CircularProgressIndicator(color = MaterialTheme.colorScheme.secondary)
                        Spacer(Modifier.height(16.dp))
                        Text(
                            "Opening the vault…\nThe first time can take a minute.",
                            textAlign = TextAlign.Center,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }

                error != null -> {
                    Column(
                        Modifier.fillMaxSize().padding(32.dp),
                        verticalArrangement = Arrangement.Center,
                        horizontalAlignment = Alignment.CenterHorizontally,
                    ) {
                        Text(
                            error!!,
                            color = MaterialTheme.colorScheme.error,
                            textAlign = TextAlign.Center,
                        )
                        Spacer(Modifier.height(20.dp))
                        Button(onClick = { scope.launch { refresh() } }) { Text("Try again") }
                    }
                }

                all.isEmpty() -> {
                    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                        Text("Nothing made yet.", color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }

                filtered.isEmpty() -> {
                    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                        Text("Nothing matches.", color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }

                else -> {
                    LazyVerticalGrid(
                        state = gridState,
                        columns = GridCells.Adaptive(minSize = 150.dp),
                        contentPadding = PaddingValues(8.dp),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                        modifier = Modifier.fillMaxSize(),
                    ) {
                        items(filtered.take(shown), key = { it.id + "|" + it.bucket }) { item ->
                            GalleryTile(
                                item = item,
                                onClick = { zoomed = item },
                                onLongClick = { menuFor = item },
                            )
                        }
                    }
                }
            }
        }
    }

    zoomed?.let { item ->
        Dialog(item, onClose = { zoomed = null })
    }

    menuFor?.let { item ->
        TileMenu(
            item = item,
            onClose = { menuFor = null },
            onNote = { msg, bad -> note = msg; noteBad = bad },
            onNavigate = onNavigate,
            onDeleted = {
                all = all.filterNot { g -> g.absPath == item.absPath }
                scope.launch { ForgeCache.saveGallery(all) }
            },
        )
    }

    AskTextDialog(askName)

    note?.let { msg ->
        AlertDialog(
            onDismissRequest = { note = null },
            title = { Text(if (noteBad) "That did not work" else "Done") },
            text = { Text(msg) },
            confirmButton = { TextButton(onClick = { note = null }) { Text("OK") } },
        )
    }
}

/**
 * Long-press menu, matching the desktop right-click menu. Delete asks first. On the Forge it moves the picture
 * to the recycle bin (the Spawning Pool) rather than erasing it, and the wording says so.
 */
@Composable
private fun TileMenu(
    item: GalleryItem,
    onClose: () -> Unit,
    onNote: (String, Boolean) -> Unit,
    onNavigate: (Screen) -> Unit,
    onDeleted: () -> Unit,
) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var confirmDelete by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var playing by remember { mutableStateOf(false) }
    var sharing by remember { mutableStateOf(false) }
    val askMove = remember { AskText() }
    val picked = AnimPicks.items.any { it.absPath == item.absPath }
    if (playing) { VideoDialog(item.relPath) { playing = false; onClose() }; return }
    if (sharing) {
        ShareDialog(listOf(item.relPath)) { msg -> sharing = false; if (msg != null) onNote(msg, false); onClose() }
        return
    }
    if (askMove.action != null) { AskTextDialog(askMove); return }

    fun run(label: String, block: suspend () -> String) {
        busy = true
        scope.launch {
            try {
                onNote(block(), false)
            } catch (e: Exception) {
                onNote((e as? ForgeError)?.friendly ?: e.message ?: "$label failed.", true)
            } finally {
                busy = false
                onClose()
            }
        }
    }

    if (confirmDelete) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            title = { Text("Delete this picture?") },
            text = {
                Text("${item.displayName}\n\nIt moves to the recycle bin on the Forge. " +
                    "You can bring it back from the desktop.")
            },
            confirmButton = {
                TextButton(onClick = {
                    confirmDelete = false
                    run("Delete") {
                        ForgeApi.deleteImages(listOf(item.absPath))
                        AnimPicks.remove(item)
                        LabPicks.remove(item)
                        onDeleted()
                        "Moved to the recycle bin."
                    }
                }) { Text("Delete", color = MaterialTheme.colorScheme.error) }
            },
            dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text("Keep") } },
        )
        return
    }

    androidx.compose.ui.window.Dialog(onDismissRequest = onClose) {
        Surface(
            color = MaterialTheme.colorScheme.surface,
            shape = RoundedCornerShape(14.dp),
        ) {
            // The menu is long: it scrolls, so the bottom rows never fall off a phone screen.
            Column(
                Modifier
                    .padding(vertical = 8.dp)
                    .widthIn(min = 260.dp)
                    .verticalScroll(rememberScrollState()),
            ) {
                Text(
                    item.displayName,
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp),
                )
                HorizontalDivider()

                MenuRow("Save to this device", busy) {
                    run("Save") {
                        val bytes = ForgeApi.fileBytes(item.absPath)
                        val name = item.displayName.ifBlank { "forge" }
                        saveToPictures(ctx, name, bytes)
                        "Saved to Pictures."
                    }
                }

                MenuRow("Copy prompt", busy) {
                    run("Copy prompt") {
                        val card = ForgeApi.galleryPrompt(item.absPath)
                        if (card.isBlank()) throw ForgeError("No prompt recorded for this one.")
                        val cm = ctx.getSystemService(android.content.ClipboardManager::class.java)
                        cm.setPrimaryClip(android.content.ClipData.newPlainText("prompt", card))
                        "Prompt copied."
                    }
                }
                MenuRow("Send to Quick Conjure", busy) {
                    run("Send") {
                        val r = ForgeApi.recipe(item.absPath)
                        if (r.positive.isBlank()) throw ForgeError("No prompt recorded for this one.")
                        QuickPrefill.pending = r
                        onNavigate(Screen.QUICK)
                        "Loaded into Quick Conjure."
                    }
                }
                MenuRow(if (picked) "Remove from Anim" else "Send to Anim", busy) {
                    if (picked) AnimPicks.remove(item) else AnimPicks.add(item)
                    onNote(
                        if (picked) "Taken off the Anim list."
                        else "Added. ${AnimPicks.items.size} waiting on LTX Anim.",
                        false,
                    )
                    onClose()
                }
                MenuRow("Upscale…", busy) {
                    // Same as the desktop: it lands in Monster Lab, where you pick 2x or 4x.
                    LabPicks.add(item)
                    onNavigate(Screen.LAB)
                    onClose()
                }
                if (item.isVideo || item.relPath.lowercase().endsWith(".mp4")) MenuRow("▶ Play", busy) { playing = true }
                MenuRow("🖼 To Img2Img", busy) { Picks.addTo(Picks.img2img, listOf(item)); onNavigate(Screen.IMG2IMG); onClose() }
                MenuRow("🛠 To Repair Bay", busy) { Picks.addTo(Picks.repair, listOf(item)); onNavigate(Screen.REPAIR); onClose() }
                MenuRow("👁 To Vision (prompt from picture)", busy) { Picks.vision = item; onNavigate(Screen.VISION); onClose() }
                MenuRow("🎬 Storyboard first frame", busy) { Picks.storyboardFrame = item; onNavigate(Screen.STORYBOARD); onClose() }
                MenuRow("✨ Mix pictures (Monster Lab)", busy) { Picks.addTo(Picks.mix, listOf(item), 5); onNavigate(Screen.LAB); onClose() }
                MenuRow("🤝 Share…", busy) { sharing = true }
                MenuRow("🎭 Move to character…", busy) {
                    askMove.show("Move to which character?", "blank = just the date folder") { who ->
                        run("Move") {
                            val o = Forge.post("/api/gallery/move", "paths" to listOf(item.relPath), "character" to who)
                            onDeleted()
                            "Moved ${o["count"].i()} into " + if (o["character"].s().isNotBlank()) "“${o["character"].s()}”." else "the date folder."
                        }
                    }
                }
                HorizontalDivider()
                MenuRow("Delete…", busy, danger = true) { confirmDelete = true }
            }
        }
    }
}

@Composable
private fun MenuRow(
    label: String,
    busy: Boolean,
    danger: Boolean = false,
    onClick: () -> Unit,
) {
    TextButton(
        onClick = onClick,
        enabled = !busy,
        modifier = Modifier.fillMaxWidth(),
    ) {
        Text(
            label,
            color = if (danger) MaterialTheme.colorScheme.error
                    else MaterialTheme.colorScheme.onSurface,
            modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp),
        )
    }
}

/**
 * Write a picture into the phone's own Pictures folder.
 *
 * MediaStore is used rather than a raw file path, so this needs no storage
 * permission on any Android version the app supports.
 */
private fun saveToPictures(ctx: android.content.Context, name: String, bytes: ByteArray) {
    val clean = name.substringAfterLast('/').ifBlank { "forge" }
    val withExt = if (clean.contains('.')) clean else "$clean.webp"
    val values = android.content.ContentValues().apply {
        put(android.provider.MediaStore.Images.Media.DISPLAY_NAME, withExt)
        put(android.provider.MediaStore.Images.Media.MIME_TYPE, "image/webp")
        put(android.provider.MediaStore.Images.Media.RELATIVE_PATH, "Pictures/The Forge")
    }
    val resolver = ctx.contentResolver
    val uri = resolver.insert(android.provider.MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values)
        ?: throw ForgeError("The phone would not give us somewhere to save it.")
    resolver.openOutputStream(uri)?.use { it.write(bytes) }
        ?: throw ForgeError("Could not write the file.")
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun GalleryTile(
    item: GalleryItem,
    onClick: () -> Unit,
    onLongClick: () -> Unit,
) {
    val picked = AnimPicks.items.any { it.absPath == item.absPath }
    Column(
        Modifier
            .clip(RoundedCornerShape(10.dp))
            .background(
                if (picked) MaterialTheme.colorScheme.secondary.copy(alpha = 0.25f)
                else MaterialTheme.colorScheme.surface
            )
            .combinedClickable(onClick = onClick, onLongClick = onLongClick)
    ) {
        AsyncImage(
            model = ImageRequest.Builder(LocalContext.current)
                .data(item.thumbUrl)
                .crossfade(true)
                .build(),
            contentDescription = item.displayName,
            contentScale = ContentScale.Crop,
            modifier = Modifier
                .fillMaxWidth()
                .aspectRatio(1f),
        )
        Text(
            item.displayName,
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 6.dp),
        )
    }
}

@Composable
private fun Dialog(item: GalleryItem, onClose: () -> Unit) {
    androidx.compose.ui.window.Dialog(onDismissRequest = onClose) {
        Surface(
            color = MaterialTheme.colorScheme.background,
            shape = RoundedCornerShape(12.dp),
            modifier = Modifier.fillMaxWidth(0.98f),
        ) {
            Column {
                Row(
                    Modifier.fillMaxWidth().padding(start = 16.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        item.displayName,
                        Modifier.weight(1f),
                        style = MaterialTheme.typography.bodyMedium,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                    )
                    IconButton(onClick = onClose) {
                        Icon(Icons.Default.Close, contentDescription = "Close")
                    }
                }
                // The thumbnail is already on the phone, so it shows at once; the full picture
                // fades in over it as soon as it arrives (or immediately, if it was saved ahead of time).
                Box(Modifier.fillMaxWidth().heightIn(max = 640.dp)) {
                    AsyncImage(
                        model = item.thumbUrl,
                        contentDescription = null,
                        contentScale = ContentScale.Fit,
                        modifier = Modifier.fillMaxWidth().heightIn(max = 640.dp),
                    )
                    AsyncImage(
                        model = item.imageUrl,
                        contentDescription = item.displayName,
                        contentScale = ContentScale.Fit,
                        modifier = Modifier.fillMaxWidth().heightIn(max = 640.dp),
                    )
                }
                Text(
                    "${item.bucket.ifBlank { "image" }} · ${item.instance}",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(16.dp),
                )
            }
        }
    }
}
