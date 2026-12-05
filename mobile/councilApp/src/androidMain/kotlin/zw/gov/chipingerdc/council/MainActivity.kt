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

class CouncilApplication : Application() {
    lateinit var sdk: CouncilSdk
        private set

    override fun onCreate() {
        super.onCreate()
        sdk = CouncilSdk(DatabaseDriverFactory(this), AppKind.COUNCIL, BuildConfig.SERVER_URL)
        SyncWorker.schedule(this)
        PhoneNotifier.watch(this, sdk, MainActivity::class.java)
    }
}

class MainActivity : ComponentActivity() {
    private val askToNotify = registerForActivityResult(androidx.activity.result.contract.ActivityResultContracts.RequestPermission()) { }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        openFrom(intent)
        // Android 13+: ask once to show the council's notifications on the phone
        if (android.os.Build.VERSION.SDK_INT >= 33 && !PhoneNotifier.allowed(this)) askToNotify.launch(android.Manifest.permission.POST_NOTIFICATIONS)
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

    override fun onStop() {
        super.onStop()
        // Make sure anything captured is uploaded as soon as a connection is available.
        SyncWorker.syncWhenOnline(this)
    }
}

/** Background sync: every 15 minutes, and once whenever connectivity returns with work queued. */
class SyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val sdk = (applicationContext as CouncilApplication).sdk
        if (!sdk.session.isLoggedIn) return Result.success()
        val state = sdk.sync.sync()
        PhoneNotifier.check(applicationContext, sdk, MainActivity::class.java)
        return if (state.online == false && sdk.store.pendingCount() > 0) Result.retry() else Result.success()
    }

    companion object {
        private val online = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

        fun schedule(context: Context) {
            val req = PeriodicWorkRequestBuilder<SyncWorker>(15, TimeUnit.MINUTES).setConstraints(online).build()
            WorkManager.getInstance(context).enqueueUniquePeriodicWork("crdc-council-sync", ExistingPeriodicWorkPolicy.KEEP, req)
        }

        fun syncWhenOnline(context: Context) {
            val req = OneTimeWorkRequestBuilder<SyncWorker>().setConstraints(online).build()
            WorkManager.getInstance(context).enqueueUniqueWork("crdc-council-sync-now", ExistingWorkPolicy.REPLACE, req)
        }
    }
}
