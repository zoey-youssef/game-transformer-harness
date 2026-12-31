package io.github.zoeyyoussef.gth.upload

/**
 * What Home and Settings say about the uploads. Pure Kotlin (`UploadTextTest`). The machine the
 * receiver runs on is "the server" in every text, whatever it is.
 */
object UploadText {
    /** Home's line. The safe ones include those the phone deleted, so nothing seems to vanish. */
    fun counts(summary: UploadState.Summary): String {
        val parts = mutableListOf(
            "${summary.waiting} waiting for the server",
            "${summary.safe} safe on it",
        )
        if (summary.refused.isNotEmpty()) parts += "${summary.refused.size} refused"
        return "Recordings: " + parts.joinToString(", ")
    }

    /** Home's and Settings' button for the recordings the server won't take. */
    fun refusedButton(count: Int): String = "${recordings(count)} refused by the server: why"

    /** Settings' one line about the server's checks: those recordings are safe all the same. */
    fun unverifiedButton(count: Int): String = "${recordings(count)} safe, not verified: why"

    private fun recordings(count: Int) = if (count == 1) "1 recording" else "$count recordings"

    /** One paragraph per recording: its name, its status and the server's detail. */
    fun problems(problems: List<UploadState.Problem>): String =
        problems.joinToString("\n\n") { problem ->
            "${problem.name}\n${problem.status}" + (problem.detail?.let { ": $it" } ?: "")
        }

    /** Home's and Settings' warning while the server refuses this phone, or null. */
    fun blocked(summary: UploadState.Summary): String? = summary.blocked?.let {
        "The server refused this phone ($it). Uploads wait until it accepts it again: join " +
            "its network, or pair again if it was set up again (uploads restart " +
            "when the app shows its games again)."
    }

    /** Settings' line about the server's last answer, as minutes or hours ago. */
    fun lastContact(lastContactMs: Long?, nowMs: Long): String {
        if (lastContactMs == null) return "The server hasn't answered yet."
        val minutes = (nowMs - lastContactMs).coerceAtLeast(0) / 60_000
        val ago = when {
            minutes < 1 -> "less than a minute ago"
            minutes == 1L -> "1 minute ago"
            minutes < 120 -> "$minutes minutes ago"
            minutes < 48 * 60 -> "${minutes / 60} hours ago"
            else -> "${minutes / (24 * 60)} days ago"
        }
        return "The server last answered $ago."
    }

    /**
     * Settings' line about the pairing, and where the server last answered ([last]). Not the
     * pairing's own name and address: they are those of the machine the phone was paired with,
     * and the receiver may have moved since (docs/upload.md, "Moving the receiver").
     */
    fun paired(paired: Boolean, last: Address?): String = when {
        !paired ->
            "Not paired with the server. With the phone on USB, run on the computer that has " +
                "the server's certificate and token: gth receive pair --adb"
        last == null -> "Paired with the server."
        else -> "Paired with the server, last found at $last."
    }

    const val ADDRESS_TITLE = "Server's address"

    /** Settings' button for the server's address typed by hand, null when there is none. */
    fun addressButton(manual: Address?): String =
        "$ADDRESS_TITLE: " + (manual?.toString() ?: "found automatically")

    const val ADDRESS_HELP =
        "Only needed if the server moved and the phone can't find it. It must be the " +
            "server this phone is paired with: nothing is sent to any other."

    /** Settings' title for deleting the phone's copies of [count] recordings. */
    fun clearTitle(count: Int): String = "Delete ${recordings(count)} from the phone?"

    /** The title over those recordings: [onServer] says whether the server holds them. */
    fun problemsTitle(onServer: Boolean): String =
        if (onServer) "Safe on the server, not verified" else "Refused by the server"

    /** What deleting them loses. */
    fun clearWarning(onServer: Boolean): String =
        "They are deleted from the phone for good. " +
            if (onServer) "The server keeps its copies."
            else "The server refused them, so it may have no copy."
}
