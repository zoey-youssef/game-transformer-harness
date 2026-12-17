package io.github.zoeyyoussef.gth.upload

import java.io.File
import java.security.MessageDigest
import org.json.JSONObject

/**
 * The upload protocol's client-side definitions (docs/upload.md is the specification). The
 * recording names are copies of Rust's (`gth_record::RECORDING_FILES`, `RECORDING_SUFFIX`,
 * `MAX_DIR_NAME_BYTES`, `is_recording_dir_name`), which the Mac's receiver uses through
 * `_native`. Pure Kotlin, tested on the JVM (`ProtocolVectorsTest`) against the shared vectors
 * in `src/test/resources/upload/protocol-vectors.json`, which Rust and the receiver are tested
 * against too, so the sides can't drift apart silently.
 */
object Protocol {
    const val VERSION = 1

    /** The mDNS service the Mac advertises (`dns-sd -R`) and `NsdManager` looks for. */
    const val SERVICE_TYPE = "_gthrec._tcp"

    /** A recording directory's files, all required, in upload order (meta.toml last). */
    val FILE_NAMES = listOf("game.toml", "start.state", "inputs.bin", "checks.bin", "meta.toml")

    /** What a recording directory's name ends with. */
    const val DIR_SUFFIX = ".gthrec"

    /** The longest directory name the server accepts, in bytes (UTF-8). */
    const val MAX_DIR_NAME_BYTES = 128

    private val DIR_NAME = Regex("^[A-Za-z0-9][A-Za-z0-9._-]*" + Regex.escape(DIR_SUFFIX) + "$")
    private val HEX64 = Regex("^[0-9a-f]{64}$")

    /** Lowercase hex SHA-256. */
    fun sha256(bytes: ByteArray): String = hex(MessageDigest.getInstance("SHA-256").digest(bytes))

    /** Lowercase hex SHA-256 of [file], read in blocks: a start state is megabytes. */
    fun sha256(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buffer = ByteArray(64 * 1024)
            while (true) {
                val read = input.read(buffer)
                if (read < 0) break
                digest.update(buffer, 0, read)
            }
        }
        return hex(digest.digest())
    }

    fun hex(bytes: ByteArray): String = bytes.joinToString("") { "%02x".format(it) }

    /**
     * A recording's key: the SHA-256 of its key manifest, one line `<name> <sha256>\n` per
     * file in [FILE_NAMES] order (docs/upload.md). Every byte of every file is in it, so the
     * key names exactly one complete recording and uploading it twice is the same request
     * twice. (meta.toml alone wouldn't do: it holds no hash of inputs.bin or checks.bin.)
     */
    fun recordingKey(sha256ByName: Map<String, String>): String {
        require(sha256ByName.keys == FILE_NAMES.toSet()) { "a key covers all five files" }
        require(sha256ByName.values.all { isKey(it) }) { "file hashes are lowercase hex" }
        return sha256(keyManifest(sha256ByName).toByteArray(Charsets.UTF_8))
    }

    /** The text [recordingKey] hashes. */
    fun keyManifest(sha256ByName: Map<String, String>): String =
        FILE_NAMES.joinToString("") { name -> "$name ${sha256ByName.getValue(name)}\n" }

    fun isKey(text: String): Boolean = HEX64.matches(text)

    /** The server's rule for a directory name; the app never sends one that fails it. */
    fun isDirName(name: String): Boolean =
        DIR_NAME.matches(name) && !name.contains("..") && name.toByteArray().size <= MAX_DIR_NAME_BYTES

    /** The commit body: the directory's name and each file's SHA-256. */
    fun manifestJson(dirName: String, sha256ByName: Map<String, String>): String {
        require(isDirName(dirName)) { "not a recording directory name: $dirName" }
        require(sha256ByName.keys == FILE_NAMES.toSet()) { "a manifest names all five files" }
        val files = JSONObject()
        for (name in FILE_NAMES) files.put(name, sha256ByName.getValue(name))
        return JSONObject().put("dir_name", dirName).put("files", files).toString()
    }

    /** The files of the recording in [dir], or null if it isn't complete. */
    fun recordingFiles(dir: File): Map<String, File>? {
        val files = FILE_NAMES.associateWith { File(dir, it) }
        return if (files.values.all { it.isFile }) files else null
    }
}

/**
 * Where a recording is, as `GET /v1/recordings/{key}` reports it (docs/upload.md,
 * "Statuses"). From [STORED] on the recording is [safe] there; only [VERIFIED] lets the phone
 * delete its copy.
 */
enum class RecordingStatus(val wire: String) {
    /** Some files are missing on the Mac: PUT those, then commit. */
    UPLOADING("uploading"),

    /** Whole and on the Mac's disk, waiting for its check. */
    STORED("stored"),
    VERIFYING("verifying"),

    /** Replayed on the Mac's pinned core with no desync. */
    VERIFIED("verified"),

    /** The replay differed: kept on both sides for the investigation. */
    DESYNCED("desynced"),

    /** The Mac couldn't replay it so far (no ROM or core there): kept on both sides. */
    UNVERIFIABLE("unverifiable");

    /** The Mac holds the whole recording: the phone has nothing left to send. */
    val safe: Boolean
        get() = this != UPLOADING

    companion object {
        fun fromWire(wire: String): RecordingStatus? = entries.firstOrNull { it.wire == wire }
    }
}

/** A status response, parsed. [detail] is the desync's or the reason, for the player. */
data class StatusReport(
    val status: RecordingStatus,
    val missingFiles: List<String>,
    val detail: String?,
) {
    companion object {
        /** Null for a status this build doesn't know (a newer server): retry later. */
        fun parse(json: String): StatusReport? {
            val obj = JSONObject(json)
            val status = RecordingStatus.fromWire(obj.getString("status")) ?: return null
            val missing = obj.optJSONArray("missing_files")
            val names = if (missing == null) emptyList() else
                (0 until missing.length()).map { missing.getString(it) }
            val detail = when (status) {
                RecordingStatus.DESYNCED ->
                    "frame ${obj.optLong("frame")}: ${obj.optString("detail")}"
                RecordingStatus.UNVERIFIABLE -> obj.optString("reason")
                else -> null
            }
            return StatusReport(status, names, detail)
        }
    }
}
