package io.github.zoeyyoussef.gth.update

import io.github.zoeyyoussef.gth.GameStatus
import io.github.zoeyyoussef.gth.update.UpdateWorker.Fetched
import io.github.zoeyyoussef.gth.upload.Protocol
import io.github.zoeyyoussef.gth.upload.UploadRefused
import java.io.File
import java.io.IOException

/**
 * Gets the ROM and BIOS files the app's games lack from the receiver (docs/android.md, "Games
 * from the receiver") into [external], the directory that holds `roms/` and `system/`.
 *
 * **Nothing of the player's is deleted or overwritten.** A file is written only where there
 * is none, or over one whose content is, by its hash, what this app wrote there before
 * ([GamesState.written]). Pure Kotlin (`GameFetchTest`).
 */
class GameFetcher(
    private val client: OfferClient,
    private val state: GamesState,
    private val external: File,
    private val freeBytes: () -> Long,
    /** Asked before a file is replaced: a game may be reading it. */
    private val gameOpen: () -> Boolean,
    private val stopped: () -> Boolean,
) {
    /** One file to put at [target], which holds an older one of ours if [replaces]. */
    private class Move(val file: GameFile, val target: File, val replaces: Boolean)

    private val incoming = File(external, INCOMING)

    /** One pass over [games] (`Native.library`'s list). */
    fun run(games: List<GameStatus>): Fetched {
        try {
            val offer = client.games()
            if (!offer.ready) return Fetched.AGAIN // it is still hashing its files
            val offered = games.filter { it.error == null && it.hasCore && it.id in offer.games }
            state.keepNotes(offered.map { it.id }.toSet())
            dropStale(offer)
            var left = offered
            do {
                left = left.filter { game -> tooLarge(game, offer.games.getValue(game.id)) }
                // Asked for while the others came.
            } while (left.any { it.id in state.allowed() })
            return Fetched.READY
        } catch (_: Stopped) {
            return Fetched.AGAIN
        } catch (_: UploadRefused) {
            return Fetched.NOTHING // an older receiver, or a file that changed there: next time
        } catch (_: IOException) {
            return Fetched.AGAIN
        }
    }

    private class Stopped : Exception()

    /** Gets what [game] lacks of [files]; true if it waits for the player's tap instead. */
    private fun tooLarge(game: GameStatus, files: List<GameFile>): Boolean {
        val moves = mutableListOf<Move>()
        for (file in files) {
            val (target, missing) = place(game, file)
            val written = state.written(path(target))
            val ours = written.isNotEmpty() && (file.role == GameFile.Role.BIOS ||
                target.parentFile == own(game))
            // What the player put here and the game runs with is never looked at.
            if (!missing && (!ours || written.last() == file.sha256)) continue
            val held = if (target.exists()) Protocol.sha256(target) else null
            when {
                held == file.sha256 -> {}
                held == null -> if (missing) moves += Move(file, target, replaces = false)
                held in written -> moves += Move(file, target, replaces = true)
                missing -> {
                    state.note(game.id, GamesState.Note.Taken(path(target)))
                    return false
                }
            }
        }
        val bytes = moves.sumOf { it.file.size }
        val here = moves.sumOf { part(it.file).length() }
        when {
            moves.isEmpty() -> state.complete(game.id, fetched = false)
            bytes > AUTO_BYTES && game.id !in state.allowed() -> {
                state.note(game.id, GamesState.Note.Large(bytes))
                return true
            }
            freeBytes() < bytes - here + SPARE_BYTES ->
                state.note(game.id, GamesState.Note.Space(bytes - here + SPARE_BYTES))
            else -> fetch(game.id, moves, bytes)
        }
        return false
    }

    private fun fetch(id: String, moves: List<Move>, bytes: Long) {
        state.note(id, GamesState.Note.Getting(bytes, moves.map { part(it.file).name }))
        incoming.mkdirs()
        for (move in moves) {
            val file = move.file
            val path = OfferClient.gamePath(file)
            if (!client.download(path, file.sha256, file.size, part(file), stopped)) throw Stopped()
        }
        // All of them are whole and checked: only now does anything change under roms/.
        if (moves.any { it.replaces } && gameOpen()) throw Stopped()
        if (moves.any { taken(id, it) }) return
        for (move in moves) {
            if (taken(id, move)) return // again: the moves before it may have taken a while
            state.writing(path(move.target), move.file.sha256)
            move.target.parentFile?.mkdirs()
            if (!part(move.file).renameTo(move.target)) throw IOException("cannot place a file")
        }
        state.complete(id, fetched = true)
    }

    /**
     * Whether another file than [move] was planned for is at its target by now: a download
     * takes minutes, in which the player may have put one there. Notes it if so.
     */
    private fun taken(id: String, move: Move): Boolean {
        if (!move.target.exists()) return false
        val path = path(move.target)
        if (move.replaces && Protocol.sha256(move.target) in state.written(path)) return false
        state.note(id, GamesState.Note.Taken(path))
        return true
    }

    /**
     * Where [file] of [game] goes, and whether the game lacks it. A parent set goes beside
     * the content, where the core looks for it, wherever the player keeps that. Each game
     * got from the receiver has a directory of its own: two may name different files alike.
     */
    private fun place(game: GameStatus, file: GameFile): Pair<File, Boolean> {
        val dir = game.contentDir?.let(::File) ?: own(game)
        return when (file.role) {
            GameFile.Role.BIOS -> File(external, "system/${file.name}") to
                (file.name in game.missingBios)
            GameFile.Role.PARENT -> File(dir, file.name) to
                (!game.hasContent || file.name in game.missingParents)
            GameFile.Role.TRACK, GameFile.Role.CONTENT -> File(dir, file.name) to !game.hasContent
        }
    }

    private fun own(game: GameStatus) = File(external, "$RECEIVED/${game.id}")

    private fun path(file: File): String = file.relativeTo(external).invariantSeparatorsPath

    private fun part(file: GameFile) = File(incoming, "${file.sha256}.part")

    /** Deletes the downloads of files the receiver no longer offers. */
    private fun dropStale(offer: GameOffer) {
        val parts = offer.games.values.flatten().map { part(it).name }.toSet()
        for (file in incoming.listFiles().orEmpty()) if (file.name !in parts) file.delete()
    }

    companion object {
        /** Beside `roms/`, so nothing half-downloaded is ever taken for a ROM. */
        const val INCOMING = "incoming"
        const val RECEIVED = "roms/received"

        /** A game that needs more than this waits for a tap (CD games). */
        const val AUTO_BYTES = 100_000_000L

        /** Left free on the phone whatever is downloaded. */
        const val SPARE_BYTES = 1_000_000_000L

        /** How much of what [note] is getting is here. */
        fun progress(external: File, note: GamesState.Note.Getting): Long =
            note.parts.sumOf { File(external, "$INCOMING/$it").length() }
    }
}
