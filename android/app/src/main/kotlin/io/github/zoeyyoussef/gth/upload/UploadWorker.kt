package io.github.zoeyyoussef.gth.upload

import android.content.Context
import androidx.work.Worker
import androidx.work.WorkerParameters
import io.github.zoeyyoussef.gth.Storage
import java.io.File
import java.io.IOException

/**
 * Uploads one recording directory and waits for the Mac's verdict (docs/upload.md,
 * "Client"). The steps, each safe to repeat after a retry or a killed process:
 *
 * 1. Hash the five files; `key` = [Protocol.recordingKey] of those hashes.
 * 2. `GET` the status. `uploading`: `PUT` each of `missing_files` (in upload order), then
 *    `POST` the commit.
 * 3. `stored` or `verifying`: retry later (the verify takes as long as the replay).
 * 4. `verified`: delete the phone's copy. This is the only place a recording is deleted
 *    for being uploaded ([UploadState.markVerified]).
 * 5. `desynced`: keep the copy, record the detail for Home, succeed (no retry: only the
 *    user clears these, in Settings).
 * 6. `unverifiable`: keep the copy and record the reason for Home, as for `desynced`, but
 *    ask again when the app next starts ([UploadQueue.resumeAll]): the Mac tries these
 *    again each time its receiver starts (a ROM was added, the app's game list and the
 *    Mac's checkout agree again).
 *
 * A failed connection, a server error or a status this build doesn't know is a retry,
 * with WorkManager's exponential backoff. A refusal of the recording (4xx) is recorded as
 * `refused` and ends the work; a refusal of the phone (401, 403, 404) is recorded once for
 * Settings and retried. Two passes that overlap (a retry, "retry now") need nothing special:
 * the Mac answers the same PUT again with 200, also once committed, and a repeated commit
 * with the current status.
 */
class UploadWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val dir = File(inputData.getString(KEY_DIR) ?: return Result.failure())
        val state = UploadState(dir.parentFile ?: return Result.failure())
        if (state.finishVerified(dir)) return Result.success() // a killed pass's deletion
        if (!dir.isDirectory) return Result.success() // cleared in Settings
        val pairing = Pairing.load(Storage(applicationContext).pairingFile)
            ?: return Result.retry() // not paired yet: the recording waits
        val client = HttpsUploadClient(
            pairing,
            addresses = { state.candidates(Discovery(applicationContext).find(), pairing) },
            onReached = { address -> state.reached(address, System.currentTimeMillis()) },
        )
        val outcome = step(dir, client) { isStopped }
        // A stopped or replaced pass may still be running here (a Worker isn't
        // interrupted): it records nothing, the pass that replaced it does.
        if (isStopped) return Result.retry()
        val now = System.currentTimeMillis()
        return when (outcome) {
            is Outcome.Done -> {
                val report = outcome.report
                if (report.status == RecordingStatus.VERIFIED) {
                    state.markVerified(dir, now)
                } else {
                    state.record(dir, report.status.wire, report.detail, now)
                }
                Result.success()
            }
            is Outcome.Wait -> {
                outcome.report?.let { state.record(dir, it.status.wire, it.detail, now) }
                Result.retry()
            }
            is Outcome.Refused -> {
                state.record(dir, UploadState.REFUSED, outcome.reason, now)
                Result.failure()
            }
            is Outcome.Blocked -> {
                state.blocked(outcome.reason, pairing.id, now)
                Result.retry()
            }
        }
    }

    /** What one pass over a recording decided. */
    sealed interface Outcome {
        /** A final status: [report] says which. */
        data class Done(val report: StatusReport) : Outcome

        /**
         * Not final yet ([report] says where it is), or the Mac is unreachable or answered
         * something this build doesn't know ([report] null): try again later.
         */
        data class Wait(val report: StatusReport?) : Outcome

        /** The Mac refused the recording for good, or the phone can't send it. */
        data class Refused(val reason: String) : Outcome

        /**
         * The Mac refused this phone, not the recording (unauthorized, a peer off the LAN, no
         * such API): nothing is recorded for the recording, the pass is retried, and
         * Home and Settings show [reason] until a request is accepted or the phone is paired
         * again ([UploadQueue.resumeIfRepaired]).
         */
        data class Blocked(val reason: String) : Outcome
    }

    companion object {
        const val KEY_DIR = "dir"

        /**
         * The Mac's refusals that are about this phone or the connection, not the recording:
         * a rotated token (re-paired), a peer off the LAN, a receiver without this API. They
         * end the pass for every recording alike, and are retried.
         */
        private val PASS_LEVEL = setOf(401, 403, 404)

        /**
         * One pass of the steps above for the recording in [dir], over [client]. Pure of
         * Android, so it is tested on the JVM (`UploadStepTest`). Never deletes: the caller
         * does, on `Done(VERIFIED)`. [stopped] is asked before every request: a stopped or
         * replaced pass ends as [Outcome.Wait] without another request.
         */
        fun step(dir: File, client: UploadClient, stopped: () -> Boolean = { false }): Outcome {
            val files = Protocol.recordingFiles(dir)
                ?: return Outcome.Refused("${dir.name} is incomplete")
            if (!Protocol.isDirName(dir.name)) {
                return Outcome.Refused("${dir.name} isn't a name the Mac accepts")
            }
            return try {
                val hashes = files.mapValues { (_, file) -> Protocol.sha256(file) }
                val key = Protocol.recordingKey(hashes)
                if (stopped()) return Outcome.Wait(null)
                var report = client.status(key) ?: return Outcome.Wait(null)
                if (report.status == RecordingStatus.UPLOADING) {
                    val unknown = report.missingFiles - Protocol.FILE_NAMES.toSet()
                    if (unknown.isNotEmpty()) {
                        return Outcome.Refused("the Mac asked for unknown files: $unknown")
                    }
                    for (name in Protocol.FILE_NAMES) {
                        if (name !in report.missingFiles) continue
                        if (stopped()) return Outcome.Wait(null)
                        // Safe if another pass committed meanwhile: the same content again is
                        // a 200, and the commit below then answers the current status.
                        client.putFile(key, name, files.getValue(name), hashes.getValue(name))
                    }
                    if (stopped()) return Outcome.Wait(null)
                    report = client.commit(key, Protocol.manifestJson(dir.name, hashes))
                        ?: return Outcome.Wait(null)
                }
                outcomeOf(report)
            } catch (refused: UploadRefused) {
                val reason = "${refused.code} (${refused.httpStatus}): ${refused.message}"
                if (refused.httpStatus in PASS_LEVEL) Outcome.Blocked(reason)
                else Outcome.Refused(reason)
            } catch (_: IOException) {
                Outcome.Wait(null)
            }
        }

        private fun outcomeOf(report: StatusReport): Outcome =
            if (report.status.final) Outcome.Done(report) else Outcome.Wait(report)
    }
}
