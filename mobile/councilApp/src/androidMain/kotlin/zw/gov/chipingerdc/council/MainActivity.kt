package zw.gov.chipingerdc.council

import android.app.Application
import android.content.Context
import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import zw.gov.chipingerdc.shared.CouncilSdk
import zw.gov.chipingerdc.shared.DatabaseDriverFactory
import zw.gov.chipingerdc.shared.LaunchTarget
import zw.gov.chipingerdc.shared.PhoneNotifier
import zw.gov.chipingerdc.shared.model.AppKind
import java.util.concurrent.TimeUnit

class CouncilApplication : Application(), zw.gov.chipingerdc.shared.PushHost {
    override lateinit var sdk: CouncilSdk
        private set
    override val mainActivity: Class<*> get() = MainActivity::class.java
    override val pushApp = "COUNCIL"

    override fun onCreate() {
        super.onCreate()
        sdk = CouncilSdk(DatabaseDriverFactory(this), AppKind.COUNCIL, BuildConfig.SERVER_URL)
        SyncWorker.schedule(this)
        SyncWorker.soon(this)
        PhoneNotifier.watch(this, sdk, MainActivity::class.java)
        zw.gov.chipingerdc.shared.Push.start(this, zw.gov.chipingerdc.shared.FirebaseConfig(BuildConfig.FIREBASE_APP_ID,
            BuildConfig.FIREBASE_API_KEY, BuildConfig.FIREBASE_SENDER_ID, BuildConfig.FIREBASE_PROJECT_ID), this)
    }
}

class MainActivity : ComponentActivity() {
    private val askToNotify = registerForActivityResult(androidx.activity.result.contract.ActivityResultContracts.RequestPermission()) { ok ->
        zw.gov.chipingerdc.shared.PhoneAlerts.enabled.value = ok || PhoneNotifier.allowed(this)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        openFrom(intent)
        // Android 13+: ask once to show the council's notifications on the phone
        if (android.os.Build.VERSION.SDK_INT >= 33 && !PhoneNotifier.allowed(this)) askToNotify.launch(android.Manifest.permission.POST_NOTIFICATIONS)
        zw.gov.chipingerdc.shared.PhoneAlerts.turnOn = {
            if (android.os.Build.VERSION.SDK_INT >= 33 && shouldShowRequestPermissionRationale(android.Manifest.permission.POST_NOTIFICATIONS))
                askToNotify.launch(android.Manifest.permission.POST_NOTIFICATIONS)
            else PhoneNotifier.openSettings(this)
        }
        val sdk = (application as CouncilApplication).sdk
        setContent { CouncilApp(sdk) }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        openFrom(intent)
    }

    /** Opened by tapping a phone notification: go straight to it. */
    private fun openFrom(intent: Intent?) {
        intent?.getStringExtra(PhoneNotifier.OPEN_EXTRA)?.let { LaunchTarget.pending.value = it }
    }

    override fun onResume() {
        super.onResume()
        zw.gov.chipingerdc.shared.PhoneAlerts.enabled.value = PhoneNotifier.allowed(this) &&
            androidx.core.app.NotificationManagerCompat.from(this).areNotificationsEnabled()
    }

    override fun onStop() {
        super.onStop()
        // Make sure anything captured is uploaded as soon as a connection is available.
        SyncWorker.syncWhenOnline(this)
    }
}

/** Background sync: about every five minutes (at least every 15), and once whenever connectivity returns with work queued. */
class SyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val sdk = (applicationContext as CouncilApplication).sdk
        if (!sdk.session.isLoggedIn) return Result.success()
        val state = sdk.sync.sync()
        PhoneNotifier.check(applicationContext, sdk, MainActivity::class.java)
        soon(applicationContext, chained = "soon" in tags)
        return if (state.online == false && sdk.store.pendingCount() > 0) Result.retry() else Result.success()
    }

    companion object {
        private val online = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

        fun schedule(context: Context) {
            val req = PeriodicWorkRequestBuilder<SyncWorker>(15, TimeUnit.MINUTES).setConstraints(online).build()
            WorkManager.getInstance(context).enqueueUniquePeriodicWork("crdc-council-sync", ExistingPeriodicWorkPolicy.KEEP, req)
        }

        /** Check again in about five minutes, so new notifications reach the phone's panel quickly. */
        fun soon(context: Context, chained: Boolean = false) {
            val req = OneTimeWorkRequestBuilder<SyncWorker>().setConstraints(online).setInitialDelay(5, TimeUnit.MINUTES).addTag("soon").build()
            // From the 5-minute job itself, the next one follows it; from anywhere else, keep the one already waiting.
            WorkManager.getInstance(context).enqueueUniqueWork("crdc-council-sync-soon",
                if (chained) ExistingWorkPolicy.APPEND_OR_REPLACE else ExistingWorkPolicy.KEEP, req)
        }

        fun syncWhenOnline(context: Context) {
            val req = OneTimeWorkRequestBuilder<SyncWorker>().setConstraints(online).build()
            WorkManager.getInstance(context).enqueueUniqueWork("crdc-council-sync-now", ExistingWorkPolicy.REPLACE, req)
        }
    }
}
