package io.github.zoeyyoussef.gth

/**
 * What a tap on the Play screen does (docs/android.md, "Screens"): it pauses a running game
 * (a hold, so the menu's Rewind works) and resumes a paused one, the way the menu's Resume
 * does. Taps on the pause menu itself never get here: the menu takes its own touches.
 */
enum class Tap {
    HOLD,
    RESUME,
    NOTHING,
    ;

    companion object {
        /**
         * The tap's action. [open]: the game is loaded. [paused]: as the last `paused` event
         * said. [dialogOpen]: a dialog (Start over's confirmation, an error) is up, and a tap
         * then belongs to it, never to the game.
         */
        fun of(open: Boolean, paused: Boolean, dialogOpen: Boolean): Tap = when {
            !open || dialogOpen -> NOTHING
            paused -> RESUME
            else -> HOLD
        }
    }
}
