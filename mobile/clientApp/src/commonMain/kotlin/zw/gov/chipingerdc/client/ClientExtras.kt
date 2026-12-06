package zw.gov.chipingerdc.client

import zw.gov.chipingerdc.shared.ui.userError
import zw.gov.chipingerdc.shared.ui.ListSearch
import zw.gov.chipingerdc.shared.ui.matching
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import kotlinx.datetime.plus
import kotlinx.datetime.toLocalDateTime
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import zw.gov.chipingerdc.shared.model.ClientAccount
import zw.gov.chipingerdc.shared.model.Entities
import zw.gov.chipingerdc.shared.ui.AppScreen
import zw.gov.chipingerdc.shared.ui.ChoicePicker
import zw.gov.chipingerdc.shared.ui.CrdcColors
import zw.gov.chipingerdc.shared.ui.EmptyState
import zw.gov.chipingerdc.shared.ui.Field
import zw.gov.chipingerdc.shared.ui.InfoBox
import zw.gov.chipingerdc.shared.ui.KeyValue
import zw.gov.chipingerdc.shared.ui.ListScreen
import zw.gov.chipingerdc.shared.ui.RowCard
import zw.gov.chipingerdc.shared.ui.PrimaryButton
import zw.gov.chipingerdc.shared.ui.ScrollColumn
import zw.gov.chipingerdc.shared.ui.SecondaryButton
import zw.gov.chipingerdc.shared.ui.SectionCard
import zw.gov.chipingerdc.shared.ui.StatusChip
import zw.gov.chipingerdc.shared.ui.money
import zw.gov.chipingerdc.shared.ui.prettyDate

private fun JsonObject.s(k: String) = (this[k] as? JsonPrimitive)?.contentOrNull ?: ""
private fun JsonObject.list(k: String) = (this[k] as? JsonArray)?.map { it.jsonObject } ?: emptyList()

// ------------------------------------------------------------------- fines
@Composable
fun FinesScreen(ctx: CCtx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val fines by ctx.sdk.observe(Entities.FINES, JsonObject.serializer()).collectAsState(initial = emptyList())
    AppScreen("Fines", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        zw.gov.chipingerdc.shared.ui.TopAction { PrimaryButton("Find a fine", onClick = { ctx.go(CScreen.FindFine) }) }
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (fines.isEmpty()) item {
                EmptyState("No fines.", "")
            }
            items(fines.sortedByDescending { it.s("date") }.matching(listQuery), key = { it.s("id") }) { f ->
                SectionCard("${f.s("reference")} – ${f.s("offence_name").substringBefore(" (")}") {
                    KeyValue("Where", f.s("location")); KeyValue("Date", prettyDate(f.s("date")))
                    KeyValue("Amount", "USD ${money(f.s("amount"))}")
                    Row { StatusChip(f.s("status_label"), when (f.s("status")) { "ISSUED" -> "UNPAID"; "COURT" -> "URGENT"; else -> f.s("status") }) }
                }
            }
        }
    }
}

@Composable
fun FindFineScreen(ctx: CCtx) {
    val scope = rememberCoroutineScope()
    var ref by remember { mutableStateOf("") }
    var key by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    AppScreen("Find a fine", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            Field("Fine number", ref, { ref = it.uppercase() })
            Field("Phone number or National ID", key, { key = it })
            error?.let { InfoBox(it, CrdcColors.Danger) }
            PrimaryButton("Add fine", busy = busy, enabled = ref.isNotBlank() && key.isNotBlank(), onClick = {
                busy = true; error = null
                scope.launch {
                    runCatching {
                        val r = ctx.sdk.postJson("fines/claim/", buildJsonObject { put("reference", ref.trim()); put("id_or_phone", key.trim()) })
                        (r["account"] as? JsonObject)?.let { ctx.sdk.store.upsert(Entities.ACCOUNTS, it) }
                        (r["fine"] as? JsonObject)?.let { ctx.sdk.store.upsert(Entities.FINES, it) }
                        listOf(Entities.ACCOUNTS, Entities.BILLS, Entities.FINES, Entities.RECEIPTS).forEach { ctx.sdk.store.resetCursor(it) }
                        ctx.sdk.sync.sync()
                        ctx.back()
                    }.onFailure { error = userError(it) }
                    busy = false
                }
            })
        }
    }
}

// ---------------------------------------------------------- resource permits
/** Same default fees as the council (the deciding officer may adjust them). */
private val TARIFF = listOf(
    Triple("SAND", "Sand extraction", "cubic metres" to 3.0), Triple("GRAVEL", "Gravel / quarry stone", "cubic metres" to 4.0),
    Triple("CLAY", "Clay / brick moulding", "cubic metres" to 2.0), Triple("FIREWOOD", "Firewood", "cords / stacks" to 5.0),
    Triple("THATCH", "Thatch grass & reeds", "bundles" to 0.5), Triple("TIMBER", "Timber harvesting", "cubic metres" to 12.0),
    Triple("MINING", "Small-scale mining", "months" to 75.0),
)

val VEHICLE_TYPES = listOf("" to "—", "TRUCK" to "Truck / tipper", "TRACTOR" to "Tractor and trailer", "PICKUP" to "Pick-up / light truck",
    "CART" to "Scotch cart", "WHEELBARROW" to "Wheelbarrow / by hand", "OTHER" to "Other")

private fun permitActions(ctx: CCtx, p: JsonObject) = buildList {
    add(zw.gov.chipingerdc.shared.ui.shareAction("${p.s("permit_type_label")} permit ${p.s("reference")} – ${p.s("status_label")}\nChipinge Rural District Council"))
    if (p.s("can_delete") == "true") add(zw.gov.chipingerdc.shared.ui.deleteAction("permit application ${p.s("reference")}") {
        ctx.sdk.deleteRecord(Entities.RESOURCE_PERMITS, p.s("id"), "Delete permit ${p.s("reference")}", it)
        ctx.back()
    })
}

@Composable
fun PermitsScreen(ctx: CCtx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val permits by ctx.sdk.observe(Entities.RESOURCE_PERMITS, JsonObject.serializer()).collectAsState(initial = emptyList())
    AppScreen("Permits", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        zw.gov.chipingerdc.shared.ui.TopAction { PrimaryButton("Apply for a permit", onClick = { ctx.go(CScreen.ApplyPermit) }) }
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (permits.isEmpty()) item { EmptyState("No permits.", "") }
            items(permits.sortedByDescending { it.s("created_at") }.matching(listQuery), key = { it.s("id") }) { p ->
                val active = p.s("status") == "ACTIVE"
                val sub = listOf(p.s("location"), if (active) "valid until ${prettyDate(p.s("valid_to"))}" else "")
                    .filter { it.isNotBlank() }.joinToString(" · ")
                RowCard("${p.s("permit_type_label")} – ${p.s("reference")}", sub, "${money(p.s("quantity_allowed"))} ${p.s("unit_label")}",
                    p.s("status_label").ifBlank { "Submitting" }, p.s("status"), actions = permitActions(ctx, p)) { ctx.go(CScreen.PermitDetail(p.s("id"))) }
            }
        }
    }
}

@Composable
fun PermitDetailScreen(ctx: CCtx, id: String) {
    val permits by ctx.sdk.observe(Entities.RESOURCE_PERMITS, JsonObject.serializer()).collectAsState(initial = emptyList())
    val p = permits.firstOrNull { it.s("id") == id }
    val scope = rememberCoroutineScope()
    val uri = androidx.compose.ui.platform.LocalUriHandler.current
    var printError by remember { mutableStateOf<String?>(null) }
    AppScreen(p?.let { "${it.s("permit_type_label")} – ${it.s("reference")}" } ?: "Permit", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        if (p == null) { EmptyState("Permit not found.", ""); return@AppScreen }
        val status = p.s("status")
        val active = status == "ACTIVE"
        val issued = status in listOf("ACTIVE", "COLLECTED", "EXPIRED", "SUSPENDED")
        if (issued) zw.gov.chipingerdc.shared.ui.TopAction { PrimaryButton("Print permit", onClick = {
            printError = null
            scope.launch {
                runCatching { ctx.sdk.postJson("permits/${p.s("id")}/print-link/", buildJsonObject { }) }
                    .onSuccess { r -> (r["url"] as? JsonPrimitive)?.contentOrNull?.let { uri.openUri(it) } }
                    .onFailure { printError = userError(it) }
            }
        }) }
        ScrollColumn {
            printError?.let { e -> InfoBox(e, CrdcColors.Danger) }
            SectionCard("Permit") {
                if (issued) KeyValue("Permit number", p.s("reference")) else KeyValue("Reference", p.s("reference"))
                KeyValue("Status", p.s("status_label").ifBlank { "Submitting" })
                if (p.s("collection_date").isNotBlank()) KeyValue("Collection date", prettyDate(p.s("collection_date")))
                if (p.s("valid_from").isNotBlank()) KeyValue("Valid", "${prettyDate(p.s("valid_from"))} – ${prettyDate(p.s("valid_to"))}")
                if (p.s("issued_at").isNotBlank()) KeyValue("Issued", prettyDate(p.s("issued_at")))
                KeyValue("Fee", "USD ${money(p.s("fee"))}")
            }
            SectionCard("Site and quantity") {
                KeyValue("Site", "${p.s("location")}${p.s("ward").takeIf { it.isNotBlank() }?.let { ", ward $it" } ?: ""}")
                if (p.s("gps").isNotBlank()) KeyValue("GPS", p.s("gps"))
                KeyValue("Allowed", "${money(p.s("quantity_allowed"))} ${p.s("unit_label")}")
                if (active) KeyValue("Collected", "${money(p.s("quantity_extracted"))} ${p.s("unit_label")}")
                if (active) KeyValue("Balance", "${money(p.s("quantity_left"))} ${p.s("unit_label")}")
                if (p.s("purpose").isNotBlank()) KeyValue("Purpose", p.s("purpose"))
                if (p.s("destination").isNotBlank()) KeyValue("Destination", p.s("destination"))
            }
            SectionCard("Transport") {
                KeyValue("Vehicle", listOf(p.s("vehicle_reg"), p.s("vehicle_type_label").ifBlank { VEHICLE_TYPES.firstOrNull { it.first == p.s("vehicle_type") && it.first != "" }?.second.orEmpty() })
                    .filter { it.isNotBlank() }.joinToString(" · ").ifBlank { "—" })
                if (p.s("driver_name").isNotBlank() || p.s("driver_id").isNotBlank())
                    KeyValue("Driver", listOf(p.s("driver_name"), p.s("driver_id").takeIf { it.isNotBlank() }?.let { "ID $it" }.orEmpty(), p.s("driver_phone"))
                        .filter { it.isNotBlank() }.joinToString(" · "))
            }
            if (p.s("conditions").isNotBlank() || p.s("decision_note").isNotBlank()) SectionCard("Conditions") {
                if (p.s("conditions").isNotBlank()) KeyValue("Conditions", p.s("conditions"))
                if (p.s("decision_note").isNotBlank()) KeyValue("Council note", p.s("decision_note"))
            }
            p.s("local_note").takeIf { it.isNotBlank() }?.let { InfoBox(it) }
            val visits = (p["extractions"] as? JsonArray)?.map { it.jsonObject }.orEmpty()
            if (visits.isNotEmpty()) SectionCard("Collection register") {
                visits.forEach { v ->
                    val q = v.s("quantity").takeIf { it.isNotBlank() }?.let { "${money(it)} ${p.s("unit_label")}" } ?: ""
                    val state = when {
                        v.s("checked_out_at").isBlank() -> "on site"
                        v.s("collected") == "true" -> "collected $q"
                        else -> "not collected"
                    }
                    KeyValue(prettyDate(v.s("date")), "${v.s("vehicle_reg").ifBlank { "—" }} · $state")
                }
            }
            zw.gov.chipingerdc.shared.ui.MoreActions(permitActions(ctx, p))
        }
    }
}

@Composable
fun ApplyPermitScreen(ctx: CCtx) {
    val accounts by ctx.sdk.observe(Entities.ACCOUNTS, ClientAccount.serializer()).collectAsState(initial = emptyList())
    var type by remember { mutableStateOf("SAND") }
    var location by remember { mutableStateOf("") }
    var ward by remember { mutableStateOf("") }
    var qty by remember { mutableStateOf("") }
    var days by remember { mutableStateOf("7") }
    var purpose by remember { mutableStateOf("") }
    var vehicleReg by remember { mutableStateOf("") }
    var vehicleType by remember { mutableStateOf("") }
    var driverName by remember { mutableStateOf("") }
    var driverId by remember { mutableStateOf("") }
    var driverPhone by remember { mutableStateOf("") }
    var destination by remember { mutableStateOf("") }
    val dates = remember { nextDays(30) }
    var collect by remember { mutableStateOf(dates.first().first) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    val t = TARIFF.first { it.first == type }
    val estimate = (qty.toDoubleOrNull() ?: 0.0) * t.third.second
    AppScreen("Apply for a permit", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            ChoicePicker("Resource", TARIFF.map { it.first to it.second }, type) { type = it }
            Field("Site *", location, { location = it })
            Field("Ward", ward, { ward = it }, number = true)
            Field("Quantity (${t.third.first}) *", qty, { qty = it }, number = true)
            ChoicePicker("Collection date *", dates, collect) { collect = it }
            Field("Validity (days)", days, { days = it }, number = true)
            Field("Purpose", purpose, { purpose = it })
            Field("Destination", destination, { destination = it })
            SectionCard("Vehicle and driver") {
                Field("Vehicle registration", vehicleReg, { vehicleReg = it.uppercase().take(20) })
                ChoicePicker("Vehicle type", VEHICLE_TYPES, vehicleType) { vehicleType = it }
                Field("Driver name", driverName, { driverName = it })
                Field("Driver National ID", driverId, { driverId = it.uppercase() })
                Field("Driver mobile number", driverPhone, { driverPhone = it }, number = true)
            }
            SectionCard("Fee") {
                KeyValue("Rate", "USD ${money(t.third.second.toString())} per ${t.third.first.removeSuffix("s")}")
                Text("USD ${money(estimate.toString())}", fontSize = 22.sp, fontWeight = FontWeight.Bold, color = CrdcColors.Green)
            }
            error?.let { InfoBox(it, CrdcColors.Danger) }
            PrimaryButton(if (busy) "Submitting…" else "Submit", enabled = !busy && location.isNotBlank() && (qty.toDoubleOrNull() ?: 0.0) > 0, onClick = {
                val id = ctx.sdk.newId()
                val optimistic = buildJsonObject {
                    put("id", id); put("reference", "(sending)"); put("permit_type", type); put("permit_type_label", t.second); put("location", location)
                    put("quantity_allowed", qty); put("unit_label", t.third.first); put("fee", estimate.toString()); put("status", "APPLIED")
                    put("collection_date", collect); put("purpose", purpose); put("destination", destination)
                    put("vehicle_reg", vehicleReg.filter { !it.isWhitespace() }); put("vehicle_type", vehicleType)
                    put("driver_name", driverName); put("driver_id", driverId); put("driver_phone", driverPhone)
                    put("status_label", "Submitting"); put("created_at", ctx.sdk.nowIso()); put("updated_at", ctx.sdk.nowIso())
                    put("local_note", "Processing")
                }
                ctx.sdk.enqueue("permit.apply", "Permit: ${t.second} at $location", Entities.RESOURCE_PERMITS, id, optimistic) {
                    put("id", id); put("permit_type", type); put("location", location); ward.toIntOrNull()?.let { put("ward", it) }
                    put("quantity", qty); put("days", days.toIntOrNull() ?: 7); put("purpose", purpose); put("collection_date", collect)
                    put("vehicle_reg", vehicleReg); put("vehicle_type", vehicleType); put("driver_name", driverName)
                    put("driver_id", driverId); put("driver_phone", driverPhone); put("destination", destination)
                    accounts.firstOrNull()?.let { put("holder", it.id) }
                }
                busy = true; error = null
                scope.launch {
                    val bill = sendThenFind(ctx, Entities.RESOURCE_PERMITS, id, "bill")
                    busy = false
                    if (bill != null) { ctx.back(); ctx.go(CScreen.PayBills(listOf(bill))) }
                    else {
                        val note = ctx.sdk.store.raw(Entities.RESOURCE_PERMITS, id)?.s("local_note").orEmpty()
                        if (note.isNotBlank() && note != "Processing") error = note else ctx.back()
                    }
                }
            })
        }
    }
}

// ------------------------------------------------------------------ notices
/** One notice as a Django admin result row. */
@Composable
fun NoticeRow(n: JsonObject) {
    RowCard(n.s("title"), "${n.s("body")}\n${n.s("category_label")} · ${n.s("ward").takeIf { it.isNotBlank() }?.let { "ward $it" } ?: "whole district"} · ${prettyDate(n.s("publish_from"))}",
        null, null, null, null)
}

@Composable
fun NoticesScreen(ctx: CCtx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val notices by ctx.sdk.observe(Entities.PUBLIC_NOTICES, JsonObject.serializer()).collectAsState(initial = emptyList())
    AppScreen("Council notices", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (notices.isEmpty()) item { EmptyState("No notices.", "") }
            items(notices.sortedByDescending { it.s("publish_from") }.matching(listQuery), key = { it.s("id") }) { n -> NoticeRow(n) }
        }
    }
}


/** The next [n] days as (ISO date, "Mon 7 Dec") pairs for a simple date choice. */
fun nextDays(n: Int): List<Pair<String, String>> {
    val tz = kotlinx.datetime.TimeZone.currentSystemDefault()
    val today = kotlinx.datetime.Clock.System.now().toLocalDateTime(tz).date
    val names = listOf("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    val months = listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    return (0 until n).map { i ->
        val d = today.plus(i, kotlinx.datetime.DateTimeUnit.DAY)
        val label = "${names[d.dayOfWeek.ordinal]} ${d.dayOfMonth} ${months[d.monthNumber - 1]} ${d.year}" +
            (if (i == 0) " (today)" else if (i == 1) " (tomorrow)" else "")
        d.toString() to label
    }
}

/** Send the outbox now and return [field] of the saved record (e.g. its bill), or null if it could not be sent. */
suspend fun sendThenFind(ctx: CCtx, entity: String, id: String, field: String): String? {
    runCatching { ctx.sdk.sync.sync() }
    return ctx.sdk.store.raw(entity, id)?.s(field)?.takeIf { it.isNotBlank() && it != "null" }
}
