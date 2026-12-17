package io.github.zoeyyoussef.gth.update

import android.content.Context
import android.content.pm.PackageInfo
import android.content.pm.PackageInstaller
import android.os.Build
import io.github.zoeyyoussef.gth.GthApp
import io.github.zoeyyoussef.gth.Storage
import io.github.zoeyyoussef.gth.upload.UploadState
import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Installs the downloaded release over this app with Android's [PackageInstaller]
 * (docs/android.md, "Updates"). Success ends this process, and [ReplacedReceiver] runs in
 * the new one; anything else comes back to [InstallReceiver]. Android itself refuses an APK
 * that isn't signed with this app's key or is an older version, and keeps the installed one.
 *
 * Every call blocks: never on the UI thread.
 */
object Installer {
    /** The session Android is installing, and what holds [GthApp.gameWorker] meanwhile. */
    private class Pending(val session: Int) {
        val answer = CountDownLatch(1)
    }

    @Volatile
    private var pending: Pending? = null

    fun installedVersion(context: Context): Long =
        versionCode(context.packageManager.getPackageInfo(context.packageName, 0))

    /** Whether the player turned on "install unknown apps" for this app. */
    fun allowed(context: Context): Boolean =
        context.packageManager.canRequestPackageInstalls()

    /** What holds the install of [release] up now, or null. */
    fun blocker(context: Context, release: AppRelease): UpdateGate.Blocker? {
        val storage = Storage(context)
        return UpdateGate.blocker(
            GthApp.gameOpen,
            UploadState(storage.recordingsDir).summary(),
            storage.filesDirFreeBytes(),
            release.size,
        )
    }

    /**
     * Installs without asking, if a release is ready, the app is out of sight, nothing holds
     * it up and Android is known to allow it. One try per release: after a failure, or if
     * Android wanted a yes after all, only Home's button tries it again.
     */
    fun installInBackground(context: Context) {
        val state = UpdateState(Storage(context).updateDir)
        val release = state.offer() ?: return
        // Before Android 12 every install asks.
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S || !allowed(context)) return
        install(context, release, tapped = false)
    }

    /** Home's button: Android may ask the player to confirm. */
    fun installNow(context: Context) {
        val state = UpdateState(Storage(context).updateDir)
        val release = state.offer() ?: return
        state.forgetAttempts()
        install(context, release, tapped = true)
    }

    /** One at a time: each abandons the sessions it finds. */
    @Synchronized
    private fun install(context: Context, release: AppRelease, tapped: Boolean) {
        val state = UpdateState(Storage(context).updateDir)
        val apk = state.apk(release)
        fun mayInstall() = state.isDownloaded(release) && blocker(context, release) == null &&
            (tapped || (GthApp.inBackground() && !state.tried(release)))
        if (!mayInstall()) return
        refusal(context, apk, release)?.let { return state.setFailure(release.sha256, it) }
        val installer = context.packageManager.packageInstaller
        try {
            // A try that was never confirmed, or that died with the process.
            for (old in installer.mySessions) installer.abandonSession(old.sessionId)
            val id = installer.createSession(params(context, apk))
            installer.openSession(id).use {
                it.openWrite("base.apk", 0, apk.length()).use { output ->
                    apk.inputStream().use { input -> input.copyTo(output) }
                    it.fsync(output)
                }
                // On the thread every game opens and closes on, held until Android answers:
                // no game can be open when the process ends, and one that is started
                // meanwhile opens once the install has failed.
                GthApp.gameWorker.submit {
                    if (!mayInstall()) return@submit it.abandon()
                    val waiting = Pending(id)
                    pending = waiting
                    it.commit(InstallReceiver.sender(context, release, tapped))
                    waiting.answer.await(ANSWER_SECONDS, TimeUnit.SECONDS)
                }.get()
            }
        } catch (error: Exception) {
            // IOException (disk full), SecurityException, IllegalStateException...: whatever
            // it is, this version of the app goes on working.
            state.setFailure(release.sha256, error.message ?: error.javaClass.simpleName)
        }
    }

    /** Android answered for [session]; an abandoned one's late answer frees nothing. */
    fun answered(session: Int) {
        pending?.takeIf { it.session == session }?.answer?.countDown()
    }

    private fun params(context: Context, apk: File): PackageInstaller.SessionParams {
        val params =
            PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
        params.setAppPackageName(context.packageName)
        params.setSize(apk.length())
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            params.setRequireUserAction(
                PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED,
            )
        }
        return params
    }

    /**
     * Why [apk] isn't [release] of this app, or null: said before Android is asked, so the
     * player is never shown a confirmation for it. The signature is checked by Android.
     */
    private fun refusal(context: Context, apk: File, release: AppRelease): String? {
        val info = context.packageManager.getPackageArchiveInfo(apk.path, 0)
        return when {
            info == null -> "the download isn't an app"
            info.packageName != context.packageName -> "it is another app (${info.packageName})"
            versionCode(info) != release.versionCode ->
                "it isn't the version the receiver named"
            else -> null
        }
    }

    @Suppress("DEPRECATION") // longVersionCode is API 28
    private fun versionCode(info: PackageInfo): Long =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) info.longVersionCode
        else info.versionCode.toLong()

    /** An install takes seconds; a game that waits for one shouldn't wait much longer. */
    private const val ANSWER_SECONDS = 60L
}
