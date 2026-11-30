package zw.gov.chipingerdc.council

import androidx.compose.foundation.layout.Row
import androidx.compose.material3.Checkbox
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import zw.gov.chipingerdc.shared.ui.AppScreen
import zw.gov.chipingerdc.shared.ui.CrdcColors
import zw.gov.chipingerdc.shared.ui.Field
import zw.gov.chipingerdc.shared.ui.KeyValue
import zw.gov.chipingerdc.shared.ui.Message
import zw.gov.chipingerdc.shared.ui.MessageKind
import zw.gov.chipingerdc.shared.ui.PrimaryButton
import zw.gov.chipingerdc.shared.ui.RowCard
import zw.gov.chipingerdc.shared.ui.ScrollColumn
import zw.gov.chipingerdc.shared.ui.SecondaryButton
import zw.gov.chipingerdc.shared.ui.SectionCard
import zw.gov.chipingerdc.shared.ui.prettyDate

private fun JsonObject.ctStr(k: String) = this[k]?.jsonPrimitive?.contentOrNull ?: ""
private fun JsonObject.ctList(k: String) = (this[k] as? JsonArray)?.map { it.jsonObject } ?: emptyList()
private fun JsonObject.ctStrings(k: String) = (this[k] as? JsonArray)?.mapNotNull { it.jsonPrimitive.contentOrNull } ?: emptyList()

private fun contractStatusCode(s: String) = when (s) { "ACTIVE" -> "APPROVED"; "PENDING" -> "PENDING"; else -> "CLOSED" }

/** Head of department: contracted personnel engaged by the department. Needs a connection (codes are issued by the server). */
@Composable
fun ContractsScreen(ctx: Ctx) {
    var data by remember { mutableStateOf<JsonObject?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var reload by remember { mutableIntStateOf(0) }
    LaunchedEffect(reload) {
        error = null
        runCatching { ctx.sdk.getJson("contracts/") }.onSuccess { data = it }.onFailure { error = it.message ?: "Could not reach the council server." }
    }
    AppScreen("Contracted Personnel", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            PrimaryButton("Engage contracted personnel", onClick = { ctx.go(Screen.NewContract) })
            error?.let { Message("Unavailable offline. $it", MessageKind.WARNING); SecondaryButton("Try again", { reload++ }) }
            var q by remember { mutableStateOf("") }
            Field("Search", q, { q = it })
            val rows = data?.ctList("contracts").orEmpty().filter { c -> q.isBlank() || c.toString().contains(q.trim(), ignoreCase = true) }
            if (data != null && rows.isEmpty()) Text("No contracted personnel.", color = CrdcColors.Muted)
            rows.forEach { c ->
                RowCard(c.ctStr("full_name"), "${c.ctStr("reference")} · ${c.ctStr("position")}\n${prettyDate(c.ctStr("start_date"))} – ${prettyDate(c.ctStr("end_date"))}",
                    null, c.ctStr("status_label"), contractStatusCode(c.ctStr("status"))) { ctx.go(Screen.ContractDetail(c.ctStr("id").toInt())) }
            }
        }
    }
}

@Composable
private fun AccessCode(code: String, name: String) {
    SectionCard("Access code") {
        Text(code, fontFamily = FontFamily.Monospace, fontSize = 24.sp, fontWeight = FontWeight.Bold)
        Text("Shown once only. Hand it to $name in person.", color = CrdcColors.Muted, fontSize = 13.sp)
    }
}

@Composable
private fun FeatureChecks(features: List<JsonObject>, chosen: MutableList<String>) {
    SectionCard("Features they may use") {
        features.forEach { f ->
            val key = f.ctStr("key")
            Row(verticalAlignment = Alignment.CenterVertically) {
                Checkbox(key in chosen, { if (it) chosen.add(key) else chosen.remove(key) })
                Text(f.ctStr("label"), fontSize = 14.sp)
            }
        }
    }
}

@Composable
fun ContractFormScreen(ctx: Ctx) {
    val scope = rememberCoroutineScope()
    var features by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    LaunchedEffect(Unit) { runCatching { ctx.sdk.getJson("contracts/") }.onSuccess { features = it.ctList("features") } }
    var first by remember { mutableStateOf("") }
    var last by remember { mutableStateOf("") }
    var nid by remember { mutableStateOf("") }
    var phone by remember { mutableStateOf("") }
    var email by remember { mutableStateOf("") }
    var position by remember { mutableStateOf("") }
    var firm by remember { mutableStateOf("") }
    var scopeOfWork by remember { mutableStateOf("") }
    var start by remember { mutableStateOf(ctx.sdk.nowIso().take(10)) }
    var end by remember { mutableStateOf("") }
    val chosen = remember { mutableStateListOf<String>() }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var issued by remember { mutableStateOf<JsonObject?>(null) }

    AppScreen("Engage contracted personnel", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            issued?.let { c ->
                AccessCode(c.ctStr("code"), c.ctStr("full_name"))
                KeyValue("Reference", c.ctStr("reference"))
                PrimaryButton("Open record", onClick = { ctx.go(Screen.ContractDetail(c.ctStr("id").toInt())) })
                return@ScrollColumn
            }
            SectionCard("Contracted person") {
                Field("First name *", first, { first = it })
                Field("Surname *", last, { last = it })
                Field("National ID number *", nid, { nid = it })
                Field("Mobile number *", phone, { phone = it })
                Field("Email", email, { email = it })
            }
            SectionCard("Contract") {
                Field("Position / assignment *", position, { position = it })
                Field("Contracting firm", firm, { firm = it })
                Field("Scope of work", scopeOfWork, { scopeOfWork = it }, singleLine = false, minLines = 3)
                Field("Start date (YYYY-MM-DD) *", start, { start = it })
                Field("End date (YYYY-MM-DD) *", end, { end = it })
            }
            FeatureChecks(features, chosen)
            error?.let { Message(it, MessageKind.ERROR) }
            PrimaryButton("Issue access code", busy = busy, onClick = {
                busy = true; error = null
                scope.launch {
                    runCatching {
                        ctx.sdk.postJson("contracts/", buildJsonObject {
                            put("first_name", first); put("last_name", last); put("national_id", nid); put("phone", phone); put("email", email)
                            put("position", position); put("firm", firm); put("scope_of_work", scopeOfWork); put("start_date", start); put("end_date", end)
                            putJsonArray("features") { chosen.forEach { add(kotlinx.serialization.json.JsonPrimitive(it)) } }
                        })
                    }.onSuccess { issued = it }.onFailure { error = it.message ?: "Could not reach the council server." }
                    busy = false
                }
            })
        }
    }
}

@Composable
fun ContractDetailScreen(ctx: Ctx, id: Int) {
    val scope = rememberCoroutineScope()
    var c by remember { mutableStateOf<JsonObject?>(null) }
    var features by remember { mutableStateOf<List<JsonObject>>(emptyList()) }
    var error by remember { mutableStateOf<String?>(null) }
    var code by remember { mutableStateOf<String?>(null) }
    var reason by remember { mutableStateOf("") }
    var editing by remember { mutableStateOf(false) }
    var end by remember { mutableStateOf("") }
    val chosen = remember { mutableStateListOf<String>() }
    var reload by remember { mutableIntStateOf(0) }
    LaunchedEffect(reload) {
        runCatching { ctx.sdk.getJson("contracts/$id/") }.onSuccess { c = it; end = it.ctStr("end_date"); chosen.clear(); chosen.addAll(it.ctStrings("features")) }
            .onFailure { error = it.message ?: "Could not reach the council server." }
        runCatching { ctx.sdk.getJson("contracts/") }.onSuccess { features = it.ctList("features") }
    }
    fun act(body: JsonObject) {
        error = null
        scope.launch {
            runCatching { ctx.sdk.postJson("contracts/$id/", body) }
                .onSuccess { r -> c = r; code = r.ctStr("code").ifBlank { null }; editing = false; reason = "" }
                .onFailure { error = it.message ?: "Could not reach the council server." }
        }
    }
    AppScreen(c?.ctStr("reference") ?: "Contracted personnel", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            error?.let { Message(it, MessageKind.ERROR) }
            val r = c ?: run { if (error == null) Text("Loading…"); return@ScrollColumn }
            code?.let { AccessCode(it, r.ctStr("full_name")) }
            SectionCard("Contracted person") {
                KeyValue("Status", r.ctStr("status_label"))
                KeyValue("Full name", r.ctStr("full_name"))
                KeyValue("National ID", r.ctStr("national_id"))
                KeyValue("Mobile number", r.ctStr("phone"))
                KeyValue("Email", r.ctStr("email").ifBlank { "—" })
                KeyValue("Position / assignment", r.ctStr("position"))
                KeyValue("Contracting firm", r.ctStr("firm").ifBlank { "—" })
                KeyValue("Department", r.ctStr("department_label"))
                KeyValue("Contract period", "${prettyDate(r.ctStr("start_date"))} – ${prettyDate(r.ctStr("end_date"))}")
                KeyValue("Scope of work", r.ctStr("scope_of_work").ifBlank { "—" })
                KeyValue("Access code", "ending …${r.ctStr("code_hint")}")
                KeyValue("Issued by", r.ctStr("issued_by"))
                if (r.ctStr("revoke_reason").isNotBlank()) KeyValue("Revoked", r.ctStr("revoke_reason"))
            }
            val cols = r.ctList("collections")
            if (cols.isNotEmpty()) SectionCard("Collections") {
                cols.forEach { x ->
                    KeyValue("${x.ctStr("currency")} collected", "${x.ctStr("total")} (${x.ctStr("count")} receipts)")
                    KeyValue("${x.ctStr("currency")} not yet cashed up", x.ctStr("outstanding"))
                }
            }
            if (editing) {
                SectionCard("Change contract") { Field("End date (YYYY-MM-DD)", end, { end = it }) }
                FeatureChecks(features, chosen)
                PrimaryButton("Save", onClick = {
                    act(buildJsonObject {
                        put("action", "update"); put("end_date", end)
                        putJsonArray("features") { chosen.forEach { add(kotlinx.serialization.json.JsonPrimitive(it)) } }
                    })
                })
                SecondaryButton("Cancel", { editing = false })
            } else {
                SectionCard("Features they may use") { r.ctStrings("feature_labels").forEach { Text(it, fontSize = 14.sp) } }
            }
            if (r.ctStr("status") != "REVOKED" && !editing) {
                SectionCard("Actions") {
                    SecondaryButton("Change features or end date", { editing = true })
                    SecondaryButton("Issue new code", { act(buildJsonObject { put("action", "new_code") }) })
                    Field("Reason for revoking", reason, { reason = it })
                    PrimaryButton("Revoke access", enabled = reason.isNotBlank(), onClick = { act(buildJsonObject { put("action", "revoke"); put("reason", reason) }) })
                }
            }
            SectionCard("Activity") {
                val acts = r.ctList("activity")
                if (acts.isEmpty()) Text("No activity.", color = CrdcColors.Muted)
                acts.take(100).forEach { a ->
                    RowCard(a.ctStr("action") + if (a.ctStr("what").isNotBlank()) " · ${a.ctStr("what")}" else "", a.ctStr("message").ifBlank { null },
                        prettyDate(a.ctStr("at")) + " · " + a.ctStr("channel"))
                }
            }
        }
    }
}
