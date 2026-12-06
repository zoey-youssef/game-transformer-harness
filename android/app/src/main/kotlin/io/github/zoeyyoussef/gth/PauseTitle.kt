package io.github.zoeyyoussef.gth

/**
 * The pause menu's title, saying why play stopped (docs/android.md, "Screens"). A rewind
 * sends `rewound` and then `paused`: the rewind's title is kept through that `paused`
 * instead of showing [PAUSED], until play goes on.
 */
object PauseTitle {
    const val PAUSED = "Paused"

    /**
     * The menu as the events left it: [shown] is its title, or null while it is hidden;
     * [kept] is the title the next `paused` shows instead of [PAUSED].
     */
    data class Menu(val shown: String?, val kept: String?)

    /** Hidden, nothing kept: before the first event. */
    val HIDDEN = Menu(null, null)

    /** The title after a [NativeEvent.Rewound] with this `cause`. */
    fun rewound(cause: String): String = when (cause) {
        "lives" -> "Lost a life, rewound: resume when ready"
        else -> "Rewound: resume when ready"
    }

    /** [menu] after [event]; events other than `rewound` and `paused` leave it as it is. */
    fun next(menu: Menu, event: NativeEvent): Menu = when (event) {
        is NativeEvent.Rewound -> rewound(event.cause).let { Menu(it, it) }
        // A rewind's `paused` follows its `rewound`: keep saying why.
        is NativeEvent.Paused ->
            if (event.paused) Menu(menu.kept ?: PAUSED, menu.kept) else HIDDEN
        else -> menu
    }
}
