package com.jarvismobile

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build

/**
 * Starts the always-listening service automatically when the phone reboots,
 * so you don't have to open the app after every restart for "always
 * listening" to actually mean always.
 */
class JarvisBootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == Intent.ACTION_BOOT_COMPLETED) {
            // Newer Android versions (14/15) restrict starting a microphone
            // service from the background at boot. When that happens this
            // must fail QUIETLY — an uncaught exception in a boot receiver
            // shows a "keeps stopping" error after every restart. If it's
            // refused, just open the Jarvis app once after a reboot and
            // listening starts from there.
            try {
                val serviceIntent = Intent(context, JarvisListenerService::class.java)
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.startForegroundService(serviceIntent)
                } else {
                    context.startService(serviceIntent)
                }
            } catch (e: Throwable) {
                // intentionally ignored — see comment above
            }
        }
    }
}
