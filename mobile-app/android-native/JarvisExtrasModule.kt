package com.jarvismobile

import android.app.KeyguardManager
import android.app.NotificationManager
import android.content.BroadcastReceiver
import android.content.IntentFilter
import android.net.wifi.WifiManager
import android.content.Context
import android.content.Intent
import android.database.Cursor
import android.location.LocationManager
import android.media.AudioAttributes
import android.media.AudioManager
import android.media.MediaPlayer
import android.media.MediaRecorder
import android.media.RingtoneManager
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.provider.CallLog
import android.provider.ContactsContract
import android.provider.Settings
import android.telephony.PhoneStateListener
import android.telephony.TelephonyManager
import android.view.KeyEvent
import android.view.WindowManager
import com.facebook.react.bridge.*
import com.facebook.react.modules.core.DeviceEventManagerModule
import java.io.File

/**
 * Phone actions added after the command audit: ringer / Do Not Disturb,
 * screen timeout, keep-awake, wake screen, screen & location state, missed
 * calls, a real ringing alarm for "find my phone", media play/pause, short
 * microphone recordings, and incoming-caller detection.
 *
 * Android only lets the USER grant a few of these (Do Not Disturb access,
 * Modify system settings, Call log / Contacts / Phone permissions) — each
 * method that needs one returns a clear error telling you which.
 */
class JarvisExtrasModule(private val ctx: ReactApplicationContext) : ReactContextBaseJavaModule(ctx) {

    override fun getName() = "JarvisExtras"

    private val audio get() = ctx.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private val main = Handler(Looper.getMainLooper())
    private var player: MediaPlayer? = null
    private var recorder: MediaRecorder? = null
    private var callListener: PhoneStateListener? = null
    private var lockReceiver: BroadcastReceiver? = null
    private var wakeLock: PowerManager.WakeLock? = null
    private var wifiLock: WifiManager.WifiLock? = null

    // ---------------------------------------------------------------- ringer / DND
    private fun policyGranted(): Boolean {
        val nm = ctx.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        return Build.VERSION.SDK_INT < 23 || nm.isNotificationPolicyAccessGranted
    }

    private fun openPolicySettings() {
        val i = Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        ctx.startActivity(i)
    }

    @ReactMethod
    fun setRingerMode(mode: String, promise: Promise) {
        try {
            when (mode) {
                "silent" -> {
                    if (!policyGranted()) { openPolicySettings(); promise.reject("NO_POLICY_ACCESS", "Turn on Do Not Disturb access for Jarvis, then ask again."); return }
                    audio.ringerMode = AudioManager.RINGER_MODE_SILENT
                }
                "vibrate" -> audio.ringerMode = AudioManager.RINGER_MODE_VIBRATE
                else -> {
                    if (!policyGranted() && audio.ringerMode == AudioManager.RINGER_MODE_SILENT) { openPolicySettings(); promise.reject("NO_POLICY_ACCESS", "Turn on Do Not Disturb access for Jarvis, then ask again."); return }
                    audio.ringerMode = AudioManager.RINGER_MODE_NORMAL
                }
            }
            promise.resolve(true)
        } catch (e: Exception) { promise.reject("RINGER_ERROR", e.message) }
    }

    @ReactMethod
    fun setDnd(on: Boolean, promise: Promise) {
        try {
            if (!policyGranted()) { openPolicySettings(); promise.reject("NO_POLICY_ACCESS", "Turn on Do Not Disturb access for Jarvis, then ask again."); return }
            val nm = ctx.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            nm.setInterruptionFilter(if (on) NotificationManager.INTERRUPTION_FILTER_NONE else NotificationManager.INTERRUPTION_FILTER_ALL)
            promise.resolve(true)
        } catch (e: Exception) { promise.reject("DND_ERROR", e.message) }
    }

    // ---------------------------------------------------------------- screen
    @ReactMethod
    fun setScreenTimeout(ms: Double, promise: Promise) {
        try {
            if (!Settings.System.canWrite(ctx)) {
                ctx.startActivity(Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS, Uri.parse("package:" + ctx.packageName)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                promise.reject("NO_WRITE_SETTINGS", "Allow 'Modify system settings' for Jarvis, then ask again."); return
            }
            Settings.System.putInt(ctx.contentResolver, Settings.System.SCREEN_OFF_TIMEOUT, ms.toInt())
            promise.resolve(true)
        } catch (e: Exception) { promise.reject("TIMEOUT_ERROR", e.message) }
    }

    @ReactMethod
    fun keepAwake(on: Boolean, promise: Promise) {
        val act = currentActivity
        if (act == null) { promise.reject("NO_ACTIVITY", "Open the Jarvis app on the phone first — keep-awake works only while it is on screen."); return }
        act.runOnUiThread {
            if (on) act.window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            else act.window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        }
        promise.resolve(true)
    }

    @Suppress("DEPRECATION")
    @ReactMethod
    fun wakeScreen(promise: Promise) {
        try {
            val pm = ctx.getSystemService(Context.POWER_SERVICE) as PowerManager
            val wl = pm.newWakeLock(PowerManager.FULL_WAKE_LOCK or PowerManager.ACQUIRE_CAUSES_WAKEUP or PowerManager.ON_AFTER_RELEASE, "jarvis:wake")
            wl.acquire(5000)
            promise.resolve(true)
        } catch (e: Exception) { promise.reject("WAKE_ERROR", e.message) }
    }

    @ReactMethod
    fun isScreenOn(promise: Promise) {
        val pm = ctx.getSystemService(Context.POWER_SERVICE) as PowerManager
        promise.resolve(pm.isInteractive)
    }

    @ReactMethod
    fun isLocationEnabled(promise: Promise) {
        val lm = ctx.getSystemService(Context.LOCATION_SERVICE) as LocationManager
        promise.resolve(if (Build.VERSION.SDK_INT >= 28) lm.isLocationEnabled else lm.isProviderEnabled(LocationManager.GPS_PROVIDER))
    }

    // ---------------------------------------------------------------- calls
    @ReactMethod
    fun getMissedCalls(promise: Promise) {
        try {
            val out = Arguments.createArray()
            val c: Cursor? = ctx.contentResolver.query(
                CallLog.Calls.CONTENT_URI, arrayOf(CallLog.Calls.NUMBER, CallLog.Calls.CACHED_NAME, CallLog.Calls.DATE),
                "${CallLog.Calls.TYPE} = ? AND ${CallLog.Calls.IS_READ} = 0", arrayOf(CallLog.Calls.MISSED_TYPE.toString()),
                "${CallLog.Calls.DATE} DESC")
            c?.use {
                var n = 0
                while (it.moveToNext() && n < 10) {
                    val m = Arguments.createMap()
                    m.putString("number", it.getString(0) ?: "")
                    m.putString("name", it.getString(1) ?: "")
                    m.putDouble("date", it.getLong(2).toDouble())
                    out.pushMap(m); n++
                }
            }
            promise.resolve(out)
        } catch (e: SecurityException) { promise.reject("NO_CALL_LOG", "Allow the Call log permission for Jarvis, then ask again.") }
        catch (e: Exception) { promise.reject("CALLS_ERROR", e.message) }
    }

    private fun lookupName(number: String): String {
        if (number.isEmpty()) return ""
        return try {
            val uri = Uri.withAppendedPath(ContactsContract.PhoneLookup.CONTENT_FILTER_URI, Uri.encode(number))
            ctx.contentResolver.query(uri, arrayOf(ContactsContract.PhoneLookup.DISPLAY_NAME), null, null, null)?.use { if (it.moveToFirst()) it.getString(0) else "" } ?: ""
        } catch (e: Exception) { "" }
    }

    /** Starts watching for incoming calls; JS receives the 'JarvisIncomingCall' event. */
    @Suppress("DEPRECATION")
    @ReactMethod
    fun startCallWatcher(promise: Promise) {
        try {
            if (callListener != null) { promise.resolve(true); return }
            val tm = ctx.getSystemService(Context.TELEPHONY_SERVICE) as TelephonyManager
            callListener = object : PhoneStateListener() {
                override fun onCallStateChanged(state: Int, number: String?) {
                    if (state == TelephonyManager.CALL_STATE_RINGING) {
                        val n = number ?: ""
                        val params = Arguments.createMap()
                        params.putString("caller", lookupName(n).ifEmpty { if (n.isEmpty()) "an unknown number" else n })
                        ctx.getJSModule(DeviceEventManagerModule.RCTDeviceEventEmitter::class.java).emit("JarvisIncomingCall", params)
                    }
                }
            }
            tm.listen(callListener, PhoneStateListener.LISTEN_CALL_STATE)
            promise.resolve(true)
        } catch (e: SecurityException) { promise.reject("NO_PHONE_STATE", "Allow the Phone permission for Jarvis, then restart it.") }
        catch (e: Exception) { promise.reject("CALL_WATCH_ERROR", e.message) }
    }

    // ---------------------------------------------------------------- find-my-phone alarm
    @ReactMethod
    fun startRinging(seconds: Double, promise: Promise) {
        try {
            stopPlayer()
            audio.setStreamVolume(AudioManager.STREAM_ALARM, audio.getStreamMaxVolume(AudioManager.STREAM_ALARM), 0)
            val uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM) ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE)
            player = MediaPlayer().apply {
                setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM).setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build())
                setDataSource(ctx, uri); isLooping = true; prepare(); start()
            }
            main.postDelayed({ stopPlayer() }, (seconds * 1000).toLong().coerceIn(3000, 180000))
            promise.resolve(true)
        } catch (e: Exception) { promise.reject("RING_ERROR", e.message) }
    }

    private fun stopPlayer() { try { player?.stop(); player?.release() } catch (_: Exception) {}; player = null }

    @ReactMethod
    fun stopRinging(promise: Promise) { stopPlayer(); promise.resolve(true) }

    // ---------------------------------------------------------------- media key
    @ReactMethod
    fun mediaPlayPause(promise: Promise) {
        try {
            audio.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE))
            audio.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_UP, KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE))
            promise.resolve(true)
        } catch (e: Exception) { promise.reject("MEDIA_ERROR", e.message) }
    }

    @ReactMethod
    fun mediaNext(promise: Promise) { sendMediaKey(KeyEvent.KEYCODE_MEDIA_NEXT, promise) }

    @ReactMethod
    fun mediaPrevious(promise: Promise) { sendMediaKey(KeyEvent.KEYCODE_MEDIA_PREVIOUS, promise) }

    private fun sendMediaKey(code: Int, promise: Promise) {
        try {
            audio.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_DOWN, code))
            audio.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_UP, code))
            promise.resolve(true)
        } catch (e: Exception) { promise.reject("MEDIA_ERROR", e.message) }
    }

    // ---------------------------------------------------------------- short mic recording
    /** Records `seconds` of audio to a file and resolves with its path. If the
     *  always-listening service holds the microphone, some phones refuse. */
    @Suppress("DEPRECATION")
    @ReactMethod
    fun recordAudio(seconds: Double, promise: Promise) {
        try {
            val file = File(ctx.cacheDir, "jarvis_rec_${System.currentTimeMillis()}.m4a")
            val rec = if (Build.VERSION.SDK_INT >= 31) MediaRecorder(ctx) else MediaRecorder()
            rec.setAudioSource(MediaRecorder.AudioSource.MIC)
            rec.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4)
            rec.setAudioEncoder(MediaRecorder.AudioEncoder.AAC)
            rec.setOutputFile(file.absolutePath)
            rec.prepare(); rec.start(); recorder = rec
            main.postDelayed({
                try { rec.stop() } catch (_: Exception) {}
                rec.release(); recorder = null
                promise.resolve(file.absolutePath)
            }, (seconds * 1000).toLong().coerceIn(2000, 120000))
        } catch (e: Exception) { promise.reject("RECORD_ERROR", "The microphone is busy or not allowed: ${e.message}") }
    }

    // ---------------------------------------------------------------- lock screen
    /** True while the lock screen is showing (or the screen is off behind a lock). */
    @ReactMethod
    fun isLocked(promise: Promise) {
        try {
            val km = ctx.getSystemService(Context.KEYGUARD_SERVICE) as KeyguardManager
            promise.resolve(km.isKeyguardLocked)
        } catch (e: Exception) { promise.resolve(false) }
    }

    /** Tells JS when the phone is unlocked / the screen turns off, so queued requests can run. */
    @ReactMethod
    fun startLockWatcher(promise: Promise) {
        try {
            if (lockReceiver != null) { promise.resolve(true); return }
            lockReceiver = object : BroadcastReceiver() {
                override fun onReceive(c: Context?, i: Intent?) {
                    val name = if (i?.action == Intent.ACTION_USER_PRESENT) "JarvisPhoneUnlocked" else "JarvisPhoneLocked"
                    ctx.getJSModule(DeviceEventManagerModule.RCTDeviceEventEmitter::class.java).emit(name, Arguments.createMap())
                }
            }
            val f = IntentFilter().apply { addAction(Intent.ACTION_USER_PRESENT); addAction(Intent.ACTION_SCREEN_OFF) }
            ctx.registerReceiver(lockReceiver, f)
            promise.resolve(true)
        } catch (e: Exception) { promise.reject("LOCK_WATCH_ERROR", e.message) }
    }

    // ---------------------------------------------------------------- stay connected while the screen is off
    /** Holds the CPU and Wi-Fi awake so the connection to the brain survives a locked, idle phone. */
    @ReactMethod
    fun keepAlive(on: Boolean, promise: Promise) {
        try {
            val pm = ctx.getSystemService(Context.POWER_SERVICE) as PowerManager
            val wm = ctx.applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager
            if (on) {
                if (wakeLock == null) wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "jarvis:link").apply { setReferenceCounted(false) }
                if (wakeLock?.isHeld != true) wakeLock?.acquire()
                if (wifiLock == null) wifiLock = wm.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "jarvis:wifi").apply { setReferenceCounted(false) }
                if (wifiLock?.isHeld != true) wifiLock?.acquire()
            } else {
                if (wakeLock?.isHeld == true) wakeLock?.release()
                if (wifiLock?.isHeld == true) wifiLock?.release()
            }
            promise.resolve(true)
        } catch (e: Exception) { promise.reject("KEEPALIVE_ERROR", e.message) }
    }

    @ReactMethod
    fun isIgnoringBatteryOptimizations(promise: Promise) {
        val pm = ctx.getSystemService(Context.POWER_SERVICE) as PowerManager
        promise.resolve(Build.VERSION.SDK_INT < 23 || pm.isIgnoringBatteryOptimizations(ctx.packageName))
    }

    /** Opens the system dialog "Allow Jarvis to run in the background" (needs the phone unlocked). */
    @ReactMethod
    fun requestIgnoreBatteryOptimizations(promise: Promise) {
        try {
            ctx.startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + ctx.packageName)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            promise.resolve(true)
        } catch (e: Exception) { promise.reject("BATTERY_OPT_ERROR", e.message) }
    }

    @ReactMethod
    fun canDrawOverlays(promise: Promise) { promise.resolve(Build.VERSION.SDK_INT < 23 || Settings.canDrawOverlays(ctx)) }

    /** "Display over other apps" — the permission that lets Jarvis open Maps, settings, other apps while in the background. */
    @ReactMethod
    fun requestOverlayPermission(promise: Promise) {
        try {
            ctx.startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + ctx.packageName)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            promise.resolve(true)
        } catch (e: Exception) { promise.reject("OVERLAY_ERROR", e.message) }
    }

    @ReactMethod fun addListener(eventName: String) {}
    @ReactMethod fun removeListeners(count: Int) {}
}
