package io.github.zoeyyoussef.gth

import org.json.JSONArray
import org.json.JSONObject

/**
 * One game of [Native.library]: the Kotlin side of `GameStatus` in
 * `crates/gth-android/src/library.rs`. [ready] mirrors `GameStatus::ready` there.
 */
data class GameStatus(
    val id: String,
    /** The name to show: game.toml's title, or the id without one. */
    val title: String,
    val core: String,
    /** The ROM's name in game.toml; the file is found by hash, whatever it is called. */
    val contentFile: String,
    val hasContent: Boolean,
    /** The directory the content was found in, where its parent sets belong too. */
    val contentDir: String?,
    val missingParents: List<String>,
    val missingBios: List<String>,
    val hasCore: Boolean,
    val corePinned: Boolean,
    val hasResume: Boolean,
    val error: String?,
) {
    /** Whether [Native.open] will load it. */
    val ready: Boolean
        get() = error == null && hasContent && hasCore &&
            missingParents.isEmpty() && missingBios.isEmpty()

    /** One line saying what is missing, or null when [ready]. */
    fun missing(): String? = when {
        error != null -> error
        !hasCore -> "core $core isn't in this build of the app"
        !hasContent -> "ROM missing: $contentFile"
        missingParents.isNotEmpty() -> "parent sets missing: ${missingParents.joinToString()}"
        missingBios.isNotEmpty() -> "BIOS missing: ${missingBios.joinToString()}"
        else -> null
    }

    companion object {
        fun parseList(json: String): List<GameStatus> {
            val array = JSONArray(json)
            return (0 until array.length()).map { parse(array.getJSONObject(it)) }
        }

        private fun parse(json: JSONObject) = GameStatus(
            id = json.getString("id"),
            title = json.getString("title"),
            core = json.getString("core"),
            contentFile = json.getString("content_file"),
            hasContent = json.getBoolean("has_content"),
            contentDir = if (json.isNull("content_dir")) null else json.getString("content_dir"),
            missingParents = strings(json.getJSONArray("missing_parents")),
            missingBios = strings(json.getJSONArray("missing_bios")),
            hasCore = json.getBoolean("has_core"),
            corePinned = json.getBoolean("core_pinned"),
            hasResume = json.getBoolean("has_resume"),
            error = if (json.isNull("error")) null else json.getString("error"),
        )

        private fun strings(array: JSONArray): List<String> =
            (0 until array.length()).map { array.getString(it) }
    }
}
