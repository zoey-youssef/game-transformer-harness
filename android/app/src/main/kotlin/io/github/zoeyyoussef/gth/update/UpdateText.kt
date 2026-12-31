package io.github.zoeyyoussef.gth.update

/** What Home says about an update and the games on their way. Pure Kotlin (`UpdateGateTest`). */
object UpdateText {
    /** A line and, when the player can do something about it, a button. */
    data class Shown(val line: String?, val button: String?)

    /**
     * For [release], of which [downloaded] bytes are here, which [blocker] holds up and whose
     * last try ended as [failure] says.
     */
    fun home(
        release: AppRelease,
        downloaded: Long,
        blocker: UpdateGate.Blocker?,
        failure: String?,
    ): Shown {
        val name = "Update ${release.versionName}"
        val space = (blocker as? UpdateGate.Blocker.Space)?.let {
            "$name needs ${megabytes(it.bytes)} of free space."
        }
        return when {
            downloaded < release.size -> Shown(
                space ?: "$name: downloading, ${downloaded * 100 / release.size}% of " +
                    megabytes(release.size),
                null,
            )
            blocker != null -> Shown(space ?: "$name is ready. ${until(blocker)}", null)
            failure != null -> Shown("$name didn't install: $failure", "Try update ${release.versionName} again")
            else -> Shown(null, "$name (the app closes; open it again after)")
        }
    }

    private fun until(blocker: UpdateGate.Blocker): String = when (blocker) {
        is UpdateGate.Blocker.Recordings ->
            "It installs once " +
                (if (blocker.count == 1) "1 recording is" else "${blocker.count} recordings are") +
                " safe on the server."
        else -> "It installs once no game is open."
    }

    /** What Home says about the game called [title], of whose files [here] bytes have come so far. */
    fun game(title: String, note: GamesState.Note, here: Long): Shown = when (note) {
        is GamesState.Note.Getting -> Shown(
            "Getting $title: ${here * 100 / note.bytes}% of ${megabytes(note.bytes)}",
            null,
        )
        is GamesState.Note.Large -> Shown(null, "Get $title (${megabytes(note.bytes)})")
        is GamesState.Note.Space ->
            Shown("$title can come from the server with ${megabytes(note.bytes)} of free space.", null)
        is GamesState.Note.Taken -> Shown(
            "$title can't come from the server: ${note.file} on the phone is another file, which the " +
                "app leaves alone. Rename or delete it.",
            null,
        )
    }

    fun megabytes(bytes: Long): String = "${(bytes + 999_999) / 1_000_000} MB"

    /** Before Android's "install unknown apps" screen, the first time. */
    const val ALLOW =
        "Android has to allow this app to install updates, once. Turn on \"Allow from this " +
            "source\" on the next screen, then come back here. Only updates signed with " +
            "this app's own key can be installed."
}
