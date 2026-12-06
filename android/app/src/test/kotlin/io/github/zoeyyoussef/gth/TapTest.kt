package io.github.zoeyyoussef.gth

import org.junit.Assert.assertEquals
import org.junit.Test

class TapTest {
    @Test
    fun pausesARunningGame() {
        assertEquals(Tap.HOLD, Tap.of(open = true, paused = false, dialogOpen = false))
    }

    @Test
    fun resumesAPausedGame() {
        assertEquals(Tap.RESUME, Tap.of(open = true, paused = true, dialogOpen = false))
    }

    @Test
    fun leavesTheGameAloneWhileADialogIsOpen() {
        assertEquals(Tap.NOTHING, Tap.of(open = true, paused = true, dialogOpen = true))
        assertEquals(Tap.NOTHING, Tap.of(open = true, paused = false, dialogOpen = true))
    }

    @Test
    fun doesNothingBeforeTheGameIsOpen() {
        assertEquals(Tap.NOTHING, Tap.of(open = false, paused = true, dialogOpen = false))
        assertEquals(Tap.NOTHING, Tap.of(open = false, paused = false, dialogOpen = false))
    }
}
