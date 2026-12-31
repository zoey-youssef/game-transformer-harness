package io.github.zoeyyoussef.gth.update

import io.github.zoeyyoussef.gth.update.UpdateGate.Blocker
import io.github.zoeyyoussef.gth.upload.Address
import io.github.zoeyyoussef.gth.upload.UploadFixtures
import io.github.zoeyyoussef.gth.upload.UploadState
import org.json.JSONException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.fail
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/** When an update may install, what Home says about it, and the receiver's answer parsed. */
class UpdateGateTest {
    @get:Rule
    val temp = TemporaryFolder()

    private fun blocker(uploads: UploadState, open: Boolean = false, free: Long = PLENTY) =
        UpdateGate.blocker(open, uploads.summary(), free, RELEASE.size)

    @Test
    fun onlyRecordingsNotYetSafeHoldAnUpdateUp() {
        val uploads = UploadState(temp.root)
        assertNull(blocker(uploads))
        val waiting = listOf(null, "uploading", "from_the_future")
        for ((i, status) in waiting.withIndex()) {
            val dir = UploadFixtures.fakeRecording(temp.root, "w$i.gthrec")
            status?.let { uploads.record(dir, it, null, 1) }
            assertEquals("$status", Blocker.Recordings(1), blocker(uploads))
            uploads.delete(dir)
        }
        val safe = listOf("stored", "verifying", "desynced", "unverifiable")
        for (status in safe + UploadState.REFUSED) {
            val dir = UploadFixtures.fakeRecording(temp.root, "$status.gthrec")
            uploads.record(dir, status, "why", 1)
            assertNull(status, blocker(uploads))
        }
    }

    @Test
    fun anOpenGameAndAFullPhoneHoldItUp() {
        val uploads = UploadState(temp.root)
        assertEquals(Blocker.GameOpen, blocker(uploads, open = true))
        val needed = 3 * RELEASE.size + 600_000_000
        assertNull(blocker(uploads, free = needed))
        assertEquals(Blocker.Space(needed), blocker(uploads, free = needed - 1))
    }

    @Test
    fun homeSaysWhereTheUpdateIs() {
        fun home(downloaded: Long, blocker: Blocker? = null, failure: String? = null) =
            UpdateText.home(RELEASE, downloaded, blocker, failure)
        val whole = RELEASE.size
        assertEquals("Update 0.2.1: downloading, 50% of 60 MB", home(whole / 2).line)
        assertEquals(null, home(whole / 2).button)
        assertEquals(
            "Update 0.2.1 needs 380 MB of free space.",
            home(0, Blocker.Space(380_000_000)).line,
        )
        assertEquals(
            "Update 0.2.1 is ready. It installs once 2 recordings are safe on the server.",
            home(whole, Blocker.Recordings(2)).line,
        )
        assertEquals(null, home(whole, Blocker.GameOpen).button)
        assertEquals(null, home(whole).line)
        assertEquals("Update 0.2.1 (the app closes; open it again after)", home(whole).button)
        assertEquals("Update 0.2.1 didn't install: why", home(whole, failure = "why").line)
        assertEquals("Try update 0.2.1 again", home(whole, failure = "why").button)
    }

    @Test
    fun theOfferIsReadAsTheReceiverWritesIt() {
        val sha = "ab".repeat(32)
        val offer = AppOffer.parse(
            """{"release": {"version_name": "0.2.1", "version_code": 2001, "size": 5,
                "sha256": "$sha"}, "also_at": [{"host": "server.home", "port": 47873}]}""",
        )
        assertEquals(AppRelease("0.2.1", 2001, 5, sha), offer.release)
        assertEquals(listOf(Address("server.home", 47873)), offer.alsoAt)
        assertEquals(AppOffer(null, emptyList()), AppOffer.parse("""{"release": null}"""))
        val bad = listOf(
            """{"release": {"version_name": "0.2.1"}}""",
            """{"release": {"version_name": "0.2.1", "version_code": 1, "size": 5,
                "sha256": "../../x"}}""",
            "[]",
        )
        for (text in bad) {
            try {
                AppOffer.parse(text)
                fail("took $text")
            } catch (_: JSONException) {
                // expected
            }
        }
    }

    private companion object {
        val RELEASE = AppRelease("0.2.1", 2001, 60_000_000, "ab".repeat(32))
        const val PLENTY = 10_000_000_000
    }
}
