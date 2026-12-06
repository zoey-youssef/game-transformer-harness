package io.github.zoeyyoussef.gth

import android.content.Context

/**
 * The player's choices (SharedPreferences). Nothing here has a default that hides a
 * choice: who recorded and under which license must be typed in once before the first game
 * ([complete]), and how far a rewind goes is asked per game on its first play
 * ([rewindSeconds] is null until then), as `gth-play`'s required options
 * (docs/human-play.md).
 */
class Settings(context: Context) {
    private val prefs = context.getSharedPreferences("settings", Context.MODE_PRIVATE)

    var player: String
        get() = prefs.getString("player", "").orEmpty()
        set(value) = prefs.edit().putString("player", value.trim()).apply()

    /** An SPDX identifier, e.g. CC-BY-4.0: the license of every recording made here. */
    var license: String
        get() = prefs.getString("license", "").orEmpty()
        set(value) = prefs.edit().putString("license", value.trim()).apply()

    /**
     * `full_width` (the default) or `integer`: how `PlayActivity.layoutSurface` sizes the
     * view. The native side isn't told: it always posts the largest whole-number scale
     * that fits the view it is given.
     */
    var scale: String
        get() = prefs.getString("scale", SCALE_FULL_WIDTH) ?: SCALE_FULL_WIDTH
        set(value) = prefs.edit().putString("scale", value).apply()

    /** The game "Continue" opens, null before the first play. */
    var lastGame: String?
        get() = prefs.getString("last_game", null)
        set(value) = prefs.edit().putString("last_game", value).apply()

    /** Home's collapsed categories, by name. */
    val collapse = CollapseState(
        load = { prefs.getStringSet("collapsed_categories", null)?.toSet().orEmpty() },
        // A new set each time: SharedPreferences must not be handed back the one it gave.
        save = { prefs.edit().putStringSet("collapsed_categories", HashSet(it)).apply() },
    )

    /** Whether a game may start: both recording fields are filled in. */
    val complete: Boolean
        get() = player.isNotBlank() && license.isNotBlank()

    /** Seconds a rewind goes back in [gameId] (0 = never), null until the player chose. */
    fun rewindSeconds(gameId: String): Float? {
        val key = "rewind_seconds.$gameId"
        return if (prefs.contains(key)) prefs.getFloat(key, 0f) else null
    }

    fun setRewindSeconds(gameId: String, seconds: Float) {
        prefs.edit().putFloat("rewind_seconds.$gameId", seconds).apply()
    }

    /** Every game's chosen rewind length, by game id. */
    fun rewindChoices(): Map<String, Float> = prefs.all
        .filterKeys { it.startsWith("rewind_seconds.") }
        .mapNotNull { (key, value) ->
            (value as? Float)?.let { key.removePrefix("rewind_seconds.") to it }
        }
        .toMap(sortedMapOf())

    companion object {
        const val SCALE_FULL_WIDTH = "full_width"
        const val SCALE_INTEGER = "integer"
    }
}
