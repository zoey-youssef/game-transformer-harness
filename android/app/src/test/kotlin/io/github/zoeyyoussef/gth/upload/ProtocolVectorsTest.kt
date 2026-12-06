package io.github.zoeyyoussef.gth.upload

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * [Protocol]'s hand-written copies of the recording names against the shared vectors
 * (`upload/protocol-vectors.json`), which `crates/gth-record/tests/vectors.rs` checks against
 * Rust and `tests/receive/test_protocol.py` against the receiver (docs/upload.md, "Test
 * vectors").
 */
class ProtocolVectorsTest {
    private val vectors: JSONObject = run {
        val stream = javaClass.getResourceAsStream("/upload/protocol-vectors.json")
            ?: error("protocol-vectors.json isn't on the class path")
        JSONObject(stream.use { it.readBytes().toString(Charsets.UTF_8) })
    }

    private fun JSONArray.strings(): List<String> = (0 until length()).map { getString(it) }

    @Test
    fun theFileListIsRusts() {
        assertEquals(vectors.getJSONArray("file_names").strings(), Protocol.FILE_NAMES)
    }

    @Test
    fun theDirectoryNameRuleIsRusts() {
        val rule = vectors.getJSONObject("dir_name")
        assertEquals(rule.getString("suffix"), Protocol.DIR_SUFFIX)
        assertEquals(rule.getInt("max_bytes"), Protocol.MAX_DIR_NAME_BYTES)
        for (name in rule.getJSONArray("valid").strings()) {
            assertTrue(name, Protocol.isDirName(name))
        }
        for (name in rule.getJSONArray("invalid").strings()) {
            assertFalse(name, Protocol.isDirName(name))
        }
    }

    @Test
    fun theProtocolIsTheReceivers() {
        val protocol = vectors.getJSONObject("protocol")
        assertEquals(protocol.getInt("version"), Protocol.VERSION)
        assertEquals(protocol.getString("service_type"), Protocol.SERVICE_TYPE)
    }
}
