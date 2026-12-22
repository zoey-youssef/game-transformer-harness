package io.github.zoeyyoussef.gth.upload

import io.github.zoeyyoussef.gth.GameStatus
import io.github.zoeyyoussef.gth.update.GameFetcher
import io.github.zoeyyoussef.gth.update.GamesState
import io.github.zoeyyoussef.gth.update.UpdateState
import io.github.zoeyyoussef.gth.update.UpdateWorker
import io.github.zoeyyoussef.gth.update.UpdateWorker.Fetched
import java.io.File
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/**
 * The app's upload client against the real receiver (docs/upload.md, "Testing the join"):
 * [UploadWorker.step] over [HttpsUploadClient], with the pairing `gth receive pair` writes
 * and a recording the Python side just made, until it is safe there, then (as when the app
 * opens again) until the receiver answers `verified`. Only
 * the Android framework is left out: WorkManager (the passes are this test's loop) and mDNS
 * discovery (the candidates are the pairing's address, as when discovery finds nothing).
 *
 * The second test downloads what the same receiver offers, an app release and the files of the
 * test core's game, over the same client ([UpdateWorker.fetch], [GameFetcher]).
 *
 * Runs only under `scripts/upload-join.sh`, which starts the receiver (`tests/upload_join.py`)
 * and sets `GTH_UPLOAD_JOIN` to its work directory; skipped otherwise.
 */
class UploadJoinTest {
    @get:Rule
    val temp = TemporaryFolder()

    @Test
    fun theAppUploadsARecordingThatTheReceiverVerifies() {
        val join = System.getenv("GTH_UPLOAD_JOIN")
        assumeTrue("GTH_UPLOAD_JOIN is unset: run scripts/upload-join.sh", join != null)
        val work = File(join!!)
        val ready = JSONObject(File(work, "ready.json").readText())
        val pairing = Pairing.load(File(work, "pairing.json"))
        assertNotNull("the app can't read the receiver's pairing.json", pairing)
        pairing!!

        // The phone's recordings directory, holding a copy: the pass deletes it once verified.
        val source = File(ready.getString("recording"))
        val dir = File(temp.newFolder("recordings"), source.name)
        source.copyRecursively(dir)
        val state = UploadState(dir.parentFile!!)

        // One client per pass, as the worker makes them; passes until `verified`. The
        // first ones may find the receiver not listening yet (a Wait, as on the phone).
        val seen = mutableListOf<RecordingStatus?>()
        val deadline = System.nanoTime() + DEADLINE_NS
        var outcome: UploadWorker.Outcome
        while (true) {
            val client = HttpsUploadClient(
                pairing,
                addresses = { state.candidates(emptyList(), pairing) },
                onReached = { state.reached(it, System.currentTimeMillis()) },
            )
            outcome = UploadWorker.step(dir, client)
            when (outcome) {
                is UploadWorker.Outcome.Done -> {
                    seen += outcome.report.status
                    if (outcome.report.status == RecordingStatus.VERIFIED) break
                }
                is UploadWorker.Outcome.Wait -> seen += outcome.report?.status
                else -> fail("the receiver refused the app's upload: $outcome")
            }
            if (System.nanoTime() > deadline) fail("not verified in time; saw $seen")
            Thread.sleep(PASS_INTERVAL_MS)
        }
        val report = (outcome as UploadWorker.Outcome.Done).report
        assertEquals("passes saw $seen", RecordingStatus.VERIFIED, report.status)
        assertEquals(Address(pairing.host, pairing.port), state.lastAddress())

        // The receiver holds what export reads, byte for byte what the phone had.
        val verified = File(ready.getString("inbox"), "verified/testcore/${dir.name}")
        for (name in Protocol.FILE_NAMES) {
            val phone = Protocol.sha256(File(dir, name))
            assertEquals(name, phone, Protocol.sha256(File(verified, name)))
        }

        // What the worker does on `verified`: the phone's copy goes, and is counted.
        state.markVerified(dir, System.currentTimeMillis())
        assertFalse("the phone's copy is deleted", dir.exists())
        assertEquals(1, state.summary().safe)
        assertTrue(source.isDirectory)
    }

    @Test
    fun theAppDownloadsAReleaseAndAGamesFiles() {
        val join = System.getenv("GTH_UPLOAD_JOIN")
        assumeTrue("GTH_UPLOAD_JOIN is unset: run scripts/upload-join.sh", join != null)
        val ready = JSONObject(File(join!!, "ready.json").readText())
        val pairing = Pairing.load(File(join, "pairing.json"))!!
        val uploads = UploadState(temp.newFolder("recordings"))
        val client = HttpsUploadClient(pairing, { uploads.candidates(emptyList(), pairing) })

        val updates = UpdateState(File(temp.root, "update"))
        until(Fetched.READY) {
            UpdateWorker.fetch(client, updates, uploads, 2000, { Long.MAX_VALUE }) { false }
        }
        val release = updates.offer()!!
        assertEquals("0.2.1", release.versionName)
        val apk = File(ready.getString("apk"))
        assertEquals(Protocol.sha256(apk), Protocol.sha256(updates.apk(release)))

        // The phone has none of the game's files; it wants its BIOS files by game.toml's names.
        val files = ready.getJSONObject("games")
        val bios = files.keys().asSequence().filter { it.startsWith("system/") }
            .map { it.removePrefix("system/") }.toList()
        val game = GameStatus(
            "testcore", "Test Core", "gth_testcore", "testcore.gthc", hasContent = false, contentDir = null,
            missingParents = emptyList(), missingBios = bios, hasCore = true, corePinned = true,
            hasResume = false, error = null,
        )
        val external = temp.newFolder("external")
        val state = GamesState(File(temp.root, "received.json"))
        until(Fetched.READY) { // not at once: the receiver hashes its files first
            GameFetcher(client, state, external, { Long.MAX_VALUE }, { false }, { false })
                .run(listOf(game))
        }
        assertEquals(1, state.arrived())
        val got = external.walk().filter { it.isFile }
            .associate { it.relativeTo(external).path to Protocol.sha256(it) }
        val want = files.keys().asSequence()
            .associateWith { Protocol.sha256(File(files.getString(it))) }
        assertEquals(want, got)
    }

    /** Passes, as the worker makes them, until one ends with [wanted]. */
    private fun until(wanted: Fetched, pass: () -> Fetched) {
        val deadline = System.nanoTime() + DEADLINE_NS
        while (true) {
            val fetched = pass()
            if (fetched == wanted) return
            if (System.nanoTime() > deadline) fail("the last pass ended $fetched, not $wanted")
            Thread.sleep(PASS_INTERVAL_MS)
        }
    }

    private companion object {
        /** The verify replays a few hundred frames; this is the receiver's start, mostly. */
        const val DEADLINE_NS = 120_000_000_000L
        const val PASS_INTERVAL_MS = 200L
    }
}
