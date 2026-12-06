package io.github.zoeyyoussef.gth

/**
 * Which of Home's categories ([Library.Category]) the player collapsed, kept by [load] and
 * [save] (in the app, [Settings.collapse]: a string set in SharedPreferences), so the list
 * looks the same on the next start. Every category starts expanded.
 */
class CollapseState(
    private val load: () -> Set<String>,
    private val save: (Set<String>) -> Unit,
) {
    fun isCollapsed(category: String): Boolean = category in load()

    /** Collapses [category] if it was expanded, and the other way round. */
    fun toggle(category: String) {
        val collapsed = load()
        save(if (category in collapsed) collapsed - category else collapsed + category)
    }
}
