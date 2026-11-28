package com.jarvismobile

import android.app.Activity
import android.content.Intent
import android.media.projection.MediaProjectionManager
import android.os.Bundle

/**
 * A transparent, instant-finishing Activity whose only job is to show
 * Android's own screen-recording consent popup and hand the result to
 * ScreenCaptureService. This popup is NOT something this code can skip or
 * make silent — Android requires a real person to tap "Start now" every
 * time an app wants to capture the screen. That's intentional on Android's
 * part, specifically so this kind of access can't happen invisibly.
 *
 * Give this activity a transparent theme in AndroidManifest.xml
 * (Theme.Translucent.NoTitleBar) so it doesn't visibly flash a blank
 * screen before the system dialog appears.
 */
class ScreenCaptureActivity : Activity() {

    // "describe" (look at the screen and speak what is on it) or "save" (save a screenshot to the gallery)
    private var mode = "describe"

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        mode = intent?.getStringExtra("mode") ?: "describe"
        val projectionManager = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        startActivityForResult(projectionManager.createScreenCaptureIntent(), REQUEST_CODE)
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == REQUEST_CODE && resultCode == RESULT_OK && data != null) {
            val serviceIntent = Intent(this, ScreenCaptureService::class.java).apply {
                putExtra("resultCode", resultCode)
                putExtra("data", data)
                putExtra("mode", mode)
            }
            startForegroundService(serviceIntent)
        }
        finish() // return control to whatever app was open before, immediately
    }

    companion object {
        const val REQUEST_CODE = 4242
    }
}
