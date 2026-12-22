package io.github.zoeyyoussef.gth.update

import io.github.zoeyyoussef.gth.GameStatus
import io.github.zoeyyoussef.gth.update.GamesState.Note
import io.github.zoeyyoussef.gth.update.UpdateWorker.Fetched
import io.github.zoeyyoussef.gth.upload.Protocol
import io.github.zoeyyoussef.gth.upload.UploadRefused
import java.io.File
import java.io.IOException
import org.json.JSONException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/** Where the receiver's game files go, and what of the player's is never touched. */
class GameFetchTest {
    @get:Rule
    val temp = TemporaryFolder()

    private lateinit var external: File
    private lateinit var state: GamesState
    private val mac = FakeGames()
    private var gameOpen = false
    private var free = Long.MAX_VALUE

    @Before
    fun setUp() {
        external = temp.newFolder("external")
        File(external, "roms").mkdirs()
        File(external, "system").mkdirs()
        state = GamesState(File(temp.root, "received.json"))
    }

    private fun run(vararg games: GameStatus, stopped: () -> Boolean = { false }) =
        GameFetcher(mac, state, external, { free }, { gameOpen }, stopped).run(games.toList())

    private fun at(path: String) = File(external, path)

    private fun text(path: String) = at(path).readText()

    /** Every file below the external directory, by path: to show nothing else changed. */
    private fun files() = external.walk().filter { it.isFile }
        .associate { it.relativeTo(external).path to it.readText() }

    @Test
    fun aGamesFilesGoWhereTheCoreLooksForThem() {
        mac.offer("winds", bios("sub/card.pce", "card"), content("winds.cue", "cue"), track("t1.bin", "t1"))
        assertEquals(Fetched.READY, run(game("winds", bios = listOf("sub/card.pce"))))
        assertEquals(
            mapOf(
                "system/sub/card.pce" to "card",
                "roms/received/winds/winds.cue" to "cue",
                "roms/received/winds/t1.bin" to "t1",
            ),
            files(),
        )
        assertEquals("the content comes last", "cue", mac.downloaded.last())
        assertEquals(1, state.arrived())
        assertEquals(emptyMap<String, Note>(), state.notes())
    }

    @Test
    fun aGameThatIsReadyIsLeftAlone() {
        at("roms/mine.pce").writeText("my dump")
        mac.offer("gunhed", content("gunhed.pce", "theirs"))
        val before = files()
        assertEquals(Fetched.READY, run(game("gunhed", dir = "roms")))
        assertEquals(before, files())
        assertEquals(0, state.arrived())
    }

    @Test
    fun onlyTheMissingParentComesBesideThePlayersContent() {
        at("roms/arcade").mkdirs()
        at("roms/arcade/clone.zip").writeText("my clone")
        mac.offer("clone", content("clone.zip", "other clone"), parent("parent.zip", "parent"))
        run(game("clone", dir = "roms/arcade", parents = listOf("parent.zip")))
        assertEquals("parent", text("roms/arcade/parent.zip"))
        assertEquals("my clone", text("roms/arcade/clone.zip"))
        assertEquals(listOf("parent"), mac.downloaded)
    }

    @Test
    fun aFileOfThePlayersIsNeverReplaced() {
        at("system/card.pce").writeText("my card")
        mac.offer("winds", bios("card.pce", "card"), content("winds.cue", "cue"))
        val before = files()
        assertEquals(Fetched.READY, run(game("winds", bios = listOf("card.pce"))))
        assertEquals(before, files())
        assertEquals(mapOf("winds" to Note.Taken("system/card.pce")), state.notes())
        // Moved away, as Home asks: now it can come.
        at("system/card.pce").delete()
        run(game("winds", bios = listOf("card.pce")))
        assertEquals("card", text("system/card.pce"))
        assertEquals(emptyMap<String, Note>(), state.notes())
    }

    @Test
    fun aFileWithTheRightContentIsTakenAsItIs() {
        at("system/card.pce").writeText("card")
        mac.offer("winds", bios("card.pce", "card"), content("winds.cue", "cue"))
        run(game("winds", bios = listOf("card.pce")))
        assertEquals(listOf("cue"), mac.downloaded)
        assertEquals("not ours", emptyList<String>(), state.written("system/card.pce"))
    }

    @Test
    fun aNewVersionReplacesOurOwnFileOnlyWhileItIsUnchanged() {
        mac.offer("set", content("set.zip", "v1"), bios("b.zip", "b1"))
        run(game("set", bios = listOf("b.zip")))
        val ready = game("set", dir = "roms/received/set")
        mac.offer("set", content("set.zip", "v2"), bios("b.zip", "b2"))
        gameOpen = true
        assertEquals("not under an open game", Fetched.AGAIN, run(ready))
        assertEquals("v1", text("roms/received/set/set.zip"))
        gameOpen = false
        assertEquals(Fetched.READY, run(ready))
        assertEquals("v2", text("roms/received/set/set.zip"))
        assertEquals("b2", text("system/b.zip"))
        // The player put another there: from now on it is theirs.
        at("roms/received/set/set.zip").writeText("mine")
        mac.offer("set", content("set.zip", "v3"), bios("b.zip", "b2"))
        assertEquals(Fetched.READY, run(ready))
        assertEquals("mine", text("roms/received/set/set.zip"))
    }

    @Test
    fun aFilePutThereDuringTheDownloadIsThePlayers() {
        mac.offer("set", content("set.zip", "v1"), bios("b.zip", "b1"))
        run(game("set", bios = listOf("b.zip")))
        val ready = game("set", dir = "roms/received/set")
        // Over one of ours, the last of the two to be moved.
        mac.offer("set", content("set.zip", "v2"), bios("b.zip", "b2"))
        mac.onDownload = { at("roms/received/set/set.zip").writeText("mine") }
        assertEquals(Fetched.READY, run(ready))
        assertEquals("mine", text("roms/received/set/set.zip"))
        assertEquals("nothing of the set changes", "b1", text("system/b.zip"))
        assertEquals(
            mapOf("set" to Note.Taken("roms/received/set/set.zip")),
            state.notes(),
        )
        // Where there was none.
        mac.offer("new", content("new.nes", "new"))
        mac.onDownload = {
            at("roms/received/new").mkdirs()
            at("roms/received/new/new.nes").writeText("mine too")
        }
        assertEquals(Fetched.READY, run(game("new")))
        assertEquals("mine too", text("roms/received/new/new.nes"))
        assertEquals(1, state.arrived())
    }

    @Test
    fun aPassKilledBetweenTheNoteAndTheRenameStillKnowsTheOldFile() {
        mac.offer("set", content("set.zip", "v1"))
        run(game("set"))
        state.writing("roms/received/set/set.zip", Protocol.sha256("v2".toByteArray()))
        mac.offer("set", content("set.zip", "v3"))
        run(game("set", dir = "roms/received/set"))
        assertEquals("v3", text("roms/received/set/set.zip"))
    }

    @Test
    fun twoGamesWithFilesOfOneNameKeepBoth() {
        mac.offer("a", content("Track.bin", "a"))
        mac.offer("b", content("Track.bin", "b"))
        run(game("a"), game("b"))
        run(game("a", dir = "roms/received/a"), game("b", dir = "roms/received/b"))
        assertEquals("a", text("roms/received/a/Track.bin"))
        assertEquals("b", text("roms/received/b/Track.bin"))
        assertEquals("each fetched once", 2, mac.downloaded.size)
    }

    @Test
    fun aLargeGameWaitsForATapAndTheOthersDont() {
        val size = GameFetcher.AUTO_BYTES + 1
        mac.offer("disc", content("disc.cue", "cue").copy(size = size))
        mac.offer("small", content("small.nes", "small"))
        assertEquals(Fetched.READY, run(game("disc"), game("small")))
        assertEquals(listOf("small"), mac.downloaded)
        assertEquals(mapOf("disc" to Note.Large(size)), state.notes())
        // Tapped while a pass runs: the same pass gets it.
        mac.offer("small2", content("small2.nes", "small2"))
        mac.onDownload = { state.allow("disc") }
        run(game("disc"), game("small2"))
        assertEquals("cue", text("roms/received/disc/disc.cue"))
        assertEquals("done with", emptySet<String>(), state.allowed())
    }

    @Test
    fun aLostConnectionOrAStopPlacesNothingYet() {
        mac.offer("winds", content("winds.cue", "cue"), track("t1.bin", "t1"))
        mac.failAt = 1
        assertEquals(Fetched.AGAIN, run(game("winds")))
        assertFalse(at("roms/received").exists())
        val getting = state.notes().getValue("winds") as Note.Getting
        assertEquals(5, getting.bytes)
        assertEquals("the track is here", 2, GameFetcher.progress(external, getting))
        mac.failAt = null
        assertEquals(Fetched.AGAIN, run(game("winds")) { true })
        assertFalse(at("roms/received").exists())
        assertEquals(Fetched.READY, run(game("winds")))
        assertEquals("cue", text("roms/received/winds/winds.cue"))
    }

    @Test
    fun withoutRoomNothingIsFetched() {
        mac.offer("small", content("small.nes", "small"))
        free = GameFetcher.SPARE_BYTES + 4
        assertEquals(Fetched.READY, run(game("small")))
        assertEquals(mapOf("small" to Note.Space(GameFetcher.SPARE_BYTES + 5)), state.notes())
        free += 1
        run(game("small"))
        assertEquals("small", text("roms/received/small/small.nes"))
    }

    @Test
    fun gamesThisAppCantPlayAreSkipped() {
        mac.offer("new", content("new.nes", "new"))
        mac.offer("coreless", content("c.nes", "c"))
        mac.offer("broken", content("b.nes", "b"))
        run(
            game("old"),
            game("coreless").copy(hasCore = false),
            game("broken").copy(error = "no"),
        )
        assertEquals(emptyList<String>(), mac.downloaded)
    }

    @Test
    fun aReceiverStillLookingIsAskedAgainAndAnOldOneIsNot() {
        mac.offer("small", content("small.nes", "small"))
        mac.ready = false
        assertEquals(Fetched.AGAIN, run(game("small")))
        mac.failure = UploadRefused(404, "not-found", "no such path")
        assertEquals(Fetched.NOTHING, run(game("small")))
        mac.failure = IOException("asleep")
        assertEquals(Fetched.AGAIN, run(game("small")))
        assertEquals(emptyMap<String, String>(), files())
    }

    @Test
    fun whatIsNoLongerOfferedIsForgotten() {
        mac.offer("disc", content("disc.cue", "cue").copy(size = GameFetcher.AUTO_BYTES + 1))
        at("incoming").mkdirs()
        at("incoming/${"0".repeat(64)}.part").writeText("half")
        run(game("disc"))
        assertFalse("its download", at("incoming/${"0".repeat(64)}.part").exists())
        mac.games.clear()
        run(game("disc"))
        assertEquals(emptyMap<String, Note>(), state.notes())
    }

    @Test
    fun theListIsReadAsTheReceiverWritesItAndOnlyNamesArePlaced() {
        val sha = "ab".repeat(32)
        fun list(role: String, name: String, sha256: String = sha) = GameOffer.parse(
            """{"ready": true, "games": {"g": {"files": [
                {"role": "$role", "name": "$name", "size": 3, "sha256": "$sha256"}]}}}""",
        ).games["g"]
        val track = GameFile(GameFile.Role.TRACK, "A (Japan) (Track 01).bin", 3, sha)
        assertEquals(listOf(track), list("track", track.name))
        assertEquals("fbneo/pgm.zip", list("bios", "fbneo/pgm.zip")!!.single().name)
        val bad = listOf("../x", "a/b", "/x", ".", "", " ", "a\\\\b", "a\\u0000b", ".hidden")
        for (name in bad) assertNull(name, list("content", name))
        for (name in listOf("../x", "a/../b", "/x", "a//b", "a/")) assertNull(name, list("bios", name))
        assertNull(list("from_the_future", "x"))
        assertNull(list("content", "x", sha256 = "../x"))
        try {
            GameOffer.parse("[]")
            fail("took a list")
        } catch (_: JSONException) {
            // expected
        }
    }

    @Test
    fun homeSaysWhereAGameIs() {
        fun shown(note: Note, here: Long = 0) = UpdateText.game("winds", note, here)
        val getting = Note.Getting(60_000_000, listOf("x.part"))
        assertEquals("Getting winds: 50% of 60 MB", shown(getting, 30_000_000).line)
        assertEquals("Get winds (510 MB)", shown(Note.Large(510_000_000)).button)
        assertTrue(shown(Note.Space(1_500_000_000)).line!!.contains("1500 MB"))
        assertTrue(shown(Note.Taken("system/card.pce")).line!!.contains("system/card.pce"))
    }

    private fun game(
        id: String,
        dir: String? = null,
        parents: List<String> = emptyList(),
        bios: List<String> = emptyList(),
    ) = GameStatus(
        id, id, "core", "$id.bin", dir != null, dir?.let { at(it).path }, parents, bios,
        hasCore = true, corePinned = true, hasResume = false, error = null,
    )

    private fun content(name: String, text: String) = file(GameFile.Role.CONTENT, name, text)
    private fun parent(name: String, text: String) = file(GameFile.Role.PARENT, name, text)
    private fun track(name: String, text: String) = file(GameFile.Role.TRACK, name, text)
    private fun bios(name: String, text: String) = file(GameFile.Role.BIOS, name, text)

    private fun file(role: GameFile.Role, name: String, text: String): GameFile {
        val sha256 = Protocol.sha256(text.toByteArray())
        mac.contents[sha256] = text
        return GameFile(role, name, text.length.toLong(), sha256)
    }

    /** The receiver: games and their files' contents. */
    private class FakeGames : OfferClient {
        val games = mutableMapOf<String, List<GameFile>>()
        val contents = mutableMapOf<String, String>()
        val downloaded = mutableListOf<String>()
        var ready = true
        var failure: Exception? = null
        var onDownload: () -> Unit = {}

        /** The download of a pass that loses its connection. */
        var failAt: Int? = null

        fun offer(id: String, vararg files: GameFile) {
            games[id] = files.sortedBy { it.role }
        }

        override fun app() = AppOffer(null, emptyList())

        override fun games(): GameOffer = failure?.let { throw it } ?: GameOffer(ready, games.toMap())

        override fun download(
            path: String,
            sha256: String,
            size: Long,
            part: File,
            stopped: () -> Boolean,
        ): Boolean {
            assertEquals("games/files/$sha256", path)
            if (stopped()) return false
            onDownload()
            if (part.exists()) return true
            if (downloaded.size == failAt) throw IOException("cut")
            part.writeText(contents.getValue(sha256))
            downloaded += contents.getValue(sha256)
            return true
        }
    }
}
