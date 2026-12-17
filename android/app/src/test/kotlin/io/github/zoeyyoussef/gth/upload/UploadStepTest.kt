package io.github.zoeyyoussef.gth.upload

import java.io.File
import java.io.IOException
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/** [UploadWorker.step] against a fake Mac: the retry and resume rules of docs/upload.md. */
class UploadStepTest {
    @get:Rule
    val temp = TemporaryFolder()

    private lateinit var dir: File
    private lateinit var mac: FakeMac

    @Before
    fun setUp() {
        dir = UploadFixtures.copyRecording(temp.root)
        mac = FakeMac()
    }

    private fun report(status: RecordingStatus, detail: String? = null) =
        StatusReport(status, emptyList(), detail)

    @Test
    fun aFreshRecordingSendsEveryFileInOrderThenCommits() {
        val outcome = UploadWorker.step(dir, mac)
        assertEquals(UploadWorker.Outcome.Done(report(RecordingStatus.STORED)), outcome)
        assertEquals(
            listOf("status") + Protocol.FILE_NAMES.map { "put $it" } + "commit",
            mac.calls,
        )
        assertEquals(setOf(UploadFixtures.KEY), mac.keys)
        assertEquals(UploadFixtures.NAME, JSONObject(mac.manifest!!).getString("dir_name"))
    }

    @Test
    fun aResumedUploadSendsOnlyWhatIsMissing() {
        mac.stored += listOf("game.toml", "start.state")
        UploadWorker.step(dir, mac)
        assertEquals(
            listOf("status", "put inputs.bin", "put checks.bin", "put meta.toml", "commit"),
            mac.calls,
        )
    }

    @Test
    fun allFilesThereButNoCommitCommitsAgain() {
        mac.stored += Protocol.FILE_NAMES
        mac.afterCommit = report(RecordingStatus.VERIFIED)
        val outcome = UploadWorker.step(dir, mac)
        assertEquals(UploadWorker.Outcome.Done(report(RecordingStatus.VERIFIED)), outcome)
        assertEquals(listOf("status", "commit"), mac.calls)
    }

    @Test
    fun aRecordingSafeOnTheMacEndsThePassWithoutUploading() {
        for (status in RecordingStatus.entries - RecordingStatus.UPLOADING) {
            mac.calls.clear()
            mac.fixed = report(status, "why")
            val outcome = UploadWorker.step(dir, mac)
            assertEquals(UploadWorker.Outcome.Done(report(status, "why")), outcome)
            assertEquals(listOf("status"), mac.calls)
        }
        mac.fixed = report(RecordingStatus.DESYNCED, "frame 9: differs")
        val outcome = UploadWorker.step(dir, mac) as UploadWorker.Outcome.Done
        assertEquals("frame 9: differs", outcome.report.detail)
        assertTrue("the step never deletes", dir.isDirectory)
    }

    @Test
    fun aMacThatLostARecordingIsSentItAgain() {
        mac.afterCommit = report(RecordingStatus.UNVERIFIABLE, "no ROM")
        UploadWorker.step(dir, mac)
        mac = FakeMac() // a new, empty inbox
        val outcome = UploadWorker.step(dir, mac)
        assertEquals(UploadWorker.Outcome.Done(report(RecordingStatus.STORED)), outcome)
        assertEquals(Protocol.FILE_NAMES.toSet(), mac.stored)
    }

    @Test
    fun aRefusedFileStopsBeforeTheCommit() {
        mac.refuse = "put inputs.bin"
        val outcome = UploadWorker.step(dir, mac)
        assertEquals(
            UploadWorker.Outcome.Refused("hash-mismatch (422): no"),
            outcome,
        )
        assertEquals(
            listOf("status", "put game.toml", "put start.state", "put inputs.bin"),
            mac.calls,
        )
    }

    @Test
    fun aPassOverlappingOneThatCommittedEndsWithTheCurrentStatus() {
        mac.otherPassCommitsDuring = "put inputs.bin"
        assertEquals(
            UploadWorker.Outcome.Done(report(RecordingStatus.STORED)),
            UploadWorker.step(dir, mac),
        )
        assertEquals(
            listOf("status") + Protocol.FILE_NAMES.map { "put $it" } + "commit",
            mac.calls,
        )
        mac = FakeMac().also {
            it.otherPassCommitsDuring = "put meta.toml"
            it.afterCommit = report(RecordingStatus.VERIFIED)
        }
        assertEquals(
            UploadWorker.Outcome.Done(report(RecordingStatus.VERIFIED)),
            UploadWorker.step(dir, mac),
        )
    }

    @Test
    fun aConflictIsARefusalOfTheRecording() {
        mac.refuse = "put start.state"
        mac.refuseStatus = 409
        assertTrue(UploadWorker.step(dir, mac) is UploadWorker.Outcome.Refused)
        assertEquals(listOf("status", "put game.toml", "put start.state"), mac.calls)
    }

    @Test
    fun aRefusalOfThePhoneBlocksThePassNotTheRecording() {
        for (status in listOf(401, 403, 404)) {
            mac = FakeMac().also {
                it.refuse = "status"
                it.refuseStatus = status
            }
            val outcome = UploadWorker.step(dir, mac)
            assertTrue("$status", outcome is UploadWorker.Outcome.Blocked)
        }
    }

    @Test
    fun aStoppedPassSendsNothingMore() {
        var requests = 0
        val outcome = UploadWorker.step(dir, mac) { ++requests > 3 }
        assertEquals(UploadWorker.Outcome.Wait(null), outcome)
        assertEquals(listOf("status", "put game.toml", "put start.state"), mac.calls)
    }

    @Test
    fun anUnreachableMacOrAnUnknownStatusIsARetry() {
        for (call in listOf("status", "put checks.bin", "commit")) {
            mac = FakeMac().also { it.fail = call }
            assertEquals(call, UploadWorker.Outcome.Wait(null), UploadWorker.step(dir, mac))
        }
        mac = FakeMac().also { it.unknown = true }
        assertEquals(UploadWorker.Outcome.Wait(null), UploadWorker.step(dir, mac))
    }

    @Test
    fun aMacAskingForAnUnknownFileIsRefused() {
        mac.fixed = StatusReport(RecordingStatus.UPLOADING, listOf("../evil"), null)
        assertTrue(UploadWorker.step(dir, mac) is UploadWorker.Outcome.Refused)
        assertEquals(listOf("status"), mac.calls)
    }

    @Test
    fun anIncompleteOrBadlyNamedRecordingIsNeverSent() {
        File(dir, "checks.bin").delete()
        assertTrue(UploadWorker.step(dir, mac) is UploadWorker.Outcome.Refused)
        val badName = UploadFixtures.fakeRecording(temp.root, "two words.gthrec")
        assertTrue(UploadWorker.step(badName, mac) is UploadWorker.Outcome.Refused)
        assertEquals(emptyList<String>(), mac.calls)
    }

    /** The Mac's side of docs/upload.md, in memory, with one recording. */
    class FakeMac : UploadClient {
        val calls = mutableListOf<String>()
        val keys = mutableSetOf<String>()
        val stored = mutableSetOf<String>()
        var manifest: String? = null
        var afterCommit = StatusReport(RecordingStatus.STORED, emptyList(), null)

        /** Answer every status request with this. */
        var fixed: StatusReport? = null

        /** The call (as in [calls]) that throws IOException, or refuses with [refuseStatus]. */
        var fail: String? = null
        var refuse: String? = null
        var refuseStatus = 422

        /**
         * The PUT (as in [calls]) during which another pass uploads everything and commits.
         * As docs/upload.md says, the same content again still answers 200, and a repeated
         * commit answers the current status.
         */
        var otherPassCommitsDuring: String? = null

        /** Answer statuses this build doesn't know. */
        var unknown = false

        private fun call(name: String) {
            calls += name
            if (name == fail) throw IOException("connection reset")
            if (name == refuse) throw UploadRefused(refuseStatus, "hash-mismatch", "no")
            if (name == otherPassCommitsDuring) {
                stored += Protocol.FILE_NAMES
                manifest = "committed by another pass"
            }
        }

        override fun status(key: String): StatusReport? {
            keys += key
            call("status")
            if (unknown) return null
            fixed?.let { return it }
            if (manifest != null) return afterCommit
            val missing = Protocol.FILE_NAMES.filter { it !in stored }
            return StatusReport(RecordingStatus.UPLOADING, missing, null)
        }

        override fun putFile(key: String, name: String, file: File, sha256: String) {
            keys += key
            call("put $name")
            check(Protocol.sha256(file) == sha256) { "X-Sha256 must be the file's" }
            stored += name
        }

        override fun commit(key: String, manifestJson: String): StatusReport? {
            keys += key
            call("commit")
            check(stored == Protocol.FILE_NAMES.toSet()) { "committed before every file" }
            val files = JSONObject(manifestJson).getJSONObject("files")
            val hashes = Protocol.FILE_NAMES.associateWith { files.getString(it) }
            if (Protocol.recordingKey(hashes) != key) {
                throw UploadRefused(422, "key-mismatch", "the key isn't the manifest's")
            }
            manifest = manifestJson
            return afterCommit
        }
    }
}
