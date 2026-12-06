package zw.gov.chipingerdc.council

import zw.gov.chipingerdc.shared.ui.ListSearch
import zw.gov.chipingerdc.shared.ui.matching
import androidx.compose.runtime.setValue
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.items
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import kotlinx.serialization.json.JsonObject
import zw.gov.chipingerdc.shared.model.Bill
import zw.gov.chipingerdc.shared.model.Entities
import zw.gov.chipingerdc.shared.model.TradingArea
import zw.gov.chipingerdc.shared.ui.AppScreen
import zw.gov.chipingerdc.shared.ui.CrdcColors
import zw.gov.chipingerdc.shared.ui.Empty
import zw.gov.chipingerdc.shared.ui.Kpi
import zw.gov.chipingerdc.shared.ui.ListScreen
import zw.gov.chipingerdc.shared.ui.PrimaryButton
import zw.gov.chipingerdc.shared.ui.RowCard
import zw.gov.chipingerdc.shared.ui.money

private fun d(s: String) = s.toDoubleOrNull() ?: 0.0
private fun ha(x: Double) = if (x % 1.0 == 0.0) x.toInt().toString() else ((x * 10).toInt() / 10.0).toString()

/** Farm levy still owed on each farmer's plot (only when this officer's phone holds the bills). */
private fun owedByProperty(bills: List<Bill>) =
    bills.filter { it.property != null && it.status in listOf("UNPAID", "PART") }.groupBy { it.property!! }.mapValues { (_, bs) -> bs.sumOf { d(it.outstanding) } }

/** Farms: one line per farm / farming scheme – its farmers, hectares and farm levy owed. */
@Composable
fun FarmsScreen(ctx: Ctx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val sdk = ctx.sdk
    val farms by sdk.observe(Entities.FARMS, JsonObject.serializer()).collectAsState(initial = emptyList())
    val areas by sdk.observe(Entities.TRADING_AREAS, TradingArea.serializer()).collectAsState(initial = emptyList())
    val bills by sdk.observe(Entities.BILLS, Bill.serializer()).collectAsState(initial = emptyList())
    val owed = owedByProperty(bills)
    val showLevy = ctx.me.can("finance.view", "accounts.manage", "receipt.create")
    val schemes = areas.filter { it.kind == "FARM" }.sortedBy { it.name }
    val live = farms.filter { it.s("is_deleted") != "true" }
    val rows = schemes.map { sc -> sc to live.filter { it.s("scheme") == sc.id } } +
        listOfNotNull(live.filter { it.s("scheme").isBlank() }.takeIf { it.isNotEmpty() }?.let { null as TradingArea? to it })
    AppScreen("Farms", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            item {
                Column(Modifier.padding(horizontal = 12.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Kpi("Farms", schemes.size.toString(), "${live.size} plots", CrdcColors.Blue, Modifier.weight(1f))
                        Kpi("Farmers", live.map { it.s("owner") }.distinct().size.toString(), "${ha(live.sumOf { d(it.s("hectares")) })} ha", CrdcColors.Success, Modifier.weight(1f))
                    }
                    if (showLevy) Kpi("Farm levy owed", "USD ${money(live.sumOf { owed[it.s("property")] ?: 0.0 }.toString())}",
                        "${live.count { (owed[it.s("property")] ?: 0.0) > 0.005 }} plots owing", CrdcColors.Danger, Modifier.fillMaxWidth())
                    if (ctx.me.can("farms.manage")) zw.gov.chipingerdc.shared.ui.ObjectTools { PrimaryButton("Add farmer", onClick = { ctx.go(Screen.RegisterForm("farms", null)) }) }
                }
            }
            if (rows.isEmpty()) item { Empty("No farms.") }
            items(rows.matching(listQuery), key = { it.first?.id ?: "none" }) { (sc, plots) ->
                val levy = plots.sumOf { owed[it.s("property")] ?: 0.0 }
                RowCard(sc?.name ?: "Farms not in a farm scheme",
                    "${plots.map { it.s("owner") }.distinct().size} farmers · ${plots.size} plots · ${ha(plots.sumOf { d(it.s("hectares")) })} ha" +
                        (sc?.ward?.let { " · Ward $it" } ?: ""),
                    if (showLevy && levy > 0.005) "USD ${money(levy.toString())} owed" else null) {
                    ctx.go(Screen.FarmScheme(sc?.id ?: ""))
                }
            }
        }
    }
}

/** One farm: every farmer's plot with its size and farm levy position. */
@Composable
fun FarmSchemeScreen(ctx: Ctx, schemeId: String) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val sdk = ctx.sdk
    val farms by sdk.observe(Entities.FARMS, JsonObject.serializer()).collectAsState(initial = emptyList())
    val areas by sdk.observe(Entities.TRADING_AREAS, TradingArea.serializer()).collectAsState(initial = emptyList())
    val bills by sdk.observe(Entities.BILLS, Bill.serializer()).collectAsState(initial = emptyList())
    val owed = owedByProperty(bills)
    val showLevy = ctx.me.can("finance.view", "accounts.manage", "receipt.create")
    val scheme = areas.firstOrNull { it.id == schemeId }
    val plots = farms.filter { it.s("is_deleted") != "true" && it.s("scheme") == schemeId }.sortedBy { it.s("farm_number") }
    AppScreen(scheme?.name ?: "Farms not in a farm scheme", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            item {
                Column(Modifier.padding(horizontal = 12.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Kpi("Farmers", plots.map { it.s("owner") }.distinct().size.toString(), "${plots.size} plots", CrdcColors.Blue, Modifier.weight(1f))
                        Kpi("Hectares", ha(plots.sumOf { d(it.s("hectares")) }), scheme?.ward?.let { "Ward $it" }, CrdcColors.Success, Modifier.weight(1f))
                    }
                    if (showLevy) Kpi("Farm levy owed", "USD ${money(plots.sumOf { owed[it.s("property")] ?: 0.0 }.toString())}",
                        "${plots.count { (owed[it.s("property")] ?: 0.0) > 0.005 }} of ${plots.size} plots owing", CrdcColors.Danger, Modifier.fillMaxWidth())
                }
            }
            if (plots.isEmpty()) item { Empty("No farmers registered on this farm.") }
            items(plots.matching(listQuery), key = { it.s("id") }) { f ->
                val o = owed[f.s("property")] ?: 0.0
                RowCard("${f.s("farm_number")} · ${f.s("owner_name")}", "${ha(d(f.s("hectares")))} ha · ${f.s("farm_type_label")} · ${f.s("activity_label")}",
                    if (showLevy && o > 0.005) "USD ${money(o.toString())}" else null,
                    if (showLevy) (if (o > 0.005) "OWING" else "PAID UP") else null, if (o > 0.005) "URGENT" else "PAID") {
                    ctx.go(Screen.RegisterItem("farms", f.s("id")))
                }
            }
        }
    }
}
