package com.jarvismobile

import android.app.*
import android.content.ContentValues
import android.content.Intent
import android.graphics.Bitmap
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.Image
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.IBinder
import android.provider.MediaStore
import android.widget.Toast
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import android.util.DisplayMetrics
import androidx.core.app.NotificationCompat
import okhttp3.*
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.IOException

/**
 * Captures exactly ONE frame of the phone's screen — not continuous
 * recording — then immediately tears everything down. Sends the frame
 * straight to the brain server's /vision/describe endpoint and speaks the
 * answer back, the same way JarvisListenerService plays other replies.
 */
class ScreenCaptureService : Service() {

    private var mediaProjection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var imageReader: ImageReader? = null
    private val httpClient = OkHttpClient()
    private val channelId = "jarvis_screen_capture_channel"
    private var mode = "describe"   // "describe" = speak what is on screen; "save" = save a screenshot to the gallery

    // Same values as JarvisListenerService.kt — keep in sync.
    private val brainUrl = "http://your-ec2-public-dns:8000"
    private val brainSharedSecret = "must-match-cloud-server-value"

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        mode = intent?.getStringExtra("mode") ?: "describe"
        startForegroundWithNotification()
        val resultCode = intent?.getIntExtra("resultCode", Activity.RESULT_CANCELED) ?: Activity.RESULT_CANCELED
        val data = intent?.getParcelableExtra<Intent>("data")
        if (data != null) captureOneFrame(resultCode, data)
        return START_NOT_STICKY // this service's job is done after one capture — no need to restart it
    }

    private fun startForegroundWithNotification() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(channelId, "Jarvis Screen Look", NotificationManager.IMPORTANCE_LOW)
            getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        }
        val notification = NotificationCompat.Builder(this, channelId)
            .setContentTitle(if (mode == "save") "Jarvis is taking a screenshot" else "Jarvis is looking at your screen")
            .setSmallIcon(android.R.drawable.ic_menu_view)
            .build()
        startForeground(2, notification)
    }

    private fun captureOneFrame(resultCode: Int, data: Intent) {
        val projectionManager = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        mediaProjection = projectionManager.getMediaProjection(resultCode, data)

        val metrics = DisplayMetrics()
        val display = (getSystemService(DISPLAY_SERVICE) as android.hardware.display.DisplayManager)
            .getDisplay(android.view.Display.DEFAULT_DISPLAY)
        display.getRealMetrics(metrics)
        val width = metrics.widthPixels
        val height = metrics.heightPixels
        val density = metrics.densityDpi

        imageReader = ImageReader.newInstance(width, height, android.graphics.PixelFormat.RGBA_8888, 2)
        virtualDisplay = mediaProjection?.createVirtualDisplay(
            "JarvisScreenCapture", width, height, density,
            DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
            imageReader?.surface, null, null
        )

        // Grabbing a frame is asynchronous — wait a moment for one to actually arrive. In "save" mode wait a little
        // longer so Android's own prompt has fully disappeared and is not in the picture.
        android.os.Handler(mainLooper).postDelayed({
            val image = imageReader?.acquireLatestImage()
            if (image != null) {
                if (mode == "save") {
                    val saved = saveScreenshot(image, width, height)
                    image.close()
                    Toast.makeText(this, if (saved) "Screenshot saved to Pictures/Jarvis" else "Couldn't save the screenshot", Toast.LENGTH_LONG).show()
                } else {
                    val jpegBase64 = imageToJpegBase64(image, width, height)
                    image.close()
                    sendForDescription(jpegBase64)
                }
            } else if (mode == "save") {
                Toast.makeText(this, "Couldn't capture the screen", Toast.LENGTH_LONG).show()
            }
            tearDown()
        }, if (mode == "save") 900L else 300L)
    }

    private fun imageToJpegBase64(image: Image, width: Int, height: Int): String {
        val plane = image.planes[0]
        val buffer = plane.buffer
        val pixelStride = plane.pixelStride
        val rowStride = plane.rowStride
        val rowPadding = rowStride - pixelStride * width

        val bitmap = Bitmap.createBitmap(width + rowPadding / pixelStride, height, Bitmap.Config.ARGB_8888)
        bitmap.copyPixelsFromBuffer(buffer)

        val out = ByteArrayOutputStream()
        bitmap.compress(Bitmap.CompressFormat.JPEG, 80, out)
        bitmap.recycle()
        return android.util.Base64.encodeToString(out.toByteArray(), android.util.Base64.NO_WRAP)
    }

    /** Saves the frame as a PNG in Pictures/Jarvis (shows up in the gallery). Needs Android 10 or newer. */
    private fun saveScreenshot(image: Image, width: Int, height: Int): Boolean {
        return try {
            val plane = image.planes[0]
            val pixelStride = plane.pixelStride
            val rowPadding = plane.rowStride - pixelStride * width
            val padded = Bitmap.createBitmap(width + rowPadding / pixelStride, height, Bitmap.Config.ARGB_8888)
            padded.copyPixelsFromBuffer(plane.buffer)
            val bitmap = Bitmap.createBitmap(padded, 0, 0, width, height)   // cut off the row-padding column
            val name = "Jarvis_" + SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(Date()) + ".png"
            val values = ContentValues().apply {
                put(MediaStore.Images.Media.DISPLAY_NAME, name)
                put(MediaStore.Images.Media.MIME_TYPE, "image/png")
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    put(MediaStore.Images.Media.RELATIVE_PATH, "Pictures/Jarvis")
                    put(MediaStore.Images.Media.IS_PENDING, 1)
                }
            }
            val uri = contentResolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values) ?: return false
            val ok = contentResolver.openOutputStream(uri)?.use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) } ?: false
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                values.clear(); values.put(MediaStore.Images.Media.IS_PENDING, 0)
                contentResolver.update(uri, values, null, null)
            }
            padded.recycle(); bitmap.recycle()
            ok
        } catch (e: Exception) { false }
    }

    private fun sendForDescription(imageBase64: String) {
        val json = JSONObject().apply { put("image_base64", imageBase64) }
        val body = json.toString().toRequestBody("application/json".toMediaType())
        val request = Request.Builder()
            .url("$brainUrl/vision/describe")
            .authorized(this@ScreenCaptureService, brainSharedSecret)
            .post(body)
            .build()
        httpClient.newCall(request).enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {}
            override fun onResponse(call: Call, response: Response) {
                val bodyText = response.body?.string()
                response.close()
                if (bodyText == null) return
                try {
                    val audioBase64 = JSONObject(bodyText).optString("audio_base64", "")
                    if (audioBase64.isNotEmpty()) playReplyAudio(audioBase64)
                } catch (e: Exception) { /* nothing to play, nothing to crash over */ }
            }
        })
    }

    private fun playReplyAudio(audioBase64: String) {
        try {
            val audioBytes = android.util.Base64.decode(audioBase64, android.util.Base64.DEFAULT)
            val tempFile = java.io.File.createTempFile("jarvis_screen_reply", ".wav", cacheDir)
            tempFile.writeBytes(audioBytes)
            val player = android.media.MediaPlayer()
            player.setDataSource(tempFile.absolutePath)
            player.setOnCompletionListener { it.release(); tempFile.delete() }
            player.prepare()
            player.start()
        } catch (e: Exception) { /* playback-only failure, not worth crashing over */ }
    }

    private fun tearDown() {
        virtualDisplay?.release()
        imageReader?.close()
        mediaProjection?.stop()
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onBind(intent: Intent?): IBinder? = null
}
