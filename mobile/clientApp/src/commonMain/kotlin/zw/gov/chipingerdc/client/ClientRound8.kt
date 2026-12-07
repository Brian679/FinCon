package zw.gov.chipingerdc.client

import androidx.compose.foundation.layout.padding
import zw.gov.chipingerdc.shared.ui.bottomRule
import zw.gov.chipingerdc.shared.ui.userError
import zw.gov.chipingerdc.shared.ui.ListSearch
import zw.gov.chipingerdc.shared.ui.matching
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import zw.gov.chipingerdc.shared.CouncilSdk
import zw.gov.chipingerdc.shared.PickedFile
import zw.gov.chipingerdc.shared.model.AppJson
import zw.gov.chipingerdc.shared.model.AvailableStand
import zw.gov.chipingerdc.shared.model.Bill
import zw.gov.chipingerdc.shared.model.BuildingPlan
import zw.gov.chipingerdc.shared.model.Certificate
import zw.gov.chipingerdc.shared.model.Choices
import zw.gov.chipingerdc.shared.model.ClientAccount
import zw.gov.chipingerdc.shared.model.Complaint
import zw.gov.chipingerdc.shared.model.Entities
import zw.gov.chipingerdc.shared.model.Licence
import zw.gov.chipingerdc.shared.model.RegisterRequest
import zw.gov.chipingerdc.shared.model.RevenueHead
import zw.gov.chipingerdc.shared.model.StandApplication
import zw.gov.chipingerdc.shared.rememberFilePicker
import zw.gov.chipingerdc.shared.ui.AppScreen
import zw.gov.chipingerdc.shared.ui.ChoicePicker
import zw.gov.chipingerdc.shared.ui.CrdcColors
import zw.gov.chipingerdc.shared.ui.Empty
import zw.gov.chipingerdc.shared.ui.Field
import zw.gov.chipingerdc.shared.ui.InfoBox
import zw.gov.chipingerdc.shared.ui.KeyValue
import zw.gov.chipingerdc.shared.ui.Kpi
import zw.gov.chipingerdc.shared.ui.ListScreen
import zw.gov.chipingerdc.shared.ui.Picker
import zw.gov.chipingerdc.shared.ui.PrimaryButton
import zw.gov.chipingerdc.shared.ui.RowCard
import zw.gov.chipingerdc.shared.ui.ScrollColumn
import zw.gov.chipingerdc.shared.ui.SecondaryButton
import zw.gov.chipingerdc.shared.ui.SectionCard
import zw.gov.chipingerdc.shared.ui.StatusChip
import zw.gov.chipingerdc.shared.ui.money
import zw.gov.chipingerdc.shared.ui.prettyDate

private fun JsonObject.str(k: String) = (this[k] as? JsonPrimitive)?.content ?: ""

/** Show / hide the balance. */
@Composable
fun EyeToggle(open: Boolean, onToggle: () -> Unit) {
    Box(Modifier.size(44.dp).clickable(onClick = onToggle), contentAlignment = Alignment.Center) {
        Canvas(Modifier.size(30.dp)) {
            val w = size.width
            val h = size.height
            val stroke = Stroke(width = w * 0.08f)
            drawOval(CrdcColors.Green, topLeft = Offset(w * 0.04f, h * 0.24f), size = Size(w * 0.92f, h * 0.52f), style = stroke)
            drawCircle(CrdcColors.Green, radius = w * 0.14f, center = Offset(w / 2, h / 2))
            if (!open) drawLine(CrdcColors.Green, Offset(w * 0.12f, h * 0.88f), Offset(w * 0.88f, h * 0.12f), strokeWidth = w * 0.08f)
        }
    }
}

// ---------------------------------------------------------------- dashboard
@Composable
fun ClientHome(ctx: CCtx) {
    val sdk = ctx.sdk
    val bills by sdk.observe(Entities.BILLS, Bill.serializer()).collectAsState(initial = emptyList())
    val licences by sdk.observe(Entities.LICENCES, Licence.serializer()).collectAsState(initial = emptyList())
    val permits by sdk.observe(Entities.RESOURCE_PERMITS, JsonObject.serializer()).collectAsState(initial = emptyList())
    val certs by sdk.observe(Entities.CERTIFICATES, Certificate.serializer()).collectAsState(initial = emptyList())
    val stands by sdk.observe(Entities.STANDS, StandApplication.serializer()).collectAsState(initial = emptyList())
    val notices by sdk.observe(Entities.PUBLIC_NOTICES, JsonObject.serializer()).collectAsState(initial = emptyList())
    val holdings = observeHoldings(ctx)
    val total = bills.filter { it.status in listOf("UNPAID", "PART") }.sumOf { it.outstanding.toDoubleOrNull() ?: 0.0 }
    var show by remember { mutableStateOf(ClientPrefs.showBalance) }
    AppScreen("Home", sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            SectionCard("Outstanding") {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Text(if (show) "USD ${money(total.toString())}" else "USD ****", Modifier.weight(1f), fontSize = 26.sp, fontWeight = FontWeight.Bold,
                        color = if (show && total > 0) CrdcColors.Danger else CrdcColors.Green)
                    EyeToggle(show) { show = !show }
                }
                zw.gov.chipingerdc.shared.ui.ObjectTools { PrimaryButton("My bills", onClick = { ctx.go(CScreen.Accounts) }) }
            }
            if (holdings.isEmpty()) SectionCard("Link a property") { LinkPropertyForm(ctx) }
            val waiting = stands.firstOrNull { it.status in listOf("FEE_DUE", "RECEIVED", "SHORTLISTED", "APPROVED") }
            zw.gov.chipingerdc.shared.ui.AdaptiveGrid(listOf(
                { m -> Kpi("Properties", holdings.size.toString(), "linked", CrdcColors.Green, m) { ctx.go(CScreen.MyStands) } },
                { m -> Kpi("Licences", licences.count { it.status == "ISSUED" }.toString(), "issued", CrdcColors.Green, m) { ctx.go(CScreen.Licences) } },
                { m -> Kpi("Permits", permits.count { it.str("status") == "ACTIVE" }.toString(), "active", CrdcColors.Green, m) { ctx.go(CScreen.Permits) } },
                { m -> Kpi("Letters", certs.count { it.status == "ISSUED" }.toString(), "issued", CrdcColors.Green, m) { ctx.go(CScreen.Certificates) } },
                { m ->
                    Kpi("Stand application", when (waiting?.status) {
                        "FEE_DUE" -> "Fee due"; "APPROVED" -> "Approved"; null -> "–"; else -> waiting.waitingPosition?.let { "No. $it" } ?: waiting.statusLabel
                    }, waiting?.reference ?: "none", CrdcColors.Green, m) { ctx.go(CScreen.Stands) }
                },
            ))
            val latest = notices.sortedByDescending { it.str("publish_from") }.take(3)
            if (latest.isNotEmpty()) SectionCard("Council notices") {
                latest.forEach { n -> RowCard(n.str("title"), prettyDate(n.str("publish_from")), null, null, null) { ctx.go(CScreen.Notices) } }
            }
        }
    }
}

// ----------------------------------------------------------------- my bills
/** My bills: everything outstanding, grouped by property (licences, levies, leases and rates included). */
@Composable
fun AccountsScreen(ctx: CCtx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val sdk = ctx.sdk
    val accounts by sdk.observe(Entities.ACCOUNTS, ClientAccount.serializer()).collectAsState(initial = emptyList())
    val props by sdk.observe(Entities.PROPERTIES, zw.gov.chipingerdc.shared.model.Property.serializer()).collectAsState(initial = emptyList())
    val rented by sdk.observe(Entities.TENANCIES, zw.gov.chipingerdc.shared.model.Tenancy.serializer()).collectAsState(initial = emptyList())
    val leases by sdk.observe(Entities.LEASES, zw.gov.chipingerdc.shared.model.Lease.serializer()).collectAsState(initial = emptyList())
    val bills by sdk.observe(Entities.BILLS, Bill.serializer()).collectAsState(initial = emptyList())
    val fines by sdk.observe(Entities.FINES, JsonObject.serializer()).collectAsState(initial = emptyList())
    val all = buildPlaces(accounts, props, rented, leases, bills, fines)
    val places = all.filter { it.bills.isNotEmpty() }
    val total = places.sumOf { it.total }
    AppScreen("My bills", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        if (props.isNotEmpty() || rented.isNotEmpty() || leases.isNotEmpty())
            zw.gov.chipingerdc.shared.ui.TopAction { SecondaryButton("Link a property", { ctx.go(CScreen.LinkProperty) }) }
        ListScreen {
            if (props.isEmpty() && rented.isEmpty() && leases.isEmpty()) item { SectionCard("Link a property") { LinkPropertyForm(ctx) } }
            if (places.size > 1) item { PrimaryButton("Pay all · USD ${money(total.toString())}", onClick = { ctx.go(CScreen.PayBills(places.flatMap { p -> p.bills.map { it.id } })) }) }
            item { ListSearch(listQuery) { listQuery = it } }
            if (places.isEmpty()) item { Empty("No outstanding bills.") }
            items(places.matching(listQuery), key = { it.key }) { p ->
                SectionCard(p.title) {
                    Text(p.subtitle, fontSize = 12.sp, color = CrdcColors.Muted)
                    p.bills.sortedBy { it.dueDate }.forEach { b ->
                        RowCard(billLabel(b, fines), "${b.number} · due ${prettyDate(b.dueDate)}", "USD ${money(b.outstanding)}", null, null)
                    }
                    PrimaryButton("Pay USD ${money(p.total.toString())}", onClick = { ctx.go(CScreen.PayBills(p.bills.map { it.id })) })
                }
            }
        }
    }
}

// ------------------------------------------------------------------ sign up
@Composable
fun RegisterScreen(sdk: CouncilSdk, onDone: () -> Unit) {
    val scope = rememberCoroutineScope()
    var first by remember { mutableStateOf("") }
    var last by remember { mutableStateOf("") }
    var username by remember { mutableStateOf("") }
    var email by remember { mutableStateOf("") }
    var phone by remember { mutableStateOf("") }
    var nid by remember { mutableStateOf("") }
    var p1 by remember { mutableStateOf("") }
    var p2 by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var msg by remember { mutableStateOf<String?>(null) }
    AppScreen("Create account", onBack = onDone) {
        ScrollColumn {
            Field("First name", first, { first = it })
            Field("Surname", last, { last = it })
            Field("Username", username, { username = it })
            Field("Email", email, { email = it })
            Field("Mobile number", phone, { phone = it })
            Field("National ID", nid, { nid = it.uppercase() })
            Field("Password", p1, { p1 = it }, password = true)
            Field("Confirm password", p2, { p2 = it }, password = true)
            msg?.let { InfoBox(it, CrdcColors.Danger) }
            PrimaryButton("Create account", busy = busy, enabled = listOf(first, last, username, phone, nid, p1).all { it.isNotBlank() } && p1 == p2, onClick = {
                busy = true
                scope.launch {
                    runCatching {
                        sdk.register(sdk.session.baseUrl, RegisterRequest(first, last, username, email, phone, nid, "", p1, p2))
                        sdk.login(sdk.session.baseUrl, username, p1)
                    }.onFailure { msg = userError(it) }
                    busy = false
                }
            })
        }
    }
}

// ----------------------------------------------------------------- settings
@Composable
fun ProfileScreen(ctx: CCtx) {
    val me = ctx.me
    val scope = rememberCoroutineScope()
    var first by remember { mutableStateOf(me.firstName.ifBlank { me.fullName.substringBeforeLast(" ") }) }
    var last by remember { mutableStateOf(me.lastName.ifBlank { me.fullName.substringAfterLast(" ", "") }) }
    var phone by remember { mutableStateOf(me.phone) }
    var email by remember { mutableStateOf(me.email) }
    var nid by remember { mutableStateOf(me.nationalId) }
    var ward by remember { mutableStateOf(me.ward?.toString() ?: "") }
    var busy by remember { mutableStateOf(false) }
    var msg by remember { mutableStateOf<Pair<String, Boolean>?>(null) }
    AppScreen("My profile", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        zw.gov.chipingerdc.shared.ui.TopAction { SecondaryButton("Change password", { ctx.go(CScreen.ChangePassword) }) }
        ScrollColumn {
            KeyValue("Username", me.username)
            Field("First name", first, { first = it })
            Field("Surname", last, { last = it })
            Field("Mobile number", phone, { phone = it })
            Field("Email", email, { email = it })
            Field("National ID", nid, { nid = it.uppercase() })
            Field("Ward", ward, { ward = it }, number = true)
            msg?.let { InfoBox(it.first, if (it.second) CrdcColors.Success else CrdcColors.Danger) }
            PrimaryButton("Save", busy = busy, enabled = first.isNotBlank() && last.isNotBlank() && phone.isNotBlank(), onClick = {
                busy = true
                scope.launch {
                    runCatching {
                        ctx.sdk.updateProfile(buildJsonObject {
                            put("first_name", first.trim()); put("last_name", last.trim()); put("phone", phone.trim()); put("email", email.trim())
                            put("national_id", nid.trim()); put("ward", ward.trim())
                        })
                    }.onSuccess { msg = "Saved." to true }.onFailure { msg = userError(it) to false }
                    busy = false
                }
            })
        }
    }
}

// --------------------------------------------------------------- messages
@Composable
fun FeedbackScreen(ctx: CCtx) {
    var listQuery by remember { mutableStateOf("") }
    val list by ctx.sdk.observe(Entities.COMPLAINTS, Complaint.serializer()).collectAsState(initial = emptyList())
    AppScreen("Feedback", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        zw.gov.chipingerdc.shared.ui.TopAction { PrimaryButton("Send feedback", onClick = { ctx.go(CScreen.NewFeedback) }) }
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (list.isEmpty()) item { Empty("No feedback.") }
            items(list.sortedByDescending { it.createdAt }.matching(listQuery), key = { it.id }) { c ->
                RowCard(c.subject, "${c.reference} · ${prettyDate(c.createdAt)}" + if (c.resolution.isNotBlank()) "\nResponse: ${c.resolution}" else "",
                    null, c.statusLabel, c.status, c.localNote,
                    actions = buildList {
                        add(zw.gov.chipingerdc.shared.ui.shareAction("${c.reference} – ${c.subject} – ${c.statusLabel}\nChipinge Rural District Council"))
                        if (c.canDelete) add(zw.gov.chipingerdc.shared.ui.deleteAction("feedback ${c.reference}") {
                            ctx.sdk.deleteRecord(Entities.COMPLAINTS, c.id, "Delete feedback ${c.reference}", it) })
                    })
            }
        }
    }
}

@Composable
fun NewFeedbackScreen(ctx: CCtx) {
    var message by remember { mutableStateOf("") }
    AppScreen("Send feedback", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            Field("Feedback", message, { message = it }, singleLine = false, minLines = 6)
            PrimaryButton("Send", enabled = message.isNotBlank(), onClick = {
                val id = ctx.sdk.newId()
                val now = ctx.sdk.nowIso()
                val text = message.trim()
                val opt = buildJsonObject {
                    put("id", id); put("reference", "(sending)"); put("subject", if (text.length > 60) text.take(57) + "…" else text); put("details", text)
                    put("status", "RECEIVED"); put("status_label", "Submitting"); put("created_at", now); put("updated_at", now)
                }
                ctx.sdk.enqueue("complaint.create", "Feedback", Entities.COMPLAINTS, id, opt) {
                    put("id", id); put("details", text); put("captured_at", now)
                }
                ctx.doneTo(CScreen.Feedback, "Feedback", "Your feedback was sent.")
            })
        }
    }
}

// --------------------------------------------------------- stand applications
private fun standActions(ctx: CCtx, s: StandApplication, open: () -> Unit, onDelete: () -> Unit = {}) = buildList {
    if (s.letterNumber.isNotBlank()) add(zw.gov.chipingerdc.shared.ui.ItemAction("View approval letter") { open() })
    add(zw.gov.chipingerdc.shared.ui.shareAction("Stand application ${s.reference} – ${s.statusLabel}\nChipinge Rural District Council"))
    if (s.canDelete) add(zw.gov.chipingerdc.shared.ui.deleteAction("stand application ${s.reference}") {
        ctx.sdk.deleteRecord(Entities.STANDS, s.id, "Delete stand application ${s.reference}", it); onDelete()
    })
}

@Composable
fun StandsScreen(ctx: CCtx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val list by ctx.sdk.observe(Entities.STANDS, StandApplication.serializer()).collectAsState(initial = emptyList())
    val uri = androidx.compose.ui.platform.LocalUriHandler.current
    val scope = rememberCoroutineScope()
    AppScreen("Stand applications", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        zw.gov.chipingerdc.shared.ui.TopAction { PrimaryButton("Apply for a stand", onClick = { ctx.go(CScreen.ApplyStand) }) }
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (list.isEmpty()) item { Empty("No stand applications.") }
            items(list.sortedByDescending { it.createdAt }.matching(listQuery), key = { it.id }) { s ->
                val trailing = when {
                    s.status == "ALLOCATED" && s.allocatedStand.isNotBlank() -> "Stand ${s.allocatedStand}"
                    s.waitingPosition != null -> "No. ${s.waitingPosition} on the list"
                    else -> null
                }
                zw.gov.chipingerdc.shared.ui.RowCard("${s.standTypeLabel.ifBlank { "Stand" }} stand · ${s.reference}",
                    s.areaName.ifBlank { s.preferredLocation }, trailing, s.statusLabel, if (s.status == "FEE_DUE") "WAITING" else s.status,
                    if (s.paymentOverdue) "Payment date passed" else null,
                    standActions(ctx, s, { openStandLetter(ctx, s.id, scope, uri) })) { ctx.go(CScreen.StandDetail(s.id)) }
            }
        }
    }
}

@Composable
fun StandDetailScreen(ctx: CCtx, id: String) {
    val list by ctx.sdk.observe(Entities.STANDS, StandApplication.serializer()).collectAsState(initial = emptyList())
    val s = list.firstOrNull { it.id == id }
    val uri = androidx.compose.ui.platform.LocalUriHandler.current
    val scope = rememberCoroutineScope()
    AppScreen(s?.let { "${it.standTypeLabel.ifBlank { "Stand" }} stand · ${it.reference}" } ?: "Stand application", onBack = ctx::back,
        sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        if (s == null) { Empty("Application not found."); return@AppScreen }
        if (s.status == "APPROVED" && s.depositBill != null && (s.depositOutstanding?.toDoubleOrNull() ?: 0.0) > 0)
            zw.gov.chipingerdc.shared.ui.TopAction { PrimaryButton("Pay for the stand", onClick = { ctx.go(CScreen.PayBills(listOf(s.depositBill!!))) }) }
        else if (s.status == "FEE_DUE" && s.feeBill != null)
            zw.gov.chipingerdc.shared.ui.TopAction { PrimaryButton("Pay the application fee", onClick = { ctx.go(CScreen.PayBills(listOf(s.feeBill!!))) }) }
        ScrollColumn {
            SectionCard("Application") {
                KeyValue("Reference", s.reference)
                KeyValue("Status", s.statusLabel)
                KeyValue("Stand type", s.standTypeLabel.ifBlank { "Stand" })
                KeyValue("Area", s.areaName.ifBlank { s.preferredLocation })
                s.waitingPosition?.let { KeyValue("Waiting list position", it.toString()) }
                if (s.status == "FEE_DUE") s.fee?.let { KeyValue("Application fee due", "USD ${money(it)}") }
                if (s.status == "ALLOCATED" && s.allocatedStand.isNotBlank()) KeyValue("Stand number", s.allocatedStand)
                if (s.letterNumber.isNotBlank()) KeyValue("Approval letter", s.letterNumber)
            }
            if (s.deposit != null && s.status in listOf("APPROVED", "ALLOCATED")) SectionCard("Purchase price") {
                KeyValue("Price", "USD ${money(s.deposit ?: "0")}")
                s.depositAmountPaid?.let { KeyValue("Paid", "USD ${money(it)}") }
                if (s.status == "APPROVED") s.toGetStandNumber?.takeIf { (it.toDoubleOrNull() ?: 0.0) > 0 }?.let {
                    KeyValue("Due before allocation", "USD ${money(it)} (${s.issuePercent ?: s.issueShare}% of the price)")
                    s.payBy?.let { d -> KeyValue("Pay by", prettyDate(d)) }
                    if (s.paymentOverdue) InfoBox("The payment date has passed.", CrdcColors.Danger)
                }
                s.depositOutstanding?.takeIf { (it.toDoubleOrNull() ?: 0.0) > 0 }?.let { KeyValue("Balance", "USD ${money(it)}") }
            }
            zw.gov.chipingerdc.shared.ui.MoreActions(standActions(ctx, s, { openStandLetter(ctx, s.id, scope, uri) }, { ctx.back() }))
        }
    }
}

/** Opens the printable approval letter in the phone's browser (a one-hour link from the council system). */
internal fun openStandLetter(ctx: CCtx, id: String, scope: kotlinx.coroutines.CoroutineScope, uri: androidx.compose.ui.platform.UriHandler) {
    scope.launch {
        runCatching { ctx.sdk.postJson("stands/$id/letter-link/", buildJsonObject { }) }
            .onSuccess { r -> (r["url"] as? kotlinx.serialization.json.JsonPrimitive)?.content?.let { uri.openUri(it) } }
    }
}

@Composable
fun ApplyStandScreen(ctx: CCtx) {
    val avail by ctx.sdk.observe(Entities.AVAILABLE_STANDS, AvailableStand.serializer()).collectAsState(initial = emptyList())
    val heads by ctx.sdk.observe(Entities.REVENUE_HEADS, RevenueHead.serializer()).collectAsState(initial = emptyList())
    var type by remember { mutableStateOf("RES") }
    val allAreas by ctx.sdk.observe(Entities.TRADING_AREAS, zw.gov.chipingerdc.shared.model.TradingArea.serializer()).collectAsState(initial = emptyList())
    val anyArea = "" to "Any area"
    var area by remember { mutableStateOf<Pair<String, String>?>(anyArea) }
    val free = avail.filter { it.status == "AVAILABLE" && it.standType == type }.groupBy { it.area }
    val areas = listOf(anyArea) + (allAreas.map { it.id to it.name } + free.map { (id, l) -> id to l.first().areaName }).distinctBy { it.first }
        .map { (id, name) -> id to (name + (free[id]?.size?.let { " – $it available" } ?: " – none available")) }.sortedBy { it.second }
    val fee = heads.firstOrNull { it.code == "STAND-APP" }?.defaultAmount ?: "0"
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    AppScreen("Apply for a stand", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            ChoicePicker("Stand type", Choices.standTypes, type) { type = it; area = null }
            Picker("Area", areas, area, { it.second }, { area = it })
            KeyValue("Application fee", "USD ${money(fee)}")
            PrimaryButton(if (busy) "Submitting…" else "Submit", enabled = area != null && !busy, onClick = {
                val id = ctx.sdk.newId()
                val a = area!!
                val name = if (a.first.isBlank()) "Any area" else a.second.substringBefore(" – ")
                val optimistic = buildJsonObject {
                    put("id", id); put("reference", "(sending)"); put("stand_type", type); if (a.first.isNotBlank()) put("area", a.first); put("area_name", name)
                    put("preferred_location", name); put("status", "FEE_DUE"); put("status_label", "Submitting"); put("updated_at", ctx.sdk.nowIso())
                }
                ctx.sdk.enqueue("stand.create", "Stand application", Entities.STANDS, id, optimistic) {
                    put("id", id); put("stand_type", type); if (a.first.isNotBlank()) put("area", a.first)
                    put("national_id", ctx.me.nationalId); put("phone", ctx.me.phone)
                }
                listOf(Entities.ACCOUNTS, Entities.BILLS).forEach { ctx.sdk.store.resetCursor(it) }
                busy = true
                scope.launch {
                    val bill = sendThenFind(ctx, Entities.STANDS, id, "fee_bill")
                    busy = false
                    ctx.back()
                    if (bill != null) ctx.go(CScreen.PayBills(listOf(bill)))
                }
            })
        }
    }
}

// ----------------------------------------------------------- building plans
private suspend fun uploadPlanFile(sdk: CouncilSdk, planId: String, file: PickedFile) {
    val res = sdk.uploadFile("plans/$planId/drawing/", "file", file.name, file.bytes, file.mime)
    sdk.store.upsert(Entities.BUILDING_PLANS, res)
}

/** Remove one file from a plan. */
private fun deletePlanFile(ctx: CCtx, planId: String, fileId: String, name: String, reason: String) {
    ctx.sdk.store.raw(Entities.BUILDING_PLANS, planId)?.let { plan ->
        val files = (plan["files"] as? kotlinx.serialization.json.JsonArray)?.filter {
            ((it as? kotlinx.serialization.json.JsonObject)?.get("id") as? kotlinx.serialization.json.JsonPrimitive)?.content != fileId
        } ?: emptyList()
        ctx.sdk.store.upsert(Entities.BUILDING_PLANS, kotlinx.serialization.json.JsonObject(plan + ("files" to kotlinx.serialization.json.JsonArray(files))), pending = true)
    }
    ctx.sdk.enqueue("record.delete", "Remove plan file $name", "plan_files", fileId) { put("entity", "plan_files"); put("id", fileId); put("reason", reason) }
}

private fun planActions(ctx: CCtx, p: BuildingPlan, onDelete: () -> Unit = {}) = buildList {
    if (p.status in listOf("SUBMITTED", "REVIEW")) p.files.forEach { f ->
        add(zw.gov.chipingerdc.shared.ui.ItemAction("Remove ${f.name}", danger = true, confirm = "file ${f.name}", onReason = { r -> deletePlanFile(ctx, p.id, f.id, f.name, r) }))
    }
    add(zw.gov.chipingerdc.shared.ui.shareAction("Building plan ${p.reference} – stand ${p.standNumber} – ${p.statusLabel}\nChipinge Rural District Council"))
    if (p.canDelete) add(zw.gov.chipingerdc.shared.ui.deleteAction("building plan ${p.reference}") {
        ctx.sdk.deleteRecord(Entities.BUILDING_PLANS, p.id, "Delete building plan ${p.reference}", it); onDelete()
    })
}

@Composable
fun PlansScreen(ctx: CCtx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val list by ctx.sdk.observe(Entities.BUILDING_PLANS, BuildingPlan.serializer()).collectAsState(initial = emptyList())
    AppScreen("Building plans", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        zw.gov.chipingerdc.shared.ui.TopAction { PrimaryButton("Submit a building plan", onClick = { ctx.go(CScreen.NewPlan) }) }
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (list.isEmpty()) item { Empty("No building plans.") }
            items(list.matching(listQuery), key = { it.id }) { p ->
                zw.gov.chipingerdc.shared.ui.RowCard("${p.developmentTypeLabel.ifBlank { "Building plan" }} – stand ${p.standNumber}",
                    listOf(p.reference, p.location).filter { it.isNotBlank() }.joinToString(" · "), "USD ${money(p.fee)}",
                    p.statusLabel.ifBlank { "Submitting" }, p.status, if (p.bill != null && p.billStatus != "PAID") "Fee outstanding" else null,
                    planActions(ctx, p)) { ctx.go(CScreen.PlanDetail(p.id)) }
            }
        }
    }
}

@Composable
fun PlanDetailScreen(ctx: CCtx, id: String) {
    val list by ctx.sdk.observe(Entities.BUILDING_PLANS, BuildingPlan.serializer()).collectAsState(initial = emptyList())
    val p = list.firstOrNull { it.id == id }
    val scope = rememberCoroutineScope()
    var msg by remember { mutableStateOf<Pair<String, Boolean>?>(null) }
    val pick = rememberFilePicker { f ->
        if (f != null) scope.launch {
            msg = "Uploading ${f.name}…" to true
            runCatching { uploadPlanFile(ctx.sdk, id, f) }.onSuccess { msg = "${f.name} uploaded." to true }.onFailure { msg = userError(it) to false }
        }
    }
    AppScreen(p?.let { "${it.developmentTypeLabel.ifBlank { "Building plan" }} – stand ${it.standNumber}" } ?: "Building plan", onBack = ctx::back,
        sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        if (p == null) { Empty("Building plan not found."); return@AppScreen }
        if (p.bill != null && p.billStatus != "PAID")
            zw.gov.chipingerdc.shared.ui.TopAction { PrimaryButton("Pay the plan fee", onClick = { ctx.go(CScreen.PayBills(listOf(p.bill!!))) }) }
        ScrollColumn {
            msg?.let { m -> InfoBox(m.first, if (m.second) CrdcColors.Success else CrdcColors.Danger) }
            SectionCard("Building plan") {
                KeyValue("Reference", p.reference)
                KeyValue("Status", p.statusLabel.ifBlank { "Submitting" })
                KeyValue("Stand number", p.standNumber)
                if (p.location.isNotBlank()) KeyValue("Location", p.location)
                KeyValue("Development", p.developmentTypeLabel.ifBlank { "—" })
                KeyValue("Fee", "USD ${money(p.fee)}" + if (p.bill != null && p.billStatus != "PAID") " (outstanding)" else " (paid)")
                if (p.decisionNotes.isNotBlank()) KeyValue("Decision", p.decisionNotes)
            }
            SectionCard("Drawings") {
                KeyValue("Files", p.files.joinToString("\n") { it.name }.ifBlank { p.drawingName.ifBlank { "None" } })
                if (p.reference != "(sending)" && p.status in listOf("SUBMITTED", "REVIEW"))
                    zw.gov.chipingerdc.shared.ui.AddAnotherLink(if (p.files.isEmpty() && p.drawingName.isBlank()) "Add a file" else "Add another file") { pick() }
            }
            zw.gov.chipingerdc.shared.ui.MoreActions(planActions(ctx, p) { ctx.back() })
        }
    }
}

@Composable
fun NewPlanScreen(ctx: CCtx) {
    var stand by remember { mutableStateOf("") }
    var location by remember { mutableStateOf("") }
    var ward by remember { mutableStateOf("") }
    var type by remember { mutableStateOf("RES") }
    var description by remember { mutableStateOf("") }
    var area by remember { mutableStateOf("") }
    var files by remember { mutableStateOf(listOf<PickedFile>()) }
    val pick = rememberFilePicker { f -> if (f != null && files.none { it.name == f.name }) files = files + f }
    AppScreen("Submit a building plan", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            Field("Stand number", stand, { stand = it }); Field("Location", location, { location = it }); Field("Ward", ward, { ward = it }, number = true)
            ChoicePicker("Development", Choices.devTypes, type) { type = it }
            Field("Description", description, { description = it }, singleLine = false, minLines = 3)
            Field("Floor area (m²)", area, { area = it }, number = true)
            SectionCard("Files") {
                files.forEach { f ->
                    Row(Modifier.fillMaxWidth().bottomRule().padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text(f.name, Modifier.weight(1f), fontSize = 14.sp)
                        zw.gov.chipingerdc.shared.ui.RemoveLink({ files = files - f })
                    }
                }
                zw.gov.chipingerdc.shared.ui.AddAnotherLink(if (files.isEmpty()) "Add a file" else "Add another file") { pick() }
            }
            PrimaryButton("Submit", enabled = stand.isNotBlank() && location.isNotBlank() && description.isNotBlank(), onClick = {
                val id = ctx.sdk.newId()
                val opt = buildJsonObject {
                    put("id", id); put("reference", "(sending)"); put("stand_number", stand); put("location", location); put("development_type", type)
                    put("status", "SUBMITTED"); put("status_label", "Submitting"); put("updated_at", ctx.sdk.nowIso())
                }
                ctx.sdk.enqueue("plan.create", "Building plan: stand $stand", Entities.BUILDING_PLANS, id, opt) {
                    put("id", id); put("stand_number", stand); put("location", location); ward.toIntOrNull()?.let { put("ward", it) }
                    put("development_type", type); put("description", description); put("floor_area", area.ifBlank { "0" })
                }
                val chosen = files
                if (chosen.isNotEmpty()) ctx.sdk.scope.launch {
                    runCatching { ctx.sdk.sync.sync() }
                    chosen.forEach { f -> runCatching { uploadPlanFile(ctx.sdk, id, f) } }
                }
                ctx.doneTo(CScreen.Plans, "Building plans", "Your building plan was submitted.")
            })
        }
    }
}


// ------------------------------------------------------------ app settings
/** Preferences kept on this phone. */
object ClientPrefs {
    var showBalance by mutableStateOf(false)
    var autoSync by mutableStateOf(true)
    var largeText by mutableStateOf(false)

    fun load(sdk: CouncilSdk) {
        showBalance = sdk.store.value("pref.show_balance") == "1"
        autoSync = sdk.store.value("pref.auto_sync") != "0"
        largeText = sdk.store.value("pref.large_text") == "1"
    }

    fun save(sdk: CouncilSdk) {
        sdk.store.setValue("pref.show_balance", if (showBalance) "1" else "0")
        sdk.store.setValue("pref.auto_sync", if (autoSync) "1" else "0")
        sdk.store.setValue("pref.large_text", if (largeText) "1" else "0")
        if (autoSync) sdk.sync.startAuto(sdk.scope) else sdk.sync.stopAuto()
    }
}

@Composable
private fun Toggle(label: String, on: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().clickable { onChange(!on) }, verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f), fontSize = 15.sp)
        androidx.compose.material3.Switch(checked = on, onCheckedChange = onChange)
    }
}

@Composable
fun AppSettingsScreen(ctx: CCtx) {
    AppScreen("Settings", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            SectionCard("Display") {
                Toggle("Show balance on Home", ClientPrefs.showBalance) { ClientPrefs.showBalance = it; ClientPrefs.save(ctx.sdk) }
                Toggle("Larger text", ClientPrefs.largeText) { ClientPrefs.largeText = it; ClientPrefs.save(ctx.sdk) }
            }
            SectionCard("About") {
                KeyValue("App", "Chipinge RDC online services")
                KeyValue("Version", "1.0")
                KeyValue("Phone", zw.gov.chipingerdc.shared.platformName)
            }
        }
    }
}
