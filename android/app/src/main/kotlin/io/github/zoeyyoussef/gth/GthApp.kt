package io.github.zoeyyoussef.gth

import android.app.Application
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

/** Process start: the native library gets its context, and the bundled files are laid out. */
class GthApp : Application() {
    override fun onCreate() {
        super.onCreate()
        Native.setContext(this)
        Storage(this).prepare()
    }

    companion object {
        /**
         * The one thread every [Native.open] and [Native.close] runs on, for the whole
         * process: a close queued by a screen that is going away always runs before the
         * next screen's open (one game at a time), and it outlives every activity, so a
         * load that finishes after its screen is gone can still be closed.
         */
        val gameWorker: ExecutorService = Executors.newSingleThreadExecutor()
    }
}
