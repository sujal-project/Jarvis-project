package com.jarvismobile

import android.app.admin.DevicePolicyManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.database.Cursor
import android.net.Uri
import android.os.Build
import com.facebook.react.bridge.*

/**
 * Native module for the pieces React Native's JS API can't reach:
 * reading SMS, reading notifications, and locking the screen.
 *
 * Registration, permissions and manifest entries are applied automatically
 * by scripts/patch-android.js during the build — nothing to do by hand.
 * Two things Android only lets the USER switch on (no API can do it for you):
 * Notification access (for reading notifications) and Device admin (for
 * lock-screen) — see BUILD_APK.md's first-run checklist.
 */
class JarvisNativeModule(reactContext: ReactApplicationContext) :
    ReactContextBaseJavaModule(reactContext) {

    override fun getName() = "JarvisNative"

    @ReactMethod
    fun openAppByName(appName: String, promise: Promise) {
        /**
         * Opens ANY installed app by name — not a fixed list. Looks through
         * every installed app's real display name (what you'd see on your
         * home screen) for the closest match to what Jarvis heard, then
         * launches it exactly like tapping its icon.
         *
         * Needs QUERY_ALL_PACKAGES in the manifest to see every app on
         * Android 11+ — this is fine for your own sideloaded app, but the
         * Play Store restricts this permission for public apps, so this
         * only works as-is for a personal build, not one you'd publish.
         */
        try {
            val pm = reactApplicationContext.packageManager
            val installedApps = pm.getInstalledApplications(android.content.pm.PackageManager.GET_META_DATA)
            val target = appName.lowercase().trim()

            val match = installedApps
                .map { it to pm.getApplicationLabel(it).toString() }
                .filter { (_, label) -> label.isNotBlank() }
                .minByOrNull { (_, label) -> levenshtein(label.lowercase(), target) }

            if (match == null) {
                promise.resolve(false)
                return
            }
            val launchIntent = pm.getLaunchIntentForPackage(match.first.packageName)
            if (launchIntent != null) {
                reactApplicationContext.startActivity(launchIntent)
                promise.resolve(true)
            } else {
                promise.resolve(false) // matched an app with no launchable entry point
            }
        } catch (e: Exception) {
            promise.reject("OPEN_APP_FAILED", e.message, e)
        }
    }

    /** Simple "how different are these two strings" measure, used to find
     * the closest-matching installed app name to whatever Jarvis heard. */
    private fun levenshtein(a: String, b: String): Int {
        val dp = Array(a.length + 1) { IntArray(b.length + 1) }
        for (i in 0..a.length) dp[i][0] = i
        for (j in 0..b.length) dp[0][j] = j
        for (i in 1..a.length) {
            for (j in 1..b.length) {
                dp[i][j] = if (a[i - 1] == b[j - 1]) dp[i - 1][j - 1]
                else 1 + minOf(dp[i - 1][j], dp[i][j - 1], dp[i - 1][j - 1])
            }
        }
        return dp[a.length][b.length]
    }

    @ReactMethod
    fun startAlwaysListening(promise: Promise) {
        try {
            val intent = Intent(reactApplicationContext, JarvisListenerService::class.java)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                reactApplicationContext.startForegroundService(intent)
            } else {
                reactApplicationContext.startService(intent)
            }
            promise.resolve(true)
        } catch (e: Exception) {
            promise.reject("START_FAILED", e.message, e)
        }
    }

    @ReactMethod
    fun stopAlwaysListening(promise: Promise) {
        reactApplicationContext.stopService(Intent(reactApplicationContext, JarvisListenerService::class.java))
        promise.resolve(true)
    }

    @ReactMethod
    fun getLatestSms(promise: Promise) {
        try {
            val cursor: Cursor? = reactApplicationContext.contentResolver.query(
                Uri.parse("content://sms/inbox"),
                arrayOf("address", "body", "date"),
                null, null, "date DESC LIMIT 1"
            )
            cursor?.use {
                if (it.moveToFirst()) {
                    val result = Arguments.createMap()
                    result.putString("from", it.getString(it.getColumnIndexOrThrow("address")))
                    result.putString("body", it.getString(it.getColumnIndexOrThrow("body")))
                    promise.resolve(result)
                    return
                }
            }
            promise.resolve(null)
        } catch (e: SecurityException) {
            promise.reject("PERMISSION_DENIED", "READ_SMS permission not granted", e)
        }
    }

    @ReactMethod
    fun getRecentNotifications(promise: Promise) {
        val notifications = JarvisNotificationListener.recentNotifications
        val array = Arguments.createArray()
        notifications.forEach { array.pushString(it) }
        promise.resolve(array)
    }

    @ReactMethod
    fun clearNotifications(promise: Promise) {
        val instance = JarvisNotificationListener.activeInstance
        if (instance == null) {
            promise.reject("NO_LISTENER", "Notification listener not connected — grant Notification access in Settings first")
            return
        }
        instance.cancelAllNotifications()
        promise.resolve(true)
    }

    @ReactMethod
    fun lockScreen(promise: Promise) {
        try {
            val dpm = reactApplicationContext.getSystemService(Context.DEVICE_POLICY_SERVICE) as DevicePolicyManager
            val admin = ComponentName(reactApplicationContext, JarvisDeviceAdminReceiver::class.java)
            if (dpm.isAdminActive(admin)) {
                dpm.lockNow()
                promise.resolve(true)
            } else {
                promise.reject("NO_ADMIN", "Device admin not activated — user must enable it in Settings first")
            }
        } catch (e: Exception) {
            promise.reject("LOCK_FAILED", e)
        }
    }
}
