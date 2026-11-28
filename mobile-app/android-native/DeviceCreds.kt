package com.jarvismobile

import android.content.Context
import okhttp3.Request

/**
 * This phone's identity with the Jarvis server.
 *
 * PAIRED (recommended): a device id + the phone's OWN secret, saved on the phone after you enter a one-time pairing code. The server can
 * revoke just this phone ("Jarvis, revoke my Vivo phone") without touching any other device.
 * NOT PAIRED (older installs): the shared secret baked into the app at build time, exactly as before.
 *
 * Read by the always-listening service and the screen-capture service, and by the app screens through the JarvisDevice module.
 */
object DeviceCreds {
    private const val PREFS = "jarvis_device"

    private fun prefs(ctx: Context) = ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun id(ctx: Context): String? = prefs(ctx).getString("device_id", null)?.takeIf { it.isNotBlank() }
    fun name(ctx: Context): String? = prefs(ctx).getString("name", null)?.takeIf { it.isNotBlank() }

    /** The phone's own secret if it is paired, else the secret baked into the app. */
    fun secret(ctx: Context, baked: String): String =
        if (id(ctx) != null) (prefs(ctx).getString("secret", null)?.takeIf { it.isNotBlank() } ?: baked) else baked

    fun save(ctx: Context, deviceId: String, secret: String, name: String) {
        prefs(ctx).edit().putString("device_id", deviceId).putString("secret", secret).putString("name", name).apply()
    }

    fun clear(ctx: Context) {
        prefs(ctx).edit().clear().apply()
    }
}

/** Adds this phone's identity headers to a server request. */
fun Request.Builder.authorized(ctx: Context, baked: String): Request.Builder {
    header("X-Brain-Secret", DeviceCreds.secret(ctx, baked))
    DeviceCreds.id(ctx)?.let { header("X-Device-Id", it) }
    return this
}
