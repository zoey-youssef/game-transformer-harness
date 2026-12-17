package io.github.zoeyyoussef.gth.update

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentSender
import android.content.pm.PackageInstaller
import android.os.Build
import androidx.core.content.IntentCompat
import io.github.zoeyyoussef.gth.Storage
import io.github.zoeyyoussef.gth.upload.UploadQueue
import java.util.concurrent.Executors

/** Android's answer to an install: it wants the player's yes, or it failed. */
class InstallReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val sha256 = intent.getStringExtra(EXTRA_SHA256) ?: return
        val state = UpdateState(Storage(context).updateDir)
        val status = intent.getIntExtra(
            PackageInstaller.EXTRA_STATUS,
            PackageInstaller.STATUS_FAILURE,
        )
        when (status) {
            PackageInstaller.STATUS_SUCCESS -> {}
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                val confirm = IntentCompat.getParcelableExtra(
                    intent,
                    Intent.EXTRA_INTENT,
                    Intent::class.java,
                )
                if (intent.getBooleanExtra(EXTRA_TAPPED, false) && confirm != null) {
                    context.startActivity(confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                } else {
                    state.setAsked(sha256) // Home's button asks, when the player is there
                }
            }
            // The player said no: the button is still there.
            PackageInstaller.STATUS_FAILURE_ABORTED -> {}
            else -> {
                val message = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE)
                state.setFailure(sha256, message ?: "Android's status $status")
            }
        }
        Installer.answered(intent.getIntExtra(PackageInstaller.EXTRA_SESSION_ID, -1))
    }

    companion object {
        private const val EXTRA_SHA256 = "io.github.zoeyyoussef.gth.SHA256"
        private const val EXTRA_TAPPED = "io.github.zoeyyoussef.gth.TAPPED"

        fun sender(context: Context, release: AppRelease, tapped: Boolean): IntentSender {
            val intent = Intent(context, InstallReceiver::class.java)
                .putExtra(EXTRA_SHA256, release.sha256)
                .putExtra(EXTRA_TAPPED, tapped)
            // Mutable: Android adds its answer. Explicit, so only this receiver gets it.
            val mutable = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                PendingIntent.FLAG_MUTABLE
            } else {
                0
            }
            return PendingIntent.getBroadcast(
                context, 0, intent, PendingIntent.FLAG_UPDATE_CURRENT or mutable,
            ).intentSender
        }
    }
}

/**
 * The first thing that runs in a new version: deletes the APK it came from and queues the
 * uploads again, as Home would. ([io.github.zoeyyoussef.gth.GthApp] has laid the new assets
 * and cores out by then.)
 */
class ReplacedReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        val done = goAsync()
        val app = context.applicationContext
        val worker = Executors.newSingleThreadExecutor()
        worker.execute {
            try {
                val storage = Storage(app)
                UpdateState(storage.updateDir).dropInstalled(Installer.installedVersion(app))
                UploadQueue(app).resumeAll(storage.recordingsDir)
            } finally {
                done.finish()
            }
        }
        worker.shutdown()
    }
}
