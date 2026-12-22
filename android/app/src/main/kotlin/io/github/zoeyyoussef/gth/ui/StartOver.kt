package io.github.zoeyyoussef.gth.ui

import android.app.Activity
import android.app.AlertDialog
import io.github.zoeyyoussef.gth.GthApp
import io.github.zoeyyoussef.gth.Storage
import io.github.zoeyyoussef.gth.Titles

/**
 * "Start <game> over", from Settings and from the pause menu (docs/android.md, "Screens"):
 * after a confirmation, deletes the game's resume state, so it opens at its beginning
 * instead of where the player stopped. Recordings are kept.
 */
object StartOver {
    /**
     * Asks; on yes runs [close] on the UI thread, which must queue the game's close on
     * [GthApp.gameWorker] when it is open (the close saves the resume state). The state is
     * deleted on that worker, behind the close and before any later open, and then [then]
     * runs on the UI thread, unless [activity] is gone by then. Returns the shown dialog.
     */
    fun confirm(
        activity: Activity,
        gameId: String,
        close: () -> Unit = {},
        then: () -> Unit,
    ): AlertDialog =
        AlertDialog.Builder(activity)
            .setTitle("Start ${Titles.of(gameId)} over?")
            .setMessage(
                "It starts from the beginning instead of where you stopped. " +
                    "Recordings are kept.",
            )
            .setPositiveButton("Start over") { _, _ ->
                close()
                val storage = Storage(activity)
                GthApp.gameWorker.execute {
                    storage.deleteResume(gameId)
                    activity.runOnUiThread { if (!activity.isDestroyed) then() }
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
}
