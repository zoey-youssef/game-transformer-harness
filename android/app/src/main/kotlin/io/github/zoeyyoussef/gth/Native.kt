package io.github.zoeyyoussef.gth

import android.content.Context
import android.view.Surface

/**
 * The JNI contract with `crates/gth-android` (`src/jni.rs` has one export per function here,
 * in this order; docs/android.md, "JNI contract", is the table of both). Change all three
 * together: a signature that differs fails only at the first call, on the phone.
 *
 * Every function throws [NativeException] on failure; its message is for the player.
 *
 * Threads: [open], [library] and [close] are slow and must not run on the UI thread.
 * [pause], [clearSurface] and [close] block until the game thread has done the work (the
 * recording is finished, the window released). Everything else returns at once.
 */
object Native {
    init {
        System.loadLibrary("gth_android")
    }

    /** Once per process, before anything else ([GthApp]): the audio device needs the context. */
    external fun setContext(context: Context)

    /** Frames between desync checks in every recording here (fixed; shown in Settings). */
    external fun checksEvery(): Int

    /** Seconds after which a running recording is split into the next one. */
    external fun splitSeconds(): Int

    /** The harness build as a JSON object (version, git_sha, target, ...), for About. */
    external fun buildInfo(): String

    /**
     * The game list as a JSON array ([GameStatus.parseList]). [queryJson] is
     * [StorageLayout.libraryQueryJson]. Hashes the ROMs and cores: off the UI thread.
     */
    external fun library(queryJson: String): String

    /**
     * Loads a game and starts its thread, paused: call [resume] when the Play screen is
     * ready. [configJson] is [StorageLayout.openConfigJson]. Returns the handle every call below
     * takes. One game at a time: throws if one is open.
     */
    external fun open(configJson: String): Long

    /** Finishes the recording, saves the resume state, unloads the core. Read [events] first. */
    external fun close(handle: Long)

    /**
     * From `surfaceChanged`, with its [width] and [height] (the view's size in pixels):
     * frames are shown on [surface] from the next one. Call it again when the size changes.
     */
    external fun setSurface(handle: Long, surface: Surface, width: Int, height: Int)

    /** From `surfaceDestroyed`; blocks until the window is released. */
    external fun clearSurface(handle: Long)

    /**
     * A controller is connected ([name] is `InputDevice.getName()`): loads its bindings
     * file, written from a template the first time. Throws if the file is invalid.
     */
    external fun controllerAdded(handle: Long, deviceId: Int, name: String)

    /** A controller disconnected: whatever it held is released. */
    external fun controllerRemoved(handle: Long, deviceId: Int)

    /** A `KeyEvent`. Returns whether it was consumed; `false` leaves it to Android. */
    external fun key(handle: Long, deviceId: Int, keyCode: Int, down: Boolean): Boolean

    /**
     * A joystick `MotionEvent`'s AXIS_X, AXIS_Y, AXIS_Z, AXIS_RZ, AXIS_HAT_X, AXIS_HAT_Y,
     * exactly as Android reports them. Returns whether the controller is known.
     */
    external fun axes(
        handle: Long,
        deviceId: Int,
        x: Float,
        y: Float,
        z: Float,
        rz: Float,
        hatX: Float,
        hatY: Float,
    ): Boolean

    /** Stops play; returns once the recording and the resume state are on disk. */
    external fun pause(handle: Long)

    /** The player's pause: stops play, keeping the recording open so [rewind] works. */
    external fun hold(handle: Long)

    /** Starts play and a recording, or goes on after a rewind or [hold]. */
    external fun resume(handle: Long)

    /** Rewinds the running recording and pauses (the pause menu's button). */
    external fun rewind(handle: Long)

    /** What happened since the last call: JSON lines for [NativeEvent.parseLines], or "". */
    external fun events(handle: Long): String
}

/** Any failure of a [Native] call. The message is written for the player. */
class NativeException(message: String) : Exception(message)
