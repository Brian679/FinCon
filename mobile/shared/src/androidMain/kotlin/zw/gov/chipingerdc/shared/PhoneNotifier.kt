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
 * Runs after every sync: every minute while the app is open, and every few minutes in the background.
 * Tapping a notification opens the app on its Notifications screen.
 */
object PhoneNotifier {
    const val OPEN_EXTRA = "crdc_open"
    private const val CHANNEL = "council-notifications"
    private const val PREFS = "crdc-phone-alerts"
    private const val GROUP = "crdc-notifications"
    private const val SUMMARY_ID = 0x0C0DC

    /** Keep posting new notifications for as long as the app process lives. */
    fun watch(context: Context, sdk: CouncilSdk, activity: Class<*>) {
        val app = context.applicationContext
        sdk.scope.launch {
            sdk.observe(Entities.NOTIFICATIONS, AppNotification.serializer()).collectLatest { check(app, sdk, activity) }
        }
    }

    /** Post any notification the person has not been alerted to yet. */
    fun check(context: Context, sdk: CouncilSdk, activity: Class<*>) = synchronized(this) {
        zw.gov.chipingerdc.shared.PhoneAlerts.enabled.value = allowed(context)
        val user = sdk.user.value?.username ?: return@synchronized
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val key = "seen-$user"
        val list = runCatching { sdk.list(Entities.NOTIFICATIONS, AppNotification.serializer()) }.getOrNull() ?: return@synchronized
        val firstTime = !prefs.contains(key)
        val seen = prefs.getStringSet(key, emptySet()).orEmpty()
        val unread = list.filter { !it.isRead && it.id !in seen }.sortedBy { it.createdAt }
        // The first time on this phone: the unread ones from the last two days, not the whole history.
        val fresh = if (firstTime) unread.filter { isRecent(it.createdAt) }.takeLast(5) else unread
        // Notifications read in the app (here or on another device) leave the panel.
        list.filter { it.isRead }.forEach { dismiss(context, it.id) }
        if (fresh.isNotEmpty() && allowed(context)) {
            ensureChannel(context)
            val nm = NotificationManagerCompat.from(context)
            fresh.takeLast(8).forEach { n ->
                val note = base(context, activity, "notification:${n.id}", n.id.hashCode())
                    .setContentTitle(n.title)
                    .setContentText(n.body)
                    .setStyle(NotificationCompat.BigTextStyle().bigText(n.body))
                    .setWhen(millis(n.createdAt))
                    .setShowWhen(true)
                    .setGroup(GROUP)
                    .setPublicVersion(base(context, activity, "notification:${n.id}", n.id.hashCode())
                        .setContentTitle("Chipinge Rural District Council").setContentText("New notification").build())
                    .build()
                runCatching { nm.notify(n.id.hashCode(), note) }
            }
            // Several at once are grouped under one summary in the panel.
            val waiting = list.filter { !it.isRead }.sortedByDescending { it.createdAt }
            if (waiting.size > 1) {
                val inbox = NotificationCompat.InboxStyle().setSummaryText("${waiting.size} unread")
                waiting.take(6).forEach { inbox.addLine(it.title) }
                val summary = base(context, activity, "notifications", SUMMARY_ID)
                    .setContentTitle("${waiting.size} new notifications")
                    .setContentText(waiting.first().title)
                    .setStyle(inbox)
                    .setNumber(waiting.size)
                    .setGroup(GROUP)
                    .setGroupSummary(true)
                    .build()
                runCatching { nm.notify(SUMMARY_ID, summary) }
            }
        }
        if (list.none { !it.isRead }) runCatching { NotificationManagerCompat.from(context).cancel(SUMMARY_ID) }
        prefs.edit().putStringSet(key, list.map { it.id }.toSet()).apply()
    }

    /** A notification that arrived instantly from the server (Firebase): show it now and remember it, so it is not shown twice. */
    fun showPushed(context: Context, activity: Class<*>, user: String, id: String, title: String, body: String, createdAt: String) =
        synchronized(this) {
            if (id.isBlank() || title.isBlank()) return@synchronized
            val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            val key = "seen-$user"
            val seen = prefs.getStringSet(key, null)
            if (seen != null && id in seen) return@synchronized
            if (allowed(context)) {
                ensureChannel(context)
                val note = base(context, activity, "notification:$id", id.hashCode())
                    .setContentTitle(title)
                    .setContentText(body)
                    .setStyle(NotificationCompat.BigTextStyle().bigText(body))
                    .setWhen(millis(createdAt))
                    .setShowWhen(true)
                    .setGroup(GROUP)
                    .setPublicVersion(base(context, activity, "notification:$id", id.hashCode())
                        .setContentTitle("Chipinge Rural District Council").setContentText("New notification").build())
                    .build()
                runCatching { NotificationManagerCompat.from(context).notify(id.hashCode(), note) }
            }
            // Mark it as shown. (On a new phone the record starts at the first full check; showing it again there only
            // replaces this same entry in the panel.)
            if (seen != null) prefs.edit().putStringSet(key, seen + id).apply()
        }

    private fun base(context: Context, activity: Class<*>, open: String, code: Int): NotificationCompat.Builder {
        val intent = Intent(context, activity).putExtra(OPEN_EXTRA, open)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        val tap = PendingIntent.getActivity(context, code, intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        return NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_council)
            .setColor(0xFF1F7A3A.toInt())
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(NotificationCompat.CATEGORY_MESSAGE)
            .setDefaults(NotificationCompat.DEFAULT_ALL)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setAutoCancel(true)
            .setContentIntent(tap)
    }

    private fun millis(iso: String): Long = runCatching { kotlinx.datetime.Instant.parse(iso).toEpochMilliseconds() }
        .getOrElse { System.currentTimeMillis() }

    private fun isRecent(iso: String) = System.currentTimeMillis() - millis(iso) < 2 * 24 * 3600_000L

    /** Opens the phone's notification settings for this app (used when notifications were refused). */
    fun openSettings(context: Context) {
        val intent = if (Build.VERSION.SDK_INT >= 26) Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
            .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, context.packageName)
        else Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS, android.net.Uri.fromParts("package", context.packageName, null))
        runCatching { context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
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
