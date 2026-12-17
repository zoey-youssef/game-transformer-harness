package io.github.zoeyyoussef.gth.update

import io.github.zoeyyoussef.gth.update.UpdateWorker.Companion.fetch
import io.github.zoeyyoussef.gth.update.UpdateWorker.Fetched
import io.github.zoeyyoussef.gth.upload.Address
import io.github.zoeyyoussef.gth.upload.Protocol
import io.github.zoeyyoussef.gth.upload.UploadRefused
import io.github.zoeyyoussef.gth.upload.UploadState
import java.io.File
import java.io.IOException
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/** One pass for the app's next version, and what it leaves on disk ([UpdateState]). */
class UpdateFetchTest {
    @get:Rule
    val temp = TemporaryFolder()

    private lateinit var dir: File
    private lateinit var state: UpdateState
    private lateinit var uploads: UploadState
    private val client = FakeOffers()

    @Before
    fun setUp() {
        dir = File(temp.root, "update")
        state = UpdateState(dir)
        uploads = UploadState(temp.newFolder("recordings"))
    }

    private fun run(installed: Long = 2000, free: Long = Long.MAX_VALUE) =
        fetch(client, state, uploads, installed, { free }) { false }

    @Test
    fun aNewerReleaseIsDownloadedOnceAndKept() {
        client.offer(release("0.2.1", 2001, APK), listOf(Address("server.home", 47873)))
        assertEquals(Fetched.READY, run())
        val release = state.offer()!!
        assertArrayEquals(APK, state.apk(release).readBytes())
        assertFalse(state.part(release).exists())
        assertEquals(listOf(Address("server.home", 47873)), uploads.alsoAt())
        assertEquals(Fetched.READY, run())
        assertEquals("not fetched again", 1, client.downloads)
    }

    @Test
    fun theInstalledVersionOrAnOlderOneIsNoUpdate() {
        client.offer(release("0.2.0", 2000, APK))
        assertEquals(Fetched.NOTHING, run(installed = 2000))
        assertEquals(Fetched.NOTHING, run(installed = 2001))
        assertNull(state.offer())
        assertEquals(0, client.downloads)
    }

    @Test
    fun aLostConnectionKeepsWhatCame() {
        val release = release("0.2.1", 2001, APK)
        client.offer(release)
        client.cutAfter = 3
        assertEquals(Fetched.AGAIN, run())
        assertEquals(3, state.downloaded(release))
        assertFalse(state.isDownloaded(release))
        client.cutAfter = null
        assertEquals(Fetched.READY, run())
        assertEquals("went on where it stopped", 3L, client.resumedFrom)
    }

    @Test
    fun aNewReleaseReplacesAHalfDownloadedOne() {
        val old = release("0.2.1", 2001, APK)
        client.offer(old)
        client.cutAfter = 3
        run()
        client.cutAfter = null
        val next = "another build".toByteArray()
        client.offer(release("0.2.2", 2002, next), bytes = next)
        assertEquals(Fetched.READY, run())
        assertFalse(state.part(old).exists())
        assertEquals("0.2.2", state.offer()!!.versionName)
    }

    @Test
    fun withoutRoomNothingIsFetched() {
        val release = release("0.2.1", 2001, APK)
        client.offer(release)
        assertEquals(
            Fetched.NOTHING,
            run(free = UpdateGate.downloadBytes(release.size) - 1),
        )
        assertEquals(0, client.downloads)
        assertEquals("Home can say why", release, state.offer())
        assertEquals(Fetched.READY, run(free = UpdateGate.downloadBytes(release.size)))
    }

    @Test
    fun aReceiverWithoutOffersChangesNothing() {
        val release = release("0.2.1", 2001, APK)
        client.offer(release)
        run()
        client.failure = UploadRefused(404, "not-found", "no such path")
        assertEquals(Fetched.NOTHING, run())
        assertTrue(state.isDownloaded(release))
        client.failure = IOException("asleep")
        assertEquals(Fetched.AGAIN, run())
        assertTrue(state.isDownloaded(release))
    }

    @Test
    fun aReleaseTheReceiverTookBackIsForgotten() {
        client.offer(release("0.2.1", 2001, APK))
        run()
        client.offer(null)
        assertEquals(Fetched.NOTHING, run())
        assertEquals(listOf("update.json"), dir.list()!!.toList())
    }

    @Test
    fun aFailedInstallIsRememberedForThatReleaseOnly() {
        val release = release("0.2.1", 2001, APK)
        client.offer(release)
        run()
        assertFalse(state.tried(release))
        state.setFailure(release.sha256, "another signer")
        assertEquals("another signer", UpdateState(dir).failure(release))
        assertTrue(state.tried(release))
        assertNull(state.failure(release.copy(sha256 = "0".repeat(64))))
        state.forgetAttempts()
        assertFalse(state.tried(release))
        state.setAsked(release.sha256)
        assertTrue(state.tried(release))
    }

    @Test
    fun theNewVersionDeletesTheApkItCameFrom() {
        val release = release("0.2.1", 2001, APK)
        client.offer(release)
        run()
        state.dropInstalled(2000)
        assertTrue("still the old version", state.isDownloaded(release))
        state.dropInstalled(2001)
        assertFalse(state.apk(release).exists())
        assertNull(state.offer())
    }

    @Test
    fun aDamagedStateFileIsNoOffer() {
        client.offer(release("0.2.1", 2001, APK))
        run()
        File(dir, "update.json").writeText("{half")
        assertNull(state.offer())
        File(dir, "update.json").writeText("""{"offer": {"version_name": "../x"}}""")
        assertNull(state.offer())
        assertEquals(Fetched.READY, run())
    }

    /** The receiver: one release, whose download may be cut off. */
    private class FakeOffers : OfferClient {
        var failure: Exception? = null
        var cutAfter: Int? = null
        var downloads = 0
        var resumedFrom = 0L
        private var answer = AppOffer(null, emptyList())
        private var bytes = APK

        fun offer(release: AppRelease?, alsoAt: List<Address> = emptyList(), bytes: ByteArray = APK) {
            answer = AppOffer(release, alsoAt)
            this.bytes = bytes
        }

        override fun app(): AppOffer = failure?.let { throw it } ?: answer

        override fun games(): GameOffer = throw AssertionError("the app's pass asks for no games")

        override fun download(
            path: String,
            sha256: String,
            size: Long,
            part: File,
            stopped: () -> Boolean,
        ): Boolean {
            assertEquals("app/$sha256", path)
            downloads += 1
            resumedFrom = part.length()
            val rest = bytes.drop(part.length().toInt())
            part.appendBytes(rest.take(cutAfter ?: rest.size).toByteArray())
            if (cutAfter != null) throw IOException("cut")
            return true
        }
    }

    private companion object {
        val APK = "an app".toByteArray()

        fun release(name: String, code: Long, bytes: ByteArray) =
            AppRelease(name, code, bytes.size.toLong(), Protocol.sha256(bytes))
    }
}
