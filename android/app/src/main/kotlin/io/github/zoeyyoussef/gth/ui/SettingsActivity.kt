package io.github.zoeyyoussef.gth.ui

import android.app.Activity
import android.app.AlertDialog
import android.os.Bundle
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import io.github.zoeyyoussef.gth.Native
import io.github.zoeyyoussef.gth.RewindLength
import io.github.zoeyyoussef.gth.Settings
import io.github.zoeyyoussef.gth.Storage
import io.github.zoeyyoussef.gth.Titles
import io.github.zoeyyoussef.gth.upload.Address
import io.github.zoeyyoussef.gth.upload.Pairing
import io.github.zoeyyoussef.gth.upload.UploadQueue
import io.github.zoeyyoussef.gth.upload.UploadState
import io.github.zoeyyoussef.gth.upload.UploadText
import java.util.concurrent.Executors

/**
 * Settings (docs/android.md, "Settings"): who records and under which license (both
 * required before the first game), how the picture is scaled, each game's rewind length and
 * "start over", and, read-only, the fixed recording constants and whether the phone is
 * paired with the Mac; then the uploads: retry now, and clearing the recordings the Mac
 * refused or didn't verify.
 */
class SettingsActivity : Activity() {
    private lateinit var settings: Settings
    private lateinit var storage: Storage
    private lateinit var perGame: LinearLayout
    private lateinit var uploads: LinearLayout

    /** Reads and deletes recordings: never on the UI thread. */
    private val worker = Executors.newSingleThreadExecutor()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        settings = Settings(this)
        storage = Storage(this)
        perGame = LinearLayout(this)
        perGame.orientation = LinearLayout.VERTICAL
        uploads = LinearLayout(this)
        uploads.orientation = LinearLayout.VERTICAL
        val column = LinearLayout(this)
        column.orientation = LinearLayout.VERTICAL
        column.setPadding(32, 96, 32, 32)

        val player = field("Player (goes into every recording)", settings.player)
        val license = field("License of your recordings (SPDX, e.g. CC-BY-4.0)", settings.license)
        val integer = CheckBox(this)
        integer.text = "Whole-number scaling (sharper, smaller) instead of full width"
        integer.isChecked = settings.scale == Settings.SCALE_INTEGER

        column.addView(label("Player"))
        column.addView(player, MATCH_PARENT, WRAP_CONTENT)
        column.addView(label("License"))
        column.addView(license, MATCH_PARENT, WRAP_CONTENT)
        column.addView(integer)
        column.addView(
            label(
                "A desync check every ${Native.checksEvery()} frames; a new recording " +
                    "every ${Native.splitSeconds() / 60} minutes. Both are fixed.",
            ),
        )
        val pairing = Pairing.load(storage.pairingFile)
        column.addView(
            label(
                if (pairing == null) {
                    "Not paired with a Mac. With the phone on USB, run on the Mac: " +
                        "gth receive pair --adb"
                } else {
                    "Paired with ${pairing.name} (${pairing.host}:${pairing.port})"
                },
            ),
        )
        if (pairing != null) {
            column.addView(addressButton(UploadState(storage.recordingsDir), pairing))
        }
        column.addView(label("Per game (changes here are kept at once)"))
        column.addView(perGame, MATCH_PARENT, WRAP_CONTENT)
        showPerGame()
        column.addView(label("Uploads"))
        column.addView(uploads, MATCH_PARENT, WRAP_CONTENT)
        showUploads()

        val save = Button(this)
        save.text = "Save"
        save.setOnClickListener {
            settings.player = player.text.toString()
            settings.license = license.text.toString()
            settings.scale =
                if (integer.isChecked) Settings.SCALE_INTEGER else Settings.SCALE_FULL_WIDTH
            finish()
        }
        column.addView(save)

        val scroll = ScrollView(this)
        scroll.addView(column, MATCH_PARENT, WRAP_CONTENT)
        setContentView(scroll)
    }

    /**
     * The receiver's address, to set by hand when it moved to where nothing finds it. It
     * changes only where the phone looks: the pairing's certificate still decides who it is.
     */
    private fun addressButton(state: UploadState, pairing: Pairing): Button {
        lateinit var view: Button
        view = button(UploadText.addressButton(state.manualAddress())) {
            val typed = field("host or host:port", state.manualAddress()?.toString().orEmpty())
            val dialog = AlertDialog.Builder(this)
                .setTitle("Receiver's address")
                .setMessage(UploadText.ADDRESS_HELP)
                .setView(typed)
                .setPositiveButton("Save", null) // set below: a bad address keeps it open
                .setNeutralButton("Find it automatically") { _, _ -> save(state, null, view) }
                .setNegativeButton("Cancel", null)
                .show()
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                val address = Address.parse(typed.text.toString(), pairing.port)
                if (address == null) {
                    typed.error = "Not an address: host or host:port"
                } else {
                    save(state, address, view)
                    dialog.dismiss()
                }
            }
        }
        return view
    }

    /** Keeps the [address] and tries the waiting uploads there at once. */
    private fun save(state: UploadState, address: Address?, shown: Button) {
        val recordings = storage.recordingsDir
        worker.execute {
            state.setManualAddress(address)
            UploadQueue(applicationContext).retryAll(recordings)
            runOnUiThread {
                if (!isDestroyed) {
                    shown.text = UploadText.addressButton(address)
                    showUploads()
                }
            }
        }
    }

    /**
     * Each played game's rewind length, to change, and each game with a resume state, to
     * start over. Rebuilt after every change.
     */
    private fun showPerGame() {
        perGame.removeAllViews()
        val rewinds = settings.rewindChoices()
        val resumable = storage.gamesWithResume()
        if (rewinds.isEmpty() && resumable.isEmpty()) {
            perGame.addView(
                label("Nothing yet: a game's rewind length is asked on its first play."),
            )
        }
        for ((gameId, seconds) in rewinds) {
            perGame.addView(
                button("${Titles.of(gameId)}: rewind ${RewindLength.describe(seconds)}") {
                    askRewindSeconds(gameId, seconds, confirm = "Save") { chosen ->
                        settings.setRewindSeconds(gameId, chosen)
                        showPerGame()
                    }
                },
            )
        }
        for (gameId in resumable) {
            perGame.addView(button("Start ${Titles.of(gameId)} over") { confirmStartOver(gameId) })
        }
    }

    /**
     * The upload queue: the counts, when the Mac last answered, "retry now", and a button
     * for the recordings it refused and one for those it has but didn't verify, if any: why,
     * and deleting them from the phone. Rebuilt after every change.
     */
    private fun showUploads() {
        val recordings = storage.recordingsDir
        worker.execute {
            val summary = UploadQueue(applicationContext).summary(recordings)
            runOnUiThread { if (!isDestroyed) showUploads(summary) }
        }
    }

    private fun showUploads(summary: UploadState.Summary) {
        uploads.removeAllViews()
        uploads.addView(label(UploadText.counts(summary)))
        val now = System.currentTimeMillis()
        uploads.addView(label(UploadText.lastContact(summary.lastContactMs, now)))
        UploadText.blocked(summary)?.let { uploads.addView(label(it)) }
        val recordings = storage.recordingsDir
        uploads.addView(
            button("Retry uploads now") {
                worker.execute {
                    UploadQueue(applicationContext).retryAll(recordings)
                    runOnUiThread { if (!isDestroyed) showUploads() }
                }
            },
        )
        val refused = summary.refused
        if (refused.isNotEmpty()) {
            val title = UploadText.refusedButton(refused.size)
            uploads.addView(button(title) { explain(refused, onMac = false) })
        }
        val unverified = summary.unverified
        if (unverified.isNotEmpty()) {
            val title = UploadText.unverifiedButton(unverified.size)
            uploads.addView(button(title) { explain(unverified, onMac = true) })
        }
    }

    /** Why each of [recordings] is refused, or ([onMac]) not verified, and deleting them. */
    private fun explain(recordings: List<UploadState.Problem>, onMac: Boolean) {
        AlertDialog.Builder(this)
            .setTitle(if (onMac) "Safe on the Mac, not verified" else "Refused by the Mac")
            .setMessage(UploadText.problems(recordings))
            .setPositiveButton("OK", null)
            .setNeutralButton("Delete from the phone…") { _, _ ->
                confirmClear(recordings.map { it.name }.toSet(), onMac)
            }
            .show()
    }

    /** Deletes the phone's copies of the recordings [names], after asking. */
    private fun confirmClear(names: Set<String>, onMac: Boolean) {
        val statuses = if (onMac) UploadState.UNVERIFIED else setOf(UploadState.REFUSED)
        AlertDialog.Builder(this)
            .setTitle(UploadText.clearTitle(names.size))
            .setMessage(UploadText.clearWarning(onMac))
            .setPositiveButton("Delete") { _, _ ->
                val recordings = storage.recordingsDir
                worker.execute {
                    UploadQueue(applicationContext).clear(recordings, statuses, names)
                    runOnUiThread { if (!isDestroyed) showUploads() }
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    override fun onDestroy() {
        worker.shutdown()
        super.onDestroy()
    }

    /** Deletes [gameId]'s resume state, after asking: the player's place is lost. */
    private fun confirmStartOver(gameId: String) {
        // The game isn't open here: Settings is never shown over a game.
        StartOver.confirm(this, gameId) { showPerGame() }
    }

    private fun button(text: String, action: () -> Unit): Button {
        val view = Button(this)
        view.text = text
        view.setAllCaps(false)
        view.setOnClickListener { action() }
        return view
    }

    private fun field(hint: String, value: String): EditText {
        val view = EditText(this)
        view.hint = hint
        view.setText(value)
        view.setSingleLine()
        return view
    }

    private fun label(content: String): TextView {
        val view = TextView(this)
        view.text = content
        view.setPadding(0, 24, 0, 8)
        return view
    }
}
