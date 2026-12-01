package org.theforge.app

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch

/**
 * The Vault: render boxes, downloads, VRAM, the app's own update, and sign-out.
 *
 * Boxes are shown, not edited. Adding or removing a render box is a desktop
 * job — doing it from a phone risks pointing the whole Forge at nothing while
 * you are away from the machine.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun VaultScreen(onSignedOut: () -> Unit, modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    var boxes by remember { mutableStateOf<List<ForgeInstance>>(emptyList()) }
    var downloads by remember { mutableStateOf<List<DownloadJob>>(emptyList()) }
    var loading by remember { mutableStateOf(true) }
    var busy by remember { mutableStateOf(false) }
    var note by remember { mutableStateOf<String?>(null) }
    var isError by remember { mutableStateOf(false) }
    var confirmVram by remember { mutableStateOf(false) }

    // Update state
    val installed = remember { Updater.installedVersionCode(ctx) }
    var offered by remember { mutableStateOf<UpdateInfo?>(null) }
    var checking by remember { mutableStateOf(false) }
    var downloadPct by remember { mutableIntStateOf(-1) }

    val scope = rememberCoroutineScope()

    suspend fun refresh() {
        try {
            boxes = ForgeApi.instances()
            downloads = runCatching { ForgeApi.downloadJobs() }.getOrDefault(emptyList())
            isError = false; note = null
        } catch (e: Exception) {
            note = (e as? ForgeError)?.friendly ?: e.message ?: "Could not reach the Forge."
            isError = true
        } finally { loading = false }
    }

    LaunchedEffect(Unit) {
        refresh()
        checking = true
        offered = Updater.check()
        checking = false
    }

    Column(modifier.fillMaxSize()) {
        ForgeHeader(screen = Screen.VAULT)

        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.TopCenter) {
            Column(
                Modifier
                    .widthIn(max = 620.dp)
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState())
                    .padding(16.dp),
            ) {
                if (loading) { LinearProgressIndicator(Modifier.fillMaxWidth()); Spacer(Modifier.height(12.dp)) }

                note?.let {
                    Card(
                        colors = CardDefaults.cardColors(
                            containerColor = if (isError)
                                MaterialTheme.colorScheme.error.copy(alpha = 0.15f)
                            else MaterialTheme.colorScheme.secondary.copy(alpha = 0.15f)
                        ),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text(
                            it, Modifier.padding(16.dp),
                            color = if (isError) MaterialTheme.colorScheme.error
                            else MaterialTheme.colorScheme.secondary,
                        )
                    }
                    Spacer(Modifier.height(16.dp))
                }

                // ── Render boxes ──────────────────────────────────────────
                SectionTitle("Render boxes")
                boxes.forEach { b ->
                    Card(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
                        Column(Modifier.padding(14.dp)) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(b.name, style = MaterialTheme.typography.titleSmall)
                                Spacer(Modifier.weight(1f))
                                Text(
                                    if (b.enabled) "on" else "off",
                                    style = MaterialTheme.typography.labelMedium,
                                    color = if (b.enabled) MaterialTheme.colorScheme.secondary
                                    else MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            }
                            Text(
                                b.url,
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                                maxLines = 1, overflow = TextOverflow.Ellipsis,
                            )
                            if (b.gpu.isNotBlank() || b.arch.isNotBlank()) {
                                Text(
                                    listOf(b.gpu, b.arch).filter { it.isNotBlank() }.joinToString(" · "),
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            }
                        }
                    }
                }
                Text(
                    "Add or change boxes on the desktop.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(top = 4.dp),
                )

                // ── Downloads ─────────────────────────────────────────────
                Spacer(Modifier.height(24.dp))
                SectionTitle("Downloads")
                // Finished downloads are history, not status. Only work still
                // in flight belongs on this screen.
                val active = downloads.filterNot {
                    it.status.lowercase() in setOf("done", "complete", "completed", "finished")
                }
                if (active.isEmpty()) {
                    Text(
                        "Nothing downloading.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                } else {
                    active.forEach { d ->
                        Card(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
                            Column(Modifier.padding(14.dp)) {
                                Text(d.name, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                Spacer(Modifier.height(6.dp))
                                LinearProgressIndicator(
                                    progress = { (d.percent / 100f).coerceIn(0f, 1f) },
                                    modifier = Modifier.fillMaxWidth(),
                                )
                                Text(
                                    "${d.status} · ${d.percent}%",
                                    style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            }
                        }
                    }
                }

                // ── Account, server and the picture cache ─────────────────
                Spacer(Modifier.height(24.dp))
                AccountSection()
                Spacer(Modifier.height(24.dp))
                ServerSection(onNote = { m, bad -> note = m; isError = bad })
                Spacer(Modifier.height(24.dp))
                CacheSection()

                // ── Machine ───────────────────────────────────────────────
                Spacer(Modifier.height(24.dp))
                SectionTitle("Machine")
                OutlinedButton(
                    onClick = { confirmVram = true },
                    enabled = !busy,
                    modifier = Modifier.fillMaxWidth(),
                ) { Text("Free VRAM") }

                // ── App update ────────────────────────────────────────────
                Spacer(Modifier.height(24.dp))
                SectionTitle("This app")
                Text(
                    "Installed: build $installed",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )

                val newer = offered?.takeIf { it.versionCode > installed }
                when {
                    checking -> {
                        Spacer(Modifier.height(8.dp))
                        Text("Checking for an update…", style = MaterialTheme.typography.bodySmall)
                    }

                    newer != null -> {
                        Spacer(Modifier.height(8.dp))
                        Card(
                            colors = CardDefaults.cardColors(
                                containerColor = MaterialTheme.colorScheme.secondary.copy(alpha = 0.15f)
                            ),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Column(Modifier.padding(14.dp)) {
                                Text(
                                    "Update ready: ${newer.versionName}",
                                    color = MaterialTheme.colorScheme.secondary,
                                )
                                if (newer.notes.isNotBlank()) {
                                    Text(
                                        newer.notes,
                                        style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    )
                                }
                                if (downloadPct in 0..99) {
                                    Spacer(Modifier.height(8.dp))
                                    LinearProgressIndicator(
                                        progress = { downloadPct / 100f },
                                        modifier = Modifier.fillMaxWidth(),
                                    )
                                }
                            }
                        }
                        Spacer(Modifier.height(8.dp))
                        Button(
                            onClick = {
                                busy = true; downloadPct = 0
                                scope.launch {
                                    try {
                                        val f = Updater.download(ctx, newer) { downloadPct = it }
                                        Updater.install(ctx, f)
                                    } catch (e: Exception) {
                                        note = (e as? ForgeError)?.friendly ?: e.message ?: "Update failed."
                                        isError = true
                                    } finally { busy = false; downloadPct = -1 }
                                }
                            },
                            enabled = !busy,
                            modifier = Modifier.fillMaxWidth(),
                        ) { Text(if (downloadPct >= 0) "Downloading… $downloadPct%" else "Update now") }
                    }

                    else -> {
                        Spacer(Modifier.height(8.dp))
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(
                                "Up to date.",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                            Spacer(Modifier.weight(1f))
                            TextButton(onClick = {
                                scope.launch {
                                    checking = true
                                    offered = Updater.check()
                                    checking = false
                                }
                            }) { Text("Check again") }
                        }
                    }
                }

                // ── Engine Room, Word Forge, Spawning Pool, keys, Decrees, Users ──
                Spacer(Modifier.height(24.dp))
                VaultExtras()

                // ── Sign out ──────────────────────────────────────────────
                Spacer(Modifier.height(28.dp))
                HorizontalDivider()
                Spacer(Modifier.height(12.dp))
                TextButton(
                    onClick = { Session.logOut(); onSignedOut() },
                    modifier = Modifier.fillMaxWidth(),
                ) { Text("Sign out", color = MaterialTheme.colorScheme.error) }

                Spacer(Modifier.height(32.dp))
            }
        }
    }

    if (confirmVram) {
        AlertDialog(
            onDismissRequest = { confirmVram = false },
            title = { Text("Free VRAM?") },
            text = { Text("This unloads models from the graphics card. Anything rendering right now may be interrupted.") },
            confirmButton = {
                TextButton(onClick = {
                    confirmVram = false
                    busy = true
                    scope.launch {
                        try { ForgeApi.freeVram(); note = "VRAM freed."; isError = false }
                        catch (e: Exception) {
                            note = (e as? ForgeError)?.friendly ?: e.message ?: "Failed."
                            isError = true
                        } finally { busy = false }
                    }
                }) { Text("Free it") }
            },
            dismissButton = { TextButton(onClick = { confirmVram = false }) { Text("Cancel") } },
        )
    }
}

/** Who is signed in, and which tabs the Forge lets this account use. */
@Composable
private fun AccountSection() {
    SectionTitle("Account")
    val name = Session.userName.ifBlank { "signed in" }
    val tabs = Session.tabs
    Text(name + if (Session.role.isNotBlank()) " · ${Session.role}" else "", style = MaterialTheme.typography.bodyMedium)
    Text(
        if (tabs.isEmpty() || "*" in tabs) "Every tab is available."
        else "Tabs: " + visibleScreens(tabs).joinToString(", ") { it.label },
        style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
}

/**
 * Where the Forge lives. Both builds of the app can change it here, so a moved server never leaves the app
 * stuck on an address that no longer answers.
 */
@Composable
private fun ServerSection(onNote: (String, Boolean) -> Unit) {
    var host by remember { mutableStateOf(Session.host) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    SectionTitle("Server")
    OutlinedTextField(
        value = host,
        onValueChange = { host = it },
        label = { Text("Forge address") },
        placeholder = { Text("http://192.168.1.50:7860") },
        singleLine = true,
        modifier = Modifier.fillMaxWidth(),
        enabled = !busy,
    )
    Spacer(Modifier.height(8.dp))
    Button(
        onClick = {
            busy = true
            val fixed = host.trim().trimEnd('/').let { if (it.isNotEmpty() && "://" !in it) "http://$it" else it }
            host = fixed
            Session.host = fixed
            scope.launch {
                try {
                    ForgeApi.reachable()
                    onNote("Reached the Forge at $fixed. If it is a different Forge, sign out and sign in again.", false)
                } catch (e: Exception) {
                    onNote((e as? ForgeError)?.friendly ?: e.message ?: "Could not reach it.", true)
                } finally { busy = false }
            }
        },
        enabled = !busy && host.isNotBlank(),
        modifier = Modifier.fillMaxWidth(),
    ) { Text(if (busy) "Testing…" else "Save and test") }
}

private fun fmtBytes(b: Long): String = when {
    b >= 1L shl 30 -> "%.1f GB".format(b / (1L shl 30).toDouble())
    b >= 1L shl 20 -> "%.0f MB".format(b / (1L shl 20).toDouble())
    else -> "%.0f KB".format(b / 1024.0)
}

/**
 * The copy of the Forge that lives on this phone. Thumbnails and the newest pictures are saved ahead of time
 * (one at a time, on Wi-Fi by default), so the Gallery opens fast and works with no connection.
 */
@Composable
private fun CacheSection() {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var tick by remember { mutableIntStateOf(0) }
    var capMb by remember { mutableIntStateOf(Settings.cacheMb) }
    var thumbs by remember { mutableIntStateOf(Settings.preloadThumbs) }
    var fulls by remember { mutableIntStateOf(Settings.preloadFull) }
    var wifi by remember { mutableStateOf(Settings.wifiOnly) }

    // Refresh the numbers while this screen is showing.
    LaunchedEffect(Unit) {
        while (true) {
            kotlinx.coroutines.delay(2000)
            tick++
        }
    }

    SectionTitle("Saved on this device")
    // Reading `tick` here is what makes these numbers redraw every two seconds.
    val used = remember(tick) { Preloader.usedBytes(ctx) }
    val age = remember(tick) { ForgeCache.galleryAgeMinutes() }
    Text(
        "Pictures: ${fmtBytes(used)} of ${fmtBytes(capMb.toLong() * 1024 * 1024)}",
        style = MaterialTheme.typography.bodyMedium,
    )
    Text(
        "Gallery list: " + (age?.let { if (it < 1) "just now" else "$it min old" } ?: "not saved yet") +
            " · lists: ${fmtBytes(ForgeCache.listBytes())}",
        style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    if (Preloader.progress.isNotBlank()) {
        Text(Preloader.progress, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.secondary)
    }

    Spacer(Modifier.height(12.dp))
    Text("Size limit: ${fmtBytes(capMb.toLong() * 1024 * 1024)}  (applies the next time the app starts)",
        style = MaterialTheme.typography.bodySmall)
    Slider(
        value = capMb / 1024f,
        onValueChange = { capMb = (Math.round(it * 2) * 512).coerceAtLeast(512) },
        onValueChangeFinished = { Settings.cacheMb = capMb },
        valueRange = 0.5f..16f,
    )

    Text("Thumbnails to save ahead of time", style = MaterialTheme.typography.bodySmall)
    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        listOf(0 to "Off", 500 to "500", 1500 to "1500", 5000 to "5000", 50000 to "All").forEach { (n, label) ->
            FilterChip(selected = thumbs == n, onClick = { thumbs = n; Settings.preloadThumbs = n }, label = { Text(label) })
        }
    }
    Spacer(Modifier.height(6.dp))
    Text("Newest pictures to save at full size", style = MaterialTheme.typography.bodySmall)
    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        listOf(0 to "Off", 30 to "30", 60 to "60", 150 to "150", 300 to "300").forEach { (n, label) ->
            FilterChip(selected = fulls == n, onClick = { fulls = n; Settings.preloadFull = n }, label = { Text(label) })
        }
    }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text("Only on Wi-Fi", Modifier.weight(1f))
        Switch(checked = wifi, onCheckedChange = { wifi = it; Settings.wifiOnly = it })
    }

    Spacer(Modifier.height(8.dp))
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton(
            onClick = { scope.launch { ForgeCache.loadGallery()?.let { Preloader.start(ctx, it) } } },
            modifier = Modifier.weight(1f),
        ) { Text("Save now") }
        OutlinedButton(
            onClick = { Preloader.stop(); Preloader.clearPictures(ctx); ForgeCache.clearLists(); tick++ },
            modifier = Modifier.weight(1f),
        ) { Text("Clear all", color = MaterialTheme.colorScheme.error) }
    }
}

@Composable
private fun SectionTitle(text: String) {
    Text(
        text,
        style = MaterialTheme.typography.titleMedium,
        color = MaterialTheme.colorScheme.secondary,
        modifier = Modifier.padding(bottom = 8.dp),
    )
}
