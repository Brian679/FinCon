package zw.gov.chipingerdc.shared

import android.content.Context
import com.google.firebase.FirebaseApp
import com.google.firebase.FirebaseOptions
import com.google.firebase.messaging.FirebaseMessaging
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch
import kotlinx.serialization.json.put

/** Implemented by each app's Application, so the push service can reach the app's data and open its screen. */
interface PushHost {
    val sdk: CouncilSdk
    val mainActivity: Class<*>
    /** "CLIENT" or "COUNCIL" */
    val pushApp: String
}

/** Firebase project values for this app, read at build time from google-services.json. Blank = instant push off. */
data class FirebaseConfig(val appId: String, val apiKey: String, val senderId: String, val projectId: String) {
    val isSet get() = appId.isNotBlank() && apiKey.isNotBlank() && projectId.isNotBlank()
}

/**
 * Instant notifications (Firebase Cloud Messaging). The council server sends a message the moment a notification is
 * created; the phone shows it in its notification panel straight away, even when the app is closed.
 * Without a Firebase configuration the apps still check for notifications every few minutes.
 */
object Push {
    private const val PREFS = "crdc-push"

    fun start(context: Context, config: FirebaseConfig, host: PushHost) {
        if (!config.isSet) return
        val ok = runCatching {
            if (FirebaseApp.getApps(context).isEmpty()) {
                FirebaseApp.initializeApp(context, FirebaseOptions.Builder().setApplicationId(config.appId).setApiKey(config.apiKey)
                    .setGcmSenderId(config.senderId).setProjectId(config.projectId).build())
            }
        }.isSuccess
        if (!ok) return
        // Each time someone signs in, tell the server which phone to reach them on.
        host.sdk.scope.launch {
            host.sdk.user.collectLatest { u -> if (u != null) refresh(context, host) }
        }
    }

    fun refresh(context: Context, host: PushHost) {
        if (FirebaseApp.getApps(context).isEmpty()) return
        runCatching {
            FirebaseMessaging.getInstance().token.addOnSuccessListener { token -> register(context, host, token) }
        }
    }

    fun register(context: Context, host: PushHost, token: String) {
        val user = host.sdk.user.value?.username ?: return
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        if (prefs.getString("sent-$user", null) == token) return
        host.sdk.enqueue("device.register", "Phone notifications") {
            put("token", token); put("app", host.pushApp); put("platform", "android")
        }
        prefs.edit().putString("sent-$user", token).apply()
        host.sdk.scope.launch { runCatching { host.sdk.sync.sync() } }
    }
}

/** Receives the council's messages from Firebase and puts them in the phone's notification panel. */
class CouncilMessagingService : FirebaseMessagingService() {
    private val host get() = application as? PushHost

    override fun onNewToken(token: String) {
        host?.let { Push.register(applicationContext, it, token) }
    }

    override fun onMessageReceived(message: RemoteMessage) {
        val h = host ?: return
        val d = message.data
        if (d["kind"] == "notification") {
            // Only for the person signed in on this phone now.
            val me = h.sdk.user.value?.username
            if (me != null && d["user"] == me) {
                PhoneNotifier.showPushed(applicationContext, h.mainActivity, me, d["id"].orEmpty(), d["title"].orEmpty(), d["body"].orEmpty(),
                    d["created_at"].orEmpty())
            }
        }
        // Bring the app's data up to date too, so the notification is there when it is opened.
        h.sdk.scope.launch { runCatching { if (h.sdk.session.isLoggedIn) h.sdk.sync.sync() } }
    }
}
