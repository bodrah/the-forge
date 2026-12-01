package org.theforge.app

/**
 * Where the app looks for the Forge.
 *
 * There is no sensible default address — it depends entirely on the machine the
 * Forge is installed on — so the app asks on first run and remembers the answer.
 */
object Flavor {
    /** Blank on purpose: an empty host is what triggers the setup screen. */
    const val DEFAULT_HOST = ""

    const val NEEDS_SETUP = true
}
