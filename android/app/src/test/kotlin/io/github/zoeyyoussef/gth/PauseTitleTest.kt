package io.github.zoeyyoussef.gth

import org.junit.Assert.assertEquals
import org.junit.Test

class PauseTitleTest {
    private fun shown(vararg events: NativeEvent): List<String?> =
        events.runningFold(PauseTitle.HIDDEN) { menu, event -> PauseTitle.next(menu, event) }
            .drop(1)
            .map { it.shown }

    private fun rewound(cause: String) = NativeEvent.Rewound(10, 0, cause, "clip")
    private val paused = NativeEvent.Paused(true)
    private val running = NativeEvent.Paused(false)
    private val lostALife = "Lost a life, rewound: resume when ready"

    @Test
    fun aRewindsPausedKeepsSayingWhy() {
        assertEquals(listOf(lostALife, lostALife), shown(rewound("lives"), paused))
        assertEquals(
            listOf("Rewound: resume when ready", "Rewound: resume when ready"),
            shown(rewound("manual"), paused),
        )
    }

    @Test
    fun resumingForgetsTheRewind() {
        assertEquals(
            listOf(lostALife, lostALife, null, PauseTitle.PAUSED),
            shown(rewound("lives"), paused, running, paused),
        )
    }

    @Test
    fun aPlainPauseSaysPaused() {
        assertEquals(
            listOf(PauseTitle.PAUSED, null, PauseTitle.PAUSED),
            shown(paused, running, paused),
        )
    }

    @Test
    fun otherEventsLeaveTheMenuAsItIs() {
        assertEquals(
            listOf(lostALife, lostALife),
            shown(rewound("lives"), NativeEvent.Warning("w")),
        )
    }
}
