package io.github.zoeyyoussef.gth

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CollapseStateTest {
    /** Stands in for SharedPreferences: what one state saves, the next one loads. */
    private var stored: Set<String> = emptySet()

    private fun state() = CollapseState(load = { stored }, save = { stored = it })

    @Test
    fun startsExpanded() {
        assertFalse(state().isCollapsed("Arcade"))
    }

    @Test
    fun aToggleIsKeptForTheNextStart() {
        state().toggle("Arcade")
        state().toggle("NES")
        val next = state()
        assertTrue(next.isCollapsed("Arcade"))
        assertTrue(next.isCollapsed("NES"))
        assertFalse(next.isCollapsed("PC Engine"))
        assertEquals(setOf("Arcade", "NES"), stored)
    }

    @Test
    fun aSecondToggleExpandsAgain() {
        state().toggle("Arcade")
        state().toggle("Arcade")
        assertFalse(state().isCollapsed("Arcade"))
        assertEquals(emptySet<String>(), stored)
    }
}
