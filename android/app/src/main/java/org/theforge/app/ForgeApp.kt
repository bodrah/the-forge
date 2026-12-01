package org.theforge.app

import android.app.Application
import android.os.Build
import coil.ImageLoader
import coil.ImageLoaderFactory
import coil.decode.ImageDecoderDecoder
import coil.disk.DiskCache
import coil.memory.MemoryCache

/**
 * Coil looks for its custom loader on the *Application*, not on an Activity.
 * Putting it here is what makes gallery images carry the session cookie —
 * without it Coil quietly builds its own client, gets a 401 for every picture,
 * and the grid renders as empty tiles with no error anywhere.
 */
class ForgeApplication : Application(), ImageLoaderFactory {

    override fun onCreate() {
        super.onCreate()
        Session.init(this)
        ForgeCache.init(this)
    }

    override fun newImageLoader(): ImageLoader =
        ImageLoader.Builder(this)
            .okHttpClient { Session.http }
            .components {
                // A lot of the Forge's output is animated WebP. Android can
                // decode it from API 28, but Coil needs telling.
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                    add(ImageDecoderDecoder.Factory())
                }
            }
            // The Forge now has a thumbnail address (/api/thumb), so a tile is about 20 KB, and the full picture is
            // fetched only when opened. Both are kept on the phone. The folder is in the app's own files (not the
            // cache folder Android may empty when it is short of space), and its size is a setting.
            .diskCache {
                DiskCache.Builder()
                    .directory(filesDir.resolve("forge_images"))
                    .maxSizeBytes(Settings.cacheMb.toLong() * 1024 * 1024)
                    .build()
            }
            .memoryCache {
                MemoryCache.Builder(this)
                    .maxSizePercent(0.25)
                    .build()
            }
            // A picture's address carries its change stamp (v=...), so a saved copy never goes stale:
            // a changed picture has a new address. Trust our own cache, whatever the headers say.
            .respectCacheHeaders(false)
            .crossfade(true)
            .build()
}
