package org.theforge.app

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException

// ── Small JSON helpers: every new screen reads the Forge's answers with these ──

fun JsonElement?.obj(): JsonObject = (this as? JsonObject) ?: JsonObject(emptyMap())
fun JsonElement?.list(): List<JsonElement> = (this as? JsonArray)?.toList() ?: emptyList()
fun JsonElement?.objs(): List<JsonObject> = list().mapNotNull { it as? JsonObject }
fun JsonElement?.sOrNull(): String? = (this as? JsonPrimitive)?.let { if (it is JsonNull) null else it.content }
fun JsonElement?.s(def: String = ""): String = sOrNull() ?: def
fun JsonElement?.i(def: Int = 0): Int = sOrNull()?.toDoubleOrNull()?.toInt() ?: def
fun JsonElement?.l(): Long? = sOrNull()?.toDoubleOrNull()?.toLong()
fun JsonElement?.d(def: Double = 0.0): Double = sOrNull()?.toDoubleOrNull() ?: def
fun JsonElement?.b(): Boolean = sOrNull() == "true"
fun JsonElement?.strings(): List<String> = list().mapNotNull { it.sOrNull() }
fun enc(s: String): String = java.net.URLEncoder.encode(s, "UTF-8")

/** Kotlin values → JSON (String, numbers, Boolean, null, List, Map, JsonElement). */
fun toJson(v: Any?): JsonElement = when (v) {
    null -> JsonNull
    is JsonElement -> v
    is String -> JsonPrimitive(v)
    is Number -> JsonPrimitive(v)
    is Boolean -> JsonPrimitive(v)
    is Map<*, *> -> JsonObject(v.entries.associate { (k, x) -> k.toString() to toJson(x) })
    is Iterable<*> -> JsonArray(v.map { toJson(it) })
    else -> JsonPrimitive(v.toString())
}

fun jsonBody(vararg pairs: Pair<String, Any?>): String = toJson(mapOf(*pairs)).toString()

/** A file the user picked on the phone, ready to upload. */
data class PickedFile(val name: String, val bytes: ByteArray, val mime: String)

/**
 * The thin layer every new screen uses: GET / POST / PUT as JSON, uploads,
 * and the queue reads that stay cheap with a very long line.
 */
object Forge {
    suspend fun get(path: String): JsonObject =
        ForgeApi.json.parseToJsonElement(ForgeApi.getString(path).ifBlank { "{}" }).obj()

    suspend fun post(path: String, vararg body: Pair<String, Any?>): JsonObject =
        ForgeApi.json.parseToJsonElement(ForgeApi.postJson(path, jsonBody(*body)).ifBlank { "{}" }).obj()

    suspend fun postMap(path: String, body: Map<String, Any?>): JsonObject =
        ForgeApi.json.parseToJsonElement(ForgeApi.postJson(path, toJson(body).toString()).ifBlank { "{}" }).obj()

    suspend fun put(path: String, body: Map<String, Any?>): JsonObject =
        ForgeApi.json.parseToJsonElement(ForgeApi.putJson(path, toJson(body).toString()).ifBlank { "{}" }).obj()

    /** DELETE (used by Users ▸ remove an account). */
    suspend fun delete(path: String): JsonObject = withContext(Dispatchers.IO) {
        val req = Request.Builder().url(Session.url(path)).delete().build()
        try {
            Session.http.newCall(req).execute().use { r ->
                val text = r.body?.string().orEmpty()
                if (r.code == 401) throw ForgeError("Your login expired. Sign in again.", rejected = true)
                if (!r.isSuccessful) {
                    val msg = runCatching { ForgeApi.json.parseToJsonElement(text).obj()["detail"].sOrNull() }.getOrNull()
                    throw ForgeError(msg ?: "Forge said ${r.code} for $path")
                }
                ForgeApi.json.parseToJsonElement(text.ifBlank { "{}" }).obj()
            }
        } catch (e: IOException) {
            throw ForgeApi.explain(e)
        }
    }

    /** A POST that may take minutes (a repair, a story being written): the long client. */
    suspend fun postLong(path: String, body: Map<String, Any?>): JsonObject = postLongRaw(path, toJson(body).toString())

    suspend fun postLongRaw(path: String, json: String): JsonObject = withContext(Dispatchers.IO) {
        val req = Request.Builder().url(Session.url(path))
            .post(json.toRequestBody("application/json; charset=utf-8".toMediaType())).build()
        try {
            Session.longHttp.newBuilder().readTimeout(900, java.util.concurrent.TimeUnit.SECONDS)
                .callTimeout(960, java.util.concurrent.TimeUnit.SECONDS).build()
                .newCall(req).execute().use { r ->
                    val text = r.body?.string().orEmpty()
                    if (r.code == 401) throw ForgeError("Your login expired. Sign in again.", rejected = true)
                    if (!r.isSuccessful) {
                        val msg = runCatching { ForgeApi.json.parseToJsonElement(text).obj()["detail"].sOrNull() }.getOrNull()
                        throw ForgeError(msg ?: "Forge said ${r.code} for $path")
                    }
                    ForgeApi.json.parseToJsonElement(text.ifBlank { "{}" }).obj()
                }
        } catch (e: IOException) {
            throw ForgeApi.explain(e)
        }
    }

    /** multipart/form-data upload (an HTML form). */
    suspend fun upload(
        path: String,
        files: List<PickedFile>,
        field: String = "files",
        fields: Map<String, String> = emptyMap(),
    ): JsonObject = withContext(Dispatchers.IO) {
        val b = MultipartBody.Builder().setType(MultipartBody.FORM)
        fields.forEach { (k, v) -> b.addFormDataPart(k, v) }
        files.forEach { f -> b.addFormDataPart(field, f.name, f.bytes.toRequestBody(f.mime.toMediaType())) }
        val req = Request.Builder().url(Session.url(path)).post(b.build()).build()
        try {
            Session.longHttp.newCall(req).execute().use { r ->
                val text = r.body?.string().orEmpty()
                if (r.code == 401) throw ForgeError("Your login expired. Sign in again.", rejected = true)
                if (!r.isSuccessful) {
                    val msg = runCatching { ForgeApi.json.parseToJsonElement(text).obj()["detail"].sOrNull() }.getOrNull()
                    throw ForgeError(msg ?: "Forge said ${r.code} for the upload.")
                }
                ForgeApi.json.parseToJsonElement(text.ifBlank { "{}" }).obj()
            }
        } catch (e: IOException) {
            throw ForgeApi.explain(e)
        }
    }

    /** Raw bytes (a picture, a video) from any Forge path. */
    suspend fun bytes(path: String): ByteArray = withContext(Dispatchers.IO) {
        val req = Request.Builder().url(Session.url(path)).get().build()
        try {
            Session.longHttp.newCall(req).execute().use { r ->
                if (!r.isSuccessful) throw ForgeError("Could not fetch it (${r.code}).")
                r.body?.bytes() ?: throw ForgeError("It was empty.")
            }
        } catch (e: IOException) {
            throw ForgeApi.explain(e)
        }
    }

    fun friendly(e: Throwable): String = (e as? ForgeError)?.friendly ?: e.message ?: "Something went wrong."

    // ── The queue, cheap even with 18,000 jobs ─────────────────────────────
    //
    // A new Forge sends one page (/api/video/queue/page) and one job
    // (/api/video/queue/job/<id>). An old one only has the whole list (~5 MB):
    // the app reads that at most once a minute and cuts pages from its copy.

    private var paged = 0          // 1 = has the page route, -1 = does not, 0 = not known yet
    private var pagedProbeAt = 0L
    private var jobRoute = 0
    private var full: JsonObject? = null
    private var fullAt = 0L

    private suspend fun fullList(maxAgeMs: Long, force: Boolean): JsonObject? {
        val now = System.currentTimeMillis()
        val have = full
        if (have == null || force || now - fullAt >= maxAgeMs) {
            val o = ForgeApi.json.parseToJsonElement(
                withContext(Dispatchers.IO) { getLong("/api/video/queue") }
            ).obj()
            full = o
            fullAt = System.currentTimeMillis()
        }
        return full
    }

    private suspend fun getLong(path: String): String {
        val req = Request.Builder().url(Session.url(path)).get().build()
        try {
            Session.longHttp.newCall(req).execute().use { r ->
                if (r.code == 401) throw ForgeError("Your login expired. Sign in again.", rejected = true)
                if (!r.isSuccessful) throw ForgeError("Forge said ${r.code} for $path")
                return r.body?.string().orEmpty()
            }
        } catch (e: IOException) {
            throw ForgeApi.explain(e)
        }
    }

    /**
     * One page of the line. `statuses` e.g. "running,queued,error" (Queue) or "jailed" (Jail).
     * Answer: {jobs, total, offset, limit, counts, meta, lanes}. Waiting rows carry `place`.
     */
    suspend fun queuePage(statuses: String, offset: Int, limit: Int, force: Boolean = false): JsonObject {
        val now = System.currentTimeMillis()
        if (paged >= 0 || now - pagedProbeAt >= 600_000) {
            try {
                val o = get("/api/video/queue/page?status=${enc(statuses)}&offset=$offset&limit=$limit")
                if (o.containsKey("total")) { paged = 1; return o }
            } catch (e: ForgeError) {
                if (e.rejected) throw e
                val m = e.friendly
                if ("404" in m || "403" in m || "405" in m || "allowed" in m) { paged = -1; pagedProbeAt = now }
                else throw e
            }
        }
        val f = fullList(60_000, force) ?: return JsonObject(emptyMap())
        return cutPage(f, statuses.split(",").map { it.trim() }.toSet(), offset, limit)
    }

    /** Cut one page from an old-style full list. Same shape as the server's page. */
    fun cutPage(f: JsonObject, statuses: Set<String>, offset: Int, limit: Int): JsonObject {
        val counts = mutableMapOf<String, Int>()
        val running = mutableListOf<JsonObject>()
        val rest = mutableListOf<JsonObject>()
        for (j in f["jobs"].objs()) {
            val st = j["status"].s()
            counts[st] = (counts[st] ?: 0) + 1
            if (st in statuses) (if (st == "running") running else rest).add(j)
        }
        val ordered = running + rest
        val rows = mutableListOf<JsonElement>()
        var place = 0
        for (i in 0 until minOf(ordered.size, offset + limit)) {
            val j = ordered[i]
            val waiting = j["status"].s() == "queued"
            if (waiting) place++
            if (i < offset) continue
            rows.add(if (waiting) JsonObject(j + ("place" to JsonPrimitive(place))) else j)
        }
        return toJson(mapOf(
            "jobs" to rows, "total" to ordered.size, "offset" to offset, "limit" to limit,
            "counts" to counts, "meta" to (f["meta"] ?: JsonObject(emptyMap())),
            "lanes" to (f["lanes"] ?: JsonObject(emptyMap())),
            "boxes" to f["boxes"].list(),
        )).obj()
    }

    /** The line's state only (paused? how many waiting / running / jailed). Cheap. */
    suspend fun queueState(): JsonObject = get("/api/video/queue/state")

    /**
     * One job's row. Returns null while unknown; {"status":"gone"} when it left the line.
     * Old server: the shared full list, re-read only when older than maxAgeMs.
     */
    suspend fun job(id: String, maxAgeMs: Long = 30_000): JsonObject? {
        if (jobRoute >= 0) {
            try {
                val o = get("/api/video/queue/job/${enc(id)}")
                if (o.containsKey("id")) { jobRoute = 1; return o }
            } catch (e: ForgeError) {
                if (e.rejected) throw e
                if ("job not found" in e.friendly) { jobRoute = 1; return toJson(mapOf("id" to id, "status" to "gone")).obj() }
                if ("404" in e.friendly || "403" in e.friendly || "405" in e.friendly) jobRoute = -1
                else return null
            }
        }
        val f = fullList(maxAgeMs, false) ?: return null
        return f["jobs"].objs().firstOrNull { it["id"].s() == id }
            ?: toJson(mapOf("id" to id, "status" to "gone")).obj()
    }

    val jobRouteLive: Boolean get() = jobRoute == 1

    /** Wait for a job to finish (done / error / cancelled / gone). onStatus gets "queued" / "running" (+ place). */
    suspend fun waitJob(id: String, limitMs: Long = 30 * 60_000, onStatus: (String, Int) -> Unit = { _, _ -> }): JsonObject {
        val t0 = System.currentTimeMillis()
        while (true) {
            delay(if (jobRouteLive) 3000 else 10_000)
            val j = job(id, 30_000)
            val st = j?.get("status").s()
            if (st == "queued" || st == "running") onStatus(st, j?.get("place").i(0))
            if (st in setOf("done", "error", "cancelled", "gone")) return j!!
            if (System.currentTimeMillis() - t0 > limitMs) return toJson(mapOf("status" to "timeout")).obj()
        }
    }

    /** Move jobs to the front, in order (old-server Rush). Returns "" or the error. */
    suspend fun bringToFront(ids: List<String>): String {
        var place = 1
        for (id in ids) {
            try {
                post("/api/video/queue/reorder", "job_id" to id, "position" to place)
                place++
            } catch (e: ForgeError) {
                if ("409" in e.friendly || "started" in e.friendly) continue
                return e.friendly
            }
        }
        return ""
    }

    /** The job ids an /api/quickgen answer names. */
    fun queuedIds(o: JsonObject): List<String> {
        val many = o["job_ids"].strings().filter { it.isNotBlank() }
        if (many.isNotEmpty()) return many
        return listOfNotNull(o["job_id"].sOrNull()?.takeIf { it.isNotBlank() })
    }
}
