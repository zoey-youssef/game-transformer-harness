package io.github.zoeyyoussef.gth

/**
 * The licence notices About shows (docs/android.md, "Cores and licences"): each core
 * cores.lock pins, its licence, the notice's file under the APK's `assets/licences/`, and
 * where its source is. The notices are verbatim copies of each core's licence file at the
 * pinned commit; LicencesTest fails when cores.lock gains a core without one.
 */
object Licences {
    /** A core's licence: [name] to show, [asset] its notice under `assets/licences/`. */
    data class Licence(val name: String, val asset: String)

    /** One pinned core's source, from cores.lock. */
    data class Source(val core: String, val repo: String, val commit: String) {
        /** The source tree at the pinned commit (all the cores are on GitHub). */
        val url: String get() = "$repo/tree/$commit"
    }

    private val gpl2 = Licence("GPL-2.0", "GPL-2.0.txt")

    /** By core name, as in cores.lock. */
    val byCore: Map<String, Licence> = mapOf(
        "ale" to gpl2,
        "fceumm" to gpl2,
        "mednafen_pce_fast" to gpl2,
        "fbneo" to Licence("FBNeo licence (non-commercial)", "fbneo.txt"),
        "genesis_plus_gx" to
            Licence("Genesis Plus GX licence (non-commercial)", "genesis_plus_gx.txt"),
        "snes9x" to Licence("Snes9x licence (non-commercial)", "snes9x.txt"),
    )

    /**
     * The `repo` and `commit` of every `[cores.<name>]` table in [lock] (cores.lock's
     * text), in file order. Enough TOML for that file's shape (docs/cores.md): a table
     * header per core, then `key = "value"` lines; other tables are skipped.
     */
    fun sources(lock: String): List<Source> {
        val table = Regex("""^\[cores\.([A-Za-z0-9_]+)]$""")
        val pair = Regex("""^(repo|commit)\s*=\s*"([^"]*)"$""")
        val found = LinkedHashMap<String, MutableMap<String, String>>()
        var current: MutableMap<String, String>? = null
        for (raw in lock.lineSequence()) {
            val line = raw.substringBefore(" #").trim()
            if (line.startsWith("[")) {
                val core = table.find(line)?.groupValues?.get(1)
                current = core?.let { found.getOrPut(it) { mutableMapOf() } }
                continue
            }
            val match = pair.find(line) ?: continue
            current?.put(match.groupValues[1], match.groupValues[2])
        }
        return found.mapNotNull { (core, keys) ->
            val repo = keys["repo"] ?: return@mapNotNull null
            val commit = keys["commit"] ?: return@mapNotNull null
            Source(core, repo, commit)
        }
    }

    /** About's text, notices excluded: one paragraph per core of [lock]. */
    fun summary(lock: String): String = sources(lock).joinToString("\n\n") { source ->
        val licence = byCore[source.core]?.name ?: "licence not recorded in the app"
        "${source.core}: $licence\nSource: ${source.url}"
    }
}
