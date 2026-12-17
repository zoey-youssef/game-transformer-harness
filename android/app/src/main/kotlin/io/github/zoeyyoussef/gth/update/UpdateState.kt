package io.github.zoeyyoussef.gth.update

import java.io.File
import java.io.IOException
import org.json.JSONException
import org.json.JSONObject

/**
 * What the phone knows about the app's next version, on disk so it survives the process
 * (docs/android.md, "Updates"):
 *
 * ```
 * update/
 *   <sha256>.apk.part    a download in progress
 *   <sha256>.apk         a whole one, its hash checked
 *   update.json          {"offer": {...}, "failed", "reason", "asked"}
 * ```
 *
 * Pure Kotlin (`UpdateFetchTest`). Every read-modify-write holds [LOCK].
 */
class UpdateState(private val dir: File) {
    /** The offer, newer than the installed app when it was kept, or null. */
    fun offer(): AppRelease? = try {
        read().optJSONObject("offer")?.let { AppRelease.parse(it) }
    } catch (_: JSONException) {
        null
    }

    /**
     * Keeps [release] as the offer, null when there is none, and deletes the downloads of
     * any other.
     */
    fun setOffer(release: AppRelease?) {
        if (release != offer()) change { it.put("offer", release?.toJson()) }
        val keep = release?.let { setOf(apk(it).name, part(it).name, STATE) } ?: setOf(STATE)
        for (file in dir.listFiles().orEmpty()) if (file.name !in keep) file.delete()
    }

    /** Forgets an offer the app, now at [installed], has caught up with, and its APK. */
    fun dropInstalled(installed: Long) {
        val release = offer()
        if (release == null || release.versionCode <= installed) setOffer(null)
    }

    fun apk(release: AppRelease) = File(dir, "${release.sha256}.apk")

    fun part(release: AppRelease) = File(dir, "${release.sha256}.apk.part")

    fun isDownloaded(release: AppRelease): Boolean = apk(release).length() == release.size

    /** The bytes of [release] here so far. */
    fun downloaded(release: AppRelease): Long =
        if (isDownloaded(release)) release.size else part(release).length()

    /** [part] is whole and its hash is right: from now on it is the [apk]. */
    fun finish(release: AppRelease) {
        if (!part(release).renameTo(apk(release))) throw IOException("cannot keep the download")
    }

    /** Why installing [release] failed, or null. It isn't tried again by itself. */
    fun failure(release: AppRelease): String? {
        val json = read()
        return json.optString("reason").takeIf { json.optString("failed") == release.sha256 }
    }

    fun setFailure(sha256: String, reason: String) = change {
        it.put("failed", sha256).put("reason", reason)
    }

    /** Whether Android wanted the player's yes for [release]: then only a tap installs it. */
    fun asked(release: AppRelease): Boolean = read().optString("asked") == release.sha256

    fun setAsked(sha256: String) = change { it.put("asked", sha256) }

    /** Whether installing [release] by itself was tried, and didn't work. */
    fun tried(release: AppRelease): Boolean = failure(release) != null || asked(release)

    /** The player wants another try. */
    fun forgetAttempts() = change { json -> ATTEMPTS.forEach { json.remove(it) } }

    private fun read(): JSONObject {
        val file = File(dir, STATE)
        return try {
            if (file.isFile) JSONObject(file.readText()) else JSONObject()
        } catch (_: JSONException) {
            JSONObject() // damaged: as if nothing was known, so the receiver is asked again
        } catch (_: IOException) {
            JSONObject()
        }
    }

    private fun change(edit: (JSONObject) -> Unit) = synchronized(LOCK) {
        dir.mkdirs()
        val json = read()
        edit(json)
        val aside = File(dir, "$STATE.tmp")
        aside.writeText(json.toString())
        if (!aside.renameTo(File(dir, STATE))) throw IOException("cannot write $STATE")
    }

    private companion object {
        const val STATE = "update.json"
        val ATTEMPTS = listOf("failed", "reason", "asked")
        val LOCK = Any()
    }
}
