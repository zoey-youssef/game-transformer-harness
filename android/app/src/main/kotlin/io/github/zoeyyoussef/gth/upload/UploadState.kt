package io.github.zoeyyoussef.gth.upload

import java.io.File
import java.io.IOException
import org.json.JSONException
import org.json.JSONObject

/**
 * What the phone knows about its uploads, kept on disk beside the recordings
 * (docs/android.md, "Upload"), never in WorkManager's output data, which is pruned:
 *
 * ```
 * recordings/
 *   <name>.gthrec/            a recording; it is queued exactly while it is here and complete
 *   <name>.gthrec.upload      the status the worker last saw for it: {"status", "detail", "time"}
 *   uploads.json              {"verified", "last_contact", "last_host", "last_port",
 *                              "blocked", "blocked_time", "blocked_pairing"}
 * ```
 *
 * `status` is a wire status (docs/upload.md, "Statuses") or [REFUSED]. A recording with no
 * status file hasn't reached the Mac yet. Pure Kotlin (tested on the JVM, `UploadStateTest`).
 * Workers for different recordings run at once, so every read-modify-write of
 * `uploads.json` holds [LOCK]; a status file is written by its recording's worker only (the
 * work is unique per recording), always whole (written aside, then renamed).
 *
 * Nothing is fsynced: a power cut can lose the last writes (a status is asked of the Mac
 * again; the verified count can fall behind) and leave a `*.tmp` beside them, which the next
 * write of the same file replaces.
 */
class UploadState(private val recordingsDir: File) {
    /** A recording's last known status. [detail] is the desync, the reason or the refusal. */
    data class Entry(val status: String, val detail: String?, val timeMs: Long)

    /** A recording the Mac didn't verify, for Home's list and Settings' clearing. */
    data class Problem(val name: String, val status: String, val detail: String?)

    /** Home's counts. [verified] counts every recording verified (and deleted) so far. */
    data class Summary(
        val queued: Int,
        val uploaded: Int,
        val verified: Int,
        val desynced: Int,
        val unverifiable: Int,
        val refused: Int,
        val problems: List<Problem>,
        /** When the Mac last accepted a request (a 2xx), or null if it never did. */
        val lastContactMs: Long?,
        /**
         * Why the Mac refused this phone (a 401, 403 or 404) since it last accepted a
         * request, or null: every upload waits until that changes (re-pairing, the LAN).
         * Null too when no recording waits for a pass any more: nothing is held up.
         */
        val blocked: String?,
    )

    /** The complete recordings on the phone (meta.toml written), by name. */
    fun recordings(): List<File> =
        recordingsDir.listFiles { file -> file.isDirectory && file.name.endsWith(SUFFIX) }
            .orEmpty()
            .filter { Protocol.recordingFiles(it) != null }
            .sortedBy { it.name }

    fun read(name: String): Entry? {
        val file = statusFile(name)
        if (!file.isFile) return null
        return try {
            val json = JSONObject(file.readText())
            Entry(
                json.getString("status"),
                if (json.isNull("detail")) null else json.optString("detail"),
                json.optLong("time"),
            )
        } catch (_: JSONException) {
            null // damaged: as if never seen, so the worker asks the Mac again
        } catch (_: IOException) {
            null
        }
    }

    /**
     * Records [status] for the recording in [dir], unless the recording is gone (cleared in
     * Settings while its worker ran): no status file outlives its recording, except a
     * [verified][markVerified] one for an instant.
     */
    fun record(dir: File, status: String, detail: String?, nowMs: Long) {
        if (!dir.isDirectory) return
        val json = JSONObject().put("status", status).put("time", nowMs)
        if (detail != null) json.put("detail", detail)
        writeWhole(statusFile(dir.name), json.toString())
    }

    /**
     * The Mac verified [dir]: deletes the phone's copy, the only place a recording is
     * deleted for being uploaded, and counts it once. A pass killed half-way leaves the
     * `verified` status file, and [finishVerified] (the next pass, or [reconcile]) completes
     * it, so the count is exact.
     */
    fun markVerified(dir: File, nowMs: Long) {
        // Already deleted (and counted) by another pass for the same recording.
        if (!dir.isDirectory) return
        writeWhole(
            statusFile(dir.name),
            JSONObject().put("status", RecordingStatus.VERIFIED.wire).put("time", nowMs).toString(),
        )
        finishVerified(dir)
    }

    /**
     * Completes [markVerified] for [dir] if its status file says `verified`. True when it
     * did (the recording is then gone, or its deletion is left for the next try).
     */
    fun finishVerified(dir: File): Boolean {
        if (read(dir.name)?.status != RecordingStatus.VERIFIED.wire) return false
        if (dir.exists() && !dir.deleteRecursively()) return true // tried again next time
        synchronized(LOCK) {
            val status = statusFile(dir.name)
            // The status file's removal is what counts the recording: only once.
            if (status.isFile && status.delete()) {
                updateLedger { it.put("verified", it.optInt("verified") + 1) }
            }
        }
        return true
    }

    /**
     * The Mac accepted a request at [address]: Settings shows when, it is tried first next
     * time, and any [blocked] refusal is over.
     */
    fun reached(address: Address, nowMs: Long) {
        updateLedger {
            it.put("last_contact", nowMs)
                .put("last_host", address.host)
                .put("last_port", address.port)
            clearBlocked(it)
        }
    }

    /**
     * The Mac refused this phone ([UploadWorker.Outcome.Blocked]) under the pairing
     * [pairingId] ([Pairing.id]): Home and Settings say why.
     */
    fun blocked(reason: String, pairingId: String, nowMs: Long) {
        updateLedger {
            it.put("blocked", reason).put("blocked_time", nowMs).put("blocked_pairing", pairingId)
        }
    }

    /**
     * Lifts a refusal recorded under another pairing than [pairingId] (the phone was paired
     * again since): true if it did, so the caller restarts the waiting work at once rather
     * than after its backoff.
     */
    fun unblockIfRepaired(pairingId: String?): Boolean {
        if (pairingId == null || !readLedger().has("blocked")) return false // no write
        var lifted = false
        updateLedger {
            if (it.has("blocked") && it.optString("blocked_pairing", "") != pairingId) {
                clearBlocked(it)
                lifted = true
            }
        }
        return lifted
    }

    private fun clearBlocked(ledger: JSONObject) {
        ledger.remove("blocked")
        ledger.remove("blocked_time")
        ledger.remove("blocked_pairing")
    }

    /** The address the Mac last answered at, or null. */
    fun lastAddress(): Address? {
        val ledger = readLedger()
        val host = ledger.optString("last_host", "")
        val port = ledger.optInt("last_port", 0)
        return if (host.isEmpty() || port <= 0) null else Address(host, port)
    }

    fun summary(): Summary {
        var queued = 0
        var uploaded = 0
        var desynced = 0
        var unverifiable = 0
        var refused = 0
        val problems = mutableListOf<Problem>()
        for (dir in recordings()) {
            val entry = read(dir.name)
            when (entry?.status) {
                RecordingStatus.STORED.wire, RecordingStatus.VERIFYING.wire -> uploaded++
                RecordingStatus.VERIFIED.wire -> {} // being deleted: counted as verified next
                RecordingStatus.DESYNCED.wire -> desynced++
                RecordingStatus.UNVERIFIABLE.wire -> unverifiable++
                REFUSED -> refused++
                else -> queued++ // never seen, uploading, or a status this build doesn't know
            }
            if (entry != null && entry.status in PROBLEMS) {
                problems += Problem(dir.name, entry.status, entry.detail)
            }
        }
        val ledger = readLedger()
        return Summary(
            queued = queued,
            uploaded = uploaded,
            verified = ledger.optInt("verified"),
            desynced = desynced,
            unverifiable = unverifiable,
            refused = refused,
            problems = problems,
            lastContactMs = ledger.optLong("last_contact").takeIf { ledger.has("last_contact") },
            blocked = ledger.optString("blocked", "").ifEmpty { null }
                .takeIf { queued + uploaded + unverifiable > 0 },
        )
    }

    /**
     * At app start: finishes deletions a killed pass left, drops status files whose
     * recording is gone, and returns the recordings that need a pass: every complete one
     * without a final status, and the `unverifiable` ones (the Mac tries those again each
     * time its receiver starts). With [includeRefused] (Settings' "retry now"), the refused
     * ones too.
     */
    fun reconcile(includeRefused: Boolean = false): List<File> {
        for (file in recordingsDir.listFiles().orEmpty()) {
            if (!file.name.endsWith(STATUS_SUFFIX)) continue
            val dir = File(recordingsDir, file.name.removeSuffix(".upload"))
            if (finishVerified(dir)) continue
            if (!dir.exists()) file.delete()
        }
        return recordings().filter { dir ->
            when (read(dir.name)?.status) {
                RecordingStatus.DESYNCED.wire, RecordingStatus.VERIFIED.wire -> false
                REFUSED -> includeRefused
                else -> true
            }
        }
    }

    /** The recordings whose last status is [status] ([PROBLEMS]), for Settings to clear. */
    fun withStatus(status: String): List<File> =
        recordings().filter { read(it.name)?.status == status }

    /** Deletes [dir] and its status file: the user cleared it in Settings. */
    fun delete(dir: File) {
        dir.deleteRecursively()
        statusFile(dir.name).delete()
    }

    private fun statusFile(name: String) = File(recordingsDir, "$name.upload")

    private fun readLedger(): JSONObject {
        val file = File(recordingsDir, LEDGER)
        return try {
            if (file.isFile) JSONObject(file.readText()) else JSONObject()
        } catch (_: JSONException) {
            JSONObject()
        } catch (_: IOException) {
            JSONObject()
        }
    }

    private fun updateLedger(change: (JSONObject) -> Unit) {
        synchronized(LOCK) {
            val ledger = readLedger()
            change(ledger)
            writeWhole(File(recordingsDir, LEDGER), ledger.toString())
        }
    }

    /** Writes [text] aside and renames it over [file], so a reader never sees half of it. */
    private fun writeWhole(file: File, text: String) {
        val aside = File(file.path + ".tmp")
        aside.writeText(text)
        if (!aside.renameTo(file)) {
            aside.delete()
            throw IOException("cannot write ${file.name}")
        }
    }

    companion object {
        /** The worker's status for a recording the Mac refused for good (a 4xx). */
        const val REFUSED = "refused"

        /** The statuses that keep a recording on the phone until the user clears it. */
        val PROBLEMS =
            listOf(RecordingStatus.DESYNCED.wire, RecordingStatus.UNVERIFIABLE.wire, REFUSED)

        private const val SUFFIX = Protocol.DIR_SUFFIX
        private const val STATUS_SUFFIX = "$SUFFIX.upload"
        private const val LEDGER = "uploads.json"

        /** One process, one lock: every worker and screen shares `uploads.json`. */
        private val LOCK = Any()
    }
}

/** Where the Mac may be. Only a hint: the pinned certificate decides (docs/upload.md). */
data class Address(val host: String, val port: Int) {
    companion object {
        /**
         * The addresses to try, in order: what discovery found now, where the Mac last
         * answered, the pairing's own. No repeats.
         */
        fun candidates(discovered: List<Address>, last: Address?, pairing: Pairing): List<Address> =
            (discovered + listOfNotNull(last) + Address(pairing.host, pairing.port)).distinct()
    }
}
