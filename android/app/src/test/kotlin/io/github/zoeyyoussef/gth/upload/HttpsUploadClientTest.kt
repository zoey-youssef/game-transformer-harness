package io.github.zoeyyoussef.gth.upload

import com.sun.net.httpserver.HttpExchange
import com.sun.net.httpserver.HttpsConfigurator
import com.sun.net.httpserver.HttpsServer
import java.io.File
import java.io.IOException
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.security.KeyStore
import java.util.Collections
import java.util.concurrent.Executors
import javax.net.ssl.KeyManagerFactory
import javax.net.ssl.SSLContext
import org.junit.After
import org.junit.AfterClass
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.BeforeClass
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/**
 * [HttpsUploadClient] against a local HTTPS server playing the Mac (docs/upload.md): the pin
 * decides trust, a refusal is final, and an address that fails moves on to the next.
 * The server's keys are made at test time with the JDK's keytool, never committed.
 */
class HttpsUploadClientTest {
    @get:Rule
    val temp = TemporaryFolder()

    private val servers = mutableListOf<FakeHttpsMac>()

    @After
    fun stopServers() = servers.forEach { it.stop() }

    private fun mac(keys: Keys): FakeHttpsMac = FakeHttpsMac(keys).also { servers += it }

    private fun client(
        vararg addresses: Address,
        token: String = TOKEN,
        reached: MutableList<Address> = mutableListOf(),
    ) = HttpsUploadClient(
        Pairing("127.0.0.1", 1, token, right.pin, "Test Mac"),
        addresses = { addresses.toList() },
        onReached = { reached += it },
    )

    @Test
    fun aFullPassOverHttpsEndsStoredWithEveryFileStreamed() {
        val mac = mac(right)
        val dir = UploadFixtures.copyRecording(temp.root)
        val outcome = UploadWorker.step(dir, client(mac.address))
        assertEquals(
            UploadWorker.Outcome.Done(StatusReport(RecordingStatus.STORED, emptyList(), null)),
            outcome,
        )
        assertEquals(Protocol.FILE_NAMES.toSet(), mac.stored.keys)
        for (name in Protocol.FILE_NAMES) {
            val put = mac.requests.single { it.path.endsWith("/files/$name") }
            assertEquals("PUT", put.method)
            assertEquals(File(dir, name).length().toString(), put.contentLength)
            assertNull("fixed length, never chunked", put.transferEncoding)
            assertEquals(UploadFixtures.SHA256[name], put.sha256)
        }
        assertTrue(mac.requests.all { it.path.contains("/v1/recordings/${UploadFixtures.KEY}") })
    }

    @Test
    fun anotherCertificateIsNeverTheMac() {
        val impostor = mac(wrong)
        try {
            client(impostor.address).status(UploadFixtures.KEY)
            fail("trusted a certificate that isn't the pinned one")
        } catch (_: IOException) {
            // expected: the handshake fails, nothing was sent
        }
        assertTrue("the token never reached the impostor", impostor.requests.isEmpty())
    }

    @Test
    fun aRefusalCarriesTheMacsCodeAndIsNoContact() {
        val mac = mac(right)
        val reached = mutableListOf<Address>()
        try {
            client(mac.address, token = "f".repeat(64), reached = reached)
                .status(UploadFixtures.KEY)
            fail("a 401 must be a refusal")
        } catch (refused: UploadRefused) {
            assertEquals(401, refused.httpStatus)
            assertEquals("unauthorized", refused.code)
        }
        assertEquals("a 401 isn't an accepted request", emptyList<Address>(), reached)
    }

    @Test
    fun aServerErrorIsARetry() {
        val mac = mac(right)
        mac.failWith = 503
        try {
            client(mac.address).status(UploadFixtures.KEY)
            fail("a 503 must be an IOException")
        } catch (refused: UploadRefused) {
            fail("a 503 isn't final")
        } catch (_: IOException) {
            // expected
        }
    }

    @Test
    fun aClosedPortOrAnImpostorFallsThroughToThePinnedMac() {
        val closed = ServerSocket(0).use { Address("127.0.0.1", it.localPort) }
        val impostor = mac(wrong)
        val mac = mac(right)
        val reached = mutableListOf<Address>()
        val client = client(closed, impostor.address, mac.address, reached = reached)
        assertEquals(RecordingStatus.UPLOADING, client.status(UploadFixtures.KEY)!!.status)
        assertEquals(RecordingStatus.UPLOADING, client.status(UploadFixtures.KEY)!!.status)
        assertEquals("reached once, then kept", listOf(mac.address), reached)
        assertTrue(impostor.requests.isEmpty())
        assertEquals(2, mac.requests.size)
    }

    @Test
    fun anAddressThatRefusesTheWayThePhoneCameFallsThroughToTheNext() {
        val offLan = mac(right)
        offLan.failWith = 403
        val impostor = mac(wrong)
        val mac = mac(right)
        val reached = mutableListOf<Address>()
        var looked = 0
        val client = HttpsUploadClient(
            Pairing("127.0.0.1", 1, TOKEN, right.pin, "Test Mac"),
            addresses = {
                looked++
                listOf(offLan.address, impostor.address, mac.address)
            },
            onReached = { reached += it },
        )
        val outcome = UploadWorker.step(UploadFixtures.copyRecording(temp.root), client)
        assertTrue("$outcome", outcome is UploadWorker.Outcome.Done)
        assertEquals("asked once, then left alone", 1, offLan.requests.size)
        assertEquals("looked for once", 1, looked)
        assertEquals(listOf(mac.address), reached)
        assertTrue("the token never reached the impostor", impostor.requests.isEmpty())
    }

    @Test
    fun aDownloadGoesOnAtTheNextAddressToo() {
        val offLan = mac(right)
        offLan.failWith = 403
        val mac = mac(right)
        val part = File(temp.root, "x.part")
        part.writeBytes(OFFERED.copyOf(1000))
        val path = "app/${mac.offeredSha256}"
        val size = OFFERED.size.toLong()
        assertTrue(
            client(offLan.address, mac.address)
                .download(path, mac.offeredSha256, size, part) { false },
        )
        assertArrayEquals(OFFERED, part.readBytes())
        assertEquals("bytes=1000-", mac.requests.single().range)
    }

    @Test
    fun aPhoneRefusedEverywhereIsToldSo() {
        val offLan = mac(right)
        offLan.failWith = 403
        val closed = ServerSocket(0).use { Address("127.0.0.1", it.localPort) }
        val client = client(offLan.address, closed)
        repeat(2) { // the next request of the pass says the same
            try {
                client.status(UploadFixtures.KEY)
                fail("a 403 everywhere must be a refusal")
            } catch (refused: UploadRefused) {
                assertEquals(403, refused.httpStatus)
            }
        }
        assertEquals(1, offLan.requests.size)
    }

    @Test
    fun anotherRefusalIsNotTakenElsewhere() {
        val first = mac(right)
        first.failWith = 401
        val second = mac(right)
        try {
            client(first.address, second.address).status(UploadFixtures.KEY)
            fail("a 401 must be a refusal")
        } catch (refused: UploadRefused) {
            assertEquals(401, refused.httpStatus)
        }
        assertTrue(second.requests.isEmpty())
    }

    @Test
    fun nobodyAnsweringIsARetry() {
        val closed = ServerSocket(0).use { Address("127.0.0.1", it.localPort) }
        try {
            client(closed).status(UploadFixtures.KEY)
            fail("expected IOException")
        } catch (error: IOException) {
            assertFalse(error is javax.net.ssl.SSLException)
        }
    }

    private fun download(mac: FakeHttpsMac, part: File, sha256: String = mac.offeredSha256) =
        client(mac.address)
            .download("app/${mac.offeredSha256}", sha256, OFFERED.size.toLong(), part) { false }

    @Test
    fun aDownloadIsWholeOrGoesOnWhereItStopped() {
        val mac = mac(right)
        val part = File(temp.root, "x.part")
        assertTrue(download(mac, part))
        assertArrayEquals(OFFERED, part.readBytes())
        assertNull(mac.requests.last().range)

        part.writeBytes(OFFERED.copyOf(1000))
        assertTrue(download(mac, part))
        assertArrayEquals(OFFERED, part.readBytes())
        assertEquals("bytes=1000-", mac.requests.last().range)

        // Already whole: checked, not asked for again.
        val before = mac.requests.size
        assertTrue(download(mac, part))
        assertEquals(before, mac.requests.size)

        // A server that ignores Range sends it all: never appended to what was there.
        mac.ignoresRange = true
        part.writeBytes(OFFERED.copyOf(1000))
        assertTrue(download(mac, part))
        assertArrayEquals(OFFERED, part.readBytes())
    }

    @Test
    fun aDownloadCutOffKeepsWhatCameAndAWrongHashKeepsNothing() {
        val mac = mac(right)
        val part = File(temp.root, "x.part")
        mac.cutAfter = 70_000
        try {
            download(mac, part)
            fail("a download that ended early must fail")
        } catch (_: IOException) {
            // expected
        }
        assertTrue("kept ${part.length()}", part.length() in 1..70_000)
        mac.cutAfter = null
        assertTrue(download(mac, part))
        assertArrayEquals(OFFERED, part.readBytes())

        part.writeBytes(ByteArray(1000)) // not the file's first 1000 bytes
        try {
            download(mac, part)
            fail("a wrong hash must fail")
        } catch (_: IOException) {
            // expected
        }
        assertFalse("starts over next time", part.exists())
    }

    @Test
    fun aDownloadStopsBetweenBlocksAndARefusalIsOne() {
        val mac = mac(right)
        val part = File(temp.root, "x.part")
        var asked = 0
        val path = "app/${mac.offeredSha256}"
        val size = OFFERED.size.toLong()
        assertFalse(
            client(mac.address).download(path, mac.offeredSha256, size, part) { asked++ >= 1 },
        )
        assertTrue("kept ${part.length()}", part.length() in 1 until size)
        try {
            client(mac.address)
                .download("app/${"0".repeat(64)}", "0".repeat(64), size, part) { false }
            fail("a 404 must be a refusal")
        } catch (refused: UploadRefused) {
            assertEquals(404, refused.httpStatus)
        }
    }

    @Test
    fun thePinIsSixtyFourLowercaseHexDigits() {
        try {
            PinnedTrustManager("AB".repeat(32))
            fail("an uppercase pin must be rejected")
        } catch (_: IllegalArgumentException) {
            // expected
        }
    }

    /** One request as the fake Mac saw it. */
    data class Seen(
        val method: String,
        val path: String,
        val contentLength: String?,
        val transferEncoding: String?,
        val sha256: String?,
        val range: String?,
    )

    /** The Mac's side of docs/upload.md, over HTTPS, enough for one recording. */
    class FakeHttpsMac(keys: Keys) {
        val requests: MutableList<Seen> = Collections.synchronizedList(mutableListOf())
        val stored: MutableMap<String, String> = Collections.synchronizedMap(mutableMapOf())

        @Volatile
        var failWith: Int? = null

        private var committed = false
        private val executor = Executors.newFixedThreadPool(2)
        private val server = HttpsServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            httpsConfigurator = HttpsConfigurator(keys.serverContext())
            createContext("/v1/") { exchange -> exchange.use { handle(it) } }
            executor = this@FakeHttpsMac.executor
            start()
        }

        val address = Address("127.0.0.1", server.address.port)

        fun stop() {
            server.stop(0)
            executor.shutdownNow()
        }

        private fun handle(exchange: HttpExchange) {
            val body = exchange.requestBody.readBytes()
            val headers = exchange.requestHeaders
            val path = exchange.requestURI.path
            requests += Seen(
                exchange.requestMethod,
                path,
                headers.getFirst("Content-Length"),
                headers.getFirst("Transfer-Encoding"),
                headers.getFirst("X-Sha256"),
                headers.getFirst("Range"),
            )
            failWith?.let { return answer(exchange, it, "{\"code\":\"busy\",\"error\":\"later\"}") }
            if (headers.getFirst("Authorization") != "Bearer $TOKEN") {
                return answer(exchange, 401, "{\"code\":\"unauthorized\",\"error\":\"bad token\"}")
            }
            if (path == "/v1/app/$offeredSha256") return offer(exchange)
            val parts = path.removePrefix("/v1/recordings/").split("/")
            when {
                exchange.requestMethod == "GET" && parts.size == 1 ->
                    answer(exchange, 200, status())
                exchange.requestMethod == "PUT" && parts.size == 3 -> {
                    val sha = Protocol.sha256(body)
                    if (sha != headers.getFirst("X-Sha256")) {
                        return answer(exchange, 422, "{\"code\":\"hash-mismatch\",\"error\":\"x\"}")
                    }
                    stored[parts[2]] = sha
                    answer(exchange, 200, "{}")
                }
                exchange.requestMethod == "POST" && parts.getOrNull(1) == "commit" -> {
                    committed = true
                    answer(exchange, 200, status())
                }
                else -> answer(exchange, 404, "{\"code\":\"not-found\",\"error\":\"x\"}")
            }
        }

        val offeredSha256 = Protocol.sha256(OFFERED)

        @Volatile
        var ignoresRange = false

        /** Ends a download's connection after this many bytes. */
        @Volatile
        var cutAfter: Int? = null

        private fun offer(exchange: HttpExchange) {
            val range = exchange.requestHeaders.getFirst("Range").takeIf { !ignoresRange }
            val from = range?.removePrefix("bytes=")?.removeSuffix("-")?.toInt() ?: 0
            val rest = OFFERED.copyOfRange(from, OFFERED.size)
            if (range != null) {
                exchange.responseHeaders
                    .add("Content-Range", "bytes $from-${OFFERED.size - 1}/${OFFERED.size}")
            }
            exchange.sendResponseHeaders(if (range == null) 200 else 206, rest.size.toLong())
            // Not `use`: closing a body that is short of its length throws.
            exchange.responseBody.write(rest, 0, cutAfter ?: rest.size)
            exchange.responseBody.flush()
        }

        private fun status(): String {
            if (committed) return "{\"status\":\"stored\"}"
            val missing = Protocol.FILE_NAMES.filter { it !in stored }
            return "{\"status\":\"uploading\",\"missing_files\":[" +
                missing.joinToString(",") { "\"$it\"" } + "]}"
        }

        private fun answer(exchange: HttpExchange, code: Int, json: String) {
            val bytes = json.toByteArray()
            exchange.responseHeaders.add("Content-Type", "application/json")
            exchange.sendResponseHeaders(code, bytes.size.toLong())
            exchange.responseBody.use { it.write(bytes) }
        }
    }

    /** A self-signed key pair in a PKCS12 file, and its certificate's pin. */
    class Keys(private val file: File) {
        private val store: KeyStore = KeyStore.getInstance("PKCS12").apply {
            file.inputStream().use { load(it, PASSWORD) }
        }

        val pin: String = Protocol.sha256(store.getCertificate(ALIAS).encoded)

        fun serverContext(): SSLContext {
            val keyManagers = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm())
                .apply { init(store, PASSWORD) }
                .keyManagers
            return SSLContext.getInstance("TLS").apply { init(keyManagers, null, null) }
        }

        companion object {
            private const val ALIAS = "gth"
            private val PASSWORD = "changeit".toCharArray()

            fun generate(file: File): Keys {
                val keytool = File(System.getProperty("java.home"), "bin/keytool").path
                val process = ProcessBuilder(
                    // EC P-256, as the receiver's certificate (docs/upload.md, "Pairing").
                    keytool, "-genkeypair", "-alias", ALIAS, "-keyalg", "EC",
                    "-groupname", "secp256r1", "-sigalg", "SHA256withECDSA",
                    "-dname", "CN=gth receive", "-validity", "2", "-storetype", "PKCS12",
                    "-keystore", file.path, "-storepass", String(PASSWORD),
                ).redirectErrorStream(true).start()
                val output = process.inputStream.bufferedReader().readText()
                check(process.waitFor() == 0) { "keytool failed: $output" }
                return Keys(file)
            }
        }
    }

    companion object {
        private val TOKEN = "a1".repeat(32)
        private val OFFERED = ByteArray(1_000_000) { (it * 31 + it / 256).toByte() }
        private lateinit var dir: File
        private lateinit var right: Keys
        private lateinit var wrong: Keys

        @BeforeClass
        @JvmStatic
        fun makeKeys() {
            dir = kotlin.io.path.createTempDirectory("gth-keys").toFile()
            right = Keys.generate(File(dir, "right.p12"))
            wrong = Keys.generate(File(dir, "wrong.p12"))
        }

        @AfterClass
        @JvmStatic
        fun removeKeys() {
            dir.deleteRecursively()
        }
    }
}
