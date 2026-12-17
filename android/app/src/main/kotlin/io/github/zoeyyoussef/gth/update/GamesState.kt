package io.github.zoeyyoussef.gth.update

import java.io.File
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject

/**
 * What the phone knows about the game files it gets from the receiver (docs/android.md,
 * "Games from the receiver"), in `received.json`:
 *
 * - `written`: the SHA-256 of every file the app put beside the player's own, by path. Only
 *   a file that still has one of these hashes is ever replaced;
 * - `allowed`: the large games the player tapped "Get" for;
 * - `notes`: what Home says about games that aren't here yet;
 * - `arrived`: goes up with every game completed, so Home knows to look again.
 *
 * Pure Kotlin (`GameFetchTest`).
 */
class GamesState(file: File) {
    private val json = JsonFile(file)

    /** Why a game's files aren't all here. */
    sealed interface Note {
        /** On their way: [bytes] in all, in the downloads called [parts]. */
        data class Getting(val bytes: Long, val parts: List<String>) : Note

        /** Too large to come without being asked for. */
        data class Large(val bytes: Long) : Note

        /** The phone needs [bytes] free. */
        data class Space(val bytes: Long) : Note

        /** The player's own [file] is where one of the game's belongs, and isn't it. */
        data class Taken(val file: String) : Note
    }

    /** The hashes of what the app wrote at [path], the latest last; none if it never did. */
    fun written(path: String): List<String> {
        val hashes = json.read().optJSONObject("written")?.optJSONArray(path) ?: return emptyList()
        return (0 until hashes.length()).map { hashes.optString(it) }
    }

    /**
     * Before a file is put at [path]: adds its hash to the ones written there. Kept beside
     * the old one, since a process killed here leaves the old file.
     */
    fun writing(path: String, sha256: String) = json.change {
        val written = it.optJSONObject("written") ?: JSONObject()
        it.put("written", written.put(path, JSONArray((written(path) - sha256) + sha256)))
    }

    fun allowed(): Set<String> {
        val ids = json.read().optJSONArray("allowed") ?: return emptySet()
        return (0 until ids.length()).map { ids.optString(it) }.toSet()
    }

    /** The player wants the game [id], whatever its size. */
    fun allow(id: String) = json.change { it.put("allowed", JSONArray(allowed() + id)) }

    /** Every file of [id] is here; [fetched] if some just came. */
    fun complete(id: String, fetched: Boolean) {
        if (!fetched && id !in allowed() && id !in notes()) return // no write
        json.change {
            it.put("allowed", JSONArray(allowed() - id))
            it.optJSONObject("notes")?.remove(id)
            if (fetched) it.put("arrived", it.optInt("arrived") + 1)
        }
    }

    fun arrived(): Int = json.read().optInt("arrived")

    /** Forgets the notes about games not in [ids]: no longer offered, or in the app. */
    fun keepNotes(ids: Set<String>) {
        if (notes().keys.all { it in ids }) return
        json.change { state ->
            val notes = state.getJSONObject("notes")
            notes.keys().asSequence().toList().filter { it !in ids }.forEach { notes.remove(it) }
        }
    }

    fun note(id: String, note: Note) {
        val entry = when (note) {
            is Note.Getting -> entry("getting", note.bytes).put("parts", JSONArray(note.parts))
            is Note.Large -> entry("large", note.bytes)
            is Note.Space -> entry("space", note.bytes)
            is Note.Taken -> entry("taken", 0).put("file", note.file)
        }
        json.change { it.put("notes", (it.optJSONObject("notes") ?: JSONObject()).put(id, entry)) }
    }

    private fun entry(kind: String, bytes: Long) =
        JSONObject().put("kind", kind).put("bytes", bytes)

    /** The notes by game id, in its order. */
    fun notes(): Map<String, Note> {
        val notes = json.read().optJSONObject("notes") ?: return emptyMap()
        val found = sortedMapOf<String, Note>()
        for (id in notes.keys()) {
            try {
                found[id] = parse(notes.getJSONObject(id)) ?: continue
            } catch (_: JSONException) {
                continue
            }
        }
        return found
    }

    private fun parse(entry: JSONObject): Note? {
        val bytes = entry.getLong("bytes")
        return when (entry.getString("kind")) {
            "getting" -> {
                val parts = entry.getJSONArray("parts")
                Note.Getting(bytes, (0 until parts.length()).map { parts.getString(it) })
            }
            "large" -> Note.Large(bytes)
            "space" -> Note.Space(bytes)
            "taken" -> Note.Taken(entry.getString("file"))
            else -> null
        }
    }
}
