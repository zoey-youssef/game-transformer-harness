package io.github.zoeyyoussef.gth.update

import io.github.zoeyyoussef.gth.upload.Address
import io.github.zoeyyoussef.gth.upload.Protocol
import java.io.File
import java.io.IOException
import org.json.JSONException
import org.json.JSONObject

/** A build of the app the receiver offers (docs/upload.md, "Updates and games"). */
data class AppRelease(
    val versionName: String,
    val versionCode: Long,
    val size: Long,
    /** The APK's SHA-256: which file it is, and what it is checked against. */
    val sha256: String,
) {
    fun toJson(): JSONObject = JSONObject()
        .put("version_name", versionName)
        .put("version_code", versionCode)
        .put("size", size)
        .put("sha256", sha256)

    companion object {
        private val VERSION = Regex("^[0-9]{1,4}\\.[0-9]{1,3}\\.[0-9]{1,3}$")

        /** Throws [JSONException] for anything that isn't a release. */
        fun parse(json: JSONObject): AppRelease {
            val release = AppRelease(
                json.getString("version_name"),
                json.getLong("version_code"),
                json.getLong("size"),
                json.getString("sha256"),
            )
            val ok = VERSION.matches(release.versionName) && release.versionCode > 0 &&
                release.size > 0 && Protocol.isKey(release.sha256)
            if (!ok) throw JSONException("not a release: $release")
            return release
        }
    }
}

/** `GET /v1/app`: the newest release, if any, and where else the receiver can be found. */
data class AppOffer(val release: AppRelease?, val alsoAt: List<Address>) {
    companion object {
        fun parse(text: String): AppOffer {
            val json = JSONObject(text)
            val release = if (json.isNull("release")) null else json.getJSONObject("release")
            return AppOffer(
                release?.let { AppRelease.parse(it) },
                Address.parseList(json.optJSONArray("also_at")),
            )
        }
    }
}

/**
 * The receiver's offers (docs/upload.md, "Updates and games"), an interface so what is done
 * with them is tested against a fake. Each method throws [IOException] when the receiver
 * can't be reached or its answer makes no sense, and
 * [io.github.zoeyyoussef.gth.upload.UploadRefused] when it refuses: a 404 is a receiver
 * without offers, or a file it no longer has.
 */
interface OfferClient {
    fun app(): AppOffer

    fun games(): GameOffer

    /**
     * Downloads the [size] bytes whose SHA-256 is [sha256] from [path] into [part], going on
     * from what [part] already holds. True once it holds them all and the hash is right;
     * false when [stopped] said so first, which it is asked between blocks. A wrong hash
     * empties [part] and throws.
     */
    fun download(
        path: String,
        sha256: String,
        size: Long,
        part: File,
        stopped: () -> Boolean,
    ): Boolean

    companion object {
        fun appPath(release: AppRelease): String = "app/${release.sha256}"

        fun gamePath(file: GameFile): String = "games/files/${file.sha256}"
    }
}
