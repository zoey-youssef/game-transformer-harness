package io.github.zoeyyoussef.gth.upload

import java.io.File
import org.json.JSONException
import org.json.JSONObject

/**
 * The Mac this phone uploads to: `pairing.json`, written into the app's files by
 * `gth receive pair --adb` (docs/upload.md, "Pairing"). The app only reads it.
 *
 * [certSha256] is the SHA-256 of the receiver's certificate (DER): the only thing that
 * authenticates the Mac. The host name and what mDNS answers are never trusted.
 */
data class Pairing(
    /** The Mac's LAN address when paired: the fallback when discovery finds nothing. */
    val host: String,
    val port: Int,
    /** 32 random bytes as 64 hex digits, sent as `Authorization: Bearer`. Never logged. */
    val token: String,
    val certSha256: String,
    /** The name of the machine it was paired on. Not shown: the receiver may have moved. */
    val name: String,
) {
    /**
     * Which pairing this is, without the token: changes when `gth receive pair` runs against
     * a receiver set up again. Kept with a refusal ([UploadState.blocked]) to see re-pairing.
     */
    val id: String
        get() = Protocol.sha256("$certSha256 $token".toByteArray(Charsets.UTF_8))

    companion object {
        /** The pairing in [file], or null when the phone isn't paired or the file is bad. */
        fun load(file: File): Pairing? {
            if (!file.isFile) return null
            return try {
                val json = JSONObject(file.readText())
                if (json.getInt("version") != Protocol.VERSION) return null
                Pairing(
                    host = json.getString("host"),
                    port = json.getInt("port"),
                    token = json.getString("token"),
                    certSha256 = json.getString("cert_sha256"),
                    name = json.optString("name", json.getString("host")),
                ).takeIf { Protocol.isKey(it.token) && Protocol.isKey(it.certSha256) }
            } catch (_: JSONException) {
                null
            }
        }
    }
}
