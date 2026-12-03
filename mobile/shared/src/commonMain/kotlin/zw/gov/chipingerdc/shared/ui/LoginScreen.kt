package zw.gov.chipingerdc.shared.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import zw.gov.chipingerdc.shared.CouncilSdk

/** Django admin login page: grey page, white box with the green/gold header. */
@Composable
fun LoginScreen(sdk: CouncilSdk, subtitle: String, footer: String, onRegister: (() -> Unit)? = null, allowServerSettings: Boolean = true) {
    val scope = rememberCoroutineScope()
    var server by remember { mutableStateOf(sdk.session.baseUrl) }
    var username by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var showServer by remember { mutableStateOf(false) }

    Column(Modifier.fillMaxSize().background(CrdcColors.Darkened)) {
        // Page header: council logo and name, as on every screen
        HeaderBrand(
            Modifier.fillMaxWidth().background(CrdcColors.Green).statusBarsPadding().height(HEADER_HEIGHT).padding(horizontal = 16.dp),
            logoSize = 34.dp,
        )
        Box(Modifier.fillMaxWidth().height(3.dp).background(CrdcColors.Gold))
        Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
        Column(
            Modifier.widthIn(max = 420.dp).fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp)
                .border(1.dp, CrdcColors.Hairline).background(androidx.compose.ui.graphics.Color.White),
        ) {
            Text("Log in", color = CrdcColors.Gold, fontSize = 20.sp, fontWeight = FontWeight.Light,
                modifier = Modifier.fillMaxWidth().background(CrdcColors.Green).padding(horizontal = 18.dp, vertical = 14.dp))
            Box(Modifier.fillMaxWidth().height(3.dp).background(CrdcColors.Gold))
            Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
                if (subtitle.isNotBlank()) Text(subtitle, color = CrdcColors.Muted, fontSize = 13.sp)
                if (error != null) Message(error!!, MessageKind.ERROR)
                Field("Username", username, { username = it })
                Field("Password", password, { password = it }, password = true)
                if (showServer) Field("Server address", server, { server = it })
                PrimaryButton("Log in", busy = busy, enabled = username.isNotBlank(), onClick = {
                    busy = true
                    error = null
                    scope.launch {
                        runCatching { sdk.login(server, username, password) }
                            .onFailure { error = loginError(it) }
                        busy = false
                    }
                })
                if (allowServerSettings) Text(if (showServer) "Hide server settings" else "Server settings", color = CrdcColors.Blue, fontSize = 13.sp,
                    modifier = Modifier.clickable { showServer = !showServer })
                if (onRegister != null) Text("No account yet? Create one – it is free", color = CrdcColors.Blue, fontSize = 13.sp,
                    modifier = Modifier.clickable { onRegister() })
                if (footer.isNotBlank()) Text(footer, color = CrdcColors.Muted, fontSize = 12.sp, textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth())
            }
        }
    }
    }
}

/** Sign-in failures: wrong details, too many attempts, no internet, or the council system cannot be reached. */
internal fun loginError(e: Throwable): String = userError(e)
