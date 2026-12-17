package io.github.zoeyyoussef.gth.upload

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
        val counts = "Recordings: 2 waiting for the Mac, 7 safe on it"
        assertEquals(counts, UploadText.counts(summary()))
        assertEquals("$counts, 1 refused", UploadText.counts(summary(refused = 1)))
    }

    @Test
    fun problemsAreListedWithTheMacsDetail() {
        assertEquals("1 recording refused by the Mac: why", UploadText.refusedButton(1))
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
        assertEquals("The Mac hasn't answered yet.", UploadText.lastContact(null, now))
        fun ago(ms: Long) = UploadText.lastContact(now - ms, now)
        assertEquals("The Mac last answered less than a minute ago.", ago(59_000))
        assertEquals("The Mac last answered 1 minute ago.", ago(61_000))
        assertEquals("The Mac last answered 5 minutes ago.", ago(300_000))
        assertEquals("The Mac last answered 3 hours ago.", ago(3 * 3_600_000))
        assertEquals("The Mac last answered 2 days ago.", ago(48 * 3_600_000))
    }

    @Test
    fun aBlockedPhoneIsExplained() {
        assertEquals(null, UploadText.blocked(summary()))
        val text = UploadText.blocked(summary(blocked = "unauthorized (401): bad token"))!!
        assertTrue(text.startsWith("The Mac refused this phone (unauthorized (401): bad token)."))
    }

    @Test
    fun clearingSaysHowManyAndWhetherTheMacHasThem() {
        assertEquals("Delete 1 recording from the phone?", UploadText.clearTitle(1))
        assertEquals("Delete 4 recordings from the phone?", UploadText.clearTitle(4))
        assertTrue(UploadText.clearWarning(onMac = false).contains("may have no copy"))
        assertTrue(UploadText.clearWarning(onMac = true).contains("keeps its copies"))
    }
}
