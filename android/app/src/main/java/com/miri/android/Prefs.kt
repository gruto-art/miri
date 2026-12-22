package com.miri.android

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey

/** App settings. The API key lives in EncryptedSharedPreferences and is never logged. */
class Prefs(context: Context) {
    private val ctx = context.applicationContext

    private val plain: SharedPreferences = ctx.getSharedPreferences("miri", Context.MODE_PRIVATE)

    private val secure: SharedPreferences by lazy {
        try {
            val key = MasterKey.Builder(ctx).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build()
            EncryptedSharedPreferences.create(
                ctx, "miri_secure", key,
                EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
                EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
            )
        } catch (e: Exception) {
            // Keystore problems on some devices: fall back to private (app-only) prefs.
            ctx.getSharedPreferences("miri_secure_fallback", Context.MODE_PRIVATE)
        }
    }

    var apiKey: String
        get() = secure.getString("api_key", "") ?: ""
        set(v) = secure.edit().putString("api_key", v.trim()).apply()

    var model: String
        get() = plain.getString("model", MODELS[0]) ?: MODELS[0]
        set(v) = plain.edit().putString("model", v).apply()

    var speak: Boolean
        get() = plain.getBoolean("speak", true)
        set(v) = plain.edit().putBoolean("speak", v).apply()

    companion object {
        val MODELS = listOf("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5")
    }
}
