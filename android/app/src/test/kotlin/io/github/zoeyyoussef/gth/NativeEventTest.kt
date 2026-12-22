package io.github.zoeyyoussef.gth

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * The lines here are the exact text `crates/gth-android/src/events.rs` produces (its own
 * test asserts the same two), so a change on either side fails one of the two tests.
 */
class NativeEventTest {
    @Test
    fun parsesTheLinesTheNativeSideWrites() {
        val lines = "{\"type\":\"paused\",\"paused\":true}\n" +
            "{\"type\":\"rewound\",\"from\":400,\"to\":220,\"cause\":\"lives\"," +
            "\"clip\":\"/r/a-rewind-000.gthrec\"}\n"
        assertEquals(
            listOf(
                NativeEvent.Paused(true),
                NativeEvent.Rewound(400, 220, "lives", "/r/a-rewind-000.gthrec"),
            ),
            NativeEvent.parseLines(lines),
        )
    }

    @Test
    fun skipsWhatItDoesNotKnowAndTakesNothingFromNothing() {
        assertEquals(emptyList<NativeEvent>(), NativeEvent.parseLines(""))
        assertEquals(
            listOf(NativeEvent.Warning("w")),
            NativeEvent.parseLines(
                "{\"type\":\"from_the_future\",\"x\":1}\n{\"type\":\"warning\",\"message\":\"w\"}\n",
            ),
        )
    }

    @Test
    fun parsesAGameStatus() {
        val json = "[{\"id\":\"gunhed\",\"title\":\"Gunhed\",\"core\":\"mednafen_pce_fast\",\"content_file\":\"g.pce\"," +
            "\"has_content\":true,\"content_dir\":\"/r/roms\",\"missing_parents\":[],\"missing_bios\":[\"syscard3.pce\"]," +
            "\"has_core\":true,\"core_pinned\":true,\"has_resume\":false,\"error\":null}]"
        val game = GameStatus.parseList(json).single()
        assertEquals("gunhed", game.id)
        assertEquals("Gunhed", game.title)
        assertEquals("/r/roms", game.contentDir)
        assertEquals(false, game.ready)
        assertEquals("BIOS missing: syscard3.pce", game.missing())
    }
}
