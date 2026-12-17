package io.github.zoeyyoussef.gth.update

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkInfo
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import io.github.zoeyyoussef.gth.GameStatus
import io.github.zoeyyoussef.gth.GthApp
import io.github.zoeyyoussef.gth.Native
import io.github.zoeyyoussef.gth.NativeException
import io.github.zoeyyoussef.gth.Storage
import io.github.zoeyyoussef.gth.upload.Pairing
import io.github.zoeyyoussef.gth.upload.UploadRefused
import io.github.zoeyyoussef.gth.upload.UploadState
import io.github.zoeyyoussef.gth.upload.UploadWorker
import java.io.IOException
import java.util.concurrent.TimeUnit

/**
 * Asks the receiver for the app's newest release, downloads it and, when nothing is in the
 * way, installs it ([Installer]); when the app is the newest, gets the files its games lack
 * ([GameFetcher]): docs/android.md, "Updates" and "Games from the receiver". Queued by
 * [check]. A failure here never touches the uploads: they have their own work and their own
 * record.
 */
class UpdateWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    // A stopped pass may still be running when the next one starts (a Worker isn't
    // interrupted), and both would append to the same file.
    override fun doWork(): Result = synchronized(LOCK) {
        val context = applicationContext
        val storage = Storage(context)
        val pairing = Pairing.load(storage.pairingFile) ?: return Result.success()
        val uploads = UploadState(storage.recordingsDir)
        val state = UpdateState(storage.updateDir)
        val client = UploadWorker.client(context, pairing, uploads)
        val fetched = fetch(
            client,
            state,
            uploads,
            installed = Installer.installedVersion(context),
            freeBytes = { storage.filesDirFreeBytes() },
        ) { isStopped }
        val done = when {
            fetched == Fetched.READY -> {
                Installer.installInBackground(context)
                fetched
            }
            // The games offered are the newest release's: an older app updates first.
            fetched == Fetched.NOTHING && state.offer() == null -> games(client, storage)
            else -> fetched
        }
        // A receiver that is off is asked again when Home next opens, so don't go on for hours.
        return if (done == Fetched.AGAIN && runAttemptCount < TRIES) Result.retry()
        else Result.success()
    }

    private fun games(client: OfferClient, storage: Storage): Fetched {
        val games = try {
            GameStatus.parseList(Native.library(storage.libraryQueryJson()))
        } catch (_: NativeException) {
            return Fetched.NOTHING // Home says why
        }
        return GameFetcher(
            client,
            GamesState(storage.receivedFile),
            storage.external,
            freeBytes = { storage.external.usableSpace },
            gameOpen = { GthApp.gameOpen },
        ) { isStopped }.run(games)
    }

    enum class Fetched {
        /** What was to be had is here, whole and checked. */
        READY,

        /** Nothing new, or nothing that can be fetched now. */
        NOTHING,

        /** The connection failed: try again soon, going on where the download stopped. */
        AGAIN,
    }

    companion object {
        private val LOCK = Any()
        private const val WORK = "update"
        private const val TRIES = 5

        /**
         * Queues a pass, off the UI thread: when Home opens and when the last recording is
         * safe on the Mac. Unmetered only, as the uploads. One that waits to try again starts
         * afresh; one that is running is left alone.
         */
        fun check(context: Context) {
            val work = WorkManager.getInstance(context)
            val running = work.getWorkInfosForUniqueWork(WORK).get()
                .any { it.state == WorkInfo.State.RUNNING }
            if (running) return
            val request = OneTimeWorkRequestBuilder<UpdateWorker>()
                .setConstraints(
                    Constraints.Builder().setRequiredNetworkType(NetworkType.UNMETERED).build(),
                )
                .setBackoffCriteria(BackoffPolicy.LINEAR, 30, TimeUnit.SECONDS)
                .build()
            work.enqueueUniqueWork(WORK, ExistingWorkPolicy.REPLACE, request)
        }

        /**
         * Brings [state] up to date with what [client] offers: the newest release, if it is
         * newer than the [installed] version code, whole in [UpdateState.apk]. Keeps in
         * [uploads] where else the receiver can be found. Pure of Android (`UpdateFetchTest`).
         */
        fun fetch(
            client: OfferClient,
            state: UpdateState,
            uploads: UploadState,
            installed: Long,
            freeBytes: () -> Long,
            stopped: () -> Boolean,
        ): Fetched {
            try {
                val offer = client.app()
                uploads.setAlsoAt(offer.alsoAt)
                val release = offer.release?.takeIf { it.versionCode > installed }
                state.setOffer(release)
                if (release == null) return Fetched.NOTHING
                if (state.isDownloaded(release)) return Fetched.READY
                val needed = UpdateGate.downloadBytes(release.size) - state.downloaded(release)
                if (freeBytes() < needed) return Fetched.NOTHING // Home says how much
                val whole = client.download(
                    OfferClient.appPath(release),
                    release.sha256,
                    release.size,
                    state.part(release),
                    stopped,
                )
                if (!whole) return Fetched.AGAIN
                state.finish(release)
                return Fetched.READY
            } catch (_: UploadRefused) {
                // A receiver from before updates (404), or one that refuses this phone: the
                // uploads say so, and a kept offer stays for when it answers again.
                return Fetched.NOTHING
            } catch (_: IOException) {
                return Fetched.AGAIN
            }
        }
    }
}
