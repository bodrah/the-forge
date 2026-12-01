package org.theforge.app

/**
 * The app's own settings, kept on the phone (not on the Forge).
 *
 * The cache numbers are the ones that matter: they decide how much of the Forge's pictures live on this
 * device, so the app opens fast and still shows pictures with no connection.
 */
object Settings {
    private val p get() = Session.prefs

    /** How much space the picture cache may use, in MB. Applies the next time the app starts. */
    var cacheMb: Int
        get() = p.getInt("cache_mb", 2048)
        set(v) = p.edit().putInt("cache_mb", v.coerceIn(128, 32768)).apply()

    /** How many of the newest pictures get a thumbnail saved ahead of time. 0 = only what you scroll past. */
    var preloadThumbs: Int
        get() = p.getInt("preload_thumbs", 1500)
        set(v) = p.edit().putInt("preload_thumbs", v.coerceIn(0, 50000)).apply()

    /** How many of the newest pictures get saved at full size ahead of time. */
    var preloadFull: Int
        get() = p.getInt("preload_full", 60)
        set(v) = p.edit().putInt("preload_full", v.coerceIn(0, 2000)).apply()

    /** Only copy pictures ahead of time on an unmetered connection (Wi-Fi). */
    var wifiOnly: Boolean
        get() = p.getBoolean("preload_wifi_only", true)
        set(v) = p.edit().putBoolean("preload_wifi_only", v).apply()

    // Small remembered text values: Quick Conjure keeps its form between launches, like the web page does.
    fun str(key: String, def: String = ""): String = p.getString("ui_$key", def) ?: def
    fun putStr(key: String, value: String) = p.edit().putString("ui_$key", value).apply()
}
