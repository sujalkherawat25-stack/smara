package com.syntarus.smara.data

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.location.Geocoder
import android.location.Location
import android.location.LocationManager
import android.os.Build
import android.os.CancellationSignal
import androidx.core.content.ContextCompat
import androidx.core.location.LocationManagerCompat
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.runInterruptible
import kotlinx.coroutines.withTimeoutOrNull
import java.util.Locale

data class Place(val latitude: Double, val longitude: Double, val accuracy: Float?, val address: String) {
    val link get() = String.format(Locale.ROOT, "https://maps.google.com/?q=%.6f,%.6f", latitude, longitude)
    val title get() = address.ifBlank { "My location" }
}

val PLACE_PERMISSIONS = arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION)

private fun Context.may(what: String) = ContextCompat.checkSelfPermission(this, what) == PackageManager.PERMISSION_GRANTED

fun mayLocate(context: Context) = PLACE_PERMISSIONS.any(context::may)

private const val GOOD_M = 60f
private const val WAIT_MS = 20_000L

/** Where the phone is right now, asked once and only when the person taps "My location". Nothing is followed or kept. */
@SuppressLint("MissingPermission")       // checked below; a permission taken away meanwhile ends in the catch
suspend fun here(context: Context): Place {
    val manager = context.getSystemService(LocationManager::class.java)
    if (manager == null || !LocationManagerCompat.isLocationEnabled(manager)) throw ApiError(400, "Location is off on this phone. Turn it on and try again.")
    val exact = context.may(Manifest.permission.ACCESS_FINE_LOCATION)
    val ways = buildList {
        if (Build.VERSION.SDK_INT >= 31) add(LocationManager.FUSED_PROVIDER)
        add(LocationManager.NETWORK_PROVIDER)
        if (exact) add(LocationManager.GPS_PROVIDER)
    }.filter { it in manager.allProviders && manager.isProviderEnabled(it) }
    var best: Location? = null
    val good = CompletableDeferred<Unit>()
    val stop = CancellationSignal()
    var open = ways.size
    try {
        for (way in ways) LocationManagerCompat.getCurrentLocation(manager, way, stop, ContextCompat.getMainExecutor(context)) { at: Location? ->
            open--
            if (at != null && (best == null || at.accuracy < best!!.accuracy)) best = at
            if (open == 0 || (best?.accuracy ?: Float.MAX_VALUE) <= GOOD_M) good.complete(Unit)
        }
        if (ways.isNotEmpty()) withTimeoutOrNull(WAIT_MS) { good.await() }
    } catch (_: SecurityException) {
        throw ApiError(403, "Smara may not see your location. You can allow it in the phone's settings.")
    } finally {
        stop.cancel()
    }
    val at = best ?: throw ApiError(400, "Your phone could not find where you are. Try again near a window or outside.")
    return Place(at.latitude, at.longitude, if (at.hasAccuracy()) at.accuracy else null, address(context, at))
}

/** The street and area in words, from the phone itself. Empty when it does not know. */
private suspend fun address(context: Context, at: Location): String {
    if (!Geocoder.isPresent()) return ""
    return withTimeoutOrNull(6_000) {
        runInterruptible(Dispatchers.IO) {
            @Suppress("DEPRECATION")
            runCatching { Geocoder(context, Locale.ENGLISH).getFromLocation(at.latitude, at.longitude, 1)?.firstOrNull()?.getAddressLine(0) }.getOrNull()
        }
    }.orEmpty().replace(Regex("^[A-Z0-9]{4,8}\\+[A-Z0-9]{2,3},? "), "").take(300)      // without the map code in front
}
