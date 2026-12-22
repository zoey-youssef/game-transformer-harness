package io.github.zoeyyoussef.gth.ui

import android.app.Activity
import android.app.AlertDialog
import android.text.InputType
import android.widget.EditText
import io.github.zoeyyoussef.gth.RewindLength
import io.github.zoeyyoussef.gth.Titles

/**
 * Asks [gameId]'s rewind length: on its first play (Home) and to change it (Settings).
 * Asks again until the answer is valid; [onChosen] gets it, nothing on Cancel.
 */
fun Activity.askRewindSeconds(
    gameId: String,
    current: Float?,
    confirm: String,
    onChosen: (Float) -> Unit,
) {
    val input = EditText(this)
    input.inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL
    input.hint = "seconds, 0 for no rewinds"
    if (current != null) input.setText(current.toString())
    AlertDialog.Builder(this)
        .setTitle("Rewind length for ${Titles.of(gameId)}")
        .setMessage(
            "After losing a life, play goes back this many seconds and pauses. " +
                "0 turns rewinds off. Up to ${RewindLength.MAX_SECONDS.toInt()}. " +
                "A change applies from the next time the game opens.",
        )
        .setView(input)
        .setPositiveButton(confirm) { _, _ ->
            val seconds = RewindLength.parse(input.text.toString())
            if (seconds != null) {
                onChosen(seconds)
            } else {
                askRewindSeconds(gameId, current, confirm, onChosen)
            }
        }
        .setNegativeButton("Cancel", null)
        .show()
}
