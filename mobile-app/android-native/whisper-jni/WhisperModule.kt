package com.jarvismobile

import com.facebook.react.bridge.*
import java.io.File

/**
 * Exposes the native Whisper bridge to JavaScript. Once this actually builds
 * (see README.md in this folder for the NDK/model-file steps still needed),
 * VoicePipeline.ts can call NativeModules.JarvisWhisper.transcribe(samples)
 * instead of @react-native-voice/voice for genuinely offline, on-device
 * transcription — matching the Faster-Whisper claim in Section 18 for real.
 */
class WhisperModule(reactContext: ReactApplicationContext) : ReactContextBaseJavaModule(reactContext) {

    // Created only when JS actually asks for it. Building it eagerly would
    // try to load the native Whisper library the moment the app starts —
    // and that library doesn't exist until you've done the optional NDK
    // build, so an eager bridge crashes the whole app on launch.
    private var bridge: WhisperBridge? = null

    private fun bridge(): WhisperBridge {
        val existing = bridge
        if (existing != null) return existing
        return WhisperBridge().also { bridge = it }
    }
    private var loaded = false

    override fun getName() = "JarvisWhisper"

    @ReactMethod
    fun loadModel(assetModelName: String, promise: Promise) {
        try {
            // Copy the bundled GGML model from assets to a real file path,
            // since whisper.cpp's file loader needs a filesystem path, not
            // an Android asset stream.
            val context = reactApplicationContext
            val modelFile = File(context.filesDir, assetModelName)
            if (!modelFile.exists()) {
                context.assets.open("models/$assetModelName").use { input ->
                    modelFile.outputStream().use { output -> input.copyTo(output) }
                }
            }
            bridge().load(modelFile.absolutePath)
            loaded = true
            promise.resolve(true)
        } catch (e: Throwable) {
            promise.reject("WHISPER_LOAD_FAILED", e.message, e)
        }
    }

    @ReactMethod
    fun transcribe(audioSamples: ReadableArray, promise: Promise) {
        if (!loaded) {
            promise.reject("NOT_LOADED", "Call loadModel() first")
            return
        }
        try {
            val samples = FloatArray(audioSamples.size()) { i -> audioSamples.getDouble(i).toFloat() }
            val text = bridge().transcribe(samples)
            promise.resolve(text)
        } catch (e: Throwable) {
            promise.reject("TRANSCRIBE_FAILED", e.message, e)
        }
    }

    override fun onCatalystInstanceDestroy() {
        super.onCatalystInstanceDestroy()
        bridge?.release()
    }
}
