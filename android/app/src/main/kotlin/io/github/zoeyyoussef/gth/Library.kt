package io.github.zoeyyoussef.gth

/**
 * What Home makes of [Native.library]'s list (docs/android.md, "Screens"): which games it
 * shows in which order, under which platform, and the exact `adb push` commands for what
 * they lack. Plain functions of the list, so the JVM tests cover them.
 */
object Library {
    /** gth-testcore's core name (games/testcore): bundled only with -Pgth.testCore=true. */
    const val TEST_CORE = "gth_testcore"

    /**
     * The games Home lists: the ready ones first, each group by title. The test core's game
     * only in a debuggable build that bundles the test core: anywhere else it is a game
     * nobody can play.
     */
    fun shown(games: List<GameStatus>, debuggable: Boolean): List<GameStatus> =
        games.filter { it.core != TEST_CORE || (debuggable && it.hasCore) }
            .sortedWith(compareBy({ !it.ready }, { it.title.lowercase() }, { it.id }))

    /** One collapsible group of Home's list: a platform and its games. */
    data class Category(val name: String, val games: List<GameStatus>)

    /**
     * The platform a game is listed under, from its config's core: one line per core, not
     * per game, so a game on a known core needs nothing here. A core missing from the
     * table is listed under its own name; a config that didn't load (no core) under
     * [OTHER].
     */
    fun platform(core: String): String = when (core) {
        "fbneo" -> "Arcade"
        "ale" -> "Atari 2600"
        "fceumm" -> "NES"
        "genesis_plus_gx" -> "Mega Drive"
        "mednafen_pce_fast" -> "PC Engine"
        "snes9x" -> "Super Nintendo"
        TEST_CORE -> "Test core"
        "" -> OTHER
        else -> core
    }

    /** Where a game whose config didn't load is listed. */
    const val OTHER = "Other"

    /**
     * [shown] (already in [shown]'s order) grouped by [platform]: the platforms by name,
     * each keeping its games' order.
     */
    fun categories(shown: List<GameStatus>): List<Category> =
        shown.groupBy { platform(it.core) }
            .toSortedMap()
            .map { (name, games) -> Category(name, games) }

    /**
     * One `adb push` per file [games] lack, in the order they are listed, each once. A ROM
     * may have any name (it is found by hash, docs/android.md "File layout"), so one line
     * covers them all; parent sets are found by name beside it, and BIOS files by name in
     * [systemDir]. A game whose config didn't load ([GameStatus.error]) adds nothing.
     */
    fun pushCommands(games: List<GameStatus>, romDir: String, systemDir: String): List<String> {
        val commands = LinkedHashSet<String>()
        for (game in games.filter { it.error == null }) {
            if (!game.hasContent) commands += "adb push <ROM file> $romDir/"
            for (parent in game.missingParents) commands += "adb push $parent $romDir/$parent"
            for (bios in game.missingBios) commands += "adb push $bios $systemDir/$bios"
        }
        return commands.toList()
    }
}
