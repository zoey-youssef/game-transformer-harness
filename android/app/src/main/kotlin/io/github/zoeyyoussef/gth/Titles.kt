package io.github.zoeyyoussef.gth

/**
 * Every game's title by id, for the screens that only know the id. Home fills it each time
 * it has loaded the game list; before that, or for a game no longer in it, the id itself is
 * shown.
 */
object Titles {
    @Volatile
    private var byId: Map<String, String> = emptyMap()

    fun update(games: List<GameStatus>) {
        byId = games.associate { it.id to it.title }
    }

    fun of(id: String): String = byId[id] ?: id
}
