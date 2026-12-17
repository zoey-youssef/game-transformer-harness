package io.github.zoeyyoussef.gth

import android.content.Context
import android.system.ErrnoException
import android.system.Os
import java.io.File

/**
 * Makes and keeps up the [StorageLayout] on the phone: the APK's assets copied out, the
 * cores and BIOS directory linked in, resume states deleted on "start over".
 */
class Storage(private val context: Context) : StorageLayout(
    files = context.filesDir,
    // No shared storage: unusual.
    external = context.getExternalFilesDir(null) ?: File(context.filesDir, "external"),
) {
    /**
     * Makes the [StorageLayout]'s directories, copies the assets and links the cores and
     * BIOS directory. Cheap when nothing changed: the assets are copied again only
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

    /** What Android would let this app write to its internal storage now. */
    fun filesDirFreeBytes(): Long = files.usableSpace

    /** Where [gameId]'s screenshot is, once Play has taken it. */
    fun screenshot(gameId: String): File = File(screenshotsDir, "$gameId.png")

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
