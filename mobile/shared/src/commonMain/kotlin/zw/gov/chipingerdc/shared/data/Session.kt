package zw.gov.chipingerdc.shared.data

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import zw.gov.chipingerdc.shared.model.AppJson
import zw.gov.chipingerdc.shared.model.Me
import kotlin.uuid.Uuid

/** Tokens, user profile and settings, persisted in the local database so the
 *  user stays signed in (and can keep working) while offline. */
class Session(private val store: LocalStore, defaultBaseUrl: String) {
    private val _user = MutableStateFlow(store.value(KEY_USER)?.let { runCatching { AppJson.decodeFromString(Me.serializer(), it) }.getOrNull() })
    val user: StateFlow<Me?> = _user.asStateFlow()

    // A saved development address (emulator / this computer) from an older build is ignored in favour of the build's default.
    var baseUrl: String = store.value(KEY_URL)?.takeUnless { url -> DEV_HOSTS.any { url.contains(it) } } ?: defaultBaseUrl
        set(value) {
            field = value.trim().trimEnd('/')
            store.setValue(KEY_URL, field)
        }

    val accessToken: String? get() = store.value(KEY_ACCESS)
    val refreshToken: String? get() = store.value(KEY_REFRESH)
    /** Password typed at a sign-in without connection; kept in memory only, to sign in to the server once it is reachable. */
    internal var offlinePassword: String? = null

    val isLoggedIn: Boolean get() = _user.value != null && (refreshToken != null || offlinePassword != null)

    @kotlinx.serialization.Serializable
    private data class OfflineLogin(val username: String, val salt: String, val hash: String, val user: Me)

    private fun offlineRecord(): OfflineLogin? =
        store.value(KEY_OFFLINE)?.let { runCatching { AppJson.decodeFromString(OfflineLogin.serializer(), it) }.getOrNull() }

    /** After a successful sign-in with the server: remember this user's password (salted hash only) for sign-in without connection. */
    fun rememberOffline(username: String, password: String, me: Me) {
        val salt = Uuid.random().toString()
        store.setValue(KEY_OFFLINE, AppJson.encodeToString(OfflineLogin.serializer(),
            OfflineLogin(username.trim().lowercase(), salt, PasswordHash.hash(password, salt), me)))
    }

    /** The server no longer accepts the saved password (changed elsewhere): stop accepting it on this phone. */
    fun forgetOffline() { store.setValue(KEY_OFFLINE, null); offlinePassword = null }

    /** Sign in on this phone when the server cannot be reached: same user and password as the last successful sign-in. */
    fun offlineLogin(username: String, password: String): Me? {
        val rec = offlineRecord() ?: return null
        if (rec.username != username.trim().lowercase() || !PasswordHash.matches(password, rec.salt, rec.hash)) return null
        offlinePassword = password
        _user.value = rec.user
        return rec.user
    }

    val deviceId: String = store.value(KEY_DEVICE) ?: Uuid.random().toString().also { store.setValue(KEY_DEVICE, it) }

    fun saveLogin(access: String, refresh: String, me: Me) {
        val previous = store.value(KEY_LAST_USER)
        if (previous != null && previous != me.username) {
            // Never show one officer's offline data to another officer.
            store.clearData()
        }
        store.setValue(KEY_ACCESS, access)
        store.setValue(KEY_REFRESH, refresh)
        store.setValue(KEY_USER, AppJson.encodeToString(Me.serializer(), me))
        store.setValue(KEY_LAST_USER, me.username)
        _user.value = me
    }

    fun updateTokens(access: String, refresh: String?) {
        store.setValue(KEY_ACCESS, access)
        if (refresh != null) store.setValue(KEY_REFRESH, refresh)
    }

    fun updateUser(me: Me) {
        store.setValue(KEY_USER, AppJson.encodeToString(Me.serializer(), me))
        _user.value = me
        offlineRecord()?.let { store.setValue(KEY_OFFLINE, AppJson.encodeToString(OfflineLogin.serializer(), it.copy(user = me))) }
    }

    /** Sign out but keep unsynced work on the phone; it is uploaded at next login by the same user. */
    fun logout() {
        store.setValue(KEY_ACCESS, null)
        store.setValue(KEY_REFRESH, null)
        store.setValue(KEY_USER, null)
        offlinePassword = null
        _user.value = null
    }

    var lastSync: String?
        get() = store.value(KEY_LAST_SYNC)
        set(v) = store.setValue(KEY_LAST_SYNC, v)

    companion object {
        private const val KEY_URL = "base_url"
        private val DEV_HOSTS = listOf("://10.0.2.2", "://localhost", "://127.0.0.1")
        private const val KEY_ACCESS = "access"
        private const val KEY_REFRESH = "refresh"
        private const val KEY_USER = "user"
        private const val KEY_LAST_USER = "last_user"
        private const val KEY_DEVICE = "device_id"
        private const val KEY_LAST_SYNC = "last_sync"
        private const val KEY_OFFLINE = "offline_login"
    }
}
