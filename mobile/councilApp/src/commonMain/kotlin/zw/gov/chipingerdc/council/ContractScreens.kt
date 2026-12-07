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
import zw.gov.chipingerdc.shared.ui.ListSearch
import zw.gov.chipingerdc.shared.ui.userError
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
import zw.gov.chipingerdc.shared.ui.ItemAction
import zw.gov.chipingerdc.shared.ui.MoreActions
import zw.gov.chipingerdc.shared.ui.Picker
import zw.gov.chipingerdc.shared.ui.ChoicePicker
import zw.gov.chipingerdc.shared.ui.shareAction
import kotlinx.serialization.json.JsonPrimitive

private fun JsonObject.ctStr(k: String) = this[k]?.jsonPrimitive?.contentOrNull ?: ""
private fun JsonObject.ctList(k: String) = (this[k] as? JsonArray)?.map { it.jsonObject } ?: emptyList()
private fun JsonObject.ctStrings(k: String) = (this[k] as? JsonArray)?.mapNotNull { it.jsonPrimitive.contentOrNull } ?: emptyList()

private fun contractStatusCode(s: String) = when (s) { "ACTIVE" -> "APPROVED"; "PENDING" -> "PENDING"; else -> "CLOSED" }

/** Head of department: contracted personnel engaged by the department (supervisors see the ones they supervise). Needs a connection. */
@Composable
fun ContractsScreen(ctx: Ctx) {
    var data by remember { mutableStateOf<JsonObject?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var reload by remember { mutableIntStateOf(0) }
    LaunchedEffect(reload) {
        error = null
        runCatching { ctx.sdk.getJson("contracts/") }.onSuccess { data = it }.onFailure { error = userError(it) }
    }
    AppScreen("Contracted Personnel", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            if (data?.ctStr("can_issue") != "false") zw.gov.chipingerdc.shared.ui.TopAction { PrimaryButton("Engage contracted personnel", onClick = { ctx.go(Screen.NewContract) }) }
            error?.let { Message(it, MessageKind.WARNING); SecondaryButton("Try again", { reload++ }) }
            var q by remember { mutableStateOf("") }
            ListSearch(q) { q = it }
            val rows = data?.ctList("contracts").orEmpty().filter { c -> q.isBlank() || c.toString().contains(q.trim(), ignoreCase = true) }
            if (data != null && rows.isEmpty()) Text("No contracted personnel.", color = CrdcColors.Muted)
            rows.forEach { c ->
                val id = c.ctStr("id").toInt()
                val pending = c.ctStr("pending_reports").toIntOrNull() ?: 0
                val actions = buildList {
                    add(ItemAction("Open") { ctx.go(Screen.ContractDetail(id)) })
                    if (c.ctStr("is_current") == "true" && data?.ctStr("can_issue") != "false")
                        add(ItemAction("Assign a task") { ctx.go(Screen.NewTaskFor(c.ctStr("user_id").toLongOrNull() ?: 0L)) })
                    add(shareAction(contractShareText(c)))
                }
                RowCard(c.ctStr("full_name"),
                    "${c.ctStr("reference")} · ${c.ctStr("engagement_label").ifBlank { c.ctStr("position") }}\n${prettyDate(c.ctStr("start_date"))} – ${prettyDate(c.ctStr("end_date"))}",
                    null, c.ctStr("status_label"), contractStatusCode(c.ctStr("status")),
                    note = if (pending > 0) "$pending work report(s) awaiting confirmation" else null, actions = actions) { ctx.go(Screen.ContractDetail(id)) }
            }
        }
    }
}

private fun contractShareText(c: JsonObject) = buildString {
    append(c.ctStr("reference")).append(" – ").append(c.ctStr("full_name")).append('\n')
    append(c.ctStr("engagement_label").ifBlank { c.ctStr("position") }).append(", ").append(c.ctStr("department_label")).append('\n')
    append(prettyDate(c.ctStr("start_date"))).append(" – ").append(prettyDate(c.ctStr("end_date"))).append('\n')
    append("Chipinge Rural District Council")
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
    SectionCard("Duties") {
        features.forEach { f ->
            val key = f.ctStr("key")
            Row(verticalAlignment = Alignment.CenterVertically) {
                Checkbox(key in chosen, { if (it) chosen.add(key) else chosen.remove(key) })
                Text(f.ctStr("label"), fontSize = 14.sp)
            }
        }
    }
}

/** Contract terms shared by the new and change forms. */
private class Terms {
    var engagement by mutableStateOf("")
    var position by mutableStateOf("")
    var firm by mutableStateOf("")
    var scopeOfWork by mutableStateOf("")
    var deliverables by mutableStateOf("")
    var supervisor by mutableStateOf("")
    var currency by mutableStateOf("USD")
    var rate by mutableStateOf("")
    var rateBasis by mutableStateOf("")
    var value by mutableStateOf("")
    var end by mutableStateOf("")

    fun load(c: JsonObject) {
        engagement = c.ctStr("engagement").ifBlank { "other" }; position = c.ctStr("position"); firm = c.ctStr("firm")
        scopeOfWork = c.ctStr("scope_of_work"); deliverables = c.ctStr("deliverables"); supervisor = c.ctStr("supervisor")
        currency = c.ctStr("currency").ifBlank { "USD" }; rate = c.ctStr("rate"); rateBasis = c.ctStr("rate_basis")
        value = c.ctStr("contract_value"); end = c.ctStr("end_date")
    }

    fun put(b: kotlinx.serialization.json.JsonObjectBuilder) {
        b.put("engagement", engagement); b.put("position", position); b.put("firm", firm); b.put("scope_of_work", scopeOfWork)
        b.put("deliverables", deliverables); b.put("supervisor", supervisor); b.put("currency", currency); b.put("rate", rate)
        b.put("rate_basis", rateBasis); b.put("contract_value", value); b.put("end_date", end)
    }
}

@Composable
private fun TermsFields(t: Terms, options: JsonObject?, chosen: MutableList<String>, editing: Boolean) {
    val engagements = options?.ctList("engagements").orEmpty()
    SectionCard("Engagement") {
        Picker("Engaged as", engagements, engagements.firstOrNull { it.ctStr("key") == t.engagement }, { it.ctStr("label") }, { e ->
            t.engagement = e.ctStr("key")
            if (!editing && e.ctStr("key") != "other") {
                chosen.clear(); chosen.addAll(e.ctStrings("features"))
                if (t.scopeOfWork.isBlank()) t.scopeOfWork = e.ctStr("duties")
            }
        })
        Field("Position / assignment" + if (t.engagement == "other") " *" else "", t.position, { t.position = it })
        Field("Contracting firm", t.firm, { t.firm = it })
        Field("Scope of work", t.scopeOfWork, { t.scopeOfWork = it }, singleLine = false, minLines = 3)
        Field("Deliverables / targets", t.deliverables, { t.deliverables = it }, singleLine = false, minLines = 2)
        val sups = options?.ctList("supervisors").orEmpty()
        Picker("Supervisor", sups, sups.firstOrNull { it.ctStr("id") == t.supervisor }, { it.ctStr("name") }, { t.supervisor = it.ctStr("id") })
    }
    SectionCard("Payment") {
        ChoicePicker("Currency", listOf("USD" to "USD", "ZWG" to "ZWG"), t.currency) { t.currency = it }
        Field("Rate", t.rate, { t.rate = it }, number = true)
        val bases = options?.ctList("rate_bases").orEmpty().map { it.ctStr("key") to it.ctStr("label") }
        ChoicePicker("Paid", bases, t.rateBasis) { t.rateBasis = it }
        Field("Contract value", t.value, { t.value = it }, number = true)
    }
}

@Composable
fun ContractFormScreen(ctx: Ctx) {
    val scope = rememberCoroutineScope()
    var options by remember { mutableStateOf<JsonObject?>(null) }
    LaunchedEffect(Unit) { runCatching { ctx.sdk.getJson("contracts/") }.onSuccess { options = it } }
    var first by remember { mutableStateOf("") }
    var last by remember { mutableStateOf("") }
    var nid by remember { mutableStateOf("") }
    var phone by remember { mutableStateOf("") }
    var email by remember { mutableStateOf("") }
    var start by remember { mutableStateOf(ctx.sdk.nowIso().take(10)) }
    val terms = remember { Terms() }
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
            TermsFields(terms, options, chosen, editing = false)
            SectionCard("Contract period") {
                Field("Start date (YYYY-MM-DD) *", start, { start = it })
                Field("End date (YYYY-MM-DD) *", terms.end, { terms.end = it })
            }
            FeatureChecks(options?.ctList("features").orEmpty(), chosen)
            error?.let { Message(it, MessageKind.ERROR) }
            PrimaryButton("Issue access code", busy = busy, onClick = {
                busy = true; error = null
                scope.launch {
                    runCatching {
                        ctx.sdk.postJson("contracts/", buildJsonObject {
                            put("first_name", first); put("last_name", last); put("national_id", nid); put("phone", phone); put("email", email)
                            put("start_date", start); terms.put(this)
                            putJsonArray("features") { chosen.forEach { add(JsonPrimitive(it)) } }
                        })
                    }.onSuccess { issued = it }.onFailure { error = userError(it) }
                    busy = false
                }
            })
        }
    }
}

@Composable
private fun Reports(r: JsonObject, canReview: Boolean, onReview: (id: String, confirm: Boolean, note: String) -> Unit) {
    val unit = r.ctStr("unit")
    SectionCard("Work reports") {
        val earned = r.ctStr("earned")
        KeyValue("Confirmed", "${r.ctStr("confirmed")} $unit" + if (earned.isNotBlank()) " · ${r.ctStr("currency")} $earned" else "")
        if (r.ctStr("balance").isNotBlank()) KeyValue("Contract balance", "${r.ctStr("currency")} ${r.ctStr("balance")}")
        val reports = r.ctList("reports")
        if (reports.isEmpty()) Text("No work reports.", color = CrdcColors.Muted)
        reports.forEach { x ->
            val id = x.ctStr("id")
            val actions = if (canReview && x.ctStr("status") == "SUBMITTED") listOf(
                ItemAction("Confirm", confirm = "this work report") { onReview(id, true, "") },
                ItemAction("Return", danger = true, confirm = "this work report", onReason = { note -> onReview(id, false, note) }),
            ) else emptyList()
            RowCard(x.ctStr("work_done"), listOf(prettyDate(x.ctStr("date")), x.ctStr("location"), x.ctStr("review_note")).filter { it.isNotBlank() }.joinToString(" · "),
                "${x.ctStr("quantity")} $unit", x.ctStr("status_label"), when (x.ctStr("status")) { "CONFIRMED" -> "APPROVED"; "RETURNED" -> "RETURNED"; else -> "PENDING" },
                actions = actions)
        }
    }
}

@Composable
private fun ContractTasks(ctx: Ctx, r: JsonObject) {
    SectionCard("Tasks") {
        val tasks = r.ctList("tasks")
        if (tasks.isEmpty()) Text("No tasks.", color = CrdcColors.Muted)
        tasks.forEach { t ->
            RowCard(t.ctStr("title"), "${t.ctStr("reference")}" + if (t.ctStr("due_date").isNotBlank()) " · due ${prettyDate(t.ctStr("due_date"))}" else "",
                null, t.ctStr("status_label"), t.ctStr("status")) { ctx.go(Screen.TaskDetail(t.ctStr("id"))) }
        }
    }
}

@Composable
fun ContractDetailScreen(ctx: Ctx, id: Int) {
    val scope = rememberCoroutineScope()
    var c by remember { mutableStateOf<JsonObject?>(null) }
    var options by remember { mutableStateOf<JsonObject?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var code by remember { mutableStateOf<String?>(null) }
    var editing by remember { mutableStateOf(false) }
    val terms = remember { Terms() }
    val chosen = remember { mutableStateListOf<String>() }
    var reload by remember { mutableIntStateOf(0) }
    LaunchedEffect(reload) {
        runCatching { ctx.sdk.getJson("contracts/$id/") }.onSuccess { c = it; terms.load(it); chosen.clear(); chosen.addAll(it.ctStrings("features")) }
            .onFailure { error = userError(it) }
        runCatching { ctx.sdk.getJson("contracts/") }.onSuccess { options = it }
    }
    fun act(body: JsonObject) {
        error = null
        scope.launch {
            runCatching { ctx.sdk.postJson("contracts/$id/", body) }
                .onSuccess { r -> c = r; terms.load(r); code = r.ctStr("code").ifBlank { null }; editing = false }
                .onFailure { error = userError(it) }
        }
    }
    AppScreen(c?.ctStr("reference") ?: "Contracted personnel", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            error?.let { Message(it, MessageKind.ERROR) }
            val r = c ?: run { if (error == null) Text("Loading…"); return@ScrollColumn }
            val manage = r.ctStr("can_manage") == "true" && r.ctStr("status") != "REVOKED"
            if (!editing) MoreActions(buildList {
                if (manage) add(ItemAction("Edit") { editing = true })
                if (manage && r.ctStr("is_current") == "true") add(ItemAction("Assign a task") { ctx.go(Screen.NewTaskFor(r.ctStr("user_id").toLongOrNull() ?: 0L)) })
                if (manage) add(ItemAction("Issue new access code", confirm = "a new access code (the current code stops working)") {
                    act(buildJsonObject { put("action", "new_code") })
                })
                add(shareAction(contractShareText(r)))
                if (manage) add(ItemAction("Revoke access", danger = true, confirm = "access for ${r.ctStr("full_name")}",
                    onReason = { reason -> act(buildJsonObject { put("action", "revoke"); put("reason", reason) }) }))
            })
            code?.let { AccessCode(it, r.ctStr("full_name")) }
            if (editing) {
                TermsFields(terms, options, chosen, editing = true)
                SectionCard("Contract period") { Field("End date (YYYY-MM-DD)", terms.end, { terms.end = it }) }
                FeatureChecks(options?.ctList("features").orEmpty(), chosen)
                zw.gov.chipingerdc.shared.ui.SubmitRow {
                    PrimaryButton("Save", onClick = {
                        act(buildJsonObject {
                            put("action", "update"); terms.put(this)
                            putJsonArray("features") { chosen.forEach { add(JsonPrimitive(it)) } }
                        })
                    })
                    SecondaryButton("Cancel", { editing = false; terms.load(r) })
                }
                return@ScrollColumn
            }
            SectionCard("Contracted person") {
                KeyValue("Status", r.ctStr("status_label"))
                KeyValue("Full name", r.ctStr("full_name"))
                KeyValue("National ID", r.ctStr("national_id"))
                KeyValue("Mobile number", r.ctStr("phone"))
                KeyValue("Email", r.ctStr("email").ifBlank { "—" })
                KeyValue("Engaged as", r.ctStr("engagement_label").ifBlank { r.ctStr("position") })
                KeyValue("Position / assignment", r.ctStr("position"))
                KeyValue("Supervisor", r.ctStr("supervisor_name").ifBlank { "Head of department" })
                KeyValue("Contracting firm", r.ctStr("firm").ifBlank { "—" })
                KeyValue("Department", r.ctStr("department_label"))
                KeyValue("Contract period", "${prettyDate(r.ctStr("start_date"))} – ${prettyDate(r.ctStr("end_date"))}")
                KeyValue("Scope of work", r.ctStr("scope_of_work").ifBlank { "—" })
                KeyValue("Deliverables / targets", r.ctStr("deliverables").ifBlank { "—" })
                if (r.ctStr("rate").isNotBlank()) KeyValue("Rate", "${r.ctStr("currency")} ${r.ctStr("rate")} ${r.ctStr("rate_basis_label").lowercase()}")
                if (r.ctStr("contract_value").isNotBlank()) KeyValue("Contract value", "${r.ctStr("currency")} ${r.ctStr("contract_value")}")
                KeyValue("Access code", "ending …${r.ctStr("code_hint")}")
                KeyValue("Issued by", r.ctStr("issued_by"))
                if (r.ctStr("revoke_reason").isNotBlank()) KeyValue("Revoked", r.ctStr("revoke_reason"))
            }
            SectionCard("Duties") { r.ctStrings("feature_labels").forEach { Text(it, fontSize = 14.sp) } }
            Reports(r, r.ctStr("can_review") == "true") { rid, ok, note ->
                act(buildJsonObject { put("action", if (ok) "confirm_report" else "return_report"); put("report", rid); put("note", note) })
            }
            ContractTasks(ctx, r)
            val cols = r.ctList("collections")
            if (cols.isNotEmpty()) SectionCard("Collections") {
                cols.forEach { x ->
                    KeyValue("${x.ctStr("currency")} collected", "${x.ctStr("total")} (${x.ctStr("count")} receipts)")
                    KeyValue("${x.ctStr("currency")} not yet cashed up", x.ctStr("outstanding"))
                }
            }
            if (r.ctStr("can_manage") == "true") SectionCard("Activity") {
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

/** Contracted personnel: their contract, tasks and work reports. */
@Composable
fun MyContractScreen(ctx: Ctx) {
    val scope = rememberCoroutineScope()
    var c by remember { mutableStateOf<JsonObject?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var done by remember { mutableStateOf<String?>(null) }
    var reload by remember { mutableIntStateOf(0) }
    var date by remember { mutableStateOf(ctx.sdk.nowIso().take(10)) }
    var work by remember { mutableStateOf("") }
    var location by remember { mutableStateOf("") }
    var qty by remember { mutableStateOf("1") }
    var busy by remember { mutableStateOf(false) }
    LaunchedEffect(reload) { runCatching { ctx.sdk.getJson("my-contract/") }.onSuccess { c = it }.onFailure { error = userError(it) } }
    AppScreen("My contract", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            val r = c ?: run { error?.let { Message(it, MessageKind.WARNING); SecondaryButton("Try again", { error = null; reload++ }) } ?: Text("Loading…"); return@ScrollColumn }
            SectionCard("${r.ctStr("reference")} – ${r.ctStr("engagement_label").ifBlank { r.ctStr("position") }}") {
                KeyValue("Status", r.ctStr("status_label"))
                KeyValue("Department", r.ctStr("department_label"))
                KeyValue("Supervisor", r.ctStr("supervisor_name").ifBlank { r.ctStr("issued_by") })
                KeyValue("Contract period", "${prettyDate(r.ctStr("start_date"))} – ${prettyDate(r.ctStr("end_date"))}")
                KeyValue("Scope of work", r.ctStr("scope_of_work").ifBlank { "—" })
                KeyValue("Deliverables / targets", r.ctStr("deliverables").ifBlank { "—" })
                if (r.ctStr("rate").isNotBlank()) KeyValue("Rate", "${r.ctStr("currency")} ${r.ctStr("rate")} ${r.ctStr("rate_basis_label").lowercase()}")
                KeyValue("Duties", r.ctStrings("feature_labels").joinToString("; "))
            }
            if (r.ctStr("is_current") == "true") SectionCard("Report work done") {
                Field("Date (YYYY-MM-DD)", date, { date = it })
                Field("Work done", work, { work = it }, singleLine = false, minLines = 3)
                Field("Location", location, { location = it })
                Field(r.ctStr("unit").replaceFirstChar { it.uppercase() }, qty, { qty = it }, number = true)
                error?.let { Message(it, MessageKind.ERROR) }
                done?.let { Message(it, MessageKind.SUCCESS) }
                PrimaryButton("Submit report", enabled = work.isNotBlank(), busy = busy, onClick = {
                    busy = true; error = null; done = null
                    scope.launch {
                        runCatching {
                            ctx.sdk.postJson("my-contract/", buildJsonObject { put("date", date); put("work_done", work); put("location", location); put("quantity", qty) })
                        }.onSuccess { c = it; work = ""; location = ""; qty = "1"; done = "Work report submitted." }.onFailure { error = userError(it) }
                        busy = false
                    }
                })
            }
            ContractTasks(ctx, r)
            Reports(r, canReview = false) { _, _, _ -> }
        }
    }
}
