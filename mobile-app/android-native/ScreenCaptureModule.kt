package com.jarvismobile

import android.content.Intent
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod

class ScreenCaptureModule(reactContext: ReactApplicationContext) : ReactContextBaseJavaModule(reactContext) {

    override fun getName() = "JarvisScreenCapture"

    @ReactMethod
    fun describeScreen() {
        // Launches the transparent Activity that shows Android's own
        // screen-recording consent popup — there is no way to skip this
        // step, by Android's own design (see ScreenCaptureActivity.kt).
        val intent = Intent(reactApplicationContext, ScreenCaptureActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        reactApplicationContext.startActivity(intent)
    }

    /** Takes ONE screenshot of the phone and saves it to the gallery (Pictures/Jarvis). Android still shows its
     *  "Start now" prompt first — no app can skip that. */
    @ReactMethod
    fun screenshotScreen() {
        val intent = Intent(reactApplicationContext, ScreenCaptureActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            putExtra("mode", "save")
        }
        reactApplicationContext.startActivity(intent)
    }
}
