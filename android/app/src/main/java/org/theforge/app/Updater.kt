package org.theforge.app

import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.core.content.FileProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.Request
import java.io.File

data class UpdateInfo(
    val versionCode: Int,
    val versionName: String,
    val url: String,
    val notes: String,
)

/**
 * Self-update.
 *
 * The Forge serves a small version file next to the APK. The app compares it
 * with its own version code, downloads the new APK when there is one, and hands
 * it to Android's package installer. Android shows the confirm prompt — an app
 * is never allowed to install silently, so one tap is the floor, not a choice.
 */
object Updater {

    private val json = Json { ignoreUnknownKeys = true; isLenient = true }

    /** What the server is offering, or null if it cannot be read. */
    suspend fun check(): UpdateInfo? = withContext(Dispatchers.IO) {
        try {
            val req = Request.Builder().url(Session.url("/static/apk/version.json")).get().build()
            Session.http.newCall(req).execute().use { r ->
                if (!r.isSuccessful) return@withContext null
                val o = json.parseToJsonElement(r.body?.string().orEmpty()) as? JsonObject
                    ?: return@withContext null
                UpdateInfo(
                    versionCode = o["versionCode"]?.jsonPrimitive?.content?.toIntOrNull() ?: 0,
                    versionName = o["versionName"]?.jsonPrimitive?.content.orEmpty(),
                    // The "anyone" build has its own application id, so it must be offered ITS OWN file. Offering
                    // it the personal build would install a second app next to it instead of updating it.
                    url = (if (Flavor.NEEDS_SETUP) o["setup_url"]?.jsonPrimitive?.content else null)
                        ?: o["url"]?.jsonPrimitive?.content ?: "/static/apk/forge.apk",
                    notes = o["notes"]?.jsonPrimitive?.content.orEmpty(),
                )
            }
        } catch (_: Exception) {
            null
        }
    }

    fun installedVersionCode(ctx: Context): Int = try {
        @Suppress("DEPRECATION")
        ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionCode
    } catch (_: Exception) {
        0
    }

    /** Download the APK into our own cache. Returns the file. */
    suspend fun download(ctx: Context, info: UpdateInfo, onProgress: (Int) -> Unit): File =
        withContext(Dispatchers.IO) {
            val dir = File(ctx.cacheDir, "updates").apply { mkdirs() }
            val out = File(dir, "forge-${info.versionCode}.apk")
            if (out.exists()) out.delete()

            val req = Request.Builder().url(Session.url(info.url)).get().build()
            Session.http.newCall(req).execute().use { r ->
                if (!r.isSuccessful) throw ForgeError("Download failed (${r.code}).")
                val body = r.body ?: throw ForgeError("Download was empty.")
                val total = body.contentLength()
                body.byteStream().use { input ->
                    out.outputStream().use { sink ->
                        val buf = ByteArray(64 * 1024)
                        var read: Int
                        var done = 0L
                        while (input.read(buf).also { read = it } != -1) {
                            sink.write(buf, 0, read)
                            done += read
                            if (total > 0) onProgress(((done * 100) / total).toInt())
                        }
                    }
                }
            }
            out
        }

    /**
     * Hand the file to Android. A FileProvider URI is required — a raw
     * file:// path throws FileUriExposedException on modern Android.
     */
    fun install(ctx: Context, apk: File) {
        val uri: Uri = FileProvider.getUriForFile(ctx, "${ctx.packageName}.updates", apk)
        val intent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "application/vnd.android.package-archive")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        ctx.startActivity(intent)
    }
}
