package io.github.zoeyyoussef.gth.upload

import android.content.Context
import androidx.work.Worker
import androidx.work.WorkerParameters
import io.github.zoeyyoussef.gth.Storage
import io.github.zoeyyoussef.gth.update.UpdateWorker
import java.io.File
import java.io.IOException

/**
 * Uploads one recording directory until it is safe on the Mac (docs/upload.md, "Client"); the
 * Mac checks it in its own time. The steps, each safe to repeat after a retry or a killed process:
 *
 * 1. Hash the five files; `key` = [Protocol.recordingKey] of those hashes.
 * 2. `GET` the status. `uploading`: `PUT` each of `missing_files` (in upload order), then
 *    `POST` the commit.
 * 3. `verified`: delete the phone's copy. This is the only place a recording is deleted
 *    for being uploaded ([UploadState.markVerified]).
 * 4. Any other status from `stored` on: the recording is safe. Keep the copy, record the
 *    status and succeed. The Mac is asked again when the app next opens
 *    ([UploadQueue.resumeAll]), which is when a copy verified meanwhile goes.
 *
 * A failed connection, a server error or a status this build doesn't know is a retry,
 * with WorkManager's exponential backoff. A refusal of the recording (4xx) is recorded as
 * `refused` and ends the work until the app next opens; a refusal of the phone (401, 403, 404)
 * is recorded once for Settings and retried. Two passes that overlap (a retry, "retry now") need
 * nothing special: the Mac answers the same PUT again with 200, also once committed, and a
 * repeated commit with the current status.
 */
class UploadWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val dir = File(inputData.getString(KEY_DIR) ?: return Result.failure())
        val state = UploadState(dir.parentFile ?: return Result.failure())
        if (state.finishVerified(dir)) return Result.success() // a killed pass's deletion
        if (!dir.isDirectory) return Result.success() // cleared in Settings
        val pairing = Pairing.load(Storage(applicationContext).pairingFile)
            ?: return Result.retry() // not paired yet: the recording waits
        val outcome = step(dir, client(applicationContext, pairing, state)) { isStopped }
        // A stopped or replaced pass may still be running here (a Worker isn't
        // interrupted): it records nothing, the pass that replaced it does.
        if (isStopped) return Result.retry()
        val now = System.currentTimeMillis()
        return when (outcome) {
            is Outcome.Done -> {
                val report = outcome.report
                val before = state.read(dir.name)?.status?.let { RecordingStatus.fromWire(it) }
                if (report.status == RecordingStatus.VERIFIED) {
                    state.markVerified(dir, now)
                } else {
                    state.record(dir, report.status.wire, report.detail, now)
                }
                // An update waits for the recordings to be safe: this was the last.
                if (before?.safe != true && state.summary().waiting == 0) {
                    UpdateWorker.check(applicationContext)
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
        /** Safe on the Mac ([RecordingStatus.safe]): [report] says how far its check is. */
        data class Done(val report: StatusReport) : Outcome

        /**
         * Not all there yet ([report] says so), or the Mac is unreachable or answered
         * something this build doesn't know ([report] null): try again later.
         */
        data class Wait(val report: StatusReport?) : Outcome

        /** The Mac refused the recording, or the phone can't send it. */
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

        /** A client for one pass, looking for the receiver wherever it may be. */
        fun client(context: Context, pairing: Pairing, state: UploadState) = HttpsUploadClient(
            pairing,
            addresses = { state.candidates(Discovery(context).find(), pairing) },
            onReached = { address -> state.reached(address, System.currentTimeMillis()) },
        )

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
                return Outcome.Refused("${dir.name} isn't a name the server accepts")
            }
            return try {
                val hashes = files.mapValues { (_, file) -> Protocol.sha256(file) }
                val key = Protocol.recordingKey(hashes)
                if (stopped()) return Outcome.Wait(null)
                var report = client.status(key) ?: return Outcome.Wait(null)
                if (report.status == RecordingStatus.UPLOADING) {
                    val unknown = report.missingFiles - Protocol.FILE_NAMES.toSet()
                    if (unknown.isNotEmpty()) {
                        return Outcome.Refused("the server asked for unknown files: $unknown")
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
            if (report.status.safe) Outcome.Done(report) else Outcome.Wait(report)
    }
}
