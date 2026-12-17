package io.github.zoeyyoussef.gth.update

import java.io.File
import java.io.IOException
import org.json.JSONException
import org.json.JSONObject

/**
 * A small JSON object kept in [file], always written whole (aside, then renamed). Workers and
 * screens share it, so every change holds one lock for the process. A missing or damaged
 * file reads as empty: whatever it said is found out again.
 */
class JsonFile(private val file: File) {
    fun read(): JSONObject = try {
        if (file.isFile) JSONObject(file.readText()) else JSONObject()
    } catch (_: JSONException) {
        JSONObject()
    } catch (_: IOException) {
        JSONObject()
    }

    fun change(edit: (JSONObject) -> Unit) = synchronized(LOCK) {
        file.parentFile?.mkdirs()
        val json = read()
        edit(json)
        val aside = File("${file.path}.tmp")
        aside.writeText(json.toString())
        if (!aside.renameTo(file)) throw IOException("cannot write ${file.name}")
    }

    private companion object {
        val LOCK = Any()
    }
}
