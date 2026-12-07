package zw.gov.chipingerdc.council

import zw.gov.chipingerdc.shared.ui.ListSearch
import zw.gov.chipingerdc.shared.ui.matching
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import zw.gov.chipingerdc.shared.model.AppNotification
import zw.gov.chipingerdc.shared.model.AuditFinding
import zw.gov.chipingerdc.shared.model.Choices
import zw.gov.chipingerdc.shared.model.Entities
import zw.gov.chipingerdc.shared.model.LeaveRequest
import zw.gov.chipingerdc.shared.model.Project
import zw.gov.chipingerdc.shared.model.ServiceStandard
import zw.gov.chipingerdc.shared.model.StandApplication
import zw.gov.chipingerdc.shared.platformName
import zw.gov.chipingerdc.shared.ui.AppScreen
import zw.gov.chipingerdc.shared.ui.ChoicePicker
import zw.gov.chipingerdc.shared.ui.CrdcColors
import zw.gov.chipingerdc.shared.ui.DecisionPanel
import zw.gov.chipingerdc.shared.ui.Empty
import zw.gov.chipingerdc.shared.ui.Field
import zw.gov.chipingerdc.shared.ui.InfoBox
import zw.gov.chipingerdc.shared.ui.KeyValue
import zw.gov.chipingerdc.shared.ui.ListScreen
import zw.gov.chipingerdc.shared.ui.PrimaryButton
import zw.gov.chipingerdc.shared.ui.Progress
import zw.gov.chipingerdc.shared.ui.RowCard
import zw.gov.chipingerdc.shared.ui.ScrollColumn
import zw.gov.chipingerdc.shared.ui.SecondaryButton
import zw.gov.chipingerdc.shared.ui.SectionCard
import zw.gov.chipingerdc.shared.ui.StatusChip
import zw.gov.chipingerdc.shared.ui.money
import zw.gov.chipingerdc.shared.ui.prettyDate

@Composable
fun ProjectsScreen(ctx: Ctx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val list by ctx.sdk.observe(Entities.PROJECTS, Project.serializer()).collectAsState(initial = emptyList())
    AppScreen("Projects", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (list.isEmpty()) item { Empty("No projects.") }
            items(list.matching(listQuery), key = { it.id }) { p ->
                RowCard(p.name, "${p.code} · ${p.categoryLabel} · Ward ${p.ward ?: "-"}\nBudget USD ${money(p.budget)} · ${p.funder.ifBlank { "Council" }}",
                    "${p.progress}%", p.statusLabel, p.status, actions = rowActions(ctx, Screen.ProjectDetail(p.id))) { ctx.go(Screen.ProjectDetail(p.id)) }
            }
        }
    }
}

@Composable
fun StandsScreen(ctx: Ctx) {
    var q by remember { mutableStateOf("") }
    var tab by remember { mutableStateOf("WAITING") }
    val list by ctx.sdk.search(Entities.STANDS, q, StandApplication.serializer()).collectAsState(initial = emptyList())
    val groups = mapOf(
        "WAITING" to listOf("RECEIVED"), "SHORTLISTED" to listOf("SHORTLISTED"), "APPROVED" to listOf("APPROVED"),
        "ALLOCATED" to listOf("ALLOCATED"), "CLOSED" to listOf("REJECTED", "WITHDRAWN", "FEE_DUE"),
    )
    val shown = list.filter { tab == "ALL" || it.status in groups[tab].orEmpty() }
        .sortedWith(compareBy<StandApplication>({ it.waitingPosition ?: Int.MAX_VALUE }, { it.createdAt }))
    fun count(k: String) = list.count { it.status in groups[k].orEmpty() }
    AppScreen("Stand Applications", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        if (ctx.me.can("stands.manage")) zw.gov.chipingerdc.shared.ui.TopAction { PrimaryButton("+ Capture Application", onClick = { ctx.go(Screen.NewStand) }) }
        Tabs(listOf("WAITING" to "Waiting List (${count("WAITING")})", "SHORTLISTED" to "Shortlisted (${count("SHORTLISTED")})",
            "APPROVED" to "Awaiting Payment (${count("APPROVED")})", "ALLOCATED" to "Allocated (${count("ALLOCATED")})",
            "CLOSED" to "Closed", "ALL" to "All"), tab) { tab = it }
        Field("Search", q, { q = it }, Modifier.padding(12.dp))
        ListScreen {
            if (shown.isEmpty()) item { Empty("No applications.") }
            items(shown, key = { it.id }) { s ->
                val where = s.areaName.ifBlank { s.preferredLocation }
                RowCard(s.applicantName, listOfNotNull(s.reference, s.standTypeLabel, where.ifBlank { null }).joinToString(" · ") +
                    (s.waitingPosition?.takeIf { s.status == "RECEIVED" }?.let { "\nWaiting-list position: $it" } ?: "") +
                    (if (s.allocatedStand.isNotBlank()) "\nAllocated stand: ${s.allocatedStand}" else ""),
                    s.deposit?.takeIf { s.status == "APPROVED" }?.let { "USD ${money(it)}" }, s.statusLabel, s.status,
                    actions = rowActions(ctx, Screen.StandDetail(s.id))) { ctx.go(Screen.StandDetail(s.id)) }
            }
        }
    }
}

@Composable
fun StandFormScreen(ctx: Ctx) {
    var name by remember { mutableStateOf("") }
    var nid by remember { mutableStateOf("") }
    var phone by remember { mutableStateOf("") }
    var type by remember { mutableStateOf("RES") }
    var location by remember { mutableStateOf("") }
    var ward by remember { mutableStateOf("") }
    AppScreen("Stand application", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            Field("Applicant name", name, { name = it })
            Field("National ID", nid, { nid = it })
            Field("Phone", phone, { phone = it })
            ChoicePicker("Stand type", Choices.standTypes, type) { type = it }
            Field("Preferred location", location, { location = it })
            Field("Ward", ward, { ward = it }, number = true)
            PrimaryButton("Save", enabled = name.isNotBlank() && nid.isNotBlank() && location.isNotBlank(), onClick = {
                val id = ctx.sdk.newId()
                val now = ctx.sdk.nowIso()
                val optimistic = buildJsonObject {
                    put("id", id); put("reference", "(pending)"); put("applicant_name", name); put("national_id", nid); put("stand_type", type)
                    put("preferred_location", location); put("status", "RECEIVED"); put("status_label", "Processing"); put("updated_at", now)
                }
                ctx.sdk.enqueue("stand.create", "Stand application: $name", Entities.STANDS, id, optimistic) {
                    put("id", id); put("applicant_name", name); put("national_id", nid); put("phone", phone); put("stand_type", type)
                    put("preferred_location", location); ward.toIntOrNull()?.let { put("ward", it) }
                }
                ctx.back()
            })
        }
    }
}

@Composable
fun FindingsScreen(ctx: Ctx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val list by ctx.sdk.observe(Entities.AUDIT_FINDINGS, AuditFinding.serializer()).collectAsState(initial = emptyList())
    AppScreen("Internal audit findings", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (list.isEmpty()) item { Empty("No findings.") }
            items(list.matching(listQuery), key = { it.id }) { f ->
                RowCard(f.title, "${f.reference} · ${f.auditTypeLabel} · ${f.departmentLabel}\nRisk: ${f.riskRatingLabel}", null, f.statusLabel,
                    if (f.riskRating in listOf("HIGH", "CRITICAL")) "URGENT" else f.status, actions = rowActions(ctx, Screen.FindingDetail(f.id))) { ctx.go(Screen.FindingDetail(f.id)) }
            }
        }
    }
}

@Composable
fun LeaveScreen(ctx: Ctx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val list by ctx.sdk.observe(Entities.LEAVE, LeaveRequest.serializer()).collectAsState(initial = emptyList())
    AppScreen("Leave", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        zw.gov.chipingerdc.shared.ui.TopAction { PrimaryButton("+ Apply for leave", onClick = { ctx.go(Screen.NewLeave) }) }
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (list.isEmpty()) item { Empty("No leave applications.") }
            items(list.matching(listQuery), key = { it.id }) { l ->
                RowCard(l.employeeName.ifBlank { ctx.me.fullName }, "${l.leaveTypeLabel} · ${prettyDate(l.startDate)} – ${prettyDate(l.endDate)} · ${l.days} day(s)" +
                    (if (l.status == "PENDING" && l.stageLabel.isNotBlank()) "\nPending approval – ${l.stageLabel}" else "\n${l.decisionComment}"), null,
                    l.statusLabel.ifBlank { l.status }, l.status, l.localNote, actions = rowActions(ctx, Screen.LeaveDetail(l.id))) { ctx.go(Screen.LeaveDetail(l.id)) }
            }
        }
    }
}

@Composable
fun LeaveFormScreen(ctx: Ctx) {
    var type by remember { mutableStateOf("ANNUAL") }
    var start by remember { mutableStateOf("") }
    var end by remember { mutableStateOf("") }
    var reason by remember { mutableStateOf("") }
    val valid = Regex("""\d{4}-\d{2}-\d{2}""")
    AppScreen("Apply for leave", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            ChoicePicker("Leave type", Choices.leaveTypes, type) { type = it }
            Field("Start date (YYYY-MM-DD)", start, { start = it })
            Field("End date (YYYY-MM-DD)", end, { end = it })
            Field("Reason", reason, { reason = it }, singleLine = false, minLines = 2)
            PrimaryButton("Submit", enabled = valid.matches(start) && valid.matches(end) && end >= start, onClick = {
                val id = ctx.sdk.newId()
                val now = ctx.sdk.nowIso()
                val optimistic = buildJsonObject {
                    put("id", id); put("employee", ctx.me.id); put("employee_name", ctx.me.fullName); put("leave_type", type); put("start_date", start)
                    put("end_date", end); put("status", "PENDING"); put("status_label", "Processing"); put("updated_at", now)
                    put("local_note", "Processing")
                }
                ctx.sdk.enqueue("leave.apply", "Leave $start – $end", Entities.LEAVE, id, optimistic) {
                    put("id", id); put("leave_type", type); put("start_date", start); put("end_date", end); put("reason", reason)
                }
                ctx.back()
            })
        }
    }
}

@Composable
fun NotificationsScreen(ctx: Ctx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val list by ctx.sdk.observe(Entities.NOTIFICATIONS, AppNotification.serializer()).collectAsState(initial = emptyList())
    AppScreen("Notifications", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        val phoneOn by zw.gov.chipingerdc.shared.PhoneAlerts.enabled.collectAsState()
        if (!phoneOn) zw.gov.chipingerdc.shared.ui.TopAction {
            PrimaryButton("Allow phone notifications", onClick = { zw.gov.chipingerdc.shared.PhoneAlerts.turnOn() })
        }
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (list.isEmpty()) item { Empty("No notifications.") }
            items(list.sortedByDescending { it.createdAt }.matching(listQuery), key = { it.id }) { n ->
                val markRead = {
                    ctx.sdk.markPending(Entities.NOTIFICATIONS, n.id, "Processing", mapOf())
                    ctx.sdk.enqueue("notification.read", "Read notification", Entities.NOTIFICATIONS, n.id) { put("notification", n.id) }
                }
                val actions = buildList {
                    add(zw.gov.chipingerdc.shared.ui.ItemAction("Open") { ctx.go(Screen.NotificationDetail(n.id)) })
                    if (!n.isRead) add(zw.gov.chipingerdc.shared.ui.ItemAction("Mark as read") { markRead() })
                    add(zw.gov.chipingerdc.shared.ui.removeAction("this notification") {
                        ctx.sdk.deleteRecord(Entities.NOTIFICATIONS, n.id, "Delete notification")
                    })
                }
                RowCard(n.title, n.body + "\n" + prettyDate(n.createdAt), null, if (n.isRead) null else "New", "PENDING", actions = actions) {
                    ctx.go(Screen.NotificationDetail(n.id))
                }
            }
        }
    }
}

@Composable
fun SyncCentreScreen(ctx: Ctx) {
    val ops by ctx.sdk.outbox.collectAsState(initial = emptyList())
    AppScreen("Sync centre", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ListScreen {
            item {
                SectionCard("This phone") {
                    KeyValue("Last sync", prettyDate(ctx.sync.lastSync))
                    KeyValue("Connection", when (ctx.sync.online) { true -> "Online"; false -> "No internet connection"; null -> "Unknown" })
                    KeyValue("Waiting to upload", ctx.pending.toString())
                    KeyValue("Device", "$platformName · ${ctx.sdk.session.deviceId.take(8)}")
                    if (ctx.sync.lastError != null) InfoBox(ctx.sync.lastError!!, CrdcColors.Warning)
                    PrimaryButton("Sync now", busy = ctx.sync.running, onClick = { ctx.syncNow() })
                }
            }
            if (ops.isEmpty()) item { Empty("Everything has been uploaded.") }
            items(ops, key = { it.op_id }) { op ->
                SectionCard(op.summary.ifBlank { op.type }) {
                    Text("${op.type} · captured ${prettyDate(op.created_at)} · attempts ${op.attempts}", fontSize = 12.sp, color = CrdcColors.Muted)
                    if (op.status == "REJECTED") {
                        InfoBox("Rejected by the server: ${op.error}", CrdcColors.Danger)
                        SecondaryButton("Dismiss", { ctx.sdk.dismissRejected(op.op_id) })
                    } else Text("Waiting to upload", color = CrdcColors.Blue, fontSize = 12.sp)
                }
            }
        }
    }
}

@Composable
fun CharterScreen(ctx: Ctx) {
    val list by ctx.sdk.observe(Entities.SERVICE_STANDARDS, ServiceStandard.serializer()).collectAsState(initial = emptyList())
    AppScreen("Client Charter 2026-2030", onBack = ctx::back) {
        ListScreen {
            item {
                SectionCard("Vision") { Text("A Provider of Responsive Quality Municipal Services by 2030.") }
            }
            item {
                SectionCard("Core values – PITTA") {
                    Text("Proactive · Integrity · Teamwork · Transparency · Accountability")
                }
            }
            item {
                SectionCard("Service standards") {
                    list.forEach { KeyValue(it.service, it.standardText) }
                }
            }
            item {
                SectionCard("Our service pledge") {
                    Text("“We are committed to responsive, transparent, accountable and quality municipal service delivery for sustainable development and improved quality of life for all residents of Chipinge District.”")
                }
            }
        }
    }
}


/** One leave application with its approval route: Head of Department → HR / Administration Officer → CEO. */
@Composable
fun LeaveDetailScreen(ctx: Ctx, id: String) {
    val l by ctx.sdk.observeOne(Entities.LEAVE, id, LeaveRequest.serializer()).collectAsState(initial = null)
    AppScreen("Leave application", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        DeleteRow(ctx, Entities.LEAVE, id)
        val lv = l ?: return@AppScreen Empty("Record not found.")
        ScrollColumn {
            SectionCard("${lv.employeeName.ifBlank { ctx.me.fullName }} – ${lv.leaveTypeLabel}") {
                KeyValue("From", prettyDate(lv.startDate)); KeyValue("To", prettyDate(lv.endDate)); KeyValue("Working days", lv.days.toString())
                KeyValue("Reason", lv.reason)
                if (lv.status == "PENDING" && lv.stageLabel.isNotBlank()) KeyValue("Status", "Pending approval – ${lv.stageLabel}")
                Row { StatusChip(lv.statusLabel.ifBlank { lv.status }, lv.status) }
                lv.localNote?.let { InfoBox(it) }
            }
            SectionCard("Approval route") {
                lv.route.forEach { r ->
                    val mark = when (r.state) { "done" -> "✔"; "rejected" -> "✖"; else -> "⚠" }
                    KeyValue("$mark ${r.stage}", listOf(r.who, prettyDate(r.`when`).takeIf { r.`when` != null } ?: "", r.comment).filter { it.isNotBlank() }
                        .joinToString(" · "))
                }
            }
            if (lv.status == "PENDING" && ctx.me.id in lv.approvers && lv.localNote == null) {
                DecisionPanel("Decision (${lv.stageLabel})") { ok, comment ->
                    ctx.sdk.markPending(Entities.LEAVE, lv.id, "Processing")
                    ctx.sdk.enqueue("leave.decide", "Leave decision ${lv.employeeName}", Entities.LEAVE, lv.id) {
                        put("leave", lv.id); put("approve", ok); put("comment", comment)
                    }
                }
            }
            if (lv.employee == ctx.me.id && lv.status in listOf("PENDING", "APPROVED") && lv.localNote == null)
                SecondaryButton("Cancel Application", {
                    ctx.sdk.markPending(Entities.LEAVE, lv.id, "Processing")
                    ctx.sdk.enqueue("leave.decide", "Cancel leave ${lv.startDate}", Entities.LEAVE, lv.id) { put("leave", lv.id); put("cancel", true) }
                })
        }
    }
}


/** One notification in full; opening it marks it as read. */
@Composable
fun NotificationDetailScreen(ctx: Ctx, id: String) {
    val n by ctx.sdk.observeOne(Entities.NOTIFICATIONS, id, AppNotification.serializer()).collectAsState(initial = null)
    androidx.compose.runtime.LaunchedEffect(n?.id, n?.isRead) {
        val cur = n ?: return@LaunchedEffect
        if (!cur.isRead) {
            ctx.sdk.markPending(Entities.NOTIFICATIONS, cur.id, "", mapOf("is_read" to "true"))
            ctx.sdk.enqueue("notification.read", "Read notification", Entities.NOTIFICATIONS, cur.id) { put("notification", cur.id) }
        }
    }
    AppScreen("Notification", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        zw.gov.chipingerdc.shared.ui.MoreActions(listOf(zw.gov.chipingerdc.shared.ui.removeAction("this notification") {
            ctx.sdk.deleteRecord(Entities.NOTIFICATIONS, id, "Delete notification")
            ctx.back()
        }))
        val x = n ?: return@AppScreen Empty("Notification not found.")
        ScrollColumn {
            SectionCard(x.title) {
                KeyValue("Received", prettyDate(x.createdAt))
                Text(x.body.ifBlank { "—" }, fontSize = 14.sp, lineHeight = 20.sp, color = CrdcColors.Body)
            }
            screenForLink(x.link)?.let { target -> zw.gov.chipingerdc.shared.ui.PrimaryButton("Open", onClick = { ctx.go(target) }) }
        }
    }
}

/** The app screen a notification's web link points to, so staff open the record itself from the notification. */
internal fun screenForLink(link: String): Screen? {
    val path = link.substringBefore("?").removePrefix("/staff/").trim('/')
    if (path.isBlank()) return null
    val id = Regex("([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})").find(path)?.value
    val base = if (id != null) path.substringBefore(id).trim('/') else path
    return when (base) {
        "growth-points/stands" -> id?.let { Screen.StandDetail(it) } ?: Screen.Stands
        "tasks" -> id?.let { Screen.TaskDetail(it) } ?: Screen.Tasks
        "memos" -> id?.let { Screen.MemoDetail(it) } ?: Screen.Memos
        "funds" -> id?.let { Screen.FundsDetail(it) } ?: Screen.Funds
        "correspondence" -> id?.let { Screen.CorrespondenceDetail(it) } ?: Screen.Correspondence
        "leave" -> id?.let { Screen.LeaveDetail(it) } ?: Screen.Leave
        "complaints" -> id?.let { Screen.ComplaintDetail(it) } ?: Screen.Complaints
        "finance/accounts" -> id?.let { Screen.AccountDetail(it) } ?: Screen.Accounts
        "finance/licences" -> id?.let { Screen.LicenceDetail(it) } ?: Screen.Licences
        "finance/receipts" -> id?.let { Screen.ReceiptDetail(it) } ?: Screen.Receipts
        "finance/vouchers" -> id?.let { Screen.VoucherDetail(it) } ?: Screen.Vouchers
        "finance/areas" -> id?.let { Screen.AreaBoard(it) } ?: Screen.Areas
        "technical/plans" -> id?.let { Screen.PlanDetail(it) } ?: Screen.Plans
        "phone-messages" -> Screen.PhoneMessages
        "growth/layouts" -> id?.let { Screen.RegisterItem("stand_layouts", it) } ?: Screen.Register("stand_layouts")
        "growth/development-inspections" -> id?.let { Screen.RegisterItem("development_inspections", it) } ?: Screen.Register("development_inspections")
        "growth/available-stands" -> Screen.Register("available_stands")
        else -> null
    }
}


/** A shop or business found at a business centre: owner's account (found by ID or opened), the stand and its type of business –
 *  the type sets the licence fee and rates. The owner gets an SMS with the account number and property code. */
@Composable
fun RegisterBusinessScreen(ctx: Ctx, areaId: String?) {
    val areas by ctx.sdk.observe(Entities.TRADING_AREAS, zw.gov.chipingerdc.shared.model.TradingArea.serializer()).collectAsState(initial = emptyList())
    val types by ctx.sdk.observe(Entities.BUSINESS_TYPES, kotlinx.serialization.json.JsonObject.serializer()).collectAsState(initial = emptyList())
    var area by remember { mutableStateOf(areaId ?: "") }
    var stand by remember { mutableStateOf("") }
    var business by remember { mutableStateOf("") }
    var type by remember { mutableStateOf("") }
    var use by remember { mutableStateOf("COM") }
    var owner by remember { mutableStateOf("") }
    var ownerKind by remember { mutableStateOf("BUS") }
    var idNo by remember { mutableStateOf("") }
    var phone by remember { mutableStateOf("") }
    var gps by remember { mutableStateOf("") }
    AppScreen("Register a Business", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            SectionCard("Business") {
                ChoicePicker("Business centre", areas.filter { it.isActive }.sortedBy { it.name }.map { it.id to it.name }, area) { area = it }
                Field("Stand number", stand, { stand = it })
                Field("Trading name", business, { business = it })
                ChoicePicker("Type of business", listOf("" to "Not set") + types.filter { it.s("is_active") != "false" }.sortedBy { it.s("name") }
                    .map { it.s("id") to "${it.s("name")} – licence USD ${money(it.s("licence_fee"))}" }, type) { type = it }
                ChoicePicker("Use of the stand", listOf("COM" to "Commercial", "IND" to "Industrial", "INST" to "Institutional", "RES" to "Residential"), use) { use = it }
                Field("GPS position (latitude, longitude)", gps, { gps = it })
            }
            SectionCard("Owner") {
                Field("Owner / company name", owner, { owner = it })
                ChoicePicker("Owner is", listOf("BUS" to "A business / company", "IND" to "An individual", "INST" to "An institution / church"), ownerKind) { ownerKind = it }
                Field("National ID or company registration number", idNo, { idNo = it })
                Field("Phone", phone, { phone = it })
                Text("An existing council account with this ID is used; otherwise a new account is opened.", fontSize = 12.sp, color = CrdcColors.Muted)
            }
            PrimaryButton("Register", enabled = area.isNotBlank() && stand.isNotBlank() && owner.isNotBlank(), onClick = {
                val id = ctx.sdk.newId()
                val optimistic = buildJsonObject {
                    put("id", id); put("stand_number", stand.trim().uppercase()); put("area", area); put("business_name", business)
                    put("account_name", owner); put("land_use", use); put("is_active", true); put("updated_at", ctx.sdk.nowIso())
                }
                ctx.sdk.enqueue("business.register", "Register business: ${business.ifBlank { stand }}", Entities.PROPERTIES, id, optimistic) {
                    put("area", area); put("stand_number", stand); put("business_name", business); put("land_use", use)
                    put("owner_name", owner); put("account_type", ownerKind); put("id_number", idNo); put("phone", phone); put("gps", gps)
                    if (type.isNotBlank()) put("business_type", type)
                }
                ctx.back()
            })
        }
    }
}
