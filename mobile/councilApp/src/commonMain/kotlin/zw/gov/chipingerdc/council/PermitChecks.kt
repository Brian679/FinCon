package zw.gov.chipingerdc.council

import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Checkbox
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.text.font.FontWeight
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import zw.gov.chipingerdc.shared.model.Entities
import zw.gov.chipingerdc.shared.ui.AppScreen
import zw.gov.chipingerdc.shared.ui.CrdcColors
import zw.gov.chipingerdc.shared.ui.Empty
import zw.gov.chipingerdc.shared.ui.Field
import zw.gov.chipingerdc.shared.ui.InfoBox
import zw.gov.chipingerdc.shared.ui.KeyValue
import zw.gov.chipingerdc.shared.ui.ListScreen
import zw.gov.chipingerdc.shared.ui.PrimaryButton
import zw.gov.chipingerdc.shared.ui.SectionCard
import zw.gov.chipingerdc.shared.ui.money
import zw.gov.chipingerdc.shared.ui.prettyDate

/** Why a permit cannot be used today (same rules as the server), or null when it is valid. */
private fun permitProblem(p: JsonObject, today: String): String? = when {
    p.s("status") == "APPROVED" -> "Not paid – the permit has not been issued."
    p.s("status") == "COLLECTED" -> "Already collected in full."
    p.s("status") != "ACTIVE" -> "Not valid (${p.s("status_label").ifBlank { p.s("status") }})."
    p.s("valid_from").isNotBlank() && today < p.s("valid_from") -> "Collection starts on ${prettyDate(p.s("valid_from"))}."
    p.s("valid_to").isNotBlank() && today > p.s("valid_to") -> "Expired on ${prettyDate(p.s("valid_to"))}."
    (p.s("quantity_left").toDoubleOrNull() ?: 0.0) <= 0.0 -> "Nothing left to collect on this permit."
    else -> null
}

private fun clean(n: String) = n.filterNot { it.isWhitespace() }.uppercase()

/** Natural resources monitors: verify a permit number, check vehicles in and out, tick loads collected. */
@Composable
fun PermitChecksScreen(ctx: Ctx) {
    val permits by ctx.sdk.observe(Entities.RESOURCE_PERMITS, JsonObject.serializer()).collectAsState(initial = emptyList())
    var number by remember { mutableStateOf("") }
    var vehicle by remember { mutableStateOf("") }
    var msg by remember { mutableStateOf<Pair<String, Boolean>?>(null) }
    val today = ctx.sdk.nowIso().take(10)
    val found = if (clean(number).length >= 4) permits.firstOrNull { clean(it.s("reference")) == clean(number) } else null
    val onSite = permits.flatMap { p -> p.list("extractions").filter { it.s("checked_in_at").isNotBlank() && it.s("checked_out_at").isBlank() }.map { p to it } }
    val todays = permits.flatMap { p -> p.list("extractions").filter { it.s("date") == today }.map { p to it } }

    fun withVisit(p: JsonObject, visit: JsonObject, replaceId: String? = null): JsonObject {
        val visits = p.list("extractions").filter { it.s("id") != (replaceId ?: visit.s("id")) } + visit
        return JsonObject(p + ("extractions" to JsonArray(visits)))
    }

    AppScreen("Permit check-in / check-out", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ListScreen {
            item {
                SectionCard("Verify a permit") {
                    Field("Permit number (e.g. NRP-2026-00012)", number, { number = it; msg = null })
                    if (clean(number).length >= 4) {
                        if (found == null) InfoBox("No paid permit with this number on this phone. Sync and try again – if it is still not found, the permit is not valid.", CrdcColors.Danger)
                        else {
                            val problem = permitProblem(found, today)
                            InfoBox(if (problem == null) "VALID – PAID" else "NOT VALID: $problem", if (problem == null) CrdcColors.Success else CrdcColors.Danger)
                            KeyValue("Holder", found.s("holder_name"))
                            KeyValue("Permit", found.s("permit_type_label"))
                            KeyValue("Site", "${found.s("location")}${found.s("ward").takeIf { it.isNotBlank() }?.let { ", ward $it" } ?: ""}")
                            KeyValue("Collection date", prettyDate(found.s("collection_date").ifBlank { found.s("valid_from") }))
                            KeyValue("Valid", "${prettyDate(found.s("valid_from"))} – ${prettyDate(found.s("valid_to"))}")
                            if (found.s("purpose").isNotBlank()) KeyValue("Purpose", found.s("purpose"))
                            if (found.s("destination").isNotBlank()) KeyValue("Destination", found.s("destination"))
                            KeyValue("Vehicle on permit", listOf(found.s("vehicle_reg"), found.s("vehicle_type_label")).filter { it.isNotBlank() }.joinToString(" · ").ifBlank { "Not stated" })
                            if (found.s("driver_name").isNotBlank() || found.s("driver_id").isNotBlank())
                                KeyValue("Driver", listOf(found.s("driver_name"), found.s("driver_id").takeIf { it.isNotBlank() }?.let { "ID $it" }.orEmpty(), found.s("driver_phone"))
                                    .filter { it.isNotBlank() }.joinToString(" · "))
                            KeyValue("Permitted / left", "${money(found.s("quantity_allowed"))} / ${money(found.s("quantity_left"))} ${found.s("unit_label")}")
                            if (problem == null) {
                                Field("Vehicle registration (or collector's name)", vehicle, { vehicle = it })
                                val onPermit = clean(found.s("vehicle_reg"))
                                if (onPermit.isNotBlank() && vehicle.isNotBlank() && clean(vehicle) != onPermit)
                                    InfoBox("This is not the vehicle on the permit ($onPermit).", CrdcColors.Danger)
                                PrimaryButton(if (vehicle.isBlank() && onPermit.isNotBlank()) "Check in $onPermit" else "Check in", onClick = {
                                    if (vehicle.isBlank()) vehicle = onPermit
                                    val vid = ctx.sdk.newId()
                                    val visit = buildJsonObject {
                                        put("id", vid); put("date", today); put("vehicle_reg", vehicle); put("checked_in_at", ctx.sdk.nowIso())
                                        put("checked_out_at", ""); put("collected", false); put("quantity", ""); put("destination", "")
                                    }
                                    ctx.sdk.enqueue("permit.check_in", "Check-in: ${found.s("reference")} ${vehicle}", Entities.RESOURCE_PERMITS, found.s("id"),
                                        withVisit(found, visit)) {
                                        put("id", vid); put("permit", found.s("id")); put("number", found.s("reference")); put("vehicle_reg", vehicle)
                                    }
                                    msg = "Checked in on ${found.s("reference")}${if (vehicle.isNotBlank()) " – $vehicle" else ""}." to true
                                    vehicle = ""; number = ""
                                })
                            }
                        }
                    }
                    msg?.let { InfoBox(it.first, if (it.second) CrdcColors.Success else CrdcColors.Danger) }
                }
            }
            item { Text("On site now – check out", fontWeight = FontWeight.Bold) }
            if (onSite.isEmpty()) item { Empty("No vehicle is checked in.") }
            items(onSite, key = { it.second.s("id") }) { (p, v) -> CheckOutCard(ctx, p, v) { visit -> withVisit(p, visit) } }
            item { Text("Today's register", fontWeight = FontWeight.Bold) }
            if (todays.isEmpty()) item { Empty("No checks today.") }
            items(todays, key = { "r" + it.second.s("id") }) { (p, v) ->
                val state = when {
                    v.s("checked_out_at").isBlank() -> "on site"
                    v.s("collected") == "true" -> "✔ collected ${money(v.s("quantity"))} ${p.s("unit_label")}"
                    else -> "not collected"
                }
                KeyValue("${p.s("reference")} · ${v.s("vehicle_reg").ifBlank { "—" }}", "${p.s("holder_name")} · in ${v.s("checked_in_at").drop(11).take(5)}" +
                    (v.s("checked_out_at").takeIf { it.isNotBlank() }?.let { " · out ${it.drop(11).take(5)}" } ?: "") + " · $state")
            }
        }
    }
}

@Composable
private fun CheckOutCard(ctx: Ctx, p: JsonObject, v: JsonObject, merged: (JsonObject) -> JsonObject) {
    var qty by remember { mutableStateOf("") }
    var dest by remember { mutableStateOf(p.s("destination")) }
    var collected by remember { mutableStateOf(true) }
    var error by remember { mutableStateOf<String?>(null) }
    SectionCard("${v.s("vehicle_reg").ifBlank { "—" }} · ${p.s("reference")}") {
        KeyValue("Holder", p.s("holder_name"))
        KeyValue("Checked in", v.s("checked_in_at").drop(11).take(5))
        if (p.s("driver_name").isNotBlank()) KeyValue("Driver", p.s("driver_name"))
        KeyValue("Left on permit", "${money(p.s("quantity_left"))} ${p.s("unit_label")}")
        Field("Quantity loaded (${p.s("unit_label")})", qty, { qty = it; error = null }, number = true)
        Field("Destination", dest, { dest = it })
        Row(verticalAlignment = Alignment.CenterVertically) { Checkbox(collected, { collected = it }); Text("Collected") }
        error?.let { InfoBox(it, CrdcColors.Danger) }
        PrimaryButton("Check out", onClick = {
            val q = qty.toDoubleOrNull()
            val left = p.s("quantity_left").toDoubleOrNull() ?: 0.0
            when {
                collected && (q == null || q <= 0.0) -> error = "Enter the quantity loaded."
                collected && q != null && q > left -> error = "Only ${money(left.toString())} ${p.s("unit_label")} is left on this permit – issue a fine for the extra."
                else -> {
                    val visit = JsonObject(v + mapOf("checked_out_at" to JsonPrimitive(ctx.sdk.nowIso()), "collected" to JsonPrimitive(collected),
                        "quantity" to JsonPrimitive(if (collected) qty else ""), "destination" to JsonPrimitive(dest)))
                    ctx.sdk.enqueue("permit.check_out", "Check-out: ${p.s("reference")} ${v.s("vehicle_reg")}", Entities.RESOURCE_PERMITS, p.s("id"), merged(visit)) {
                        put("visit", v.s("id")); put("quantity", if (collected) qty else ""); put("collected", collected); put("destination", dest)
                    }
                }
            }
        })
    }
}
