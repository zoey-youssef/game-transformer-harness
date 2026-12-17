package io.github.zoeyyoussef.gth

import java.io.File
import org.json.JSONObject

/**
 * Where everything lives on the phone (docs/android.md, "File layout"), and the JSON that
 * tells the native side ([openConfigJson], [libraryQueryJson]: the fields of `OpenConfig`
 * and `LibraryQuery` in crates/gth-android). [files] is `filesDir` and [external]
 * `getExternalFilesDir()`; [Storage] passes them and makes the layout. Plain Kotlin, so the
 * JSON is tested on the JVM against the fixtures the Rust side parses
 * (`NativeConfigTest`, `crates/gth-android/tests/contract.rs`).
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
 *   update/                      the app's next version, downloading or ready (update/)
 *   received.json                which ROM and BIOS files the app wrote (update/GamesState)
 *   pairing.json                 written by `gth receive pair --adb` (docs/upload.md)
 * getExternalFilesDir()/         /sdcard/Android/data/<package>/files: adb pushes here
 *   roms/                        the user's ROMs, any names (found by hash)
 *   roms/received/<id>/          what the app got from the paired receiver for a game
 *   system/                      BIOS files, by the names game.toml gives
 *   incoming/                    downloads that aren't whole yet
 * ```
 *
 * ROMs and BIOS files are put there by the user's hand, or come from the user's own receiver
 * (docs/roms.md), which never replaces what the user put there (`GameFetcher`). The
 * screenshots are derived from them, so like the resume states they never leave the phone.
 */
open class StorageLayout(protected val files: File, val external: File) {
    val gamesDir = File(files, "games")
    val lock = File(files, "cores.lock")
    val dataDir = File(files, "data")
    val recordingsDir = File(files, "recordings")
    val statesDir = File(files, "states")
    val bindingsDir = File(files, "bindings")
    val screenshotsDir = File(files, "screenshots")
    val updateDir = File(files, "update")
    val receivedFile = File(files, "received.json")
    val pairingFile = File(files, "pairing.json")
    val romDir = File(external, "roms")
    val systemDir = File(external, "system")

    /**
     * [Native.open]'s argument for [gameId]. [player] and [license] are [Settings]'s,
     * [rewindSeconds] the player's choice for this game.
     */
    fun openConfigJson(
        gameId: String,
        player: String,
        license: String,
        rewindSeconds: Float,
    ): String =
        JSONObject()
            .put("game_id", gameId)
            .put("games_dir", gamesDir.path)
            .put("data_dir", dataDir.path)
            .put("rom_dir", romDir.path)
            .put("lock", lock.path)
            .put("recordings_dir", recordingsDir.path)
            .put("states_dir", statesDir.path)
            .put("bindings_dir", bindingsDir.path)
            .put("player", player)
            .put("license", license)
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
}
