package io.github.zoeyyoussef.gth.upload

/** What Home and Settings say about the uploads. Pure Kotlin (`UploadTextTest`). */
object UploadText {
    /** Home's line. The safe ones include those the phone deleted, so nothing seems to vanish. */
    fun counts(summary: UploadState.Summary): String {
        val parts = mutableListOf(
            "${summary.waiting} waiting for the Mac",
            "${summary.safe} safe on it",
        )
        if (summary.refused.isNotEmpty()) parts += "${summary.refused.size} refused"
        return "Recordings: " + parts.joinToString(", ")
    }

    /** Home's and Settings' button for the recordings the Mac won't take. */
    fun refusedButton(count: Int): String = "${recordings(count)} refused by the Mac: why"

    /** Settings' one line about the Mac's checks: those recordings are safe all the same. */
    fun unverifiedButton(count: Int): String = "${recordings(count)} safe, not verified: why"

    private fun recordings(count: Int) = if (count == 1) "1 recording" else "$count recordings"

    /** One paragraph per recording: its name, its status and the Mac's detail. */
    fun problems(problems: List<UploadState.Problem>): String =
        problems.joinToString("\n\n") { problem ->
            "${problem.name}\n${problem.status}" + (problem.detail?.let { ": $it" } ?: "")
        }

    /** Home's and Settings' warning while the Mac refuses this phone, or null. */
    fun blocked(summary: UploadState.Summary): String? = summary.blocked?.let {
        "The Mac refused this phone ($it). Uploads wait until it accepts it again: join " +
            "its network, or pair again if its receiver was set up again (uploads restart " +
            "when the app shows its games again)."
    }

    /** Settings' line about the Mac's last answer, as minutes or hours ago. */
    fun lastContact(lastContactMs: Long?, nowMs: Long): String {
        if (lastContactMs == null) return "The Mac hasn't answered yet."
        val minutes = (nowMs - lastContactMs).coerceAtLeast(0) / 60_000
        val ago = when {
            minutes < 1 -> "less than a minute ago"
            minutes == 1L -> "1 minute ago"
            minutes < 120 -> "$minutes minutes ago"
            minutes < 48 * 60 -> "${minutes / 60} hours ago"
            else -> "${minutes / (24 * 60)} days ago"
        }
        return "The Mac last answered $ago."
    }

    /** Settings' button for the receiver's address typed by hand, null when there is none. */
    fun addressButton(manual: Address?): String =
        "Receiver's address: " + (manual?.toString() ?: "found automatically")

    const val ADDRESS_HELP =
        "Only needed if the receiver moved and the phone can't find it. It must be the " +
            "receiver this phone is paired with: nothing is sent to any other."

    /** Settings' title for deleting the phone's copies of [count] recordings. */
    fun clearTitle(count: Int): String = "Delete ${recordings(count)} from the phone?"

    /** What that loses: [onMac] says whether the Mac holds them. */
    fun clearWarning(onMac: Boolean): String =
        "They are deleted from the phone for good. " +
            if (onMac) "The Mac keeps its copies." else "The Mac refused them, so it may have no copy."
}
