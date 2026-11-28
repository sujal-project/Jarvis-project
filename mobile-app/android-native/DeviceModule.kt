package com.jarvismobile

import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import org.json.JSONObject

/** Lets the app screens read / save / clear this phone's pairing (device id + own secret + name). See DeviceCreds. */
class DeviceModule(private val reactContext: ReactApplicationContext) : ReactContextBaseJavaModule(reactContext) {

    override fun getName() = "JarvisDevice"

    /** Read at app start (before the first screen), so it is a blocking call. Returns "" when this phone is not paired. */
    @ReactMethod(isBlockingSynchronousMethod = true)
    fun getCredentials(): String {
        val id = DeviceCreds.id(reactContext) ?: return ""
        return JSONObject().put("deviceId", id).put("secret", DeviceCreds.secret(reactContext, "")).put("name", DeviceCreds.name(reactContext) ?: "").toString()
    }

    @ReactMethod
    fun saveCredentials(deviceId: String, secret: String, name: String, promise: Promise) {
        DeviceCreds.save(reactContext, deviceId, secret, name)
        promise.resolve(true)
    }

    @ReactMethod
    fun clearCredentials(promise: Promise) {
        DeviceCreds.clear(reactContext)
        promise.resolve(true)
    }
}
