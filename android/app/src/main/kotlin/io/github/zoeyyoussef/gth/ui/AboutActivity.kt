package io.github.zoeyyoussef.gth.ui

import android.app.Activity
import android.os.Bundle
import android.widget.ScrollView
import android.widget.TextView
import io.github.zoeyyoussef.gth.Library
import io.github.zoeyyoussef.gth.Licences
import io.github.zoeyyoussef.gth.Native
import java.io.File

/**
 * About (docs/android.md, "Cores and licences"): the harness build, then each core
 * cores.lock pins with its licence and source link, and the notices themselves, read from
 * the APK's assets. A core-bundled APK is published only by the release workflow,
 * with these notices; they are shown all the same.
 */
class AboutActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val text = TextView(this)
        text.setPadding(32, 96, 32, 32)
        text.setTextIsSelectable(true)
        text.text = content()
        val scroll = ScrollView(this)
        scroll.addView(text)
        setContentView(scroll)
    }

    private fun asset(path: String): String =
        assets.open(path).bufferedReader().use { it.readText() }

    private fun content(): String {
        val lock = asset("cores.lock")
        val libs = File(applicationInfo.nativeLibraryDir)
        // The pinned cores, and the test core of a -Pgth.testCore=true build.
        val bundled = (Licences.sources(lock).map { it.core } + Library.TEST_CORE)
            .filter { File(libs, "lib${it}_libretro.so").isFile }
        val notices = Licences.byCore.values.distinct().joinToString("\n\n") { licence ->
            "──── ${licence.name} (${licence.asset}) ────\n\n" +
                asset("licences/${licence.asset}")
        }
        return "gth play\n\nBuild: ${Native.buildInfo()}\n\n" +
            "The harness: MIT licence (below).\n\n" +
            "Cores in this build: " +
            (if (bundled.isEmpty()) "none" else bundled.joinToString()) + "\n\n" +
            "The cores an APK may bundle, each built from the source at its pinned " +
            "commit:\n\n" + Licences.summary(lock) + "\n\n" +
            "──── gth (MIT) ────\n\n" + asset("LICENSE") + "\n\n" + notices
    }
}
