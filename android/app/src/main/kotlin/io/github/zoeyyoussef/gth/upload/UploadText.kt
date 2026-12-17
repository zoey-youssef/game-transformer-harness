package io.github.zoeyyoussef.gth.upload

/** What Home and Settings say about the uploads. Pure Kotlin (`UploadTextTest`). */
object UploadText {
    /** Home's line: every count, the zero ones too, so nothing seems to vanish. */
    fun counts(summary: UploadState.Summary): String {
        val parts = mutableListOf(
            "${summary.queued} waiting for the Mac",
            "${summary.uploaded} on the Mac being verified",
            "${summary.verified} verified",
            "${summary.desynced} desynced",
            "${summary.unverifiable} unverifiable",
        )
        if (summary.refused > 0) parts += "${summary.refused} refused"
        return "Recordings: " + parts.joinToString(", ")
    }

    fun problemsButton(summary: UploadState.Summary): String {
        val count = summary.problems.size
        return if (count == 1) "1 recording not verified: why"
        else "$count recordings not verified: why"
    }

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

    /** What Settings' confirmation says is lost by clearing the recordings with [status]. */
    fun clearWarning(status: String): String =
        "They are deleted from the phone for good. " + when (status) {
            UploadState.REFUSED ->
                "The Mac refused them, so it may have no copy: read why under the counts first."
            else -> "The Mac keeps its copies for the investigation."
        }

    /** Settings' button for clearing the recordings with [status] ([UploadState.PROBLEMS]). */
    fun clearButton(status: String, count: Int): String =
        "Delete $count $status recording" + if (count == 1) "" else "s"
}
