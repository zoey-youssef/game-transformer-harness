package io.github.zoeyyoussef.gth.ui

import android.app.Activity
import android.app.AlertDialog
import android.app.Dialog
import android.content.Context
import android.content.Intent
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.Color
import android.hardware.input.InputManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.view.Gravity
import android.view.InputDevice
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.PixelCopy
import android.view.SurfaceHolder
import android.view.SurfaceView
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import io.github.zoeyyoussef.gth.GthApp
import io.github.zoeyyoussef.gth.Native
import io.github.zoeyyoussef.gth.NativeEvent
import io.github.zoeyyoussef.gth.NativeException
import io.github.zoeyyoussef.gth.PauseTitle
import io.github.zoeyyoussef.gth.Settings
import io.github.zoeyyoussef.gth.Storage
import io.github.zoeyyoussef.gth.SurfaceSize
import io.github.zoeyyoussef.gth.Tap
import io.github.zoeyyoussef.gth.upload.UploadQueue
import java.io.File
import java.util.concurrent.Executors

/**
 * The Play screen (docs/android.md, "Screens" and "Threading"): a `SurfaceView` for the
 * game, pinned to the top of a portrait screen so the bottom stays free for the
 * controller, and a pause menu over the top of the picture. All it does is pass things to [Native]:
 *
 * - the surface (`surfaceChanged` / `surfaceDestroyed`);
 * - controller keys and axes (`dispatchKeyEvent` / `dispatchGenericMotionEvent`);
 * - the lifecycle: `onPause` always pauses natively, which finishes the recording and
 *   saves the resume state before it returns; coming back never resumes by itself.
 *
 * and react to [NativeEvent]s, polled on the UI thread while the screen is shown.
 *
 * State: [handle] is 0 until `Native.open` returns and after close. Every native call
 * checks it; all of them but `open` and `close` run on the UI thread, and those two run
 * on [GthApp.gameWorker], in the order they were queued. [resumed] says whether the screen
 * is in front: the game only ever runs while it is.
 */
class PlayActivity : Activity(), SurfaceHolder.Callback, InputManager.InputDeviceListener {
    private val ui = Handler(Looper.getMainLooper())
    private lateinit var surface: SurfaceView
    private lateinit var menu: LinearLayout
    private lateinit var menuTitle: TextView
    private lateinit var uploads: UploadQueue
    private var handle = 0L
    private var paused = true
    /** The pause menu as the events left it, with why play stopped ([PauseTitle]). */
    private var pauseMenu = PauseTitle.HIDDEN
    private var resumed = false
    private var scaleMode = Settings.SCALE_FULL_WIDTH
    private var video: NativeEvent.Video? = null
    private lateinit var root: FrameLayout
    private lateinit var recMark: TextView
    /** The controllers passed to [Native.controllerAdded], by device id, with their names. */
    private val controllers = HashMap<Int, String>()
    /** Devices whose [Native.controllerAdded] failed, with their name: told once. */
    private val refused = HashMap<Int, String>()
    /** The screen's size in dp when last seen: a change while playing is a fold or unfold. */
    private var screenDp = 0 to 0
    /** The last dialog shown (Start over's confirmation, an error): taps are its while up. */
    private var dialog: Dialog? = null
    /** Home's picture of this game ([Storage.screenshot]); taken once, while playing. */
    private var screenshot: File? = null
    /** Whether [screenshot] exists: read on the worker at open, set when one is written. */
    private var taken = true
    /** Writes the screenshot, off the UI thread. */
    private val writer = Executors.newSingleThreadExecutor()
    private val capture = Runnable { captureScreenshot() }

    private val poll = object : Runnable {
        override fun run() {
            drainEvents()
            ui.postDelayed(this, EVENT_POLL_MS)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val gameId = intent.getStringExtra(EXTRA_GAME)
        val rewindSeconds = intent.getFloatExtra(EXTRA_REWIND_SECONDS, -1f)
        if (gameId == null || rewindSeconds < 0f) {
            finish()
            return
        }
        uploads = UploadQueue(this)
        val settings = Settings(this)
        scaleMode = settings.scale
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        screenDp = resources.configuration.let { it.screenWidthDp to it.screenHeightDp }
        setContentView(buildLayout())
        enterImmersive()
        (getSystemService(Context.INPUT_SERVICE) as InputManager)
            .registerInputDeviceListener(this, ui)

        val storage = Storage(this)
        val target = storage.screenshot(gameId)
        screenshot = target
        val config = storage.openConfigJson(gameId, settings, rewindSeconds)
        GthApp.gameWorker.execute {
            val exists = target.exists() // a disk read: off the UI thread
            try {
                val opened = Native.open(config) // slow: finds the ROM by hash, loads the core
                ui.post {
                    taken = exists
                    onOpened(opened, gameId, settings)
                }
            } catch (error: NativeException) {
                ui.post { fail(error.message ?: "the game didn't open") }
            }
        }
    }

    /** The load finished. The player may have left meanwhile, for good or for a moment. */
    private fun onOpened(opened: Long, gameId: String, settings: Settings) {
        if (isFinishing || isDestroyed) {
            // Left during the load: nothing was played, so there is nothing to keep.
            closeLater(opened)
            return
        }
        handle = opened
        settings.lastGame = gameId
        for (id in InputDevice.getDeviceIds()) onInputDeviceAdded(id)
        val holder = surface.holder
        if (holder.surface?.isValid == true) {
            val frame = holder.surfaceFrame
            setSurface(holder, frame.width(), frame.height())
        }
        if (resumed) {
            startPolling()
            // "Continue, play": the game starts as soon as it is open and on screen.
            Native.resume(handle)
        } else {
            // In the background (Home was pressed during the load): never start a game
            // nobody is watching. It waits, paused, for the player to come back.
            showMenu(PauseTitle.PAUSED)
        }
    }

    private fun startPolling() {
        ui.removeCallbacks(poll) // never two polls at once
        ui.post(poll)
    }

    private fun setSurface(holder: SurfaceHolder, width: Int, height: Int) {
        if (handle != 0L && width > 0 && height > 0) {
            Native.setSurface(handle, holder.surface, width, height)
        }
    }

    /** Unloads the core, behind anything already queued and before any later open. */
    private fun close() {
        val closing = handle
        handle = 0L
        if (closing == 0L) return
        // The game is paused; this hands the window back before the surface can go away
        // (surfaceDestroyed no longer has a handle to do it with).
        try {
            Native.clearSurface(closing)
        } catch (_: NativeException) {
        }
        closeLater(closing)
    }

    private fun closeLater(closing: Long) {
        GthApp.gameWorker.execute {
            try {
                Native.close(closing)
            } catch (_: NativeException) {
                // Already closed: nothing is left to unload.
            }
        }
    }

    /**
     * The pause menu's "Start over", as Settings' (the same [StartOver]): finishes the
     * recording and queues it for upload, closes the game, deletes its resume state, and
     * plays it again from the beginning in a fresh screen, recording again.
     */
    private fun confirmStartOver() {
        val gameId = intent.getStringExtra(EXTRA_GAME) ?: return
        val close = {
            if (handle != 0L) {
                Native.pause(handle) // finishes the recording
                drainEvents() // queues it now: close drops unread events
                close()
            }
        }
        dialog = StartOver.confirm(this, gameId, close) {
            if (!isFinishing) {
                // The same game and rewind length; its open queues behind the deletion.
                startActivity(intent)
                finish()
            }
        }
    }

    // --- Layout ---------------------------------------------------------------------------

    private fun buildLayout(): View {
        root = FrameLayout(this)
        root.setBackgroundColor(Color.BLACK)
        root.setOnApplyWindowInsetsListener { _, insets -> applyInsets(insets) }
        // Whenever the space changes (insets, a fold): the picture is sized from it.
        root.addOnLayoutChangeListener { _, l, t, r, b, ol, ot, or_, ob ->
            if (r - l != or_ - ol || b - t != ob - ot) video?.let { layoutSurface(it) }
        }
        surface = SurfaceView(this)
        surface.holder.addCallback(this)
        // Sized from the first Video event; until then nothing is shown.
        root.addView(surface, FrameLayout.LayoutParams(MATCH_PARENT, 1, Gravity.TOP))
        // A tap anywhere outside the menu pauses or resumes ([Tap]). The pause is a hold:
        // the recording stays open, so the menu's Rewind works (onPause still finishes it).
        root.setOnClickListener { onTap() }

        // A compact panel, the title over one row of buttons (about 100 dp: a third of a
        // 4:3 picture at full width), on a light scrim, so the frozen frame stays visible.
        menu = LinearLayout(this)
        menu.orientation = LinearLayout.VERTICAL
        menu.gravity = Gravity.CENTER_HORIZONTAL
        menu.setBackgroundColor(Color.argb(0x99, 0, 0, 0))
        menu.setPadding(dp(8), dp(8), dp(8), dp(4))
        // Takes the touches between its buttons, so a tap that misses one doesn't resume.
        menu.isClickable = true
        menuTitle = TextView(this)
        menuTitle.textSize = 18f
        menuTitle.setTextColor(Color.WHITE)
        menuTitle.gravity = Gravity.CENTER
        // Clear of the REC mark at the top right, and centred, so the same on the left.
        menuTitle.setPadding(dp(REC_CLEARANCE_DP), 0, dp(REC_CLEARANCE_DP), dp(4))
        menu.addView(menuTitle, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        val buttons = LinearLayout(this)
        buttons.orientation = LinearLayout.HORIZONTAL
        buttons.addView(menuButton("Resume") { if (handle != 0L) Native.resume(handle) })
        buttons.addView(menuButton("Rewind") { if (handle != 0L) Native.rewind(handle) })
        buttons.addView(menuButton("Start over") { if (handle != 0L) confirmStartOver() })
        buttons.addView(menuButton("Quit") { finish() })
        menu.addView(buttons, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        // Over the top of the game, as the surface is, on its translucent background: with
        // the controller clipped to the phone's lower half, anything below the picture is
        // hidden behind it. Added after the surface, so it draws over the frozen frame.
        root.addView(
            menu,
            FrameLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT, Gravity.TOP),
        )
        recMark = TextView(this)
        recMark.text = "● REC"
        recMark.textSize = 12f
        recMark.setTextColor(Color.RED)
        recMark.setPadding(16, 8, 16, 8)
        recMark.visibility = View.GONE
        root.addView(
            recMark,
            FrameLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT, Gravity.TOP or Gravity.END),
        )
        showMenu("Loading…")
        return root
    }

    private fun onTap() {
        when (Tap.of(handle != 0L, paused, dialog?.isShowing == true)) {
            Tap.HOLD -> Native.hold(handle)
            Tap.RESUME -> Native.resume(handle)
            Tap.NOTHING -> {}
        }
    }

    /** One of the menu's row of four: an equal share of the width, wrapping if narrower. */
    private fun menuButton(label: String, action: () -> Unit): Button {
        val button = Button(this)
        button.text = label
        button.isAllCaps = false
        button.minWidth = 0
        button.minimumWidth = 0
        button.setPadding(dp(4), button.paddingTop, dp(4), button.paddingBottom)
        button.layoutParams = LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f)
        // Buttons take touches only: a focused button would swallow the controller's keys.
        button.isFocusable = false
        button.setOnClickListener { action() }
        return button
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    /** Shows or hides the pause menu after [event], with the title [PauseTitle] gives. */
    private fun updateMenu(event: NativeEvent) {
        pauseMenu = PauseTitle.next(pauseMenu, event)
        val title = pauseMenu.shown
        if (title != null) showMenu(title) else menu.visibility = View.GONE
    }

    private fun showMenu(title: String) {
        menuTitle.text = title
        menu.visibility = View.VISIBLE
    }

    /**
     * Sizes the `SurfaceView` for the shown picture (docs/android.md, "Display";
     * [SurfaceSize]) within the root's space net of the cutout's padding. Always at the
     * top, centred.
     */
    // TODO(B3): on the phone, check both modes with a 4:3 game and a tate game: in integer
    // mode the view must be exactly the posted buffer or the compositor resamples it.
    private fun layoutSurface(video: NativeEvent.Video) {
        val size = SurfaceSize.of(
            integer = scaleMode == Settings.SCALE_INTEGER,
            availableWidth = root.width - root.paddingLeft - root.paddingRight,
            availableHeight = root.height - root.paddingTop - root.paddingBottom,
            width = video.width,
            height = video.height,
            aspect = video.aspect,
        ) ?: return
        val params = surface.layoutParams as FrameLayout.LayoutParams
        val gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
        val (width, height) = size
        if (params.width == width && params.height == height && params.gravity == gravity) {
            return // unchanged: a new layout would only come back here
        }
        params.width = width
        params.height = height
        params.gravity = gravity
        surface.layoutParams = params
    }

    /**
     * Full screen, with the bars back for a moment on a swipe from the edge. The window
     * draws under the cutout and the bars (which Android 15 enforces for this targetSdk
     * anyway); [applyInsets] keeps the picture and the menu clear of the cutout, and the
     * bars may come over them on a swipe.
     */
    // TODO(B3): on the phone, check the picture clears the camera cutout and a swipe
    // brings the bars back over the game without moving it.
    @Suppress("DEPRECATION")
    private fun enterImmersive() {
        if (Build.VERSION.SDK_INT >= 28) {
            window.attributes = window.attributes.also {
                it.layoutInDisplayCutoutMode =
                    WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
            }
        }
        if (Build.VERSION.SDK_INT >= 30) {
            window.setDecorFitsSystemWindows(false)
            window.insetsController?.let {
                it.hide(WindowInsets.Type.systemBars())
                it.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            }
        } else {
            window.decorView.systemUiVisibility = View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY or
                View.SYSTEM_UI_FLAG_FULLSCREEN or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION or
                View.SYSTEM_UI_FLAG_LAYOUT_STABLE or View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN or
                View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
        }
    }

    /**
     * Pads the root by the cutout, so the picture and the menu over it stay clear of the
     * camera. The navigation bar needs nothing: the picture may run under it (a swipe
     * shows it over the game), and the menu is at the top.
     */
    private fun applyInsets(insets: WindowInsets): WindowInsets {
        // Every DisplayCutout call stays inside the check: lint's NewApi doesn't follow a
        // nullable value out of it.
        if (Build.VERSION.SDK_INT >= 28) {
            val cutout = insets.displayCutout
            root.setPadding(
                cutout?.safeInsetLeft ?: 0,
                cutout?.safeInsetTop ?: 0,
                cutout?.safeInsetRight ?: 0,
                0,
            )
        }
        // The padding changes the space but not the root's size, which the layout
        // listener watches.
        video?.let { layoutSurface(it) }
        return insets
    }

    // --- Surface --------------------------------------------------------------------------

    override fun surfaceCreated(holder: SurfaceHolder) {}

    override fun surfaceChanged(holder: SurfaceHolder, format: Int, width: Int, height: Int) {
        // Also on every resize (a fold, an unfold): the native side scales to this size.
        setSurface(holder, width, height)
    }

    override fun surfaceDestroyed(holder: SurfaceHolder) {
        // Blocks until the game thread has let go of the window, as this callback requires.
        if (handle != 0L) Native.clearSurface(handle)
    }

    // --- Input ----------------------------------------------------------------------------

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        val down = when (event.action) {
            KeyEvent.ACTION_DOWN -> true
            KeyEvent.ACTION_UP -> false
            else -> return super.dispatchKeyEvent(event)
        }
        if (handle != 0L && isController(event.source) &&
            Native.key(handle, event.deviceId, event.keyCode, down)
        ) {
            return true
        }
        return super.dispatchKeyEvent(event) // volume, Back, an unbound button
    }

    override fun dispatchGenericMotionEvent(event: MotionEvent): Boolean {
        if (handle != 0L && event.action == MotionEvent.ACTION_MOVE &&
            event.isFromSource(InputDevice.SOURCE_JOYSTICK)
        ) {
            // The latest sample only: the historical ones are already superseded.
            val known = Native.axes(
                handle,
                event.deviceId,
                event.getAxisValue(MotionEvent.AXIS_X),
                event.getAxisValue(MotionEvent.AXIS_Y),
                event.getAxisValue(MotionEvent.AXIS_Z),
                event.getAxisValue(MotionEvent.AXIS_RZ),
                event.getAxisValue(MotionEvent.AXIS_HAT_X),
                event.getAxisValue(MotionEvent.AXIS_HAT_Y),
            )
            if (known) return true
        }
        return super.dispatchGenericMotionEvent(event)
    }

    private fun isController(source: Int): Boolean =
        source and InputDevice.SOURCE_GAMEPAD == InputDevice.SOURCE_GAMEPAD ||
            source and InputDevice.SOURCE_JOYSTICK == InputDevice.SOURCE_JOYSTICK ||
            source and InputDevice.SOURCE_DPAD == InputDevice.SOURCE_DPAD

    override fun onInputDeviceAdded(deviceId: Int) {
        val device = InputDevice.getDevice(deviceId) ?: return
        if (handle == 0L || device.isVirtual || !isController(device.sources)) return
        if (deviceId in controllers) return
        try {
            Native.controllerAdded(handle, deviceId, device.name)
            controllers[deviceId] = device.name
            refused.remove(deviceId)
        } catch (error: NativeException) {
            // An invalid bindings file: the message names it. The controller does nothing.
            // Said once per device and name, not on each of its change callbacks.
            if (refused.put(deviceId, device.name) != device.name) {
                toast(error.message ?: "controller ignored")
            }
        }
    }

    override fun onInputDeviceRemoved(deviceId: Int) {
        refused.remove(deviceId)
        if (controllers.remove(deviceId) != null && handle != 0L) {
            Native.controllerRemoved(handle, deviceId)
        }
    }

    /**
     * A controller that changes identity under the same id (8BitDo pads switch mode and
     * name) is removed and added again, so its bindings are looked up by the new name; one
     * that becomes a controller is added.
     */
    // TODO(B3): on the phone, check what the user's controller does on a mode switch
    // (same id with a new name, or a remove and an add, which needs nothing here).
    override fun onInputDeviceChanged(deviceId: Int) {
        val device = InputDevice.getDevice(deviceId)
        val known = controllers[deviceId]
        val same = device != null && device.name == known && isController(device.sources)
        if (known != null && !same) {
            onInputDeviceRemoved(deviceId)
        }
        onInputDeviceAdded(deviceId)
    }

    // --- Events ---------------------------------------------------------------------------

    private fun drainEvents() {
        if (handle == 0L) return
        val events = try {
            NativeEvent.parseLines(Native.events(handle))
        } catch (error: NativeException) {
            return fail(error.message ?: "the game stopped")
        }
        for (event in events) {
            when (event) {
                is NativeEvent.Video -> {
                    video = event
                    layoutSurface(event)
                }
                is NativeEvent.Paused -> {
                    paused = event.paused
                    updateMenu(event)
                    scheduleScreenshot()
                }
                is NativeEvent.RecordingStarted -> recMark.visibility = View.VISIBLE
                is NativeEvent.RecordingFinished -> {
                    recMark.visibility = View.GONE
                    uploads.enqueue(File(event.dir))
                }
                is NativeEvent.Rewound -> {
                    uploads.enqueue(File(event.clip))
                    updateMenu(event)
                }
                is NativeEvent.ResumeDiscarded ->
                    toast("Starting from the beginning: ${event.reason}")
                is NativeEvent.Warning -> toast(event.message)
                is NativeEvent.Fatal -> fail(event.message)
                // For E1's measurements: `adb logcat -s gth`.
                is NativeEvent.Stats -> Log.i(
                    LOG_TAG,
                    "frames ${event.frames}, late ${event.lateFrames}, " +
                        "audio underruns ${event.audioUnderruns}",
                )
            }
        }
    }

    // --- Screenshot -----------------------------------------------------------------------

    /**
     * Home shows each game with a frame of the player's own play (docs/android.md,
     * "Screens"): taken [SCREENSHOT_AFTER_MS] into uninterrupted play, when the game has
     * none yet, so it is past the title screens. Any pause restarts the wait.
     */
    private fun scheduleScreenshot() {
        ui.removeCallbacks(capture)
        if (!paused && !taken) {
            ui.postDelayed(capture, SCREENSHOT_AFTER_MS)
        }
    }

    /**
     * Copies what the surface shows (the game's picture only: the menu and the REC mark
     * are other views) and writes it scaled down to [SCREENSHOT_WIDTH] on [writer], through
     * a temporary file so Home never reads half a picture.
     */
    private fun captureScreenshot() {
        val target = screenshot ?: return
        val width = surface.width
        val height = surface.height
        if (handle == 0L || paused || width <= 1 || height <= 1 ||
            surface.holder.surface?.isValid != true
        ) {
            return
        }
        val bitmap = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        PixelCopy.request(surface, bitmap, { result ->
            if (result != PixelCopy.SUCCESS || writer.isShutdown) {
                // A copy that finishes after onDestroy has nowhere to go: the next session
                // takes the screenshot instead.
                if (result != PixelCopy.SUCCESS) {
                    Log.w(LOG_TAG, "screenshot failed: PixelCopy result $result")
                }
                bitmap.recycle()
                return@request
            }
            writer.execute {
                if (writeScreenshot(bitmap, target)) ui.post { taken = true }
            }
        }, ui)
    }

    /**
     * Whether [target] was written. Any failure, out of memory included, is logged and
     * dropped: on this executor's thread an uncaught one would end the app mid-game, and a
     * missing screenshot only means a grey box on Home until the next session takes one.
     */
    private fun writeScreenshot(bitmap: Bitmap, target: File): Boolean {
        var scaled: Bitmap = bitmap
        val partial = File(target.path + ".part")
        return try {
            if (bitmap.width > SCREENSHOT_WIDTH) {
                val height = (bitmap.height.toLong() * SCREENSHOT_WIDTH / bitmap.width).toInt()
                scaled = Bitmap.createScaledBitmap(bitmap, SCREENSHOT_WIDTH, maxOf(height, 1), true)
            }
            target.parentFile?.mkdirs()
            partial.outputStream().use { scaled.compress(Bitmap.CompressFormat.PNG, 100, it) }
            partial.renameTo(target).also { if (!it) partial.delete() }
        } catch (error: Throwable) {
            Log.w(LOG_TAG, "screenshot not saved", error)
            partial.delete()
            false
        } finally {
            if (scaled !== bitmap) scaled.recycle()
            bitmap.recycle()
        }
    }

    // --- Lifecycle ------------------------------------------------------------------------

    override fun onPause() {
        // Before super and before anything else: when this returns the process may be
        // killed, and the recording and the resume state must already be on disk.
        resumed = false
        if (handle != 0L) {
            Native.pause(handle)
            drainEvents() // queue the finished recording for upload now
        }
        ui.removeCallbacks(poll)
        ui.removeCallbacks(capture)
        // Quitting: close now rather than in onDestroy, which Android may run only after
        // the next game's screen has asked to open.
        if (isFinishing) close()
        super.onPause()
    }

    override fun onResume() {
        super.onResume()
        resumed = true
        enterImmersive()
        // Stays paused: the player resumes from the menu (or the pause hotkey).
        if (handle != 0L) startPolling()
    }

    /**
     * Folding or unfolding the phone mid-game pauses it (the user's rule). With
     * configChanges set, a fold arrives here without onPause; any change of the screen's
     * size counts, which also covers a multi-window resize. The surface is laid out again
     * by the root's layout listener, and surfaceChanged passes the new size on.
     */
    // TODO(B3): on the phone, check a fold mid-game pauses and the picture is resized.
    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        val size = newConfig.screenWidthDp to newConfig.screenHeightDp
        if (size != screenDp) {
            screenDp = size
            // Not gated on [paused]: that only changes when the event is polled, so a
            // fold just after a resume would be missed. Pausing a paused game is a no-op.
            if (handle != 0L) Native.pause(handle)
        }
    }

    override fun onDestroy() {
        (getSystemService(Context.INPUT_SERVICE) as InputManager)
            .unregisterInputDeviceListener(this)
        ui.removeCallbacks(poll)
        ui.removeCallbacks(capture)
        writer.shutdown() // a screenshot being written still finishes
        // Destroyed without finishing (the system reclaimed the screen): onPause already
        // made everything durable; this unloads the core.
        close()
        super.onDestroy()
    }

    private fun fail(message: String) {
        if (isFinishing || isDestroyed) return
        dialog = AlertDialog.Builder(this)
            .setMessage(message)
            .setCancelable(false)
            .setPositiveButton("Back") { _, _ -> finish() }
            .show()
    }

    private fun toast(message: String) = Toast.makeText(this, message, Toast.LENGTH_LONG).show()

    companion object {
        private const val EXTRA_GAME = "game"
        private const val EXTRA_REWIND_SECONDS = "rewind_seconds"
        private const val EVENT_POLL_MS = 100L
        private const val LOG_TAG = "gth"
        private const val SCREENSHOT_AFTER_MS = 20_000L
        /** Home shows it about 120 dp wide: this is enough for the densest screens. */
        private const val SCREENSHOT_WIDTH = 480
        /** Room either side of the menu's title for the REC mark (about 50 dp wide). */
        private const val REC_CLEARANCE_DP = 56

        /** The intent that plays [gameId] with the player's rewind length for it. */
        fun newIntent(context: Context, gameId: String, rewindSeconds: Float): Intent =
            Intent(context, PlayActivity::class.java)
                .putExtra(EXTRA_GAME, gameId)
                .putExtra(EXTRA_REWIND_SECONDS, rewindSeconds)
    }
}
