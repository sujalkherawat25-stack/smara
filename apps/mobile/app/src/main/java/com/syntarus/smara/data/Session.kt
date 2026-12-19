package com.syntarus.smara.data

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import java.io.File
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** The sign-in (encrypted with a key that never leaves this phone) and the few settings. Nothing here is backed up. */
class Session(private val context: Context) {
    private val secret = context.getSharedPreferences("smara_device_secret", Context.MODE_PRIVATE)
    private val settings = context.getSharedPreferences("smara_settings", Context.MODE_PRIVATE)
    private val _token = MutableStateFlow(read())

    /** null: signed out. The whole app follows this. */
    val token: StateFlow<String?> = _token

    var language: String
        get() = settings.getString("voice_language", AUTO) ?: AUTO
        set(value) = settings.edit().putString("voice_language", value).apply()

    /** They were told once that speech is turned into text by a speech service. */
    var voiceAgreed: Boolean
        get() = settings.getBoolean("voice_agreed", false)
        set(value) = settings.edit().putBoolean("voice_agreed", value).apply()

    /** Android asks about notifications once, right after signing in. */
    var askedNotifications: Boolean
        get() = settings.getBoolean("asked_notifications", false)
        set(value) = settings.edit().putBoolean("asked_notifications", value).apply()

    /** The newest line already shown or notified, so nobody is told twice. */
    var seen: Long
        get() = settings.getLong("seen", 0)
        set(value) { if (value > seen) settings.edit().putLong("seen", value).apply() }

    fun signIn(token: String) {
        val cipher = Cipher.getInstance(TRANSFORMATION).apply { init(Cipher.ENCRYPT_MODE, key()) }
        secret.edit()
            .putString("token", Base64.encodeToString(cipher.doFinal(token.toByteArray()), Base64.NO_WRAP))
            .putString("iv", Base64.encodeToString(cipher.iv, Base64.NO_WRAP))
            .apply()
        _token.value = token
    }

    /** Forget everything of this person on this phone. */
    fun signOut() {
        secret.edit().clear().apply()
        settings.edit().clear().apply()
        File(context.cacheDir, "files").deleteRecursively()
        _token.value = null
    }

    private fun read(): String? = runCatching {
        val token = secret.getString("token", null) ?: return null
        val iv = secret.getString("iv", null) ?: return null
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, Base64.decode(iv, Base64.NO_WRAP)))
        String(cipher.doFinal(Base64.decode(token, Base64.NO_WRAP)))
    }.getOrNull()

    private fun key(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getKey(ALIAS, null) as? SecretKey)?.let { return it }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").run {
            init(
                KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .build(),
            )
            generateKey()
        }
    }

    companion object {
        const val AUTO = "auto"
        private const val ALIAS = "smara_device_pairing"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
    }
}
