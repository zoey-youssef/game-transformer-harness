package io.github.zoeyyoussef.gth

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test
import java.io.File

class LibraryTest {
    private fun game(
        id: String,
        core: String = "fceumm",
        hasContent: Boolean = true,
        hasCore: Boolean = true,
        parents: List<String> = emptyList(),
        bios: List<String> = emptyList(),
        error: String? = null,
        title: String = id,
    ) = GameStatus(id, title, core, "$id.bin", hasContent, null, parents, bios, hasCore, hasCore, false, error)

    @Test
    fun listsReadyGamesFirstEachGroupByTitle() {
        val games = listOf(
            game("zanac", hasContent = false),
            game("gunhed"),
            game("abadox", hasContent = false),
            game("bgaregga"),
            game("s1945", title = "Aces 1945"),
        )
        assertEquals(
            listOf("s1945", "bgaregga", "gunhed", "abadox", "zanac"),
            Library.shown(games, debuggable = false).map { it.id },
        )
    }

    @Test
    fun namesAGameByItsIdUntilTheListIsKnown() {
        Titles.update(listOf(game("s1945", title = "Strikers 1945")))
        assertEquals("Strikers 1945", Titles.of("s1945"))
        assertEquals("gunhed", Titles.of("gunhed"))
    }

    @Test
    fun showsTheTestCoresGameOnlyInADebuggableBuildThatBundlesIt() {
        val bundled = game("testcore", core = Library.TEST_CORE)
        val absent = game("testcore", core = Library.TEST_CORE, hasCore = false)
        assertEquals(listOf(bundled), Library.shown(listOf(bundled), debuggable = true))
        assertEquals(emptyList<GameStatus>(), Library.shown(listOf(bundled), debuggable = false))
        assertEquals(emptyList<GameStatus>(), Library.shown(listOf(absent), debuggable = true))
    }

    @Test
    fun givesEachMissingFileItsPushOnce() {
        val games = listOf(
            game("a", hasContent = false, bios = listOf("syscard3.pce")),
            game("b", hasContent = false, parents = listOf("parent.zip"), bios = listOf("syscard3.pce")),
            game("c", hasContent = false, bios = listOf("gth/bios.zip"), error = "c: bad config"),
            game("d"),
        )
        assertEquals(
            listOf(
                "adb push <ROM file> /ext/roms/",
                "adb push syscard3.pce /ext/system/syscard3.pce",
                "adb push parent.zip /ext/roms/parent.zip",
            ),
            Library.pushCommands(games, "/ext/roms", "/ext/system"),
        )
        assertEquals(emptyList<String>(), Library.pushCommands(listOf(game("d")), "/r", "/s"))
    }

    @Test
    fun groupsByPlatformFromTheCoreKeepingTheListsOrder() {
        val shown = Library.shown(
            listOf(
                game("zanac"),
                game("gunhed", core = "mednafen_pce_fast"),
                game("bgaregga", core = "fbneo"),
                game("gradius-nes", hasContent = false),
                game("atari-pong", core = "ale"),
                game("ket", core = "fbneo"),
                game("truxton-md", core = "genesis_plus_gx"),
                game("a-snes-game", core = "snes9x"),
            ),
            debuggable = false,
        )
        assertEquals(
            listOf(
                "Arcade" to listOf("bgaregga", "ket"),
                "Atari 2600" to listOf("atari-pong"),
                "Mega Drive" to listOf("truxton-md"),
                // Ready before missing, as in the flat list.
                "NES" to listOf("zanac", "gradius-nes"),
                "PC Engine" to listOf("gunhed"),
                "Super Nintendo" to listOf("a-snes-game"),
            ),
            Library.categories(shown).map { it.name to it.games.map { game -> game.id } },
        )
    }

    @Test
    fun listsAnUnknownCoreUnderItsNameAndABrokenConfigUnderOther() {
        val games = listOf(
            game("new", core = "new_core"),
            game("broken", core = "", error = "broken: bad config"),
        )
        assertEquals(
            listOf(Library.OTHER to listOf("broken"), "new_core" to listOf("new")),
            Library.categories(games).map { it.name to it.games.map { game -> game.id } },
        )
    }

    @Test
    fun namesThePlatformOfEveryPinnedCore() {
        // Gradle runs unit tests in the module's directory (android/app).
        val sources = Licences.sources(File("../../cores.lock").readText())
        assertNotEquals(0, sources.size)
        for (source in sources) {
            assertNotEquals("${source.core} has no platform name", source.core, Library.platform(source.core))
        }
    }
}
