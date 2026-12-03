package zw.gov.chipingerdc.council

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.unit.dp
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import zw.gov.chipingerdc.shared.ui.AdminButton
import zw.gov.chipingerdc.shared.ui.AppScreen
import zw.gov.chipingerdc.shared.ui.CrdcColors
import zw.gov.chipingerdc.shared.ui.ListSearch
import zw.gov.chipingerdc.shared.ui.Message
import zw.gov.chipingerdc.shared.ui.MessageKind
import zw.gov.chipingerdc.shared.ui.RowCard
import zw.gov.chipingerdc.shared.ui.ScrollColumn
import zw.gov.chipingerdc.shared.ui.SecondaryButton

private fun JsonObject.m(k: String) = this[k]?.jsonPrimitive?.contentOrNull ?: ""

/** Registers that hold GPS positions – who sees the Map (the server decides what is on it). */
val MAP_CAPS = arrayOf("areas.view", "accounts.manage", "farms.view", "farms.manage", "water.view", "water.manage", "facilities.view",
    "facilities.manage", "sanitation.view", "sanitation.manage", "health.view", "health.manage", "wildlife.view", "wildlife.manage", "permits.view",
    "permits.manage", "incidents.view", "projects.view", "roads.view", "roads.manage", "lighting.view", "lighting.manage", "land.view", "land.manage",
    "assets.view")

/** Every located business centre, stand and field record the officer may see; a place opens in Google Maps. */
@Composable
fun MapScreen(ctx: Ctx) {
    var points by remember { mutableStateOf<List<JsonObject>?>(null) }
    var layers by remember { mutableStateOf<List<Pair<String, String>>>(emptyList()) }
    var error by remember { mutableStateOf<String?>(null) }
    var reload by remember { mutableIntStateOf(0) }
    var q by remember { mutableStateOf("") }
    var layer by remember { mutableStateOf("") }
    val uri = LocalUriHandler.current
    LaunchedEffect(reload) {
        error = null
        runCatching { ctx.sdk.getJson("map/") }
            .onSuccess { r ->
                points = (r["points"] as? JsonArray)?.map { it.jsonObject } ?: emptyList()
                layers = (r["layers"] as? JsonArray)?.map { it.jsonObject }?.map { it.m("key") to it.m("label") } ?: emptyList()
            }
            .onFailure { error = it.message ?: "Could not reach the council server." }
    }
    AppScreen("Map", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            error?.let { Message("The map needs a connection. $it", MessageKind.WARNING); SecondaryButton("Try again", { reload++ }) }
            val all = points.orEmpty()
            val counts = all.groupingBy { it.m("layer") }.eachCount()
            val shownLayers = layers.filter { (counts[it.first] ?: 0) > 0 }
            if (shownLayers.size > 1) {
                Row(Modifier.horizontalScroll(rememberScrollState()).padding(bottom = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    AdminButton("All (${all.size})", { layer = "" }, if (layer == "") CrdcColors.Action else CrdcColors.CloseButton, true, false, Modifier)
                    shownLayers.forEach { (k, label) ->
                        AdminButton("$label (${counts[k]})", { layer = k }, if (layer == k) CrdcColors.Action else CrdcColors.CloseButton, true, false, Modifier)
                    }
                }
            }
            ListSearch(q) { q = it }
            val words = q.trim().lowercase().split(" ").filter { it.isNotBlank() }
            val shown = all.filter { p ->
                (layer == "" || p.m("layer") == layer) &&
                    words.all { w -> "${p.m("title")} ${p.m("subtitle")} ${p.m("layer_label")}".lowercase().contains(w) }
            }
            if (points != null && shown.isEmpty()) Text(if (all.isEmpty()) "No places have a GPS position yet." else "No place matches.", color = CrdcColors.Muted)
            shown.take(400).forEach { p ->
                RowCard(p.m("title"), listOf(p.m("layer_label"), p.m("subtitle")).filter { it.isNotBlank() }.joinToString(" · "),
                    null, null, null, "${p.m("lat")}, ${p.m("lng")}") { uri.openUri(p.m("link")) }
            }
            if (shown.size > 400) Text("Showing the first 400 – search to narrow the list.", color = CrdcColors.Muted)
        }
    }
}
