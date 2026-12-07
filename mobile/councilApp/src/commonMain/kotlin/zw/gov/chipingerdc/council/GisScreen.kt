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
import zw.gov.chipingerdc.shared.ui.userError
import zw.gov.chipingerdc.shared.ui.AdminButton
import zw.gov.chipingerdc.shared.ui.AppScreen
import zw.gov.chipingerdc.shared.ui.CrdcColors
import zw.gov.chipingerdc.shared.ui.ListSearch
import zw.gov.chipingerdc.shared.ui.Message
import zw.gov.chipingerdc.shared.ui.MessageKind
import zw.gov.chipingerdc.shared.ui.RowCard
import zw.gov.chipingerdc.shared.ui.ScrollColumn
import zw.gov.chipingerdc.shared.ui.SecondaryButton

private fun JsonObject.g(k: String) = this[k]?.jsonPrimitive?.contentOrNull ?: ""

private fun fmtNum(s: String, digits: Int): String {
    val d = s.toDoubleOrNull() ?: return ""
    val p = when (digits) { 3 -> 1000.0; 2 -> 100.0; else -> 1.0 }
    val r = kotlin.math.round(d * p) / p
    val whole = r.toLong()
    val frac = kotlin.math.round((r - whole) * p).toLong()
    val w = whole.toString().reversed().chunked(3).joinToString(",").reversed()
    return if (digits == 0) w else w + "." + frac.toString().padStart(digits, '0')
}

/** Size of a GIS feature: area for areas, length for lines, the position for points. */
private fun featureSize(f: JsonObject): String {
    val ha = f.g("area_ha"); val km = f.g("length_km")
    return when {
        ha.isNotBlank() && ha != "null" -> fmtNum(ha, 2) + " ha"
        km.isNotBlank() && km != "null" -> fmtNum(km, 2) + " km"
        else -> "${f.g("lat")}, ${f.g("lng")}"
    }
}

/** GIS layers (ward boundaries, zoning, parcels, pipelines …) and their features; a feature opens in Google Maps. Drawing is on the staff website. */
@Composable
fun GisScreen(ctx: Ctx) {
    var features by remember { mutableStateOf<List<JsonObject>?>(null) }
    var layers by remember { mutableStateOf<List<Pair<String, String>>>(emptyList()) }
    var error by remember { mutableStateOf<String?>(null) }
    var reload by remember { mutableIntStateOf(0) }
    var q by remember { mutableStateOf("") }
    var layer by remember { mutableStateOf("") }
    val uri = LocalUriHandler.current
    LaunchedEffect(reload) {
        error = null
        runCatching { ctx.sdk.getJson("gis/") }
            .onSuccess { r ->
                features = (r["features"] as? JsonArray)?.map { it.jsonObject } ?: emptyList()
                layers = (r["layers"] as? JsonArray)?.map { it.jsonObject }?.map { it.g("id") to it.g("name") } ?: emptyList()
            }
            .onFailure { error = userError(it) }
    }
    AppScreen("GIS", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            error?.let { Message(it, MessageKind.WARNING); SecondaryButton("Try again", { reload++ }) }
            val all = features.orEmpty()
            val counts = all.groupingBy { it.g("layer") }.eachCount()
            if (layers.size > 1) {
                Row(Modifier.horizontalScroll(rememberScrollState()).padding(bottom = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    AdminButton("All (${all.size})", { layer = "" }, if (layer == "") CrdcColors.Action else CrdcColors.CloseButton, true, false, Modifier)
                    layers.forEach { (k, label) ->
                        AdminButton("$label (${counts[k] ?: 0})", { layer = k }, if (layer == k) CrdcColors.Action else CrdcColors.CloseButton, true, false, Modifier)
                    }
                }
            }
            ListSearch(q) { q = it }
            val names = layers.toMap()
            val words = q.trim().lowercase().split(" ").filter { it.isNotBlank() }
            val shown = all.filter { f ->
                (layer == "" || f.g("layer") == layer) &&
                    words.all { w -> "${f.g("name")} ${names[f.g("layer")]} ward ${f.g("ward")}".lowercase().contains(w) }
            }
            if (features != null && shown.isEmpty()) Text(if (all.isEmpty()) "None yet." else "Nothing matches.", color = CrdcColors.Muted)
            shown.take(400).forEach { f ->
                val ward = f.g("ward").takeIf { it.isNotBlank() && it != "null" }?.let { "Ward $it" }
                RowCard(f.g("name").ifBlank { names[f.g("layer")] ?: "Feature" }, listOfNotNull(names[f.g("layer")], ward).joinToString(" · "),
                    featureSize(f)) { uri.openUri("https://www.google.com/maps/search/?api=1&query=${f.g("lat")},${f.g("lng")}") }
            }
            if (shown.size > 400) Text("Showing the first 400 – search to narrow the list.", color = CrdcColors.Muted)
        }
    }
}
