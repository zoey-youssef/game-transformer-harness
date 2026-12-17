package io.github.zoeyyoussef.gth.upload

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkInfo
import androidx.work.WorkManager
import androidx.work.workDataOf
import io.github.zoeyyoussef.gth.Storage
import java.io.File
import java.util.concurrent.TimeUnit

/**
 * The queue of recordings waiting for the Mac (docs/android.md, "Upload"). The recordings
 * directory is the queue's truth: a recording is queued exactly while its directory
 * exists there, so nothing is lost if WorkManager's own state is cleared. [enqueue] only
 * makes sure a worker will look at it.
 */
class UploadQueue(private val context: Context) {
    /**
     * Called for every `RecordingFinished` and every `Rewound` clip. Safe to call twice for
     * the same recording: the work is unique by directory name. With [now] (Settings' "retry
     * now"), a recording's waiting work is replaced, which restarts its backoff.
     */
    fun enqueue(recordingDir: File, now: Boolean = false) {
        val request = OneTimeWorkRequestBuilder<UploadWorker>()
            .setInputData(workDataOf(UploadWorker.KEY_DIR to recordingDir.path))
            // Unmetered only: start states are megabytes, and the Mac is on the home Wi-Fi.
            .setConstraints(
                Constraints.Builder().setRequiredNetworkType(NetworkType.UNMETERED).build(),
            )
            // A sleeping Mac just delays the queue.
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        val policy = if (now) ExistingWorkPolicy.REPLACE else ExistingWorkPolicy.KEEP
        WorkManager.getInstance(context)
            .enqueueUniqueWork(workName(recordingDir), policy, request)
    }

    /**
     * When the app opens, off the UI thread: finishes what a killed pass left and enqueues every
     * recording that still needs a pass ([UploadState.reconcile]): the process may have
     * died between `RecordingFinished` and [enqueue], a recording safe on the Mac may be
     * verified by now, and a refused one is sent again.
     */
    fun resumeAll(recordingsDir: File) {
        if (resumeIfRepaired(recordingsDir)) return
        for (dir in UploadState(recordingsDir).reconcile()) enqueue(dir)
    }

    /**
     * When Home shows, off the UI thread: if the Mac refused this phone and it has been
     * paired again since (`gth receive pair --adb` writes the pairing without telling the
     * app), lifts the refusal and restarts the waiting work now rather than after its
     * backoff (up to hours). True if it did.
     */
    fun resumeIfRepaired(recordingsDir: File): Boolean {
        val state = UploadState(recordingsDir)
        val pairing = Pairing.load(Storage(context).pairingFile) ?: return false
        if (!state.unblockIfRepaired(pairing.id)) return false
        restart(state.reconcile())
        return true
    }

    /**
     * Settings' "retry now": as [resumeAll], restarting each recording's backoff. A pass that is
     * running is left alone: replacing it would leave it running beside its replacement (a
     * `Worker` isn't interrupted). Off the UI thread.
     */
    fun retryAll(recordingsDir: File) {
        val state = UploadState(recordingsDir)
        Pairing.load(Storage(context).pairingFile)?.let { state.unblockIfRepaired(it.id) }
        restart(state.reconcile())
    }

    /** Enqueues [dirs] afresh (no backoff), leaving the ones whose pass is running alone. */
    private fun restart(dirs: List<File>) {
        val work = WorkManager.getInstance(context)
        for (dir in dirs) {
            val running = work.getWorkInfosForUniqueWork(workName(dir)).get()
                .any { it.state == WorkInfo.State.RUNNING }
            if (!running) enqueue(dir, now = true)
        }
    }

    /**
     * Deletes the recordings among [names] (the ones the confirmation showed) whose last
     * status is still one of [statuses], after cancelling their work. Off the UI thread.
     * Returns how many.
     */
    fun clear(recordingsDir: File, statuses: Set<String>, names: Set<String>): Int {
        require(UploadState.UNVERIFIED.plus(UploadState.REFUSED).containsAll(statuses)) {
            "only refused and unverified recordings are cleared: $statuses"
        }
        val state = UploadState(recordingsDir)
        val dirs = state.withStatus(statuses).filter { it.name in names }
        val work = WorkManager.getInstance(context)
        for (dir in dirs) {
            work.cancelUniqueWork(workName(dir)).result.get()
            state.delete(dir)
        }
        return dirs.size
    }

    /** Home's and Settings' counts. Reads a few small files per recording. */
    fun summary(recordingsDir: File): UploadState.Summary = UploadState(recordingsDir).summary()

    private fun workName(recordingDir: File) = "upload:${recordingDir.name}"
}
