package io.github.zoeyyoussef.gth.upload

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.util.Log
import java.net.Inet4Address
import java.util.concurrent.CountDownLatch
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Finds the Mac on the LAN by mDNS (docs/upload.md, "Pairing"): the receiver advertises
 * [Protocol.SERVICE_TYPE] with TXT `v=1`. What it finds is only a hint: [HttpsUploadClient]
 * still requires the pinned certificate, and falls back to the last address that answered
 * and the pairing's own.
 *
 * Blocking, for a worker thread: [find] browses for [BROWSE_MS] in all (starting included),
 * then resolves what it saw one service at a time, [RESOLVE_MS] at most each (older Androids
 * refuse a second resolve while one runs).
 */
class Discovery(context: Context) {
    private val nsd = context.getSystemService(NsdManager::class.java)

    /** The IPv4 addresses advertising the receiver, nearest first as NSD reports them. */
    fun find(): List<Address> {
        val manager = nsd ?: return emptyList()
        val seen = LinkedBlockingQueue<NsdServiceInfo>()
        val started = CountDownLatch(1)
        val failed = AtomicBoolean(false)
        val listener = object : NsdManager.DiscoveryListener {
            override fun onDiscoveryStarted(serviceType: String) = started.countDown()
            override fun onServiceFound(service: NsdServiceInfo) {
                seen.add(service)
            }
            override fun onServiceLost(service: NsdServiceInfo) {}
            override fun onDiscoveryStopped(serviceType: String) {}
            override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) {
                Log.w(TAG, "mDNS browse failed: $errorCode")
                failed.set(true)
                started.countDown()
            }
            override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) {}
        }
        try {
            manager.discoverServices(Protocol.SERVICE_TYPE, NsdManager.PROTOCOL_DNS_SD, listener)
        } catch (error: IllegalArgumentException) {
            Log.w(TAG, "mDNS browse refused", error)
            return emptyList()
        }
        // One budget for starting and browsing: a pass waits [BROWSE_MS] at most here.
        val deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(BROWSE_MS)
        try {
            started.await(BROWSE_MS, TimeUnit.MILLISECONDS)
            if (failed.get()) return emptyList() // never started: nothing to stop
            val left = TimeUnit.NANOSECONDS.toMillis(deadline - System.nanoTime())
            if (left > 0) Thread.sleep(left)
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
        } finally {
            try {
                manager.stopServiceDiscovery(listener)
            } catch (_: IllegalArgumentException) {
                // never started
            }
        }
        return seen.toList().take(MAX_SERVICES).mapNotNull { resolve(manager, it) }.distinct()
    }

    @Suppress("DEPRECATION") // resolveService: its replacement is API 34; minSdk is 26
    private fun resolve(manager: NsdManager, service: NsdServiceInfo): Address? {
        val done = CountDownLatch(1)
        var found: Address? = null
        manager.resolveService(
            service,
            object : NsdManager.ResolveListener {
                override fun onServiceResolved(info: NsdServiceInfo) {
                    val version = info.attributes["v"]?.let { String(it, Charsets.UTF_8) }
                    val host = info.host
                    if (version == Protocol.VERSION.toString() && host is Inet4Address) {
                        found = Address(host.hostAddress ?: "", info.port)
                    }
                    done.countDown()
                }

                override fun onResolveFailed(info: NsdServiceInfo, errorCode: Int) {
                    done.countDown()
                }
            },
        )
        try {
            done.await(RESOLVE_MS, TimeUnit.MILLISECONDS)
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
        }
        return found?.takeIf { it.host.isNotEmpty() && it.port > 0 }
    }

    private companion object {
        const val TAG = "gth"
        const val BROWSE_MS = 2_000L
        const val RESOLVE_MS = 2_000L

        /** A home LAN has one receiver; a few more are tolerated, the pin picks the Mac. */
        const val MAX_SERVICES = 4
    }
}
