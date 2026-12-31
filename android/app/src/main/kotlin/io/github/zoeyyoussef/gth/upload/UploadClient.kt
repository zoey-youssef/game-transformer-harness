package io.github.zoeyyoussef.gth.upload

import io.github.zoeyyoussef.gth.update.AppOffer
import io.github.zoeyyoussef.gth.update.GameOffer
import io.github.zoeyyoussef.gth.update.OfferClient
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.io.InputStream
import java.net.Socket
import java.net.URI
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import javax.net.ssl.HostnameVerifier
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLEngine
import javax.net.ssl.X509ExtendedTrustManager
import org.json.JSONException
import org.json.JSONObject

/**
 * The three requests of the protocol (docs/upload.md, "Requests"). An interface so the
 * worker's state machine is tested against a fake ([UploadWorker]'s tests) without a
 * network.
 *
 * Every method throws [IOException] when the Mac can't be reached or answers with a server
 * error (retry later) and [UploadRefused] when it refuses the request for good (4xx: a
 * retry would be refused again).
 */
interface UploadClient {
    /** `GET /v1/recordings/{key}`. */
    fun status(key: String): StatusReport?

    /** `PUT /v1/recordings/{key}/files/{name}` with `X-Sha256`. Idempotent. */
    fun putFile(key: String, name: String, file: File, sha256: String)

    /** `POST /v1/recordings/{key}/commit`; [manifestJson] is [Protocol.manifestJson]. */
    fun commit(key: String, manifestJson: String): StatusReport?
}

/** The Mac refused a request and will refuse it again: [code] is the response's `code`. */
class UploadRefused(val httpStatus: Int, val code: String, message: String) : Exception(message)

/**
 * [UploadClient] and [OfferClient] over HTTPS to the paired Mac (docs/upload.md, "Security
 * model"), with `HttpsURLConnection` (no OkHttp). Pure of Android: tested on the JVM against a
 * local HTTPS server (`HttpsUploadClientTest`).
 *
 * - **Trust** is the pinned certificate alone ([PinnedTrustManager]): no system
 *   authorities, and any host name, since the certificate is self-signed for no particular
 *   host.
 * - **Where**: the first request tries [addresses] in order
 *   ([UploadState.candidates]) until one completes the TLS handshake, and the client keeps
 *   that one. A refused connection or another certificate moves on to the next, and so does a
 *   403: the receiver refuses the way the phone came (`forbidden-peer`), and may see it come
 *   from elsewhere at another of its addresses. If none is better, the 403 is the answer.
 * - **The token** goes in `Authorization: Bearer` and nowhere else: never in a log or an
 *   exception's message.
 * - **PUT streams** the file with a fixed length, never reading it whole.
 *
 * One instance serves one worker pass; it isn't shared between threads.
 */
class HttpsUploadClient(
    private val pairing: Pairing,
    private val addresses: () -> List<Address>,
    private val onReached: (Address) -> Unit = {},
) : UploadClient, OfferClient {
    private val socketFactory = SSLContext.getInstance("TLS")
        .apply { init(null, arrayOf(PinnedTrustManager(pairing.certSha256)), null) }
        .socketFactory
    private var reached: Address? = null

    /** What [addresses] gave, until a connection fails. */
    private var candidates: List<Address>? = null

    /** The addresses that answered 403, which this pass doesn't try again, and the first answer. */
    private val refusedAt = mutableSetOf<Address>()
    private var refusal: UploadRefused? = null

    /** [onReached] is called once, on the first 2xx: a 401 is no sign of a working pairing. */
    private var accepted = false

    override fun status(key: String): StatusReport? =
        parseStatus(request("GET", "recordings/${checked(key)}", null))

    override fun putFile(key: String, name: String, file: File, sha256: String) {
        require(name in Protocol.FILE_NAMES) { "not a recording file: $name" }
        request("PUT", "recordings/${checked(key)}/files/$name", Body.OfFile(file, sha256))
    }

    override fun commit(key: String, manifestJson: String): StatusReport? =
        parseStatus(
            request(
                "POST",
                "recordings/${checked(key)}/commit",
                Body.OfJson(manifestJson.toByteArray()),
            ),
        )

    override fun app(): AppOffer {
        val text = request("GET", "app", null)
        try {
            return AppOffer.parse(text)
        } catch (error: JSONException) {
            throw IOException("the server's answer isn't an offer", error)
        }
    }

    override fun games(): GameOffer {
        val text = request("GET", "games", null, MAX_GAMES_BYTES)
        try {
            return GameOffer.parse(text)
        } catch (error: JSONException) {
            throw IOException("the server's answer isn't a list of games", error)
        }
    }

    override fun download(
        path: String,
        sha256: String,
        size: Long,
        part: File,
        stopped: () -> Boolean,
    ): Boolean {
        if (part.length() > size) part.delete()
        if (part.length() < size && !append(path, size, part, stopped)) return false
        if (Protocol.sha256(part) != sha256) {
            part.delete()
            throw IOException("the download's SHA-256 is wrong")
        }
        return true
    }

    /** Appends what [part] lacks of the [size] bytes at [path]. False when [stopped]. */
    private fun append(path: String, size: Long, part: File, stopped: () -> Boolean): Boolean {
        val from = part.length()
        return send("GET", path, if (from > 0) Body.Rest(from) else null) { connection ->
            val code = connection.responseCode
            if (code in 400..499) throw refusal(code, readCapped(connection.errorStream, MAX_RESPONSE_BYTES))
            // A 200 to a Range starts over; a 206 must go on exactly where the part ends.
            val goesOn = code == 206 &&
                connection.getHeaderField("Content-Range") == "bytes $from-${size - 1}/$size"
            if (code != 200 && !goesOn) {
                throw IOException("the server answered HTTP $code to a download")
            }
            noteAccepted()
            connection.inputStream.use { input ->
                FileOutputStream(part, goesOn).use { output ->
                    val block = ByteArray(256 * 1024)
                    var held = if (goesOn) from else 0L
                    while (held < size) {
                        if (stopped()) return@send false
                        val read = input.read(block, 0, minOf(block.size.toLong(), size - held).toInt())
                        if (read < 0) throw IOException("the download ended early")
                        output.write(block, 0, read)
                        held += read
                    }
                    output.fd.sync() // whole on disk before anyone renames it
                }
            }
            true
        }
    }

    private fun noteAccepted() {
        if (accepted) return
        accepted = true
        reached?.let(onReached)
    }

    private sealed interface Body {
        /** No body: the answer's bytes from [from] on. */
        class Rest(val from: Long) : Body
        class OfFile(val file: File, val sha256: String) : Body
        class OfJson(val bytes: ByteArray) : Body
    }

    /** Sends one request and returns the body of a 2xx answer; throws as [UploadClient] says. */
    private fun request(
        method: String,
        path: String,
        body: Body?,
        cap: Int = MAX_RESPONSE_BYTES,
    ): String =
        send(method, path, body) { connection ->
            when (body) {
                is Body.OfFile -> connection.outputStream.use { output ->
                    body.file.inputStream().use { it.copyTo(output, 64 * 1024) }
                }
                is Body.OfJson -> connection.outputStream.use { it.write(body.bytes) }
                is Body.Rest, null -> {}
            }
            val code = connection.responseCode
            val stream = if (code < 400) connection.inputStream else connection.errorStream
            val text = readCapped(stream, cap)
            when (code) {
                in 200..299 -> {
                    noteAccepted()
                    text
                }
                in 400..499 -> throw refusal(code, text)
                else -> throw IOException("the server answered HTTP $code to $method $path")
            }
        }

    /**
     * What [exchange] makes of a connection for the request, once connected. After a 403 it is
     * asked again with a connection to the next address, as long as there is one.
     */
    private fun <T> send(
        method: String,
        path: String,
        body: Body?,
        exchange: (HttpsURLConnection) -> T,
    ): T {
        while (true) {
            val connection = connect(method, path, body)
            try {
                return exchange(connection)
            } catch (refused: UploadRefused) {
                if (refused.httpStatus != 403) throw refused
                refusal = refusal ?: refused
                reached?.let { refusedAt += it }
                reached = null
                accepted = false // whoever accepts next is where the Mac is reached now
            } finally {
                connection.disconnect()
            }
        }
    }

    /**
     * A connection for [method] [path], connected (TCP and TLS) to the address in use, or to
     * the first of [addresses] that completes a handshake with the pinned certificate and
     * hasn't answered 403. Throws that refusal if there is no other.
     */
    private fun connect(method: String, path: String, body: Body?): HttpsURLConnection {
        reached?.let { address ->
            val connection = open(address, method, path, body)
            try {
                connection.connect()
                return connection
            } catch (error: IOException) {
                reached = null // the next pass looks again
                candidates = null
                throw error
            }
        }
        val found = candidates ?: addresses().also { candidates = it }
        var last: IOException? = null
        for (address in found) {
            if (address in refusedAt) continue
            val connection = open(address, method, path, body)
            try {
                connection.connect()
            } catch (error: IOException) {
                last = error
                continue
            }
            reached = address
            return connection
        }
        candidates = null
        refusal?.let { throw it }
        throw IOException("the paired server isn't at any of ${found.size} addresses", last)
    }

    private fun open(
        address: Address,
        method: String,
        path: String,
        body: Body?,
    ): HttpsURLConnection {
        val versioned = "/v${Protocol.VERSION}/$path"
        val url = URI("https", null, address.host, address.port, versioned, null, null).toURL()
        val connection = url.openConnection() as HttpsURLConnection
        connection.sslSocketFactory = socketFactory
        connection.hostnameVerifier = ANY_HOST
        connection.instanceFollowRedirects = false
        connection.useCaches = false
        connection.connectTimeout = CONNECT_TIMEOUT_MS
        connection.readTimeout = READ_TIMEOUT_MS
        connection.requestMethod = method
        connection.setRequestProperty("Authorization", "Bearer ${pairing.token}")
        connection.setRequestProperty("Accept", "application/json")
        when (body) {
            is Body.OfFile -> {
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/octet-stream")
                connection.setRequestProperty("X-Sha256", body.sha256)
                connection.setFixedLengthStreamingMode(body.file.length())
            }
            is Body.OfJson -> {
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json")
                connection.setFixedLengthStreamingMode(body.bytes.size.toLong())
            }
            is Body.Rest -> connection.setRequestProperty("Range", "bytes=${body.from}-")
            null -> {}
        }
        return connection
    }

    private companion object {
        const val CONNECT_TIMEOUT_MS = 5_000
        const val READ_TIMEOUT_MS = 60_000

        /** The most of a response body read: statuses and refusals are small. */
        const val MAX_RESPONSE_BYTES = 64 * 1024

        /** The list of games grows with them: some 200 bytes a file. */
        const val MAX_GAMES_BYTES = 4 * 1024 * 1024

        /** The pin is the identity: the certificate names no particular host. */
        val ANY_HOST = HostnameVerifier { _, _ -> true }

        /** A key goes into a path: never anything but 64 lowercase hex digits. */
        fun checked(key: String): String {
            require(Protocol.isKey(key)) { "not a recording key" }
            return key
        }

        fun readCapped(stream: InputStream?, cap: Int): String {
            if (stream == null) return ""
            stream.use { input ->
                // readNBytes is API 33: read by hand, up to the cap.
                val text = ByteArrayOutputStream()
                val block = ByteArray(16 * 1024)
                while (text.size() < cap) {
                    val read = input.read(block, 0, minOf(block.size, cap - text.size()))
                    if (read < 0) break
                    text.write(block, 0, read)
                }
                return text.toString("UTF-8")
            }
        }

        fun parseStatus(text: String): StatusReport? =
            try {
                StatusReport.parse(text)
            } catch (error: JSONException) {
                throw IOException("the server's answer isn't a status", error)
            }

        fun refusal(code: Int, text: String): UploadRefused =
            try {
                val json = JSONObject(text)
                val slug = json.optString("code", "http-$code")
                UploadRefused(code, slug, json.optString("error", ""))
            } catch (_: JSONException) {
                UploadRefused(code, "http-$code", "the server refused the request")
            }
    }
}

/**
 * Trusts exactly the certificate whose DER SHA-256 is [certSha256] (64 hex digits), as the
 * leaf, and nothing else: not the system's authorities, not a chain. Its validity dates are
 * not checked: the pin, not a calendar, is what identifies the Mac. Extended, so neither the
 * JVM nor Android wraps it with checks of its own (a host name).
 */
class PinnedTrustManager(certSha256: String) : X509ExtendedTrustManager() {
    init {
        require(Protocol.isKey(certSha256)) { "a pin is 64 lowercase hex digits" }
    }

    private val pin: ByteArray = ByteArray(32) { i ->
        certSha256.substring(2 * i, 2 * i + 2).toInt(16).toByte()
    }

    private fun check(chain: Array<out X509Certificate>?) {
        val leaf = chain?.firstOrNull() ?: throw CertificateException("no certificate")
        val digest = MessageDigest.getInstance("SHA-256").digest(leaf.encoded)
        if (!MessageDigest.isEqual(digest, pin)) {
            throw CertificateException("not the paired server's certificate")
        }
    }

    override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) =
        check(chain)

    override fun checkServerTrusted(
        chain: Array<out X509Certificate>?,
        authType: String?,
        socket: Socket?,
    ) = check(chain)

    override fun checkServerTrusted(
        chain: Array<out X509Certificate>?,
        authType: String?,
        engine: SSLEngine?,
    ) = check(chain)

    override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {
        throw CertificateException("the app never accepts connections")
    }

    override fun checkClientTrusted(
        chain: Array<out X509Certificate>?,
        authType: String?,
        socket: Socket?,
    ) {
        throw CertificateException("the app never accepts connections")
    }

    override fun checkClientTrusted(
        chain: Array<out X509Certificate>?,
        authType: String?,
        engine: SSLEngine?,
    ) {
        throw CertificateException("the app never accepts connections")
    }

    override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
}
