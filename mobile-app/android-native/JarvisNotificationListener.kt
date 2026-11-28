package com.jarvismobile

import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification

/**
 * Captures incoming notifications so Jarvis can read them back to you.
 * Requires the user to manually grant "Notification access" for this app
 * in Android Settings → Apps → Special access — this cannot be requested
 * programmatically, by Android design.
 */
class JarvisNotificationListener : NotificationListenerService() {

    companion object {
        val recentNotifications = ArrayDeque<String>(20)
        // Kept so a native-module call can reach the live service instance to clear notifications.
        var activeInstance: JarvisNotificationListener? = null
    }

    override fun onListenerConnected() {
        super.onListenerConnected()
        activeInstance = this
    }

    override fun onListenerDisconnected() {
        super.onListenerDisconnected()
        activeInstance = null
    }

    override fun onNotificationPosted(sbn: StatusBarNotification) {
        val extras = sbn.notification.extras
        val title = extras.getCharSequence("android.title")?.toString() ?: ""
        val text = extras.getCharSequence("android.text")?.toString() ?: ""
        val entry = "$title: $text"
        synchronized(recentNotifications) {
            if (recentNotifications.size >= 20) recentNotifications.removeLast()
            recentNotifications.addFirst(entry)
        }
    }
}
