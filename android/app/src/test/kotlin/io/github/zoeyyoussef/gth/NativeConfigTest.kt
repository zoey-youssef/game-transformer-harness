package io.github.zoeyyoussef.gth

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Test
import java.io.File

/**
 * The JSON [StorageLayout] builds for the native side is the JSON in
 * `src/test/resources/native/`, which `crates/gth-android/tests/contract.rs` parses as
 * `Native.open` and `Native.library` do: together, what Kotlin sends is what Rust accepts
 * (docs/android.md, "JNI contract"). Change a field on either side and one of the two tests
 * fails.
 */
class NativeConfigTest {
    // The directories a phone gives the app (`filesDir`, `getExternalFilesDir(null)`).
    private val layout = StorageLayout(
        files = File("/data/user/0/io.github.zoeyyoussef.gth/files"),
        external = File("/storage/emulated/0/Android/data/io.github.zoeyyoussef.gth/files"),
    )

    private fun fixture(name: String): JSONObject {
        val stream = NativeConfigTest::class.java.getResourceAsStream("/native/$name")
            ?: error("no fixture $name")
        return JSONObject(stream.use { it.readBytes().decodeToString() })
    }

    /** The same fields with the same values; numbers compared as numbers (3 is 3.0). */
    private fun assertSameJson(expected: JSONObject, actual: JSONObject) {
        // keys(), not keySet(): the tests compile against Android's org.json.
        val keys = { json: JSONObject -> json.keys().asSequence().toList().sorted() }
        assertEquals(keys(expected), keys(actual))
        for (key in keys(expected)) {
            val want = expected.get(key)
            val got = actual.get(key)
            if (want is Number && got is Number) {
                assertEquals(key, want.toDouble(), got.toDouble(), 0.0)
            } else {
                assertEquals(key, want, got)
            }
        }
    }

    @Test
    fun openConfigIsTheFixtureRustParses() {
        val built = layout.openConfigJson("gunhed", "tester", "CC-BY-4.0", rewindSeconds = 2.5f)
        assertSameJson(fixture("open-config.json"), JSONObject(built))
    }

    @Test
    fun libraryQueryIsTheFixtureRustParses() {
        assertSameJson(fixture("library-query.json"), JSONObject(layout.libraryQueryJson()))
    }
}
