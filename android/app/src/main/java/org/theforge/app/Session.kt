package org.theforge.app

import android.content.Context
import android.content.SharedPreferences
import okhttp3.Cookie
import okhttp3.CookieJar
import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import java.util.concurrent.TimeUnit

/**
 * Where the Forge lives and how we stay logged in.
 *
 * The session cookie is written to SharedPreferences the moment the server
 * hands it over, so closing the app does not log you out.
 */
object Session {

    /** Set per build: fixed for one machine, blank for everybody else. */
    val DEFAULT_HOST = Flavor.DEFAULT_HOST

    private const val PREFS = "forge_session_prefs"
    private const val KEY_COOKIE = "forge_session_cookie"
    private const val KEY_HOST = "forge_host"

    internal lateinit var prefs: SharedPreferences

    /** Set once from Application/Activity start. */
    fun init(ctx: Context) {
        prefs = ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    }

    var host: String
        get() = prefs.getString(KEY_HOST, DEFAULT_HOST) ?: DEFAULT_HOST
        set(v) = prefs.edit().putString(KEY_HOST, v.trimEnd('/')).apply()

    /** The raw `forge_session=...` value, or null when logged out. */
    var token: String?
        get() = prefs.getString(KEY_COOKIE, null)
        set(v) {
            if (v == null) prefs.edit().remove(KEY_COOKIE).apply()
            else prefs.edit().putString(KEY_COOKIE, v).apply()
        }

    val isLoggedIn: Boolean get() = !token.isNullOrBlank()

    /** Who is signed in, and which tabs the server says they may use. Remembered so the app opens right offline. */
    var userName: String
        get() = prefs.getString("forge_user", "") ?: ""
        set(v) = prefs.edit().putString("forge_user", v).apply()

    var role: String
        get() = prefs.getString("forge_role", "") ?: ""
        set(v) = prefs.edit().putString("forge_role", v).apply()

    /** Tab keys from /api/auth/me ("*" = everything). Empty = not learned yet, so show everything. */
    var tabs: Set<String>
        get() = (prefs.getString("forge_tabs", "") ?: "").split(',').filter { it.isNotBlank() }.toSet()
        set(v) = prefs.edit().putString("forge_tabs", v.joinToString(",")).apply()

    /** True until the user has told us where their Forge lives. */
    val needsSetup: Boolean get() = Flavor.NEEDS_SETUP && host.isBlank()

    fun logOut() {
        token = null
        role = ""
        tabs = emptySet()
    }

    /**
     * One client for everything, including Coil's image loading — that is how
     * gallery thumbnails end up carrying the session cookie without any extra
     * wiring.
     */
    val http: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(60, TimeUnit.SECONDS)
            .callTimeout(120, TimeUnit.SECONDS)
            .cookieJar(object : CookieJar {
                override fun saveFromResponse(url: HttpUrl, cookies: List<Cookie>) {
                    cookies.firstOrNull { it.name == "forge_session" }?.let { token = it.value }
                }

                override fun loadForRequest(url: HttpUrl): List<Cookie> {
                    val t = token ?: return emptyList()
                    return listOf(
                        Cookie.Builder()
                            .name("forge_session")
                            .value(t)
                            .domain(url.host)
                            .path("/")
                            .build()
                    )
                }
            })
            .build()
    }

    /**
     * For the one slow call: the Gallery list. The server rebuilds it from disk when it is busy, which has
     * taken over a minute while it was rendering, so the normal 60 second limit gave up too early.
     */
    val longHttp: OkHttpClient by lazy {
        http.newBuilder()
            .readTimeout(240, TimeUnit.SECONDS)
            .callTimeout(300, TimeUnit.SECONDS)
            .build()
    }

    /** Absolute URL for an API path. */
    fun url(path: String): String =
        host.trimEnd('/') + (if (path.startsWith("/")) path else "/$path")
}
