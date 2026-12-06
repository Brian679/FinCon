package zw.gov.chipingerdc.shared

import androidx.compose.runtime.Composable
import app.cash.sqldelight.db.SqlDriver

/** Creates the platform SQLite driver (Android: AndroidSqliteDriver, iOS: NativeSqliteDriver). */
expect class DatabaseDriverFactory {
    fun createDriver(name: String): SqlDriver
}

/** Hardware / gesture back navigation (Android back button; no-op on iOS). */
@Composable
expect fun PlatformBackHandler(enabled: Boolean, onBack: () -> Unit)

expect val platformName: String

/** Whether the device has a working network (Wi-Fi or mobile data); null when the platform cannot tell. */
expect fun deviceHasNetwork(): Boolean?

/** A file the user picked (e.g. a building plan PDF or photo). */
class PickedFile(val name: String, val bytes: ByteArray, val mime: String)

/** Returns a function that opens the platform's file chooser; [onPicked] gets the file, or null when cancelled. */
@Composable
expect fun rememberFilePicker(onPicked: (PickedFile?) -> Unit): () -> Unit


/** Returns a function that opens the camera to photograph a document (a scanned letter, an invoice, a delivery note).
 *  [onPicked] gets the photo as a JPEG, or null when cancelled. Where there is no camera the file chooser opens instead. */
@Composable
expect fun rememberCameraCapture(onPicked: (PickedFile?) -> Unit): () -> Unit


/** A position from the device's GPS: decimal degrees, and how accurate it is in metres. */
class GpsFix(val latitude: Double, val longitude: Double, val accuracyMetres: Double?) {
    /** "latitude, longitude" – the form the council's registers store. */
    val text: String get() = "${fmt6(latitude)}, ${fmt6(longitude)}"
}

internal fun fmt6(v: Double): String {
    val neg = v < 0
    val micro = kotlin.math.round(kotlin.math.abs(v) * 1_000_000).toLong()
    val whole = micro / 1_000_000
    val frac = (micro % 1_000_000).toString().padStart(6, '0')
    return (if (neg) "-" else "") + whole + "." + frac
}

/** Returns a function that asks for the device's current position (asking for permission the first time).
 *  [onResult] gets the position, or null and the reason it could not be found. */
@Composable
expect fun rememberLocationRequest(onResult: (GpsFix?, String?) -> Unit): () -> Unit

/** Share a short text (a record's reference and details): the phone's share sheet; on computers it is copied to the clipboard. */
@Composable
expect fun rememberShareText(): (String) -> Unit
