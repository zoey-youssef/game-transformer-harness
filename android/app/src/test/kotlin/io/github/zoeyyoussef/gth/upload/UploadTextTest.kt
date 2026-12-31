package io.github.zoeyyoussef.gth.upload

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class UploadTextTest {
    private fun summary(refused: Int = 0, blocked: String? = null) = UploadState.Summary(
        waiting = 2,
        safe = 7,
        unverified = emptyList(),
        refused = List(refused) { UploadState.Problem("p$it", "refused", null) },
        lastContactMs = null,
        blocked = blocked,
    )

    @Test
    fun countsShowRefusedOnlyWhenThereAreSome() {
        val counts = "Recordings: 2 waiting for the server, 7 safe on it"
        assertEquals(counts, UploadText.counts(summary()))
        assertEquals("$counts, 1 refused", UploadText.counts(summary(refused = 1)))
    }

    @Test
    fun problemsAreListedWithTheServersDetail() {
        assertEquals("1 recording refused by the server: why", UploadText.refusedButton(1))
        assertEquals("3 recordings safe, not verified: why", UploadText.unverifiedButton(3))
        assertEquals(
            "a.gthrec\ndesynced: frame 3: differs\n\nb.gthrec\nrefused",
            UploadText.problems(
                listOf(
                    UploadState.Problem("a.gthrec", "desynced", "frame 3: differs"),
                    UploadState.Problem("b.gthrec", "refused", null),
                ),
            ),
        )
    }

    @Test
    fun lastContactReadsAsTimeAgo() {
        val now = 1_000_000_000L
        assertEquals("The server hasn't answered yet.", UploadText.lastContact(null, now))
        fun ago(ms: Long) = UploadText.lastContact(now - ms, now)
        assertEquals("The server last answered less than a minute ago.", ago(59_000))
        assertEquals("The server last answered 1 minute ago.", ago(61_000))
        assertEquals("The server last answered 5 minutes ago.", ago(300_000))
        assertEquals("The server last answered 3 hours ago.", ago(3 * 3_600_000))
        assertEquals("The server last answered 2 days ago.", ago(48 * 3_600_000))
    }

    @Test
    fun aBlockedPhoneIsExplained() {
        assertEquals(null, UploadText.blocked(summary()))
        val text = UploadText.blocked(summary(blocked = "unauthorized (401): bad token"))!!
        val why = "The server refused this phone (unauthorized (401): bad token)."
        assertTrue(text.startsWith(why))
    }

    @Test
    fun clearingSaysHowManyAndWhetherTheServerHasThem() {
        assertEquals("Delete 1 recording from the phone?", UploadText.clearTitle(1))
        assertEquals("Delete 4 recordings from the phone?", UploadText.clearTitle(4))
        assertTrue(UploadText.clearWarning(onServer = false).contains("may have no copy"))
        assertTrue(UploadText.clearWarning(onServer = true).contains("keeps its copies"))
    }

    @Test
    fun thePairingNamesTheServerAndWhereItLastWas() {
        assertEquals("Paired with the server.", UploadText.paired(true, null))
        assertEquals(
            "Paired with the server, last found at 192.0.2.7:47873.",
            UploadText.paired(true, Address("192.0.2.7", 47873)),
        )
        assertTrue(UploadText.paired(false, null).startsWith("Not paired with the server."))
        assertEquals("Server's address: found automatically", UploadText.addressButton(null))
        assertEquals("Refused by the server", UploadText.problemsTitle(onServer = false))
        val safe = "Safe on the server, not verified"
        assertEquals(safe, UploadText.problemsTitle(onServer = true))
    }

    /** Every text in the code, the screens' own too, which no other test here sees. */
    @Test
    fun noTextCallsTheServerAMac() {
        val texts = File("src/main").walk()
            .filter { it.extension == "kt" || it.name == "strings.xml" }
            .flatMap { it.readLines() }.map { it.trim() }
            .filterNot { it.startsWith("//") || it.startsWith("*") || it.startsWith("/*") }
            .map { it.substringBefore(" // ") }
            .toList()
        assertTrue("found no sources", texts.size > 1000)
        assertEquals(
            // The computer the phone is plugged into, to copy ROMs with adb.
            listOf("\"From the Mac, with the phone on USB (a ROM may have any name; \" +"),
            texts.filter { Regex("\\bMacs?\\b").containsMatchIn(it) },
        )
    }
}
