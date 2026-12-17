package io.github.zoeyyoussef.gth.update

import io.github.zoeyyoussef.gth.upload.Protocol
import org.json.JSONException
import org.json.JSONObject

/** A file one game needs, as the receiver lists it (docs/upload.md, "Updates and games"). */
data class GameFile(val role: Role, val name: String, val size: Long, val sha256: String) {
    /** In the order they are put in place: a game counts as there once its content is. */
    enum class Role { BIOS, PARENT, TRACK, CONTENT }
}

/** `GET /v1/games`: each game's files, by id. Not [ready] while the receiver still looks. */
data class GameOffer(val ready: Boolean, val games: Map<String, List<GameFile>>) {
    companion object {
        private val ID = Regex("^[a-z0-9][a-z0-9-]*$")

        /**
         * Throws [JSONException] for anything that isn't a list of games. A game with a file
         * this build can't place (an unknown role, a name that isn't one) is left out.
         */
        fun parse(text: String): GameOffer {
            val json = JSONObject(text)
            val listed = json.getJSONObject("games")
            val games = sortedMapOf<String, List<GameFile>>()
            for (id in listed.keys()) {
                val files = listed.getJSONObject(id).getJSONArray("files")
                val parsed = (0 until files.length()).map { file(files.getJSONObject(it)) }
                if (ID.matches(id) && parsed.isNotEmpty() && null !in parsed) {
                    games[id] = parsed.filterNotNull().sortedBy { it.role }
                }
            }
            return GameOffer(json.getBoolean("ready"), games)
        }

        private fun file(json: JSONObject): GameFile? {
            val role = GameFile.Role.entries
                .firstOrNull { it.name.lowercase() == json.getString("role") } ?: return null
            val file = GameFile(
                role,
                json.getString("name"),
                json.getLong("size"),
                json.getString("sha256"),
            )
            val ok = isName(file.name, directories = role == GameFile.Role.BIOS) &&
                file.size > 0 && Protocol.isKey(file.sha256)
            return file.takeIf { ok }
        }

        /** A file's name, or with [directories] a path below the directory it goes in. */
        private fun isName(name: String, directories: Boolean): Boolean {
            val parts = name.split("/")
            return (directories || parts.size == 1) && parts.all { part ->
                part.isNotBlank() && !part.startsWith(".") && part.length <= 200 &&
                    part.none { it == '\\' || it.isISOControl() }
            }
        }
    }
}
