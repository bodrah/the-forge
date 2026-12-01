package org.theforge.app

import android.content.Context
import android.net.ConnectivityManager
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import coil.imageLoader
import coil.request.CachePolicy
import coil.request.ErrorResult
import coil.request.ImageRequest
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.Json
import java.io.File

/**
 * What the app keeps on the phone.
 *
 *   - The Gallery list (names and change stamps only, a few MB), so the Gallery opens at once and works with
 *     no connection. The server's own list is 28 MB and slow to build; it is only refreshed in the background.
 *   - Small lists (models, LoRAs, boxes) so the Quick Conjure form fills in even when the Forge cannot be reached.
 *   - The pictures themselves live in Coil's disk cache (see ForgeApplication).
 *
 * Everything is kept per server and per signed-in user, so two accounts never see each other's pictures.
 */
object ForgeCache {
    private val json = Json { ignoreUnknownKeys = true }
    private lateinit var dir: File

    fun init(ctx: Context) {
        dir = File(ctx.filesDir, "forge_cache").apply { mkdirs() }
    }

    private fun scope(): String =
        Integer.toHexString((Session.host.trimEnd('/') + "|" + Session.userName).hashCode())

    private fun file(name: String) = File(dir, "${name}_${scope()}.json")

    private fun writeAtomic(f: File, text: String) {
        val tmp = File(f.parentFile, f.name + ".tmp")
        tmp.writeText(text, Charsets.UTF_8)
        if (!tmp.renameTo(f)) {            // some filesystems will not rename over an existing file
            f.delete()
            tmp.renameTo(f)
        }
    }

    // ── the Gallery list ───────────────────────────────────────────────
    suspend fun loadGallery(): List<GalleryItem>? = withContext(Dispatchers.IO) {
        try {
            val f = file("gallery")
            if (!f.isFile) null
            else json.decodeFromString(ListSerializer(GalleryItem.serializer()), f.readText(Charsets.UTF_8))
        } catch (_: Exception) {
            null
        }
    }

    suspend fun saveGallery(items: List<GalleryItem>) = withContext(Dispatchers.IO) {
        try {
            writeAtomic(file("gallery"), json.encodeToString(ListSerializer(GalleryItem.serializer()), items))
        } catch (_: Exception) { /* a full disk must not break the Gallery */ }
    }

    fun galleryAgeMinutes(): Long? {
        val f = file("gallery")
        return if (f.isFile) (System.currentTimeMillis() - f.lastModified()) / 60000 else null
    }

    // ── small lists ────────────────────────────────────────────────────
    fun putBlob(key: String, text: String) {
        try { writeAtomic(file("blob_$key"), text) } catch (_: Exception) { }
    }

    fun getBlob(key: String): String? = try {
        file("blob_$key").takeIf { it.isFile }?.readText(Charsets.UTF_8)
    } catch (_: Exception) {
        null
    }

    fun listBytes(): Long = dir.listFiles()?.sumOf { it.length() } ?: 0L

    fun clearLists() {
        dir.listFiles()?.forEach { it.delete() }
    }
}

/**
 * Copies the newest pictures to the phone ahead of time, so you never wait for one you are about to look at.
 *
 * Gentle on purpose: one download at a time with a short pause, only on an unmetered connection by default,
 * and it gives up for a while if the Forge keeps saying "busy". The Forge also renders on the same machine.
 */
object Preloader {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var job: Job? = null

    /** Shown in Settings: what it is doing right now. */
    var progress by mutableStateOf("")
        private set

    fun stop() {
        job?.cancel()
        job = null
        progress = ""
    }

    private fun allowed(ctx: Context): Boolean {
        if (!Settings.wifiOnly) return true
        val cm = ctx.getSystemService(ConnectivityManager::class.java) ?: return true
        return !cm.isActiveNetworkMetered
    }

    fun start(ctx: Context, items: List<GalleryItem>) {
        val app = ctx.applicationContext
        job?.cancel()
        if (items.isEmpty()) return
        job = scope.launch {
            if (!allowed(app)) { progress = "Waiting for Wi-Fi."; return@launch }
            val loader = app.imageLoader
            val disk = loader.diskCache
            suspend fun fetch(url: String): Boolean {
                if (disk != null) {
                    disk.openSnapshot(url)?.let { it.close(); return true }     // already on the phone
                }
                val req = ImageRequest.Builder(app)
                    .data(url)
                    .memoryCachePolicy(CachePolicy.DISABLED)    // fill the disk cache, do not churn memory
                    .diskCachePolicy(CachePolicy.ENABLED)
                    .build()
                return loader.execute(req) !is ErrorResult
            }

            var failures = 0
            val thumbs = items.take(Settings.preloadThumbs)
            for ((i, it) in thumbs.withIndex()) {
                if (!isActive) return@launch
                if (!allowed(app)) { progress = "Paused: not on Wi-Fi."; return@launch }
                progress = "Saving thumbnails ${i + 1} / ${thumbs.size}"
                if (fetch(it.thumbUrl)) failures = 0 else failures++
                if (failures >= 5) { progress = "The Forge is busy. Will try again later."; return@launch }
                delay(120)
            }
            val fulls = items.filter { !it.isVideo }.take(Settings.preloadFull)
            for ((i, it) in fulls.withIndex()) {
                if (!isActive) return@launch
                if (!allowed(app)) { progress = "Paused: not on Wi-Fi."; return@launch }
                progress = "Saving full-size pictures ${i + 1} / ${fulls.size}"
                if (fetch(it.imageUrl)) failures = 0 else failures++
                if (failures >= 5) { progress = "The Forge is busy. Will try again later."; return@launch }
                delay(200)
            }
            progress = "All up to date."
        }
    }

    /** Bytes the picture cache uses now. */
    fun usedBytes(ctx: Context): Long = ctx.applicationContext.imageLoader.diskCache?.size ?: 0L

    fun clearPictures(ctx: Context) {
        ctx.applicationContext.imageLoader.diskCache?.clear()
        ctx.applicationContext.imageLoader.memoryCache?.clear()
    }
}
