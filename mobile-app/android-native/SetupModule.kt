package com.jarvismobile

import android.Manifest
import android.app.NotificationManager
import android.app.admin.DevicePolicyManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.os.PowerManager
import android.provider.Settings
import android.speech.SpeechRecognizer
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import java.io.File

/**
 * Setup helper for the Setup screen and the "check my setup" voice command.
 *   getStatus() -> what this phone is (Android version, maker, model) and which permissions / special switches are ON.
 *                  It only LOOKS; it changes nothing.
 *   open(key)   -> opens the exact Android Settings screen where that switch lives, so the Setup screen's "Fix" button is one tap.
 * No app can switch the special-access items on by itself — Android makes you do it in Settings. This takes you to the right page.
 */
class SetupModule(private val reactContext: ReactApplicationContext) : ReactContextBaseJavaModule(reactContext) {

    override fun getName() = "JarvisSetup"

    private fun granted(permission: String): Boolean =
        Build.VERSION.SDK_INT < 23 || reactContext.checkSelfPermission(permission) == android.content.pm.PackageManager.PERMISSION_GRANTED

    @ReactMethod
    fun getStatus(promise: Promise) {
        try {
            val ctx = reactContext
            val perms = Arguments.createMap().apply {
                putBoolean("record_audio", granted(Manifest.permission.RECORD_AUDIO))
                putBoolean("post_notifications", if (Build.VERSION.SDK_INT >= 33) granted("android.permission.POST_NOTIFICATIONS") else true)
                putBoolean("location", granted(Manifest.permission.ACCESS_FINE_LOCATION) || granted(Manifest.permission.ACCESS_COARSE_LOCATION))
                putBoolean("camera", granted(Manifest.permission.CAMERA))
                putBoolean("contacts", granted(Manifest.permission.READ_CONTACTS))
                putBoolean("sms", granted(Manifest.permission.READ_SMS))
                putBoolean("call_log", granted(Manifest.permission.READ_CALL_LOG))
                putBoolean("phone_state", granted(Manifest.permission.READ_PHONE_STATE))
            }
            val nm = ctx.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            val pm = ctx.getSystemService(Context.POWER_SERVICE) as PowerManager
            val dpm = ctx.getSystemService(Context.DEVICE_POLICY_SERVICE) as DevicePolicyManager
            val admin = ComponentName(ctx, JarvisDeviceAdminReceiver::class.java)
            val listeners = Settings.Secure.getString(ctx.contentResolver, "enabled_notification_listeners") ?: ""
            val special = Arguments.createMap().apply {
                putBoolean("dnd", nm.isNotificationPolicyAccessGranted)
                putBoolean("write_settings", Settings.System.canWrite(ctx))
                putBoolean("overlay", Settings.canDrawOverlays(ctx))
                putBoolean("battery_exempt", pm.isIgnoringBatteryOptimizations(ctx.packageName))
                putBoolean("device_admin", dpm.isAdminActive(admin))
                putBoolean("notification_listener", listeners.contains(ctx.packageName))
                putBoolean("all_files", if (Build.VERSION.SDK_INT >= 30) Environment.isExternalStorageManager() else true)
            }
            val voskDir = File(ctx.filesDir, "vosk-model")
            val bundled = try { !ctx.assets.list("vosk-model").isNullOrEmpty() } catch (e: Exception) { false }
            val speech = Arguments.createMap().apply {
                putBoolean("google_recognizer", SpeechRecognizer.isRecognitionAvailable(ctx))
                putBoolean("vosk_model", bundled || File(voskDir, ".copied").exists())
            }
            val map = Arguments.createMap().apply {
                putInt("sdk", Build.VERSION.SDK_INT)
                putString("release", Build.VERSION.RELEASE)
                putString("manufacturer", Build.MANUFACTURER)
                putString("model", Build.MODEL)
                putMap("permissions", perms)
                putMap("special", special)
                putMap("speech", speech)
            }
            promise.resolve(map)
        } catch (e: Exception) {
            promise.reject("SETUP_STATUS_FAILED", e)
        }
    }

    private fun start(intent: Intent): Boolean = try {
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        reactContext.startActivity(intent)
        true
    } catch (e: Exception) {
        false
    }

    private fun appUri() = Uri.parse("package:" + reactContext.packageName)

    private fun appDetails() = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, appUri())

    /** Best-effort list of each maker's own "Auto-start" / "Background activity" page. Makers rename these between versions, so each is tried
     *  and the app's own settings page is the fallback. */
    private val autoStartPages = listOf(
        "com.miui.securitycenter" to "com.miui.permcenter.autostart.AutoStartManagementActivity",
        "com.coloros.safecenter" to "com.coloros.safecenter.permission.startup.StartupAppListActivity",
        "com.coloros.safecenter" to "com.coloros.safecenter.startupapp.StartupAppListActivity",
        "com.oppo.safe" to "com.oppo.safe.permission.startup.StartupAppListActivity",
        "com.vivo.permissionmanager" to "com.vivo.permissionmanager.activity.BgStartUpManagerActivity",
        "com.iqoo.secure" to "com.iqoo.secure.ui.phoneoptimize.AddWhiteListActivity",
        "com.iqoo.secure" to "com.iqoo.secure.ui.phoneoptimize.BgStartUpManager",
        "com.huawei.systemmanager" to "com.huawei.systemmanager.startupmgr.ui.StartupNormalAppListActivity",
        "com.huawei.systemmanager" to "com.huawei.systemmanager.optimize.process.ProtectActivity",
        "com.oneplus.security" to "com.oneplus.security.chainlaunch.view.ChainLaunchAppListActivity",
        "com.samsung.android.lool" to "com.samsung.android.sm.battery.ui.BatteryActivity",
        "com.asus.mobilemanager" to "com.asus.mobilemanager.powersaver.PowerSaverSettings",
    )

    @ReactMethod
    fun open(key: String, promise: Promise) {
        val admin = ComponentName(reactContext, JarvisDeviceAdminReceiver::class.java)
        val ok = when (key) {
            "dnd" -> start(Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS))
            "write_settings" -> start(Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS, appUri()))
            "overlay" -> start(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, appUri()))
            "battery" -> start(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, appUri())) ||
                start(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
            "device_admin" -> start(Intent(DevicePolicyManager.ACTION_ADD_DEVICE_ADMIN).apply {
                putExtra(DevicePolicyManager.EXTRA_DEVICE_ADMIN, admin)
                putExtra(DevicePolicyManager.EXTRA_ADD_EXPLANATION, "Lets Jarvis lock your phone screen when you ask.")
            })
            "notification_listener" -> start(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
            "all_files" -> if (Build.VERSION.SDK_INT >= 30) start(Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION, appUri())) else start(appDetails())
            "autostart" -> autoStartPages.any { (pkg, cls) -> start(Intent().setComponent(ComponentName(pkg, cls))) } || start(appDetails())
            else -> start(appDetails())
        }
        promise.resolve(ok)
    }
}
