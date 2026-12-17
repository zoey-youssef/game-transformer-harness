package io.github.zoeyyoussef.gth.update

import io.github.zoeyyoussef.gth.upload.UploadState

/**
 * When the app may be replaced (docs/android.md, "Updates"). Installing ends the process, and
 * the new app may bring another core, so it waits for anything either would disturb. Pure
 * Kotlin (`UpdateGateTest`).
 */
object UpdateGate {
    sealed interface Blocker {
        /** A game is open, played or paused. */
        data object GameOpen : Blocker

        /** [count] recordings aren't safe on the Mac yet. */
        data class Recordings(val count: Int) : Blocker

        /** The phone needs [bytes] free. */
        data class Space(val bytes: Long) : Blocker
    }

    /**
     * What holds the install up, or null. Safe recordings don't, whatever the Mac's check
     * says, and neither do refused ones: the update keeps them on the phone, and one the
     * receiver never takes would otherwise hold every update up for good.
     */
    fun blocker(
        gameOpen: Boolean,
        uploads: UploadState.Summary,
        freeBytes: Long,
        size: Long,
    ): Blocker? {
        val needed = installBytes(size)
        return when {
            gameOpen -> Blocker.GameOpen
            uploads.waiting > 0 -> Blocker.Recordings(uploads.waiting)
            freeBytes < needed -> Blocker.Space(needed)
            else -> null
        }
    }

    /** Free space to download an APK of [size] bytes: itself, then [installBytes]. */
    fun downloadBytes(size: Long): Long = size + installBytes(size)

    /**
     * Free space to install one: Android's copy, the cores it extracts from it, and the old
     * version beside both until the new one is in place.
     */
    private fun installBytes(size: Long): Long = 3 * size + SPARE_BYTES

    /**
     * Android refuses an install that would leave under 5% of the storage free, or 500 MB if
     * that is less. Such a refusal counts as a failed try, so stay clear of it.
     */
    private const val SPARE_BYTES = 600_000_000L
}
