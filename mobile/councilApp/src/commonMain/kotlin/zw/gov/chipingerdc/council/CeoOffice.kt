package zw.gov.chipingerdc.council

import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import zw.gov.chipingerdc.shared.ui.ListSearch
import zw.gov.chipingerdc.shared.ui.userError
import zw.gov.chipingerdc.shared.ui.AppScreen
import zw.gov.chipingerdc.shared.ui.CrdcColors
import zw.gov.chipingerdc.shared.ui.Field
import zw.gov.chipingerdc.shared.ui.Message
import zw.gov.chipingerdc.shared.ui.MessageKind
import zw.gov.chipingerdc.shared.ui.RowCard
import zw.gov.chipingerdc.shared.ui.ScrollColumn
import zw.gov.chipingerdc.shared.ui.SecondaryButton

private fun JsonObject.aw(k: String) = this[k]?.jsonPrimitive?.contentOrNull ?: ""

/** Everything waiting for the CEO's decision – the CEO's own list and the Personal Assistant's follow-up list. */
@Composable
fun CeoAwaitingScreen(ctx: Ctx) {
    var items by remember { mutableStateOf<List<JsonObject>?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var reload by remember { mutableIntStateOf(0) }
    var q by remember { mutableStateOf("") }
    LaunchedEffect(reload) {
        error = null
        runCatching { ctx.sdk.getJson("ceo/awaiting/") }
            .onSuccess { items = (it["items"] as? JsonArray)?.map { x -> x.jsonObject } ?: emptyList() }
            .onFailure { error = userError(it) }
    }
    AppScreen("Awaiting the CEO", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            error?.let { Message(it, MessageKind.WARNING); SecondaryButton("Try again", { reload++ }) }
            ListSearch(q) { q = it }
            val shown = items.orEmpty().filter { q.isBlank() || it.toString().contains(q.trim(), ignoreCase = true) }
            if (items != null && shown.isEmpty()) Text("Nothing is awaiting the CEO.", color = CrdcColors.Muted)
            shown.forEach { i -> RowCard("${i.aw("kind")} ${i.aw("ref")}", i.aw("text"), null, i.aw("stage"), "PENDING") }
        }
    }
}
