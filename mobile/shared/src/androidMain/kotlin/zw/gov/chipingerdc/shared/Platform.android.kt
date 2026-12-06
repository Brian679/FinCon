package zw.gov.chipingerdc.shared

import android.content.Context
import androidx.activity.compose.BackHandler
import androidx.compose.runtime.Composable
import app.cash.sqldelight.db.SqlDriver
import app.cash.sqldelight.driver.android.AndroidSqliteDriver
import zw.gov.chipingerdc.db.CouncilDatabase

private var appContext: Context? = null

actual class DatabaseDriverFactory(private val context: Context) {
    init { appContext = context.applicationContext }
    actual fun createDriver(name: String): SqlDriver = AndroidSqliteDriver(CouncilDatabase.Schema, context, name)
}

@Composable
actual fun PlatformBackHandler(enabled: Boolean, onBack: () -> Unit) = BackHandler(enabled, onBack)

actual val platformName: String = "Android ${android.os.Build.VERSION.RELEASE}"

actual fun deviceHasNetwork(): Boolean? {
    val cm = appContext?.getSystemService(Context.CONNECTIVITY_SERVICE) as? android.net.ConnectivityManager ?: return null
    return runCatching {
        val caps = cm.getNetworkCapabilities(cm.activeNetwork) ?: return false
        caps.hasCapability(android.net.NetworkCapabilities.NET_CAPABILITY_INTERNET)
    }.getOrNull()
}


@Composable
actual fun rememberFilePicker(onPicked: (PickedFile?) -> Unit): () -> Unit {
    val context = androidx.compose.ui.platform.LocalContext.current
    val callback = androidx.compose.runtime.rememberUpdatedState(onPicked)
    val launcher = androidx.activity.compose.rememberLauncherForActivityResult(androidx.activity.result.contract.ActivityResultContracts.OpenDocument()) { uri ->
        if (uri == null) {
            callback.value(null)
        } else {
            val cr = context.contentResolver
            val name = cr.query(uri, null, null, null, null)?.use { c ->
                val i = c.getColumnIndex(android.provider.OpenableColumns.DISPLAY_NAME)
                if (i >= 0 && c.moveToFirst()) c.getString(i) else null
            } ?: "plan"
            val bytes = cr.openInputStream(uri)?.use { it.readBytes() }
            callback.value(bytes?.let { PickedFile(name, it, cr.getType(uri) ?: "application/octet-stream") })
        }
    }
    return { launcher.launch(arrayOf("application/pdf", "image/*", "*/*")) }
}


@Composable
actual fun rememberCameraCapture(onPicked: (PickedFile?) -> Unit): () -> Unit {
    val context = androidx.compose.ui.platform.LocalContext.current
    val callback = androidx.compose.runtime.rememberUpdatedState(onPicked)
    val fallback = rememberFilePicker(onPicked)
    val target = androidx.compose.runtime.remember { arrayOfNulls<java.io.File>(1) }
    val launcher = androidx.activity.compose.rememberLauncherForActivityResult(androidx.activity.result.contract.ActivityResultContracts.TakePicture()) { ok ->
        val f = target[0]
        if (ok && f != null && f.length() > 0) {
            val stamp = java.text.SimpleDateFormat("yyyyMMdd-HHmm", java.util.Locale.US).format(java.util.Date())
            callback.value(PickedFile("scan-$stamp.jpg", f.readBytes(), "image/jpeg"))
        } else callback.value(null)
        f?.delete()
    }
    return {
        val dir = java.io.File(context.cacheDir, "scans").apply { mkdirs() }
        val f = java.io.File.createTempFile("scan", ".jpg", dir)
        target[0] = f
        val uri = androidx.core.content.FileProvider.getUriForFile(context, context.packageName + ".crdcfiles", f)
        try { launcher.launch(uri) } catch (e: android.content.ActivityNotFoundException) { fallback() }
    }
}


@Composable
actual fun rememberLocationRequest(onResult: (GpsFix?, String?) -> Unit): () -> Unit {
    val context = androidx.compose.ui.platform.LocalContext.current
    val callback = androidx.compose.runtime.rememberUpdatedState(onResult)

    @android.annotation.SuppressLint("MissingPermission")
    fun locate() {
        val lm = context.getSystemService(Context.LOCATION_SERVICE) as android.location.LocationManager
        val providers = listOf(android.location.LocationManager.GPS_PROVIDER, android.location.LocationManager.NETWORK_PROVIDER)
            .filter { runCatching { lm.isProviderEnabled(it) }.getOrDefault(false) }
        if (providers.isEmpty()) { callback.value(null, "Turn on Location in the phone's settings."); return }
        val main = android.os.Handler(android.os.Looper.getMainLooper())
        var done = false
        fun finish(loc: android.location.Location?) {
            if (done) return
            done = true
            if (loc == null) callback.value(null, "Your position could not be found. Try again in the open.")
            else callback.value(GpsFix(loc.latitude, loc.longitude, if (loc.hasAccuracy()) loc.accuracy.toDouble() else null), null)
        }
        val listener = object : android.location.LocationListener {
            override fun onLocationChanged(location: android.location.Location) { lm.removeUpdates(this); finish(location) }
            @Deprecated("Deprecated in Java")
            override fun onStatusChanged(provider: String?, status: Int, extras: android.os.Bundle?) {}
            override fun onProviderEnabled(provider: String) {}
            override fun onProviderDisabled(provider: String) {}
        }
        providers.forEach { lm.requestLocationUpdates(it, 0L, 0f, listener, android.os.Looper.getMainLooper()) }
        main.postDelayed({
            lm.removeUpdates(listener)
            // no fresh fix within 30 s: fall back to the most recent known position, if any
            finish(providers.mapNotNull { runCatching { lm.getLastKnownLocation(it) }.getOrNull() }.maxByOrNull { it.time })
        }, 30_000)
    }

    val launcher = androidx.activity.compose.rememberLauncherForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.RequestMultiplePermissions()) { granted ->
        if (granted.values.any { it }) locate() else callback.value(null, "Location access was refused.")
    }
    return {
        val fine = androidx.core.content.ContextCompat.checkSelfPermission(context, android.Manifest.permission.ACCESS_FINE_LOCATION)
        val coarse = androidx.core.content.ContextCompat.checkSelfPermission(context, android.Manifest.permission.ACCESS_COARSE_LOCATION)
        if (fine == android.content.pm.PackageManager.PERMISSION_GRANTED || coarse == android.content.pm.PackageManager.PERMISSION_GRANTED) locate()
        else launcher.launch(arrayOf(android.Manifest.permission.ACCESS_FINE_LOCATION, android.Manifest.permission.ACCESS_COARSE_LOCATION))
    }
}

@Composable
actual fun rememberShareText(): (String) -> Unit {
    val context = androidx.compose.ui.platform.LocalContext.current
    return { text ->
        val send = android.content.Intent(android.content.Intent.ACTION_SEND).apply { type = "text/plain"; putExtra(android.content.Intent.EXTRA_TEXT, text) }
        context.startActivity(android.content.Intent.createChooser(send, "Share").addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK))
    }
}
