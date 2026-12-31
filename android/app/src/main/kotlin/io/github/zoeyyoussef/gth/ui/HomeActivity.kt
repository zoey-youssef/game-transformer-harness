package io.github.zoeyyoussef.gth.ui

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.content.pm.ApplicationInfo
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.Button
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import io.github.zoeyyoussef.gth.GameStatus
import io.github.zoeyyoussef.gth.Library
import io.github.zoeyyoussef.gth.Native
import io.github.zoeyyoussef.gth.NativeException
import io.github.zoeyyoussef.gth.Settings
import io.github.zoeyyoussef.gth.Storage
import io.github.zoeyyoussef.gth.Titles
import io.github.zoeyyoussef.gth.update.GameFetcher
import io.github.zoeyyoussef.gth.update.GamesState
import io.github.zoeyyoussef.gth.update.Installer
import io.github.zoeyyoussef.gth.update.UpdateState
import io.github.zoeyyoussef.gth.update.UpdateText
import io.github.zoeyyoussef.gth.update.UpdateWorker
import io.github.zoeyyoussef.gth.upload.UploadQueue
import io.github.zoeyyoussef.gth.upload.UploadState
import io.github.zoeyyoussef.gth.upload.UploadText
import java.util.concurrent.Executors

/**
 * The first screen (docs/android.md, "Screens"): one big "Continue" for the last game, the
 * games in collapsible platform categories ([Library.categories]), each with its
 * screenshot and what it still needs, and the upload queue's count. It is rebuilt on every
 * return ([onResume]), since a play session changes all of them.
 *
 * Starting a game ([play]) is the one place that enforces the recording rules: Settings
 * must be complete, and the game's rewind length must have been chosen.
 */
class HomeActivity : Activity() {
    private val worker = Executors.newSingleThreadExecutor()
    /** The update's own thread: an install blocks it, and the game list shouldn't wait. */
    private val updates = Executors.newSingleThreadExecutor()
    private var updateShown: List<Offered>? = null

    /** How many games had come from the receiver when the list was last made. */
    private var arrived: Int? = null

    /** One line or button of [updateBox]: about the app, or the game [gameId]. */
    private data class Offered(val gameId: String?, val shown: UpdateText.Shown)

    private lateinit var settings: Settings
    private lateinit var storage: Storage
    private lateinit var list: LinearLayout
    /** The app's update and the games on their way, kept up to date while in sight. */
    private lateinit var updateBox: LinearLayout
    private val ui = Handler(Looper.getMainLooper())
    private val refreshUpdate = Runnable { loadUpdate() }
    /** What [showLibrary] last showed, to show again when a category opens or closes. */
    private var redraw: (() -> Unit)? = null
    private var askedAtMs = 0L

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        settings = Settings(this)
        storage = Storage(this)
        list = LinearLayout(this)
        list.orientation = LinearLayout.VERTICAL
        list.setPadding(32, 96, 32, 32)
        updateBox = LinearLayout(this)
        updateBox.orientation = LinearLayout.VERTICAL
        val scroll = ScrollView(this)
        scroll.addView(list, MATCH_PARENT, WRAP_CONTENT)
        setContentView(scroll)
    }

    /**
     * The app was opened, or a game left: passes for the recordings that need one, at most
     * every [ASK_EVERY_MS] (the activity can live for days, so [onCreate] alone is too rare).
     */
    override fun onStart() {
        super.onStart()
        val now = SystemClock.elapsedRealtime()
        if (askedAtMs != 0L && now - askedAtMs < ASK_EVERY_MS) return
        askedAtMs = now
        val recordings = storage.recordingsDir
        worker.execute { UploadQueue(applicationContext).resumeAll(recordings) }
    }

    override fun onResume() {
        super.onResume()
        show(listOf(updateBox, text("Looking for games…")))
        worker.execute { UpdateWorker.check(applicationContext) }
        loadUpdate()
        loadLibrary()
    }

    private fun loadLibrary() {
        val query = storage.libraryQueryJson()
        val recordings = storage.recordingsDir
        val box = dp(THUMB_WIDTH_DP) to dp(THUMB_HEIGHT_DP)
        worker.execute {
            // Hashes the ROM directory and the cores: seconds, so never on the UI thread.
            val result = try {
                Result.success(GameStatus.parseList(Native.library(query)))
            } catch (error: NativeException) {
                Result.failure(error)
            }
            result.onSuccess(Titles::update)
            val queue = UploadQueue(applicationContext)
            queue.resumeIfRepaired(recordings) // back from `gth receive pair --adb`, say
            val uploads = queue.summary(recordings)
            val pictures = screenshots(result.getOrNull().orEmpty(), box)
            runOnUiThread {
                if (!isDestroyed) {
                    val again = { showLibrary(result, uploads, pictures) }
                    redraw = again
                    again()
                }
            }
        }
    }

    override fun onPause() {
        ui.removeCallbacks(refreshUpdate)
        super.onPause()
    }

    /** Shows the update, and again every [UPDATE_POLL_MS]: it downloads and may fail here. */
    private fun loadUpdate() {
        ui.removeCallbacks(refreshUpdate)
        ui.postDelayed(refreshUpdate, UPDATE_POLL_MS)
        updates.execute {
            val state = UpdateState(storage.updateDir)
            val app = state.offer()
                ?.takeIf { it.versionCode > Installer.installedVersion(this) }
                ?.let { release ->
                    UpdateText.home(
                        release,
                        state.downloaded(release),
                        Installer.blocker(this, release),
                        state.failure(release),
                    )
                }
            val received = GamesState(storage.receivedFile)
            val games = received.notes().map { (id, note) ->
                val here = (note as? GamesState.Note.Getting)
                    ?.let { GameFetcher.progress(storage.external, it) } ?: 0
                Offered(id, UpdateText.game(Titles.of(id), note, here))
            }
            val offered = listOfNotNull(app?.let { Offered(null, it) }) + games
            val count = received.arrived()
            runOnUiThread { if (!isDestroyed) showUpdate(offered, count) }
        }
    }

    private fun showUpdate(offered: List<Offered>, count: Int) {
        if (arrived != null && arrived != count) loadLibrary() // a game can be played now
        arrived = count
        if (offered == updateShown) return // or a tap could land on a button being replaced
        updateShown = offered
        updateBox.removeAllViews()
        for ((gameId, shown) in offered) {
            shown.line?.let { updateBox.addView(text(it)) }
            shown.button?.let {
                updateBox.addView(
                    button(it) { if (gameId == null) installUpdate() else getGame(gameId) },
                )
            }
        }
    }

    /** The player wants a large game's files. A pass that is running sees it by itself. */
    private fun getGame(id: String) = updates.execute {
        GamesState(storage.receivedFile).allow(id)
        UpdateWorker.check(applicationContext)
    }

    /** The first time, Android has to be told to let the app install anything. */
    private fun installUpdate() {
        if (Installer.allowed(this)) {
            updates.execute { Installer.installNow(applicationContext) }
            return
        }
        AlertDialog.Builder(this)
            .setTitle("Allow updates")
            .setMessage(UpdateText.ALLOW)
            .setPositiveButton("Open the setting") { _, _ ->
                val uri = Uri.fromParts("package", packageName, null)
                startActivity(Intent(ACTION_MANAGE_UNKNOWN_APP_SOURCES, uri))
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    /**
     * The screenshots Play took ([Storage.screenshot]), by game id, each decoded no larger
     * than it needs to fill [box] (width to height, in pixels). Reads files: a worker's.
     */
    private fun screenshots(games: List<GameStatus>, box: Pair<Int, Int>): Map<String, Bitmap> =
        games.mapNotNull { game ->
            val file = storage.screenshot(game.id)
            if (!file.isFile) return@mapNotNull null
            val bounds = BitmapFactory.Options().also { it.inJustDecodeBounds = true }
            BitmapFactory.decodeFile(file.path, bounds)
            val options = BitmapFactory.Options()
            options.inSampleSize = sampleSize(bounds.outWidth, bounds.outHeight, box)
            BitmapFactory.decodeFile(file.path, options)?.let { game.id to it }
        }.toMap()

    private fun showLibrary(
        result: Result<List<GameStatus>>,
        uploads: UploadState.Summary,
        pictures: Map<String, Bitmap>,
    ) {
        val games = result.getOrElse { error ->
            return show(listOf(updateBox, text(error.message ?: "the game list didn't load")))
        }
        val views = mutableListOf<android.view.View>(updateBox)
        games.firstOrNull { it.id == settings.lastGame && it.ready }?.let { last ->
            val continueButton = button("Continue ${last.title}") { play(last) }
            continueButton.textSize = 24f
            continueButton.minHeight = 240
            views += continueButton
        }
        views += text(UploadText.counts(uploads))
        UploadText.blocked(uploads)?.let { views += text(it) }
        if (uploads.refused.isNotEmpty()) {
            val why = UploadText.refusedButton(uploads.refused.size)
            views += button(why) { showRefused(uploads.refused) }
        }
        val debuggable = (applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE) != 0
        val shown = Library.shown(games, debuggable)
        for (category in Library.categories(shown)) {
            val collapsed = settings.collapse.isCollapsed(category.name)
            val mark = if (collapsed) "▸" else "▾"
            views += button("$mark ${category.name} (${category.games.size})") {
                settings.collapse.toggle(category.name)
                redraw?.invoke()
            }.also { it.gravity = Gravity.START or Gravity.CENTER_VERTICAL }
            if (!collapsed) {
                for (game in category.games) views += gameRow(game, pictures[game.id])
            }
        }
        val pushes = Library.pushCommands(shown, storage.romDir.path, storage.systemDir.path)
        views += if (pushes.isEmpty()) {
            text("ROMs go in ${storage.romDir.path}/ (adb push; any file name)")
        } else {
            // Selectable, so the command can be copied to the Mac.
            text(
                "From the Mac, with the phone on USB (a ROM may have any name; " +
                    "the app finds it by its hash):\n\n" + pushes.joinToString("\n"),
            ).also { it.setTextIsSelectable(true) }
        }
        views += button("Settings") { startActivity(Intent(this, SettingsActivity::class.java)) }
        views += button("About and licences") {
            startActivity(Intent(this, AboutActivity::class.java))
        }
        show(views)
    }

    /** Each recording the server won't take, with its reason. */
    private fun showRefused(refused: List<UploadState.Problem>) {
        AlertDialog.Builder(this)
            .setTitle(UploadText.problemsTitle(onServer = false))
            .setMessage(UploadText.problems(refused))
            .setPositiveButton("OK", null)
            .show()
    }

    /** Starts [game], first asking for whatever a recording needs and doesn't have yet. */
    private fun play(game: GameStatus) {
        if (!settings.complete) {
            // Player and license are never defaulted: they go into every recording.
            startActivity(Intent(this, SettingsActivity::class.java))
            return
        }
        val rewind = settings.rewindSeconds(game.id)
        if (rewind == null) {
            // Asked once per game: how far a rewind goes decides which frames a recording
            // keeps.
            askRewindSeconds(game.id, current = null, confirm = "Play") { seconds ->
                settings.setRewindSeconds(game.id, seconds)
                play(game)
            }
            return
        }
        startActivity(PlayActivity.newIntent(this, game.id, rewind))
    }

    private fun show(views: List<android.view.View>) {
        list.removeAllViews()
        for (view in views) list.addView(view, MATCH_PARENT, WRAP_CONTENT)
    }

    /**
     * A game: its screenshot (a plain grey box until Play has taken one) and its name, or
     * what it lacks. Tapping a ready game plays it.
     */
    private fun gameRow(game: GameStatus, picture: Bitmap?): View {
        val row = LinearLayout(this)
        row.orientation = LinearLayout.HORIZONTAL
        row.gravity = Gravity.CENTER_VERTICAL
        row.setPadding(0, dp(4), 0, dp(4))
        val image = ImageView(this)
        image.scaleType = ImageView.ScaleType.FIT_CENTER
        image.setBackgroundColor(if (picture == null) Color.DKGRAY else Color.BLACK)
        picture?.let { image.setImageBitmap(it) }
        image.contentDescription = null // decorative: the label beside it names the game
        row.addView(image, LinearLayout.LayoutParams(dp(THUMB_WIDTH_DP), dp(THUMB_HEIGHT_DP)))
        val missing = game.missing()
        val label = text(
            when {
                missing != null -> "${game.title}: $missing"
                game.hasResume -> "${game.title} (resume)"
                else -> game.title
            },
        )
        label.setPadding(dp(12), 0, 0, 0)
        row.addView(label, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
        if (missing == null) {
            val ripple = TypedValue()
            theme.resolveAttribute(android.R.attr.selectableItemBackground, ripple, true)
            row.foreground = getDrawable(ripple.resourceId)
            row.setOnClickListener { play(game) }
        }
        return row
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    private fun text(content: String): TextView {
        val view = TextView(this)
        view.text = content
        view.textSize = 16f
        view.setPadding(0, 16, 0, 16)
        return view
    }

    private fun button(label: String, action: () -> Unit): Button {
        val view = Button(this)
        view.text = label
        view.setAllCaps(false)
        view.setOnClickListener { action() }
        return view
    }

    override fun onDestroy() {
        worker.shutdown()
        updates.shutdown()
        super.onDestroy()
    }

    companion object {
        private const val ASK_EVERY_MS = 10 * 60_000L

        /** A 4:3 box: tate and wide pictures fit inside it. */
        private const val THUMB_WIDTH_DP = 120
        private const val THUMB_HEIGHT_DP = 90

        private const val UPDATE_POLL_MS = 2_000L

        /**
         * The largest power of two that [BitmapFactory] can divide a [width] x [height]
         * picture by and still cover [box] in both directions (a picture smaller than the
         * box, or unreadable, gives 1).
         */
        private fun sampleSize(width: Int, height: Int, box: Pair<Int, Int>): Int {
            var sample = 1
            while (width / (sample * 2) >= box.first && height / (sample * 2) >= box.second) {
                sample *= 2
            }
            return sample
        }
    }
}
