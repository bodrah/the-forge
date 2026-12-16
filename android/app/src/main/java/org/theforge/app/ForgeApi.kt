package org.theforge.app

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.decodeFromStream
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.net.ConnectException
import java.net.SocketTimeoutException
import java.net.UnknownHostException

/**
 * One finished picture, as the gallery screen needs it.
 *
 * `v` is the server's change stamp for the file. It goes in the picture's address, so a picture that changes
 * gets a new address, and the copy kept on the phone can be trusted for good.
 */
@Serializable
data class GalleryItem(
    val id: String,
    val relPath: String,
    /** The Forge's own absolute path - what /api/ltx/run wants. */
    val absPath: String,
    val displayName: String,
    val bucket: String,
    val instance: String,
    val v: Long = 0L,
    val runId: String = "",
) {
    private val enc get() = java.net.URLEncoder.encode(relPath, "UTF-8")
    private val stamp get() = if (v > 0) "&v=$v" else ""

    /** The full picture. */
    val imageUrl: String
        get() = Session.url("/api/file?path=$enc$stamp")

    /** A small copy for tiles: about 20 KB instead of a couple of MB. */
    val thumbUrl: String
        get() = Session.url("/api/thumb?path=$enc$stamp&w=480")

    /**
     * Where the picture stands in the list, as a time in ms. The number in "run_20261216_013228_950" is when the job
     * STARTED, and jobs start in the order of the line, so a fast box never pushes its pictures past a slow one.
     * Edits, clips and old batch names carry the time of something else: for those the file's own time counts.
     */
    fun lineTime(): Long {
        val made = v / 1_000_000
        val m = if ("__edit_" in relPath) null else RUN_NAME.find(relPath)
        val start = m?.let {
            runCatching {
                java.time.LocalDateTime.parse(it.groupValues[1] + it.groupValues[2], RUN_TIME)
                    .atZone(java.time.ZoneId.systemDefault()).toInstant().toEpochMilli() + (it.groupValues[3].toLongOrNull() ?: 0L)
            }.getOrNull()
        }
        return if (start != null && made - start in 0..3_600_000L) start else made
    }

    /** LTX output is animated and large: it is never saved ahead of time at full size. */
    val isVideo: Boolean get() = bucket == "ltx"
}

private val RUN_NAME = Regex("""run_(\d{8})_(\d{6})(?:_(\d{3}))?""")
private val RUN_TIME = java.time.format.DateTimeFormatter.ofPattern("yyyyMMddHHmmss")

@Serializable
private data class WireGalleryItem(
    val id: String? = null,
    @SerialName("rel_path") val relPath: String? = null,
    val path: String? = null,
    @SerialName("display_name") val displayName: String? = null,
    val filename: String? = null,
    val bucket: String? = null,
    val instance: String? = null,
    @SerialName("run_id") val runId: String? = null,
    val v: Long? = null,
)

@Serializable
private data class WireGallery(val items: List<WireGalleryItem> = emptyList())

/** The signed-in account, and which tabs the server lets it use. */
@Serializable
data class MeInfo(
    val username: String = "",
    val role: String = "user",
    val features: List<String> = emptyList(),
    val tabs: List<String> = emptyList(),
)

/** One cancelled job the Forge has saved, so it can be put back in the line. */
data class CancelledItem(
    val id: String,
    val kind: String,
    val label: String,
    val prompt: String,
    val loras: List<String>,
    val requeuedAs: String?,
    val restorable: Boolean,
)

data class CancelledDay(val date: String, val items: List<CancelledItem>)

/** One row in Monster Lab's list. */
data class LabJob(
    val id: String,
    val kind: String,
    val label: String,
    val status: String,
    val from: String?,
    val to: String?,
    val error: String?,
)

/** A LoRA the render box can load. */
@Serializable
data class LoraChoice(val filename: String, val name: String, val compatible: Boolean)

@Serializable
data class LoraList(val items: List<LoraChoice>, val max: Int)

/** A picture's saved recipe, for sending it back into Quick Conjure. */
data class Recipe(
    val positive: String,
    val negative: String,
    val checkpoint: String,
    val seed: Long?,
    val width: Int?,
    val height: Int?,
    val steps: Int?,
    val cfg: Float?,
    val loras: List<Pair<String, Float>>,
)

/** What went wrong, in words the user can act on. */
class ForgeError(
    val friendly: String,
    cause: Throwable? = null,
    /** True only when the Forge itself refused the session. */
    val rejected: Boolean = false,
) : Exception(friendly, cause)

/**
 * The three possible answers to "is my login still good?".
 *
 * UNREACHABLE is deliberately NOT the same as REJECTED. Treating them alike
 * means a dropped VPN silently throws the login away and makes you type your
 * password again - which is exactly the wrong response to a network blip.
 */
enum class AuthState { OK, REJECTED, UNREACHABLE }

/** What Hermes is up to, per /api/hermes/status. */
data class HermesStatus(
    val running: Boolean,
    val gatewayUp: Boolean,
    val model: String?,
    val vramGb: Double,
    val port: Int,
)

object ForgeApi {

    internal val json = Json { ignoreUnknownKeys = true; isLenient = true }
    private val JSON_MEDIA = "application/json; charset=utf-8".toMediaType()

    /**
     * Every network failure becomes a sentence, never a blank screen. The most
     * likely cause by far is Tailscale being switched off, so that is named
     * first rather than buried.
     */
    internal fun explain(e: Exception): ForgeError = when (e) {
        is UnknownHostException -> ForgeError(
            "Cannot find ${Session.host}.\n\nIs Tailscale switched on?"
        )
        is ConnectException -> ForgeError(
            "Tailscale looks fine, but nothing answered at ${Session.host}.\n\n" +
                "Is The Forge running on the PC?"
        )
        is SocketTimeoutException -> ForgeError(
            "${Session.host} did not answer in time.\n\nThe PC may be asleep."
        )
        is ForgeError -> e
        else -> ForgeError(e.message ?: "Something went wrong.", e)
    }

    internal suspend fun getString(path: String): String = withContext(Dispatchers.IO) {
        try {
            val req = Request.Builder().url(Session.url(path)).get().build()
            Session.http.newCall(req).execute().use { r ->
                val body = r.body?.string().orEmpty()
                if (r.code == 401) {
                    throw ForgeError("Your login expired. Sign in again.", rejected = true)
                }
                // 403 is "you may not": the login is fine, so it must NOT sign you out.
                if (r.code == 403) throw ForgeError("Your account is not allowed to do that.")
                if (!r.isSuccessful) throw ForgeError("Forge said ${r.code} for $path")
                body
            }
        } catch (e: IOException) {
            throw explain(e)
        }
    }

    internal suspend fun postJson(path: String, payload: String): String = withContext(Dispatchers.IO) {
        try {
            val req = Request.Builder()
                .url(Session.url(path))
                .post(payload.toRequestBody(JSON_MEDIA))
                .build()
            Session.http.newCall(req).execute().use { r ->
                val body = r.body?.string().orEmpty()
                if (r.code == 401) throw ForgeError("Your login expired. Sign in again.", rejected = true)
                if (!r.isSuccessful) {
                    val msg = runCatching {
                        json.parseToJsonElement(body).jsonObject["detail"]?.jsonPrimitive?.content
                    }.getOrNull()
                    throw ForgeError(msg ?: if (r.code == 403) "Your account is not allowed to do that."
                                            else "Forge said ${r.code} for $path")
                }
                body
            }
        } catch (e: IOException) {
            throw explain(e)
        }
    }

    internal suspend fun putJson(path: String, payload: String): String = withContext(Dispatchers.IO) {
        try {
            val req = Request.Builder()
                .url(Session.url(path))
                .put(payload.toRequestBody(JSON_MEDIA))
                .build()
            Session.http.newCall(req).execute().use { r ->
                val body = r.body?.string().orEmpty()
                if (!r.isSuccessful) throw ForgeError("Forge said ${r.code} for $path")
                body
            }
        } catch (e: IOException) {
            throw explain(e)
        }
    }

    /** Sign in. The cookie jar stores the session for us on success. */
    suspend fun login(username: String, password: String): String {
        val payload = buildJsonObject {
            put("username", username)
            put("password", password)
            put("remember", true)
        }.toString()
        val body = postJson("/api/auth/login", payload)
        val obj = json.parseToJsonElement(body) as JsonObject
        return obj["username"]?.jsonPrimitive?.content ?: username
    }

    /**
     * Does a Forge answer at the configured address?
     *
     * Used by first-run setup. Being told "sign in" counts as success - it
     * proves a Forge is there. Only a network failure means the address is
     * wrong, and that arrives as a ForgeError with a plain-English reason.
     */
    suspend fun reachable() {
        try {
            getString("/api/auth/status")
        } catch (e: ForgeError) {
            if (!e.rejected) throw e
        }
    }

    /**
     * Is the stored cookie still good?
     *
     * Returns UNREACHABLE - never REJECTED - when the Forge cannot be contacted,
     * so a VPN drop leaves the login intact instead of quietly signing you out.
     */
    suspend fun checkAuth(): AuthState = try {
        val obj = json.parseToJsonElement(getString("/api/auth/status")) as JsonObject
        val ok = obj["authenticated"]?.jsonPrimitive?.contentOrNull() == "true"
        if (ok) AuthState.OK else AuthState.REJECTED
    } catch (e: ForgeError) {
        if (e.rejected) AuthState.REJECTED else AuthState.UNREACHABLE
    } catch (e: Exception) {
        AuthState.UNREACHABLE
    }

    /**
     * The whole gallery in one call. The server ignores `limit` and sends everything: about 28 MB for 12,000
     * pictures (1.4 MB on the wire, because it is compressed).
     *
     * The old code read that into one string and parsed it into a tree of objects, which runs a phone out of
     * memory. This reads it as a stream straight into a small list, skipping everything the app does not use,
     * and waits as long as the server needs to build it.
     */
    @OptIn(ExperimentalSerializationApi::class)
    suspend fun gallery(source: String = "all"): List<GalleryItem> = withContext(Dispatchers.IO) {
        try {
            val req = Request.Builder().url(Session.url("/api/gallery?source=$source")).get().build()
            Session.longHttp.newCall(req).execute().use { r ->
                if (r.code == 401) throw ForgeError("Your login expired. Sign in again.", rejected = true)
                if (r.code == 403) throw ForgeError("Your account is not allowed to open the gallery.")
                if (!r.isSuccessful) throw ForgeError("The Forge said ${r.code} for the gallery.")
                val body = r.body ?: throw ForgeError("The gallery answer was empty.")
                val wire = body.byteStream().use { json.decodeFromStream<WireGallery>(it) }
                wire.items.mapNotNull { o ->
                    val rel = o.relPath ?: o.path ?: return@mapNotNull null
                    GalleryItem(
                        id = o.id ?: rel,
                        relPath = rel,
                        absPath = o.path ?: rel,
                        // The name shown is the real file name (no extension), the same name a download gets.
                        displayName = rel.substringAfterLast('/').substringAfterLast('\\').substringBeforeLast('.')
                            .ifBlank { o.displayName ?: o.filename ?: rel },
                        bucket = o.bucket ?: "",
                        instance = o.instance ?: "local",
                        v = o.v ?: 0L,
                        runId = o.runId ?: "",
                    )
                }.map { it.lineTime() to it }.sortedByDescending { it.first }.map { it.second }
            }
        } catch (e: IOException) {
            throw explain(e)
        }
    }

    /** Who am I, and which tabs may I use? Stored so the app opens the right screens even offline. */
    suspend fun refreshAccount() {
        val me = json.decodeFromString<MeInfo>(getString("/api/auth/me"))
        Session.userName = me.username
        Session.role = me.role
        Session.tabs = me.tabs.toSet()
    }

    /** The copy-to-clipboard recipe card for one picture. */
    suspend fun galleryPrompt(path: String): String {
        val q = java.net.URLEncoder.encode(path, "UTF-8")
        val o = json.parseToJsonElement(getString("/api/gallery/prompt?path=$q")) as JsonObject
        return o["card"]?.jsonPrimitive?.contentOrNull()
            ?: o["text"]?.jsonPrimitive?.contentOrNull()
            ?: o["prompt"]?.jsonPrimitive?.contentOrNull()
            ?: ""
    }

    /** Destroy files on the Forge. There is no undo. */
    suspend fun deleteImages(paths: List<String>) {
        val payload = buildJsonObject {
            put("paths", kotlinx.serialization.json.JsonArray(
                paths.map { kotlinx.serialization.json.JsonPrimitive(it) }
            ))
        }.toString()
        postJson("/api/gallery/delete", payload)
    }

    /**
     * Grow pictures 2x or 4x. Each one becomes a job in the same queue as every render, so a grow never runs
     * beside a render. Returns how many were added, plus a sentence for each one that was refused.
     */
    suspend fun growPictures(items: List<GalleryItem>, scale: Int): Pair<Int, List<String>> {
        val payload = buildJsonObject {
            put("scale", scale)
            put("items", kotlinx.serialization.json.JsonArray(items.map {
                buildJsonObject {
                    put("path", it.absPath)
                    put("run_id", it.runId.ifBlank { "upscales" })
                }
            }))
        }.toString()
        val o = json.parseToJsonElement(postJson("/api/upscale/image/add", payload)) as JsonObject
        val added = (o["added"] as? kotlinx.serialization.json.JsonArray)?.size ?: 0
        val errs = (o["errors"] as? kotlinx.serialization.json.JsonArray)
            ?.mapNotNull { (it as? kotlinx.serialization.json.JsonPrimitive)?.contentOrNull() } ?: emptyList()
        return added to errs
    }

    /** Monster Lab's own rows (video and picture grows), read from the one shared queue. */
    suspend fun labQueue(): List<LabJob> {
        val o = json.parseToJsonElement(getString("/api/upscale/video/queue")) as JsonObject
        return (o["jobs"] as? kotlinx.serialization.json.JsonArray)?.mapNotNull { el ->
            val j = el as? JsonObject ?: return@mapNotNull null
            LabJob(
                id = j["id"]?.jsonPrimitive?.contentOrNull() ?: return@mapNotNull null,
                kind = j["kind"]?.jsonPrimitive?.contentOrNull() ?: "grow",
                label = j["label"]?.jsonPrimitive?.contentOrNull().orEmpty(),
                status = j["status"]?.jsonPrimitive?.contentOrNull().orEmpty(),
                from = j["from"]?.jsonPrimitive?.contentOrNull(),
                to = j["to"]?.jsonPrimitive?.contentOrNull(),
                error = j["error"]?.jsonPrimitive?.contentOrNull(),
            )
        } ?: emptyList()
    }

    suspend fun labCancel(id: String) {
        postJson("/api/upscale/video/cancel", buildJsonObject { put("id", id) }.toString())
    }

    suspend fun labClearFinished() { postJson("/api/upscale/video/clear", "{}") }

    /** A picture's saved recipe, to load it back into Quick Conjure. */
    suspend fun recipe(path: String): Recipe {
        val q = java.net.URLEncoder.encode(path, "UTF-8")
        val o = json.parseToJsonElement(getString("/api/gallery/prompt-fields?path=$q")) as JsonObject
        fun str(k: String) = o[k]?.jsonPrimitive?.contentOrNull().orEmpty()
        val loras = (o["loras"] as? kotlinx.serialization.json.JsonArray)?.mapNotNull { el ->
            val l = el as? JsonObject ?: return@mapNotNull null
            val n = l["name"]?.jsonPrimitive?.contentOrNull() ?: return@mapNotNull null
            n to (l["weight"]?.jsonPrimitive?.contentOrNull()?.toFloatOrNull() ?: 1f)
        } ?: emptyList()
        return Recipe(
            positive = str("positive"), negative = str("negative"), checkpoint = str("checkpoint"),
            seed = o["seed"]?.jsonPrimitive?.contentOrNull()?.toDoubleOrNull()?.toLong(),
            width = o["width"]?.jsonPrimitive?.contentOrNull()?.toDoubleOrNull()?.toInt(),
            height = o["height"]?.jsonPrimitive?.contentOrNull()?.toDoubleOrNull()?.toInt(),
            steps = o["steps"]?.jsonPrimitive?.contentOrNull()?.toDoubleOrNull()?.toInt(),
            cfg = o["cfg"]?.jsonPrimitive?.contentOrNull()?.toFloatOrNull(),
            loras = loras,
        )
    }

    /** The LoRAs a box can load. `profile` (e.g. "anima") hides the ones that do not fit the chosen model. */
    suspend fun loras(profile: String?, instance: String?): LoraList {
        val parts = mutableListOf<String>()
        if (!profile.isNullOrBlank()) parts += "profile=" + java.net.URLEncoder.encode(profile, "UTF-8")
        if (!instance.isNullOrBlank()) parts += "instance=" + java.net.URLEncoder.encode(instance, "UTF-8")
        val q = if (parts.isEmpty()) "" else "?" + parts.joinToString("&")
        val o = json.parseToJsonElement(getString("/api/loras/local$q")) as JsonObject
        val items = (o["loras"] as? kotlinx.serialization.json.JsonArray)?.mapNotNull { el ->
            val l = el as? JsonObject ?: return@mapNotNull null
            if (l["video"]?.jsonPrimitive?.contentOrNull() == "true") return@mapNotNull null
            LoraChoice(
                // comfy_ref carries the subfolder ("illustrious\\foo.safetensors"); ComfyUI only accepts that exact
                // text. The bare file name works only for LoRAs sitting at the top of the folder.
                filename = l["comfy_ref"]?.jsonPrimitive?.contentOrNull()
                    ?: l["filename"]?.jsonPrimitive?.contentOrNull() ?: return@mapNotNull null,
                name = l["name"]?.jsonPrimitive?.contentOrNull().orEmpty(),
                compatible = l["compatible"]?.jsonPrimitive?.contentOrNull() != "false",
            )
        } ?: emptyList()
        return LoraList(items, o["max_loras"]?.jsonPrimitive?.contentOrNull()?.toIntOrNull() ?: 2)
    }

    // ── held queue, and cancelled jobs ────────────────────────────────

    /** Hold the line: what is running finishes, nothing new starts. */
    suspend fun queuePause() { postJson("/api/video/queue/pause", "{}") }

    /** Every job you cancelled, by day. The Forge saves them, so they can be put back. */
    suspend fun cancelledJobs(): List<CancelledDay> {
        val o = json.parseToJsonElement(getString("/api/video/queue/cancelled")) as JsonObject
        return (o["dates"] as? kotlinx.serialization.json.JsonArray)?.mapNotNull { dEl ->
            val d = dEl as? JsonObject ?: return@mapNotNull null
            val items = (d["items"] as? kotlinx.serialization.json.JsonArray)?.mapNotNull { iEl ->
                val i = iEl as? JsonObject ?: return@mapNotNull null
                CancelledItem(
                    id = i["id"]?.jsonPrimitive?.contentOrNull() ?: return@mapNotNull null,
                    kind = i["kind"]?.jsonPrimitive?.contentOrNull().orEmpty(),
                    label = i["label"]?.jsonPrimitive?.contentOrNull().orEmpty(),
                    prompt = i["prompt"]?.jsonPrimitive?.contentOrNull().orEmpty(),
                    loras = (i["loras"] as? kotlinx.serialization.json.JsonArray)
                        ?.mapNotNull { (it as? kotlinx.serialization.json.JsonPrimitive)?.contentOrNull() } ?: emptyList(),
                    requeuedAs = i["requeued_as"]?.jsonPrimitive?.contentOrNull(),
                    restorable = i["restorable"]?.jsonPrimitive?.contentOrNull() == "true",
                )
            } ?: emptyList()
            CancelledDay(d["date"]?.jsonPrimitive?.contentOrNull().orEmpty(), items)
        } ?: emptyList()
    }

    /** Put cancelled jobs back at the END of the line. This never starts the queue. Returns (put back, skipped). */
    suspend fun requeueCancelled(ids: List<String>, date: String? = null): Pair<Int, Int> {
        val payload = buildJsonObject {
            if (date != null) put("date", date)
            else put("ids", kotlinx.serialization.json.JsonArray(ids.map { kotlinx.serialization.json.JsonPrimitive(it) }))
        }.toString()
        val o = json.parseToJsonElement(postJson("/api/video/queue/cancelled/requeue", payload)) as JsonObject
        val ok = (o["requeued"] as? kotlinx.serialization.json.JsonArray)?.size ?: 0
        val skipped = (o["skipped"] as? kotlinx.serialization.json.JsonArray)?.size ?: 0
        return ok to skipped
    }

    /** Raw bytes of one picture, for saving to the phone. */
    suspend fun fileBytes(path: String): ByteArray = withContext(Dispatchers.IO) {
        val q = java.net.URLEncoder.encode(path, "UTF-8")
        val req = Request.Builder().url(Session.url("/api/file?path=$q")).get().build()
        try {
            Session.http.newCall(req).execute().use { r ->
                if (!r.isSuccessful) throw ForgeError("Could not fetch the file (${r.code}).")
                r.body?.bytes() ?: throw ForgeError("The file was empty.")
            }
        } catch (e: IOException) {
            throw explain(e)
        }
    }

    // â”€â”€ Quick Conjure â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    /** Checkpoints available on a box, which one is selected, which family each is, and the saved defaults. */
    suspend fun checkpoints(instance: String?): CheckpointList {
        val q = if (instance.isNullOrBlank()) "" else "&instance=" + java.net.URLEncoder.encode(instance, "UTF-8")
        val root = json.parseToJsonElement(getString("/api/generation?filter=all$q")) as JsonObject
        val names = (root["checkpoints"] as? kotlinx.serialization.json.JsonArray)
            ?.mapNotNull { (it as? kotlinx.serialization.json.JsonPrimitive)?.contentOrNull() }
            ?: emptyList()
        val current = root["current"]?.jsonPrimitive?.contentOrNull() ?: names.firstOrNull() ?: ""
        val arch = (root["arch_by_name"] as? JsonObject)?.mapNotNull { (k, v) ->
            (v as? kotlinx.serialization.json.JsonPrimitive)?.contentOrNull()?.let { k to it }
        }?.toMap() ?: emptyMap()
        val gen = root["generation"] as? JsonObject
        return CheckpointList(
            names, current, arch,
            width = gen?.get("width")?.jsonPrimitive?.contentOrNull()?.toIntOrNull() ?: 0,
            height = gen?.get("height")?.jsonPrimitive?.contentOrNull()?.toIntOrNull() ?: 0,
            steps = gen?.get("steps")?.jsonPrimitive?.contentOrNull()?.toIntOrNull() ?: 0,
            cfg = gen?.get("cfg")?.jsonPrimitive?.contentOrNull()?.toFloatOrNull() ?: 0f,
        )
    }

    /**
     * Send a raw prompt off to be rendered. Returns nothing useful - the work
     * shows up on the Queue screen, same as the desktop.
     */
    suspend fun quickGen(
        positive: String,
        negative: String,
        checkpoint: String?,
        count: Int,
        steps: Int?,
        cfg: Float?,
        instance: String?,
        hold: Boolean = true,
        width: Int? = null,
        height: Int? = null,
        seed: Long? = null,
        /** "filename::weight", the same form the web page sends. */
        loraNames: List<String> = emptyList(),
        /** true = the shared line: whichever box is free takes the job (the "All boxes" tab). */
        balance: Boolean = false,
        /** Rush: the front of the line (a new Forge does it in one step; see the screen for the fallback). */
        front: Boolean = false,
        /** Straight into the Jail: it runs only when released. */
        jail: Boolean = false,
        /** "sfw" or "nsfw": how this job is paid when CivitAI makes it. null = the switch on the Queue screen. */
        civitai: String? = null,
    ): JsonObject {
        val payload = buildJsonObject {
            put("positive", positive)
            if (balance) put("balance", true)
            put("negative", negative)
            if (!checkpoint.isNullOrBlank()) put("checkpoint", checkpoint)
            put("count", count)
            if (steps != null) put("steps", steps)
            if (cfg != null) put("cfg", cfg)
            if (width != null && height != null) { put("width", width); put("height", height) }
            if (seed != null) put("seed", seed)
            if (loraNames.isNotEmpty()) put("lora_names", kotlinx.serialization.json.JsonArray(
                loraNames.map { kotlinx.serialization.json.JsonPrimitive(it) }
            ))
            // Always sent, as the web page does: blank = the plain day folder.
            put("character_name", "")
            if (!instance.isNullOrBlank()) put("instance", instance)
            put("hold", hold)
            if (front) put("front", true)
            if (jail) put("jail", true)
            if (civitai != null) put("civitai", civitai)
        }.toString()
        return json.parseToJsonElement(postJson("/api/quickgen", payload).ifBlank { "{}" }) as? JsonObject ?: JsonObject(emptyMap())
    }

    /** Models that exist on every box (the shared line can only use these). `perBox` is the file name each box uses. */
    suspend fun matchedModels(): List<MatchedModel> {
        val root = json.parseToJsonElement(getString("/api/instances/matched?types=checkpoints")) as JsonObject
        val ck = (root["types"] as? JsonObject)?.get("checkpoints") as? JsonObject ?: return emptyList()
        val arr = ck["matched"] as? kotlinx.serialization.json.JsonArray ?: return emptyList()
        return arr.mapNotNull { el ->
            val o = el as? JsonObject ?: return@mapNotNull null
            val key = o["key"]?.jsonPrimitive?.contentOrNull() ?: return@mapNotNull null
            val per = (o["per_box"] as? JsonObject)?.mapValues {
                (it.value as? kotlinx.serialization.json.JsonPrimitive)?.contentOrNull() ?: ""
            } ?: emptyMap()
            MatchedModel(key = key, perBox = per)
        }
    }

    /** The render boxes configured on the Forge. */
    suspend fun instances(): List<ForgeInstance> {
        val root = json.parseToJsonElement(getString("/api/instances")) as JsonObject
        return (root["instances"] as? kotlinx.serialization.json.JsonArray)?.mapNotNull { el ->
            val o = el as? JsonObject ?: return@mapNotNull null
            ForgeInstance(
                id = o["id"]?.jsonPrimitive?.contentOrNull() ?: return@mapNotNull null,
                name = o["name"]?.jsonPrimitive?.contentOrNull() ?: "box",
                url = o["url"]?.jsonPrimitive?.contentOrNull() ?: "",
                gpu = o["gpu"]?.jsonPrimitive?.contentOrNull() ?: "",
                arch = o["arch"]?.jsonPrimitive?.contentOrNull() ?: "",
                enabled = o["enabled"]?.jsonPrimitive?.contentOrNull() != "false",
                paid = o["paid"].b(),
            )
        } ?: emptyList()
    }

    // â”€â”€ Queue â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    /**
     * One window of the line (running first, then waiting in line order, then failed; plus finished when asked).
     * A new Forge sends just that page; an old one is read whole at most once a minute and cut here
     * (see Forge.queuePage). Whether the line is held comes from the small state call.
     */
    suspend fun queue(offset: Int = 0, showDone: Boolean = false, limit: Int = 100): QueueState {
        val page = Forge.queuePage(if (showDone) "running,queued,error,done" else "running,queued,error", offset, limit)
        val lanes = page["lanes"].obj().mapValues { it.value.s(it.key) }
        val jobs = page["jobs"].objs().mapNotNull { o ->
            QueueJob(
                id = o["id"].sOrNull() ?: return@mapNotNull null,
                kind = o["kind"].s(), label = o["label"].s(), status = o["status"].s(),
                error = o["error"].sOrNull(), instance = o["instance"].sOrNull(), place = o["place"].i(0),
            )
        }
        val st = runCatching { Forge.queueState() }.getOrNull()
        val meta = page["meta"].obj()
        return QueueState(
            jobs = jobs, lanes = lanes, multi = lanes.size > 1,
            paused = st?.get("paused")?.b() ?: meta["paused"].b(),
            pauseReason = st?.get("pause_reason")?.s() ?: meta["pause_reason"].s(),
            total = page["total"].i(jobs.size), offset = page["offset"].i(offset),
            waiting = st?.get("waiting")?.i() ?: page["counts"].obj()["queued"].i(),
            running = st?.get("running")?.i() ?: page["counts"].obj()["running"].i(),
            failed = st?.get("failed")?.i() ?: page["counts"].obj()["error"].i(),
            counts = page["counts"].obj().mapValues { it.value.i() },
            boxes = page["boxes"].objs().map(::boxRow),
        )
    }

    private fun boxRow(o: JsonObject) = BoxRow(
        id = o["id"].s(), name = o["name"].s(), on = o["on"].b(), why = o["why"].s(),
        paid = o["paid"].b(), mode = o["mode"].s("sfw"), slots = o["slots"].i(1),
    )

    /** Switch a render box on or off, or change how the CivitAI box pays. */
    suspend fun setBox(id: String, field: String, value: Any): BoxRow =
        boxRow(Forge.post("/api/instances/${enc(id)}/set", field to value)["box"].obj())

    /** The Buzz that is left: blue, green, yellow. */
    suspend fun buzz(): List<Int> =
        Forge.get("/api/civitai/buzz").let { listOf(it["blue"].i(), it["green"].i(), it["yellow"].i()) }

    private fun civitaiModels(o: JsonObject) = o["models"].objs().map {
        CivitaiModel(it["kind"].s(), it["name"].s(), it["title"].s(), it["words"].strings(), it["page"].s())
    }

    /** The models that were added with a CivitAI link. */
    suspend fun civitaiModels(): List<CivitaiModel> = civitaiModels(Forge.get("/api/civitai/models"))

    /** Add one by its link. The second value: the title, when it was in the list already. */
    suspend fun addCivitaiModel(link: String): Pair<List<CivitaiModel>, String?> {
        val o = Forge.post("/api/civitai/models", "link" to link)
        return civitaiModels(o) to (if (o["old"].b()) o["model"].obj()["title"].s() else null)
    }

    suspend fun removeCivitaiModel(m: CivitaiModel): List<CivitaiModel> =
        civitaiModels(Forge.post("/api/civitai/models/remove", "kind" to m.kind, "name" to m.name))

    /** Move one waiting job to place `position` (1 = next to run). */
    suspend fun queueMove(jobId: String, position: Int) {
        Forge.post("/api/video/queue/reorder", "job_id" to jobId, "position" to position)
    }

    /** Release a held queue - the phone's "Run queue". */
    suspend fun runQueue() { postJson("/api/video/queue/resume", "{}") }

    /**
     * Is Hermes sitting on the GPU? Checked before the queue is released, same
     * as the desktop: renders need that VRAM, and a forgotten Hermes session is
     * the usual thief.
     */
    suspend fun hermesStatus(): HermesStatus {
        val o = json.parseToJsonElement(getString("/api/hermes/status")) as JsonObject
        return HermesStatus(
            running = o["running"]?.jsonPrimitive?.contentOrNull() == "true",
            gatewayUp = o["gateway_up"]?.jsonPrimitive?.contentOrNull() == "true",
            model = o["model"]?.jsonPrimitive?.contentOrNull(),
            vramGb = o["vram_gb"]?.jsonPrimitive?.contentOrNull()?.toDoubleOrNull() ?: 0.0,
            port = o["port"]?.jsonPrimitive?.contentOrNull()?.toIntOrNull() ?: 0,
        )
    }

    /** Banish Hermes: shut the gateway down and free whatever it holds. */
    suspend fun hermesDestroy() { postJson("/api/hermes/destroy", "{}") }

    // â”€â”€ The Mountain â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    suspend fun masterPrompt(): MasterPrompt {
        val o = json.parseToJsonElement(getString("/api/master-prompt")) as JsonObject
        return MasterPrompt(
            text = o["text"]?.jsonPrimitive?.contentOrNull().orEmpty(),
            negative = o["negative"]?.jsonPrimitive?.contentOrNull().orEmpty(),
        )
    }

    suspend fun saveMasterPrompt(text: String, negative: String) {
        val payload = buildJsonObject {
            put("text", text)
            put("negative", negative)
        }.toString()
        putJson("/api/master-prompt", payload)
    }

    /**
     * Vision rewrite for LTX Anim: Qwen LOOKS at the chosen picture and writes a
     * motion prompt for it, keeping whatever the user typed as the intent.
     *
     * The Forge runs this as a queue job that jumps the line, so this waits for
     * that job to finish and hands back the text. Leave `guidance` blank to get
     * a prompt written purely from the picture.
     */
    suspend fun visionMotionPrompt(
        paths: List<String>,
        guidance: String,
        onWaiting: (String) -> Unit = {},
    ): String {
        val payload = buildJsonObject {
            put("paths", kotlinx.serialization.json.JsonArray(
                paths.map { kotlinx.serialization.json.JsonPrimitive(it) }
            ))
            put("dry_run", false)
            put("refresh", false)
            put("guidance", guidance)
        }.toString()
        val started = json.parseToJsonElement(
            postJson("/api/ltx/vision-prompt", payload)
        ) as JsonObject
        val jobId = started["job_id"]?.jsonPrimitive?.contentOrNull()
            ?: throw ForgeError("The Forge did not start the vision job.")

        // Qwen has to load into VRAM, so this is minutes rather than seconds. One job is followed (an old
        // Forge: the shared copy of the whole line, re-read at most every 30 s), never the whole list every 2 s.
        val job = Forge.waitJob(jobId, 30 * 60_000L) { st, place ->
            onWaiting(if (st == "running") "looking at the picture…" else "waiting for the GPU" + if (place > 0) " (#$place)…" else "…")
        }
        run {
            when (job["status"]?.jsonPrimitive?.contentOrNull()) {
                "done" -> {
                    val prompts = (job["result"] as? JsonObject)
                        ?.get("prompts") as? kotlinx.serialization.json.JsonArray
                        ?: throw ForgeError("The vision job returned nothing.")
                    val first = prompts.mapNotNull { it as? JsonObject }
                        .firstOrNull { !(it["vision_prompt"]?.jsonPrimitive?.contentOrNull()).isNullOrBlank() }
                        ?: throw ForgeError(
                            prompts.mapNotNull { (it as? JsonObject) }
                                .firstNotNullOfOrNull { it["error"]?.jsonPrimitive?.contentOrNull() }
                                ?: "The vision model had nothing to say about that picture."
                        )
                    return first["vision_prompt"]!!.jsonPrimitive.content
                }
                "gone" -> throw ForgeError("The vision job finished and left the line before its answer was read. Try again.")
                "timeout" -> throw ForgeError("The vision model took longer than 30 minutes. Try again.")
                else -> throw ForgeError(
                    job["error"]?.jsonPrimitive?.contentOrNull() ?: "The vision job failed."
                )
            }
        }
    }

    /** Server-side prompt rewrite. kind is "image" or "video". */
    suspend fun transmute(prompt: String, kind: String): String {
        val payload = buildJsonObject {
            put("prompt", prompt)
            put("kind", kind)
        }.toString()
        val o = json.parseToJsonElement(postJson("/api/transmute/prompt", payload)) as JsonObject
        return o["prompt"]?.jsonPrimitive?.contentOrNull()
            ?: o["result"]?.jsonPrimitive?.contentOrNull()
            ?: prompt
    }

    /** Rewrite every job for the next round. */
    suspend fun evolve(extra: String?) {
        val payload = buildJsonObject {
            if (!extra.isNullOrBlank()) put("extra", extra)
            put("round", 0)
        }.toString()
        postJson("/api/evolve", payload)
    }

    /** Kick off a batch round. */
    suspend fun runRound(
        rounds: Int,
        jobsPerRound: Int,
        imagesPerJob: Int,
        instance: String?,
        hold: Boolean = true,
    ) {
        val payload = buildJsonObject {
            put("rounds", rounds)
            put("jobs_per_round", jobsPerRound)
            put("images_per_job", imagesPerJob)
            put("evolve_between", false)
            if (!instance.isNullOrBlank()) put("instance", instance)
            put("hold", hold)
        }.toString()
        postJson("/api/run-round", payload)
    }

    // â”€â”€ Text to Video â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    suspend fun textToVideo(
        prompt: String,
        seconds: Int,
        size: String,
        smooth: Boolean,
        nsfw: Boolean,
        hold: Boolean = true,
    ) {
        val payload = buildJsonObject {
            put("prompt", prompt)
            put("seconds", seconds)
            put("size", size)
            put("smooth", smooth)
            put("nsfw", nsfw)
            put("hold", hold)
        }.toString()
        postJson("/api/ltx/t2v", payload)
    }

    suspend fun t2vStatus(): T2vStatus {
        val o = json.parseToJsonElement(getString("/api/ltx/t2v/status")) as JsonObject
        return T2vStatus(
            running = o["running"]?.jsonPrimitive?.contentOrNull() == "true",
            stage = o["stage"]?.jsonPrimitive?.contentOrNull().orEmpty(),
            percent = o["percent"]?.jsonPrimitive?.contentOrNull()?.toFloatOrNull()?.toInt() ?: 0,
        )
    }

    // â”€â”€ LTX Anim â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    /** Animate pictures that already exist. Paths are the Forge's own absolute paths. */
    suspend fun ltxRun(
        paths: List<String>,
        seconds: Int,
        size: String,
        smooth: Boolean,
        nsfw: Boolean,
        motion: String = "",
        hold: Boolean = true,
    ) {
        val payload = buildJsonObject {
            put("paths", kotlinx.serialization.json.JsonArray(
                paths.map { kotlinx.serialization.json.JsonPrimitive(it) }
            ))
            put("dry_run", false)
            put("seconds", seconds)
            put("size", size)
            put("smooth", smooth)
            put("nsfw", nsfw)
            // One motion prompt applied to every chosen still. Left out entirely
            // when blank, so the Forge falls back to writing one per picture.
            if (motion.isNotBlank()) {
                put("vision_prompts", buildJsonObject {
                    paths.forEach { put(it, motion) }
                })
            }
            put("hold", hold)
        }.toString()
        postJson("/api/ltx/run", payload)
    }

    // â”€â”€ The Vault â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    suspend fun downloadJobs(): List<DownloadJob> {
        val root = json.parseToJsonElement(getString("/api/downloads/jobs"))
        val arr = when (root) {
            is kotlinx.serialization.json.JsonArray -> root
            is JsonObject -> root["jobs"] as? kotlinx.serialization.json.JsonArray
            else -> null
        } ?: return emptyList()
        return arr.mapNotNull { el ->
            val o = el as? JsonObject ?: return@mapNotNull null
            DownloadJob(
                id = o["id"]?.jsonPrimitive?.contentOrNull() ?: return@mapNotNull null,
                name = o["name"]?.jsonPrimitive?.contentOrNull()
                    ?: o["filename"]?.jsonPrimitive?.contentOrNull() ?: "download",
                status = o["status"]?.jsonPrimitive?.contentOrNull().orEmpty(),
                percent = o["percent"]?.jsonPrimitive?.contentOrNull()?.toFloatOrNull()?.toInt() ?: 0,
            )
        }
    }

    /** Free VRAM on the render boxes. */
    suspend fun freeVram() { postJson("/api/vram/free", "{}") }

    suspend fun queueRemove(jobId: String) { postJson("/api/video/queue/$jobId/remove", "{}") }
    suspend fun queueRetry(jobId: String) { postJson("/api/video/queue/$jobId/retry", "{}") }
    suspend fun cancelAll() { postJson("/api/gen/cancel-all", "{}") }

    private fun kotlinx.serialization.json.JsonPrimitive.contentOrNull(): String? =
        if (this is kotlinx.serialization.json.JsonNull) null else content
}

/** One row in the queue. */
data class QueueJob(
    val id: String,
    val kind: String,
    val label: String,
    val status: String,
    val error: String?,
    val instance: String?,
    /** Its place in the waiting line (1 = next), 0 when not waiting. */
    val place: Int = 0,
)

data class QueueState(
    val jobs: List<QueueJob>,
    val lanes: Map<String, String>,
    val multi: Boolean,
    /** Queue is holding: jobs are lined up but nothing starts until released. */
    val paused: Boolean = false,
    val pauseReason: String = "",
    /** Rows in the whole list, and where this window of rows starts. */
    val total: Int = 0,
    val offset: Int = 0,
    val waiting: Int = 0,
    val running: Int = 0,
    val failed: Int = 0,
    /** Rows per status in the whole line (done and cancelled too). */
    val counts: Map<String, Int> = emptyMap(),
    /** The render boxes and whether each may work. Empty from an older Forge. */
    val boxes: List<BoxRow> = emptyList(),
)

/** One render box on the Queue screen. `why`: why it switched itself off. The rest is for CivitAI only. */
data class BoxRow(
    val id: String,
    val name: String,
    val on: Boolean,
    val why: String,
    val paid: Boolean,
    val mode: String,
    val slots: Int,
)

@Serializable
data class CheckpointList(
    val names: List<String>,
    val current: String,
    val arch: Map<String, String> = emptyMap(),
    val width: Int = 0,
    val height: Int = 0,
    val steps: Int = 0,
    val cfg: Float = 0f,
) {
    /**
     * Which family a model belongs to ("anima", "illustrious", ...). The Forge lists models with backslashes
     * in this table and with forward slashes elsewhere, so the two kinds of slash are treated as the same.
     */
    fun familyOf(name: String): String? {
        if (name.isBlank()) return null
        arch[name]?.let { return it }
        val n = name.replace('\\', '/')
        return arch.entries.firstOrNull { it.key.replace('\\', '/') == n }?.value
    }
}

data class MasterPrompt(val text: String, val negative: String)

data class T2vStatus(val running: Boolean, val stage: String, val percent: Int)

data class DownloadJob(val id: String, val name: String, val status: String, val percent: Int)

/** One model found on every box. `perBox[boxId]` is the file name that box loads it by. */
data class MatchedModel(
    val key: String,
    val perBox: Map<String, String>,
)

data class ForgeInstance(
    val id: String,
    val name: String,
    val url: String,
    val gpu: String,
    val arch: String,
    val enabled: Boolean,
    /** The CivitAI box: it takes models by link, not from files. */
    val paid: Boolean = false,
)

/** A model on CivitAI that was added with a link (no file on the PC). */
data class CivitaiModel(
    val kind: String,
    val name: String,
    val title: String,
    val words: List<String>,
    val page: String,
)

