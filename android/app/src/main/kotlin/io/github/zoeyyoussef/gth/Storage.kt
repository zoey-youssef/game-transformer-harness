package io.github.zoeyyoussef.gth

import android.content.Context
import android.system.ErrnoException
import android.system.Os
import java.io.File
import org.json.JSONObject

/**
 * Where everything lives on the phone (docs/android.md, "File layout"), and the JSON that
 * tells the native side ([openConfigJson], [libraryQueryJson]: the fields of `OpenConfig`
 * and `LibraryQuery` in crates/gth-android).
 *
 * ```
 * filesDir/                      app-internal: only the app (and `adb shell run-as`) reads it
 *   games/<id>/game.toml         copied from the APK's assets on install or update
 *   cores.lock                   likewise
 *   data/cores/<core>_libretro.so   symlinks to the cores bundled in the APK
 *   data/system                  symlink to the external system/ (BIOS files)
 *   recordings/<name>.gthrec     until the Mac reports them verified (upload/)
 *   states/<id>.resume[.toml]    resume states; never uploaded
 *   bindings/gamepad-<name>.toml one per controller model
 *   screenshots/<id>.png         Home's picture of each game, from the player's own play
 *   pairing.json                 written by `gth receive pair --adb` (docs/upload.md)
 * getExternalFilesDir()/         /sdcard/Android/data/<package>/files: adb pushes here
 *   roms/                        the user's ROMs, any names (found by hash)
 *   system/                      BIOS files, by the names game.toml gives
 * ```
 *
 * ROMs and BIOS files are only ever put there by the user's hand (docs/roms.md). The
 * screenshots are derived from them, so like the resume states they never leave the phone.
 */
class Storage(private val context: Context) {
    private val files: File = context.filesDir
    private val external: File =
        context.getExternalFilesDir(null) ?: File(files, "external") // no shared storage: unusual

    val gamesDir = File(files, "games")
    val lock = File(files, "cores.lock")
    val dataDir = File(files, "data")
    val recordingsDir = File(files, "recordings")
    val statesDir = File(files, "states")
    val bindingsDir = File(files, "bindings")
    val screenshotsDir = File(files, "screenshots")
    val pairingFile = File(files, "pairing.json")
    val romDir = File(external, "roms")
    val systemDir = File(external, "system")

    /**
     * Makes the layout above. Cheap when nothing changed: the assets are copied again only
     * when the APK was installed or updated since the last copy.
     */
    fun prepare() {
        val dirs = listOf(recordingsDir, statesDir, bindingsDir, screenshotsDir, romDir, systemDir)
        for (dir in dirs) dir.mkdirs()
        copyAssetsIfUpdated()
        linkCores()
        link(File(dataDir, "system"), systemDir)
    }

    /** The games with a resume state, by id: what "start over" can delete. */
    fun gamesWithResume(): List<String> =
        statesDir.listFiles().orEmpty().map { it.name }
            .filter { it.endsWith(".resume") }
            .map { it.removeSuffix(".resume") }
            .sorted()

    /**
     * "Start over": deletes [gameId]'s resume state, so its next open starts from the
     * beginning. Only on [GthApp.gameWorker], which also runs every open and close, so the
     * game is never open while its files go.
     */
    fun deleteResume(gameId: String) {
        File(statesDir, "$gameId.resume").delete()
        File(statesDir, "$gameId.resume.toml").delete()
    }

    /** Where [gameId]'s screenshot is, once Play has taken it. */
    fun screenshot(gameId: String): File = File(screenshotsDir, "$gameId.png")

    /** [Native.open]'s argument for [gameId]. [rewindSeconds] is the player's choice for it. */
    fun openConfigJson(gameId: String, settings: Settings, rewindSeconds: Float): String =
        JSONObject()
            .put("game_id", gameId)
            .put("games_dir", gamesDir.path)
            .put("data_dir", dataDir.path)
            .put("rom_dir", romDir.path)
            .put("lock", lock.path)
            .put("recordings_dir", recordingsDir.path)
            .put("states_dir", statesDir.path)
            .put("bindings_dir", bindingsDir.path)
            .put("player", settings.player)
            .put("license", settings.license)
            .put("rewind_seconds", rewindSeconds.toDouble())
            .toString()

    /** [Native.library]'s argument. */
    fun libraryQueryJson(): String =
        JSONObject()
            .put("games_dir", gamesDir.path)
            .put("data_dir", dataDir.path)
            .put("rom_dir", romDir.path)
            .put("lock", lock.path)
            .put("states_dir", statesDir.path)
            .toString()

    private fun copyAssetsIfUpdated() {
        val info = context.packageManager.getPackageInfo(context.packageName, 0)
        val stamp = File(files, "assets.stamp")
        val current = info.lastUpdateTime.toString()
        if (stamp.isFile && stamp.readText() == current && gamesDir.isDirectory && lock.isFile) {
            return
        }
        gamesDir.deleteRecursively()
        copyAsset("games", gamesDir)
        copyAsset("cores.lock", lock)
        stamp.writeText(current)
    }

    /** Copies an asset file or directory tree. `AssetManager.list` is empty for a file. */
    private fun copyAsset(path: String, to: File) {
        val children = context.assets.list(path).orEmpty()
        if (children.isEmpty()) {
            to.parentFile?.mkdirs()
            context.assets.open(path).use { input ->
                to.outputStream().use { output -> input.copyTo(output) }
            }
            return
        }
        to.mkdirs()
        for (child in children) {
            copyAsset("$path/$child", File(to, child))
        }
    }

    /**
     * The cores bundled in the APK are extracted by the installer to `nativeLibraryDir` as
     * `lib<core>_libretro.so`; the native side looks for `data/cores/<core>_libretro.so`, as
     * in a desktop data directory. A symlink per core joins the two, and `dlopen` follows it
     * to a directory Android lets the app execute from.
     */
    // TODO(B3): the first on-device check (plan risk 8): with gth-testcore bundled as a
    // "core", confirm dlopen through this symlink works on the user's Android version and
    // that `Native.library` then reports has_core. If it doesn't, the fallback is to pass
    // nativeLibraryDir to the native side as the cores directory with the lib* names
    // (a `core_file_prefix` field in OpenConfig and LibraryQuery; that part is B2b's).
    private fun linkCores() {
        val coresDir = File(dataDir, "cores")
        coresDir.mkdirs()
        coresDir.listFiles()?.forEach { it.delete() } // links into a previous install's path
        val bundled = File(context.applicationInfo.nativeLibraryDir).listFiles().orEmpty()
        for (lib in bundled) {
            if (lib.name.startsWith("lib") && lib.name.endsWith("_libretro.so")) {
                link(File(coresDir, lib.name.removePrefix("lib")), lib)
            }
        }
    }

    /** Makes [link] a symlink to [target], replacing a stale one. */
    private fun link(link: File, target: File) {
        try {
            if (Os.readlink(link.path) == target.path) return
        } catch (_: ErrnoException) {
            // not a link (or missing): made below
        }
        link.delete()
        link.parentFile?.mkdirs()
        try {
            Os.symlink(target.path, link.path)
        } catch (error: ErrnoException) {
            // Left missing: the game list then says what it can't find (core or BIOS).
            android.util.Log.w("gth", "cannot link ${link.path} to ${target.path}", error)
        }
    }
}
