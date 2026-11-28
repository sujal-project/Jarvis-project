package com.jarvismobile

/**
 * Thin Kotlin wrapper over the JNI calls into whisper.cpp (see whisper_jni.cpp
 * in this same folder). Loads the native library built by CMakeLists.txt —
 * this will throw UnsatisfiedLinkError until you've actually done the NDK
 * build described in this folder's README.md.
 */
class WhisperBridge {
    companion object {
        init {
            System.loadLibrary("jarvis_whisper_jni")
        }
    }

    private var contextPtr: Long = 0

    fun load(modelPath: String) {
        contextPtr = initContext(modelPath)
    }

    fun transcribe(audioSamples: FloatArray): String {
        if (contextPtr == 0L) throw IllegalStateException("Whisper model not loaded — call load() first")
        return transcribe(contextPtr, audioSamples)
    }

    fun release() {
        if (contextPtr != 0L) {
            freeContext(contextPtr)
            contextPtr = 0
        }
    }

    private external fun initContext(modelPath: String): Long
    private external fun transcribe(contextPtr: Long, audioSamples: FloatArray): String
    private external fun freeContext(contextPtr: Long)
}
