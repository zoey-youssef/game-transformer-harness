package io.github.zoeyyoussef.gth.upload

import java.io.File
import org.json.JSONArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/** What the phone keeps about its uploads beside the recordings (docs/android.md, "Upload"). */
class UploadStateTest {
    @get:Rule
    val temp = TemporaryFolder()

    private lateinit var root: File
    private lateinit var state: UploadState

    @Before
    fun setUp() {
        root = temp.root
        state = UploadState(root)
    }

    private fun recording(name: String) = UploadFixtures.fakeRecording(root, "$name.gthrec")

    @Test
    fun aStatusIsReadBackAndOnlyForAnExistingRecording() {
        val a = recording("a")
        state.record(a, "stored", null, 5)
        assertEquals(UploadState.Entry("stored", null, 5), state.read(a.name))
        state.record(a, "desynced", "frame 3: differs", 6)
        assertEquals(UploadState.Entry("desynced", "frame 3: differs", 6), state.read(a.name))
        val gone = File(root, "gone.gthrec")
        state.record(gone, "stored", null, 7)
        assertNull(state.read(gone.name))
        File(root, "${a.name}.upload").writeText("{not json")
        assertNull(state.read(a.name))
    }

    @Test
    fun onlyCompleteRecordingsCount() {
        recording("a")
        File(recording("partial"), "meta.toml").delete()
        File(root, "loose.gthrec").writeText("a file, not a recording")
        assertEquals(listOf("a.gthrec"), state.recordings().map { it.name })
    }

    @Test
    fun theSummaryCountsEveryStatus() {
        recording("new")
        state.record(recording("up"), "uploading", null, 1)
        state.record(recording("st"), "stored", null, 1)
        state.record(recording("vg"), "verifying", null, 1)
        state.record(recording("de"), "desynced", "frame 1: x", 1)
        state.record(recording("un"), "unverifiable", "no ROM", 1)
        state.record(recording("re"), UploadState.REFUSED, "bad-recording (422): x", 1)
        state.record(recording("fu"), "from_the_future", null, 1)
        val summary = state.summary()
        assertEquals(3, summary.waiting) // new, uploading, unknown
        assertEquals(4, summary.safe) // stored, verifying, desynced, unverifiable
        assertEquals(
            listOf(
                UploadState.Problem("de.gthrec", "desynced", "frame 1: x"),
                UploadState.Problem("un.gthrec", "unverifiable", "no ROM"),
            ),
            summary.unverified,
        )
        assertEquals(
            listOf(UploadState.Problem("re.gthrec", UploadState.REFUSED, "bad-recording (422): x")),
            summary.refused,
        )
        assertNull(summary.lastContactMs)
    }

    @Test
    fun aVerifiedRecordingIsDeletedAndCountedOnce() {
        val a = recording("a")
        state.markVerified(a, 10)
        assertFalse(a.exists())
        assertFalse(File(root, "a.gthrec.upload").exists())
        assertEquals(1, state.summary().safe)
        assertFalse(state.finishVerified(a))
        state.reconcile()
        assertEquals(1, state.summary().safe)
    }

    @Test
    fun twoPassesVerifyingOneRecordingCountItOnce() {
        val a = recording("a")
        state.markVerified(a, 10)
        state.markVerified(a, 11) // a second pass that got "verified" too
        assertFalse(File(root, "a.gthrec.upload").exists())
        assertEquals(1, state.summary().safe)
    }

    @Test
    fun aRefusalOfThePhoneShowsUntilTheMacAcceptsARequest() {
        recording("a")
        state.blocked("unauthorized (401): bad token", PAIRED, 5)
        assertEquals("unauthorized (401): bad token", state.summary().blocked)
        state.reached(Address("192.168.1.9", 8765), 6)
        assertNull(state.summary().blocked)
        assertEquals(6L, state.summary().lastContactMs)
    }

    @Test
    fun aRefusalIsLiftedByPairingAgainOnly() {
        recording("a")
        assertFalse("nothing to lift", state.unblockIfRepaired(PAIRED))
        state.blocked("unauthorized (401): bad token", PAIRED, 5)
        assertFalse(state.unblockIfRepaired(PAIRED))
        assertFalse("not paired at all", state.unblockIfRepaired(null))
        assertEquals("unauthorized (401): bad token", state.summary().blocked)
        val again = Pairing("192.168.1.2", 8765, "2".repeat(64), "3".repeat(64), "Mac").id
        assertTrue(state.unblockIfRepaired(again))
        assertNull(state.summary().blocked)
    }

    @Test
    fun aRefusalHoldingNothingUpIsNotShown() {
        val a = recording("a")
        state.blocked("forbidden-peer (403): not on the LAN", PAIRED, 5)
        state.record(a, RecordingStatus.UPLOADING.wire, null, 6)
        assertEquals("forbidden-peer (403): not on the LAN", state.summary().blocked)
        state.record(a, RecordingStatus.STORED.wire, null, 7)
        assertNull("the only recording is safe", state.summary().blocked)
    }

    @Test
    fun aPairingsIdChangesWithItsTokenOrCertificateAndHidesTheToken() {
        val token = "0".repeat(64)
        val pairing = Pairing("192.168.1.2", 8765, token, "1".repeat(64), "Mac")
        assertTrue(Protocol.isKey(pairing.id))
        assertFalse(pairing.id.contains(token))
        assertEquals(pairing.id, pairing.copy(host = "10.0.0.5", name = "Other").id)
        assertNotEquals(pairing.id, pairing.copy(token = "2".repeat(64)).id)
        assertNotEquals(pairing.id, pairing.copy(certSha256 = "2".repeat(64)).id)
    }

    @Test
    fun aPassKilledAfterTheVerdictIsFinishedAtTheNextStart() {
        val a = recording("a")
        // markVerified's first half: the status file is written, the deletion never ran.
        File(root, "a.gthrec.upload").writeText("{\"status\":\"verified\",\"time\":1}")
        assertEquals(0, state.summary().waiting)
        assertEquals(emptyList<File>(), state.reconcile())
        assertFalse(a.exists())
        assertEquals(1, state.summary().safe)
    }

    @Test
    fun reconcileDropsOrphansAndListsWhatNeedsAPass() {
        recording("new")
        state.record(recording("st"), "stored", null, 1)
        state.record(recording("de"), "desynced", "x", 1)
        state.record(recording("un"), "unverifiable", "x", 1)
        state.record(recording("re"), UploadState.REFUSED, "x", 1)
        File(root, "orphan.gthrec.upload").writeText("{\"status\":\"stored\",\"time\":1}")
        assertEquals(
            listOf("new.gthrec", "re.gthrec", "st.gthrec", "un.gthrec"),
            state.reconcile().map { it.name },
        )
        assertFalse(File(root, "orphan.gthrec.upload").exists())
    }

    @Test
    fun clearingDeletesTheRecordingsWithAStatus() {
        state.record(recording("d1"), "desynced", "x", 1)
        state.record(recording("un"), "unverifiable", "x", 1)
        state.record(recording("re"), UploadState.REFUSED, "x", 1)
        state.record(recording("st"), "stored", null, 1)
        recording("new")
        assertEquals(
            listOf("re.gthrec"),
            state.withStatus(setOf(UploadState.REFUSED)).map { it.name },
        )
        val unverified = state.withStatus(UploadState.UNVERIFIED)
        assertEquals(listOf("d1.gthrec", "un.gthrec"), unverified.map { it.name })
        unverified.forEach(state::delete)
        assertEquals(
            listOf("new.gthrec", "re.gthrec", "st.gthrec"),
            state.recordings().map { it.name },
        )
        assertFalse(File(root, "d1.gthrec.upload").exists())
        assertEquals("only the stored one", 1, state.summary().safe)
    }

    @Test
    fun theLastAddressIsRememberedAndTriedBeforeThePairings() {
        assertNull(state.lastAddress())
        state.reached(Address("192.168.1.9", 8765), 42)
        assertEquals(Address("192.168.1.9", 8765), state.lastAddress())
        assertEquals(42L, state.summary().lastContactMs)
        val pairing = Pairing("192.168.1.2", 8765, "0".repeat(64), "1".repeat(64), "Mac")
        assertEquals(
            listOf(
                Address("10.0.0.5", 8765),
                Address("192.168.1.9", 8765),
                Address("192.168.1.2", 8765),
            ),
            state.candidates(listOf(Address("10.0.0.5", 8765)), pairing),
        )
        assertTrue(File(root, "uploads.json").isFile)
        val fresh = UploadState(temp.newFolder())
        assertEquals(
            "no repeats",
            listOf(Address("192.168.1.2", 8765)),
            fresh.candidates(listOf(Address("192.168.1.2", 8765)), pairing),
        )
    }

    @Test
    fun aReceiverThatMovesIsFoundWithoutPairingAgain() {
        val pairing = Pairing("192.168.1.2", 8765, "0".repeat(64), "1".repeat(64), "Mac")
        val old = Address("192.168.1.9", 8765)
        val server = Address("server.home", 47873)
        state.reached(old, 1)
        state.setAlsoAt(listOf(server))
        val paired = Address("192.168.1.2", 8765)
        assertEquals(listOf(old, server, paired), state.candidates(emptyList(), pairing))
        // Once it answers at the new place, that comes first.
        state.reached(server, 2)
        assertEquals(listOf(server, paired), state.candidates(emptyList(), pairing))
        // The new one names no other address: the old list goes.
        state.setAlsoAt(emptyList())
        assertEquals(emptyList<Address>(), state.alsoAt())
        // Typed in Settings: before anything else, until it is taken back.
        val typed = Address("10.1.1.1", 47873)
        state.setManualAddress(typed)
        assertEquals(typed, UploadState(root).manualAddress())
        assertEquals(listOf(typed, server, paired), state.candidates(emptyList(), pairing))
        state.setManualAddress(null)
        assertNull(state.manualAddress())
        assertEquals(listOf(server, paired), state.candidates(emptyList(), pairing))
    }

    @Test
    fun onlyAHostAndAPortAreAnAddress() {
        assertEquals(Address("server.home", 47873), Address.parse(" server.home ", 47873))
        assertEquals(Address("10.0.0.2", 81), Address.parse("10.0.0.2:81", 47873))
        val bad = listOf("", "a b", "host:", "host:0", "host:70000", "https://x", "a/b", "-x", "u@h")
        for (text in bad) assertNull(text, Address.parse(text, 47873))
        val listed = JSONArray("""[{"host":"a","port":1},{"host":"b/c","port":1},7,{"host":"d"}]""")
        assertEquals(listOf(Address("a", 1)), Address.parseList(listed))
        assertEquals(listOf(Address("a", 1)), Address.parseList(Address.toJson(listOf(Address("a", 1)))))
    }

    private companion object {
        val PAIRED = Pairing("192.168.1.2", 8765, "0".repeat(64), "1".repeat(64), "Mac").id
    }
}
