package zw.gov.chipingerdc.shared

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch
import zw.gov.chipingerdc.shared.model.AppNotification
import zw.gov.chipingerdc.shared.model.Entities

/**
 * Shows the council's notifications on the phone (notification tray, sound, lock screen) – not only inside the app.
 * Runs after every sync: while the app is open and from the background sync (about every 15 minutes).
 * Tapping a notification opens the app on its Notifications screen.
 */
object PhoneNotifier {
    const val OPEN_EXTRA = "crdc_open"
    private const val CHANNEL = "council-notifications"
    private const val PREFS = "crdc-phone-alerts"

    /** Keep posting new notifications for as long as the app process lives. */
    fun watch(context: Context, sdk: CouncilSdk, activity: Class<*>) {
        val app = context.applicationContext
        sdk.scope.launch {
            sdk.observe(Entities.NOTIFICATIONS, AppNotification.serializer()).collectLatest { check(app, sdk, activity) }
        }
    }

    /** Post any notification the person has not been alerted to yet. */
    fun check(context: Context, sdk: CouncilSdk, activity: Class<*>) = synchronized(this) {
        val user = sdk.user.value?.username ?: return@synchronized
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val key = "seen-$user"
        val list = runCatching { sdk.list(Entities.NOTIFICATIONS, AppNotification.serializer()) }.getOrNull() ?: return@synchronized
        val firstTime = !prefs.contains(key)
        val seen = prefs.getStringSet(key, emptySet()).orEmpty()
        // The first time on this phone, older notifications are not replayed – only those that arrive from now on.
        val fresh = if (firstTime) emptyList() else list.filter { !it.isRead && it.id !in seen }.sortedBy { it.createdAt }
        if (fresh.isNotEmpty() && allowed(context)) {
            ensureChannel(context)
            val nm = NotificationManagerCompat.from(context)
            fresh.takeLast(6).forEach { n ->
                val intent = Intent(context, activity).putExtra(OPEN_EXTRA, "notification:${n.id}")
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
                val tap = PendingIntent.getActivity(context, n.id.hashCode(), intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
                val note = NotificationCompat.Builder(context, CHANNEL)
                    .setSmallIcon(R.drawable.ic_stat_council)
                    .setColor(0xFF1F7A3A.toInt())
                    .setContentTitle(n.title)
                    .setContentText(n.body)
                    .setStyle(NotificationCompat.BigTextStyle().bigText(n.body))
                    .setPriority(NotificationCompat.PRIORITY_HIGH)
                    .setCategory(NotificationCompat.CATEGORY_MESSAGE)
                    .setAutoCancel(true)
                    .setContentIntent(tap)
                    .build()
                runCatching { nm.notify(n.id.hashCode(), note) }
            }
        }
        prefs.edit().putStringSet(key, list.map { it.id }.toSet()).apply()
    }

    /** Remove a notification from the tray (it was opened in the app). */
    fun dismiss(context: Context, id: String) = runCatching { NotificationManagerCompat.from(context).cancel(id.hashCode()) }

    fun allowed(context: Context): Boolean =
        Build.VERSION.SDK_INT < 33 || ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    private fun ensureChannel(context: Context) {
        if (Build.VERSION.SDK_INT >= 26) {
            val nm = context.getSystemService(NotificationManager::class.java)
            if (nm.getNotificationChannel(CHANNEL) == null) {
                nm.createNotificationChannel(NotificationChannel(CHANNEL, "Council notifications", NotificationManager.IMPORTANCE_HIGH).apply {
                    description = "Approvals, payments, applications and messages from the council"
                })
            }
        }
    }
}
