package io.github.zoeyyoussef.gth

import android.app.Activity
import android.app.Application
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import io.github.zoeyyoussef.gth.update.Installer
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

/** Process start: the native library gets its context, and the bundled files are laid out. */
class GthApp : Application() {
    override fun onCreate() {
        super.onCreate()
        Native.setContext(this)
        Storage(this).prepare()
        registerActivityLifecycleCallbacks(visible)
    }

    /**
     * Counts the screens in sight. When the last one goes, an update that is ready installs
     * a little later, if nobody came back ([Installer.installInBackground]).
     */
    private val visible = object : ActivityLifecycleCallbacks {
        override fun onActivityStarted(activity: Activity) {
            started += 1
        }

        override fun onActivityStopped(activity: Activity) {
            started -= 1
            if (started == 0) ui.postDelayed(::installIfAway, AWAY_MS)
        }

        override fun onActivityCreated(activity: Activity, state: Bundle?) {}
        override fun onActivityResumed(activity: Activity) {}
        override fun onActivityPaused(activity: Activity) {}
        override fun onActivitySaveInstanceState(activity: Activity, state: Bundle) {}
        override fun onActivityDestroyed(activity: Activity) {}
    }

    private val ui = Handler(Looper.getMainLooper())

    private fun installIfAway() {
        if (inBackground()) updateWorker.execute { Installer.installInBackground(this) }
    }

    companion object {
        /**
         * The one thread every [Native.open] and [Native.close] runs on, for the whole
         * process: a close queued by a screen that is going away always runs before the
         * next screen's open (one game at a time), and it outlives every activity, so a
         * load that finishes after its screen is gone can still be closed.
         */
        val gameWorker: ExecutorService = Executors.newSingleThreadExecutor()

        /** Whether a game is open, played or paused. Written only on [gameWorker]. */
        @Volatile
        var gameOpen = false

        /** The screens in sight; written on the UI thread. */
        @Volatile
        private var started = 0

        /** Whether no screen of the app is in sight. */
        fun inBackground(): Boolean = started == 0

        private val updateWorker = Executors.newSingleThreadExecutor()

        /**
         * Longer than switching to another app and back by mistake, and shorter than Android
         * waits before it may freeze an app that is out of sight.
         */
        private const val AWAY_MS = 5_000L
    }
}
