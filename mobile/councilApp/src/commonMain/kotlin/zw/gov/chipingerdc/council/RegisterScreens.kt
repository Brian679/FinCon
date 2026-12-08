package zw.gov.chipingerdc.council

import zw.gov.chipingerdc.shared.ui.ListSearch
import zw.gov.chipingerdc.shared.ui.matching
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.unit.sp
import kotlinx.serialization.json.buildJsonObject
import kotlinx.coroutines.launch
import zw.gov.chipingerdc.shared.ui.SecondaryButton
import kotlinx.serialization.json.put
import zw.gov.chipingerdc.shared.model.Asset
import zw.gov.chipingerdc.shared.model.AuditFinding
import zw.gov.chipingerdc.shared.model.BuildingPlan
import zw.gov.chipingerdc.shared.model.Choices
import zw.gov.chipingerdc.shared.model.CommunityActivity
import zw.gov.chipingerdc.shared.model.CouncilMeeting
import zw.gov.chipingerdc.shared.model.Entities
import zw.gov.chipingerdc.shared.model.IctTicket
import zw.gov.chipingerdc.shared.model.Incident
import zw.gov.chipingerdc.shared.model.Policy
import zw.gov.chipingerdc.shared.model.Project
import zw.gov.chipingerdc.shared.model.Resolution
import zw.gov.chipingerdc.shared.model.Risk
import zw.gov.chipingerdc.shared.model.StandApplication
import zw.gov.chipingerdc.shared.ui.ActionPanel
import zw.gov.chipingerdc.shared.ui.AppScreen
import zw.gov.chipingerdc.shared.ui.ChoicePicker
import zw.gov.chipingerdc.shared.ui.CrdcColors
import zw.gov.chipingerdc.shared.ui.Empty
import zw.gov.chipingerdc.shared.ui.Field
import zw.gov.chipingerdc.shared.ui.FieldSpec
import zw.gov.chipingerdc.shared.ui.InfoBox
import zw.gov.chipingerdc.shared.ui.KeyValue
import zw.gov.chipingerdc.shared.ui.ListScreen
import zw.gov.chipingerdc.shared.ui.PrimaryButton
import zw.gov.chipingerdc.shared.ui.Progress
import zw.gov.chipingerdc.shared.ui.RowCard
import zw.gov.chipingerdc.shared.ui.ScrollColumn
import zw.gov.chipingerdc.shared.ui.SectionCard
import zw.gov.chipingerdc.shared.ui.StatusChip
import zw.gov.chipingerdc.shared.ui.isPast
import zw.gov.chipingerdc.shared.ui.money
import zw.gov.chipingerdc.shared.ui.prettyDate

private fun isHeadOf(ctx: Ctx, dept: String) = ctx.me.isCeo || (ctx.me.isHead && ctx.me.department == dept)

// ------------------------------------------------------- social services
@Composable
fun StandDetailScreen(ctx: Ctx, id: String) {
    val st by ctx.sdk.observeOne(Entities.STANDS, id, StandApplication.serializer()).collectAsState(initial = null)
    val avail by ctx.sdk.observe(Entities.AVAILABLE_STANDS, zw.gov.chipingerdc.shared.model.AvailableStand.serializer()).collectAsState(initial = emptyList())
    val apps by ctx.sdk.observe(Entities.STANDS, StandApplication.serializer()).collectAsState(initial = emptyList())
    val uri = androidx.compose.ui.platform.LocalUriHandler.current
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    AppScreen("Stand Application", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        DeleteRow(ctx, Entities.STANDS, id)
        val s = st ?: return@AppScreen Empty("Record not found.")
        ScrollColumn {
            SectionCard("${s.reference} – ${s.applicantName}") {
                KeyValue("National ID", s.nationalId); KeyValue("Phone", s.phone); KeyValue("Stand type", s.standTypeLabel)
                KeyValue("Area", "${s.areaName.ifBlank { s.preferredLocation }} · Ward ${s.ward ?: "-"}")
                if (s.allocatedStand.isNotBlank()) KeyValue(if (s.status == "ALLOCATED") "Stand allocated" else "Stand reserved", s.allocatedStand)
                s.waitingPosition?.let { KeyValue("Waiting-list number", it.toString()) }
                s.fee?.let { KeyValue("Waiting-list fee", "USD ${money(it)}" + if (s.status == "FEE_DUE") " – not paid yet" else " – paid") }
                Row { StatusChip(s.statusLabel, s.status) }
            }
            if (s.letterNumber.isNotBlank()) SectionCard("Approval Letter ${s.letterNumber}") {
                s.approvedAt?.let { KeyValue("Approved", prettyDate(it)) }
                s.deposit?.let { KeyValue("Stand price", "USD ${money(it)}") }
                s.depositAmountPaid?.let { KeyValue("Paid", "USD ${money(it)}") }
                s.amountRequired?.let { KeyValue("Required before allocation", "USD ${money(it)} (${s.issuePercent ?: s.issueShare}%)") }
                if (s.status == "APPROVED") {
                    s.toGetStandNumber?.let { KeyValue("Still to pay before allocation", "USD ${money(it)}") }
                    s.payBy?.let { KeyValue("Pay by", prettyDate(it)) }
                    if (s.paymentOverdue) StatusChip("Payment overdue", "URGENT")
                }
                s.depositOutstanding?.takeIf { (it.toDoubleOrNull() ?: 0.0) > 0 }?.let { KeyValue("Balance on the stand", "USD ${money(it)}") }
                SecondaryButton("View Approval Letter", {
                    scope.launch {
                        runCatching { ctx.sdk.postJson("stands/${s.id}/letter-link/", buildJsonObject { }) }
                            .onSuccess { r -> (r["url"] as? kotlinx.serialization.json.JsonPrimitive)?.content?.let { uri.openUri(it) } }
                    }
                })
            }
            fun send(action: String, v: Map<String, String>) {
                ctx.sdk.markPending(Entities.STANDS, s.id, "Processing")
                ctx.sdk.enqueue("stand.action", "Stand ${s.reference}: $action", Entities.STANDS, s.id) {
                    put("stand", s.id); put("action", action); put("note", v["note"] ?: "")
                    listOf("price", "percent", "pay_days", "area", "allocated_stand").forEach { k -> v[k]?.takeIf { it.isNotBlank() }?.let { put(k, it) } }
                }
            }
            // places that can still be promised: stands available less applicants approved and still paying
            fun freeIn(area: String) = avail.count { it.status == "AVAILABLE" && it.standType == s.standType && it.area == area } -
                apps.count { it.status == "APPROVED" && it.allocatedStand.isBlank() && it.standType == s.standType && it.area == area }
            if (s.status in listOf("RECEIVED", "SHORTLISTED") && ctx.me.can("stands.manage")) {
                val buttons = buildList {
                    if (ctx.me.can("stands.allocate")) add("approve" to "Approve – send the approval letter")
                    if (s.status == "RECEIVED") add("shortlist" to "Shortlist")
                    add("reject" to "Reject")
                }
                val centres = avail.filter { it.status == "AVAILABLE" && it.standType == s.standType }.associate { it.area to it.areaName }
                    .map { (a, n) -> Triple(a, n, freeIn(a)) }.filter { it.third > 0 }.sortedBy { it.second }
                val fields = buildList {
                    val area = s.area
                    if (area == null) {
                        // the centre the applicant asked for comes first when it has stands
                        val wanted = centres.firstOrNull { (_, n, _) -> n.equals(s.preferredLocation.trim(), ignoreCase = true) }?.first ?: ""
                        add(FieldSpec("area", "Business centre", "choice", centres.map { (a, n, c) -> a to "$n – $c free" }, initial = wanted))
                    }
                    add(FieldSpec("price", "Price (USD)", "number"))
                    add(FieldSpec("percent", "Percentage to pay before allocation", "number", initial = "${s.issueShare}"))
                    add(FieldSpec("pay_days", "Days to pay", "number", initial = "30"))
                    add(FieldSpec("note", "Note", "multiline"))
                }
                s.area?.let { a -> InfoBox("${s.standTypeLabel} stands available in ${s.areaName}: ${maxOf(freeIn(a), 0)}") }
                if (s.area == null && centres.isEmpty())
                    zw.gov.chipingerdc.shared.ui.Message("No ${s.standTypeLabel.lowercase()} stands are available in any business centre. Add stands under Stands available before approving.", zw.gov.chipingerdc.shared.ui.MessageKind.WARNING)
                ActionPanel("Process Application", fields, buttons) { action, v -> send(action, v) }
            }
            if (s.status == "APPROVED" && ctx.me.can("stands.manage")) {
                val paid = (s.toGetStandNumber?.toDoubleOrNull() ?: 1.0) <= 0.0
                if (paid && ctx.me.can("stands.allocate")) {
                    val free = avail.filter { it.status == "AVAILABLE" && it.standType == s.standType && (s.area == null || it.area == s.area) }
                    InfoBox("Paid. Choose a stand to allocate.")
                    ActionPanel("Allocate a Stand", listOf(FieldSpec("allocated_stand", "Stand", "choice", free.map { it.standNumber to "${it.standNumber} – ${it.areaName}" })),
                        listOf("issue" to "Allocate this Stand")) { action, v -> send(action, v) }
                } else {
                    val buttons = buildList {
                        add("extend" to "Give More Time")
                        if (s.paymentOverdue && (s.depositAmountPaid?.toDoubleOrNull() ?: 0.0) == 0.0) add("lapse" to "Approval Lapsed – Release the Place")
                    }
                    ActionPanel("Waiting for Payment", listOf(FieldSpec("pay_days", "More days to pay", "number", initial = "30"), FieldSpec("note", "Note", "multiline")),
                        buttons) { action, v -> send(action, v) }
                }
            }
        }
    }
}

@Composable
fun IncidentsScreen(ctx: Ctx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val list by ctx.sdk.observe(Entities.INCIDENTS, Incident.serializer()).collectAsState(initial = emptyList())
    AppScreen("Incidents & disasters", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        if (ctx.me.can("incidents.manage")) zw.gov.chipingerdc.shared.ui.TopAction { PrimaryButton("+ Report incident", onClick = { ctx.go(Screen.NewIncident) }) }
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (list.isEmpty()) item { Empty("No incidents.") }
            items(list.matching(listQuery), key = { it.id }) { i ->
                RowCard(i.title, "${i.reference} · ${i.incidentTypeLabel} · ${withWard(i.location, i.ward)}\n${prettyDate(i.occurredAt)} · ${i.householdsAffected} households",
                    null, i.statusLabel, if (i.status == "CLOSED") "CLOSED" else "URGENT", i.localNote, actions = rowActions(ctx, Screen.IncidentDetail(i.id))) { ctx.go(Screen.IncidentDetail(i.id)) }
            }
        }
    }
}

@Composable
fun NewIncidentScreen(ctx: Ctx) {
    var type by remember { mutableStateOf("FIRE") }
    var title by remember { mutableStateOf("") }
    var location by remember { mutableStateOf("") }
    var ward by remember { mutableStateOf("") }
    var description by remember { mutableStateOf("") }
    var households by remember { mutableStateOf("0") }
    var injured by remember { mutableStateOf("0") }
    var deaths by remember { mutableStateOf("0") }
    var livestock by remember { mutableStateOf("0") }
    var crops by remember { mutableStateOf("0") }
    AppScreen("Report incident", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            ChoicePicker("Type", Choices.incidentTypes, type) { type = it }
            Field("Title", title, { title = it }); Field("Location / village", location, { location = it }); Field("Ward", ward, { ward = it }, number = true)
            Field("What happened", description, { description = it }, singleLine = false, minLines = 3)
            Field("Households affected", households, { households = it }, number = true); Field("People injured", injured, { injured = it }, number = true)
            Field("Deaths", deaths, { deaths = it }, number = true); Field("Livestock lost", livestock, { livestock = it }, number = true)
            Field("Crops destroyed (ha)", crops, { crops = it }, number = true)
            PrimaryButton("Report", enabled = title.isNotBlank() && location.isNotBlank(), onClick = {
                val id = ctx.sdk.newId(); val now = ctx.sdk.nowIso()
                val opt = buildJsonObject {
                    put("id", id); put("reference", "(pending)"); put("title", title); put("incident_type", type); put("location", location)
                    put("occurred_at", now); put("status", "REPORTED"); put("status_label", "Processing"); put("updated_at", now)
                    put("households_affected", households.toIntOrNull() ?: 0); put("local_note", "Processing")
                }
                ctx.sdk.enqueue("incident.create", "Incident: $title", Entities.INCIDENTS, id, opt) {
                    put("id", id); put("incident_type", type); put("title", title); put("location", location); ward.toIntOrNull()?.let { put("ward", it) }
                    put("description", description.ifBlank { title }); put("households_affected", households.toIntOrNull() ?: 0)
                    put("people_injured", injured.toIntOrNull() ?: 0); put("deaths", deaths.toIntOrNull() ?: 0)
                    put("livestock_lost", livestock.toIntOrNull() ?: 0); put("crops_hectares", crops.ifBlank { "0" }); put("captured_at", now)
                }
                ctx.back()
            })
        }
    }
}

@Composable
fun IncidentDetailScreen(ctx: Ctx, id: String) {
    val inc by ctx.sdk.observeOne(Entities.INCIDENTS, id, Incident.serializer()).collectAsState(initial = null)
    AppScreen("Incident", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        DeleteRow(ctx, Entities.INCIDENTS, id)
        val i = inc ?: return@AppScreen Empty("Record not found.")
        ScrollColumn {
            SectionCard("${i.reference} – ${i.title}") {
                KeyValue("Type", i.incidentTypeLabel); KeyValue("Where", withWard(i.location, i.ward)); KeyValue("When", prettyDate(i.occurredAt))
                KeyValue("Households", i.householdsAffected.toString()); KeyValue("Injured / deaths", "${i.peopleInjured} / ${i.deaths}")
                KeyValue("Livestock / crops", "${i.livestockLost} / ${i.cropsHectares} ha"); KeyValue("Lead officer", i.leadOfficerName)
                Text(i.description); KeyValue("Response log", i.response)
                Row { StatusChip(i.statusLabel, i.status) }
                i.localNote?.let { InfoBox(it) }
            }
            if (i.status != "CLOSED" && ctx.me.can("incidents.manage")) {
                val statuses = Choices.incidentStatuses.filter { it.first != "CLOSED" || isHeadOf(ctx, "SOCIAL") }
                ActionPanel("Response update", listOf(FieldSpec("response", "Action taken / relief given", "multiline"),
                    FieldSpec("households_affected", "Households affected", "number", initial = i.householdsAffected.toString()),
                    FieldSpec("status", "Status", "choice", statuses, i.status)), listOf("update" to "Save update")) { _, v ->
                    ctx.sdk.markPending(Entities.INCIDENTS, i.id, "Processing")
                    ctx.sdk.enqueue("incident.update", "Incident ${i.reference} update", Entities.INCIDENTS, i.id) {
                        put("incident", i.id); put("response", v["response"] ?: ""); put("status", v["status"] ?: "")
                        v["households_affected"]?.toIntOrNull()?.let { put("households_affected", it) }
                    }
                }
            }
        }
    }
}

@Composable
fun ActivitiesScreen(ctx: Ctx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val list by ctx.sdk.observe(Entities.ACTIVITIES, CommunityActivity.serializer()).collectAsState(initial = emptyList())
    AppScreen("Community programmes & campaigns", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        if (ctx.me.can("activities.manage")) zw.gov.chipingerdc.shared.ui.TopAction { PrimaryButton("+ Plan / record an activity", onClick = { ctx.go(Screen.NewActivity) }) }
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (list.isEmpty()) item { Empty("No activities.") }
            items(list.sortedByDescending { it.date }.matching(listQuery), key = { it.id }) { a ->
                RowCard(a.title, "${a.reference} · ${a.activityTypeLabel}\n${prettyDate(a.date)} ${a.ward?.let { "· ward $it " } ?: ""}· ${a.participants} people · ${a.officerName}",
                    null, a.statusLabel, a.status, a.localNote, actions = rowActions(ctx, Screen.ActivityDetail(a.id))) { ctx.go(Screen.ActivityDetail(a.id)) }
            }
        }
    }
}

@Composable
fun NewActivityScreen(ctx: Ctx) {
    var type by remember { mutableStateOf("HYGIENE") }
    var title by remember { mutableStateOf("") }
    var venue by remember { mutableStateOf("") }
    var ward by remember { mutableStateOf("") }
    var date by remember { mutableStateOf(ctx.sdk.nowIso().take(10)) }
    var participants by remember { mutableStateOf("") }
    var report by remember { mutableStateOf("") }
    AppScreen("Community activity", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            ChoicePicker("Type", Choices.activityTypes, type) { type = it }
            Field("Title", title, { title = it }); Field("Venue", venue, { venue = it }); Field("Ward", ward, { ward = it }, number = true)
            Field("Date (YYYY-MM-DD)", date, { date = it })
            Field("Participants", participants, { participants = it }, number = true)
            Field("Report (outcome, issues raised)", report, { report = it }, singleLine = false, minLines = 3)
            PrimaryButton("Save", enabled = title.isNotBlank() && date.length == 10, onClick = {
                val id = ctx.sdk.newId()
                val opt = buildJsonObject {
                    put("id", id); put("reference", "(pending)"); put("title", title); put("activity_type", type); put("date", date)
                    put("department", ctx.me.department); put("status", if (report.isBlank()) "PLANNED" else "DONE"); put("status_label", "Processing")
                    put("officer_id", ctx.me.id); put("officer_name", ctx.me.fullName); put("updated_at", ctx.sdk.nowIso())
                }
                ctx.sdk.enqueue("activity.create", "Activity: $title", Entities.ACTIVITIES, id, opt) {
                    put("id", id); put("activity_type", type); put("title", title); put("venue", venue); ward.toIntOrNull()?.let { put("ward", it) }
                    put("date", date); put("department", ctx.me.department)
                    if (report.isNotBlank()) { put("report", report); put("participants", participants.toIntOrNull() ?: 0) }
                }
                ctx.back()
            })
        }
    }
}

@Composable
fun ActivityDetailScreen(ctx: Ctx, id: String) {
    val act by ctx.sdk.observeOne(Entities.ACTIVITIES, id, CommunityActivity.serializer()).collectAsState(initial = null)
    AppScreen("Activity", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        DeleteRow(ctx, Entities.ACTIVITIES, id)
        val a = act ?: return@AppScreen Empty("Record not found.")
        ScrollColumn {
            SectionCard("${a.reference} – ${a.title}") {
                KeyValue("Type", a.activityTypeLabel); KeyValue("Department", a.departmentLabel); KeyValue("Date", prettyDate(a.date))
                KeyValue("Venue", withWard(a.venue, a.ward)); KeyValue("Participants", a.participants.toString()); KeyValue("Officer", a.officerName)
                KeyValue("Report", a.report); Row { StatusChip(a.statusLabel, a.status) }
                a.localNote?.let { InfoBox(it) }
            }
            if (a.localNote == null && a.status in listOf("PLANNED", "DONE") && ctx.me.can("activities.manage") && a.officerId == ctx.me.id) {
                ActionPanel("Submit activity report (stage 1: officer)", listOf(FieldSpec("participants", "Participants", "number", initial = a.participants.toString()),
                    FieldSpec("report", "Report", "multiline", initial = a.report)), listOf("report" to "Submit to Head of Department")) { _, v ->
                    ctx.sdk.markPending(Entities.ACTIVITIES, a.id, "Processing")
                    ctx.sdk.enqueue("activity.report", "Activity report ${a.reference}", Entities.ACTIVITIES, a.id) {
                        put("activity", a.id); put("report", v["report"] ?: ""); put("participants", v["participants"]?.toIntOrNull() ?: 0)
                    }
                }
            }
            if (a.localNote == null && a.status == "DONE" && isHeadOf(ctx, a.department) && a.officerId != ctx.me.id) {
                ActionPanel("Verification (stage 2: Head of Department)", listOf(FieldSpec("note", "Comment")),
                    listOf("verify" to "Verify report", "return" to "Return to officer")) { action, v ->
                    ctx.sdk.markPending(Entities.ACTIVITIES, a.id, "Processing")
                    ctx.sdk.enqueue("activity.verify", "Verify ${a.reference}", Entities.ACTIVITIES, a.id) {
                        put("activity", a.id); put("approve", action == "verify"); put("note", v["note"] ?: "")
                    }
                }
            }
        }
    }
}

// ---------------------------------------------------- technical services
@Composable
fun ProjectDetailScreen(ctx: Ctx, id: String) {
    val pr by ctx.sdk.observeOne(Entities.PROJECTS, id, Project.serializer()).collectAsState(initial = null)
    AppScreen("Project", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        DeleteRow(ctx, Entities.PROJECTS, id)
        val p = pr ?: return@AppScreen Empty("Record not found.")
        ScrollColumn {
            SectionCard("${p.code} – ${p.name}") {
                KeyValue("Category", p.categoryLabel); KeyValue("Where", withWard(p.location, p.ward))
                KeyValue("Budget", "USD ${money(p.budget)} · ${p.funder.ifBlank { "Council" }}"); KeyValue("Dates", "${prettyDate(p.startDate)} – ${prettyDate(p.endDate)}")
                Progress(p.progress); Text("${p.progress}% complete · ${p.statusLabel}", fontSize = 12.sp)
            }
            if (ctx.me.can("projects.manage")) {
                ActionPanel("Site progress update", listOf(FieldSpec("progress", "Progress %", "number", initial = p.progress.toString()),
                    FieldSpec("status", "Status", "choice", Choices.projectStatuses, p.status), FieldSpec("note", "Site report", "multiline")),
                    listOf("update" to "Save")) { _, v ->
                    ctx.sdk.enqueue("project.update", "Project ${p.code} progress", Entities.PROJECTS, p.id) {
                        put("project", p.id); v["progress"]?.toIntOrNull()?.let { put("progress", it) }; put("status", v["status"] ?: ""); put("note", v["note"] ?: "")
                    }
                }
            }
        }
    }
}

@Composable
fun PlansScreen(ctx: Ctx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val list by ctx.sdk.observe(Entities.BUILDING_PLANS, BuildingPlan.serializer()).collectAsState(initial = emptyList())
    AppScreen("Building plans", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (list.isEmpty()) item { Empty("No building plans.") }
            items(list.matching(listQuery), key = { it.id }) { p ->
                val late = isPast(p.dueAt) && p.status in listOf("SUBMITTED", "REVIEW", "RECOMMEND")
                RowCard("${p.applicantName} – stand ${p.standNumber}", "${p.reference} · ${p.developmentTypeLabel} · ${p.location}\nDecision due ${prettyDate(p.dueAt)}" +
                    if (late) " – PAST CHARTER DEADLINE" else "", null, p.statusLabel, if (late) "URGENT" else p.status, p.localNote, actions = rowActions(ctx, Screen.PlanDetail(p.id))) { ctx.go(Screen.PlanDetail(p.id)) }
            }
        }
    }
}

@Composable
fun PlanDetailScreen(ctx: Ctx, id: String) {
    val pl by ctx.sdk.observeOne(Entities.BUILDING_PLANS, id, BuildingPlan.serializer()).collectAsState(initial = null)
    AppScreen("Building plan", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        DeleteRow(ctx, Entities.BUILDING_PLANS, id)
        val p = pl ?: return@AppScreen Empty("Record not found.")
        ScrollColumn {
            SectionCard("${p.reference} – ${p.applicantName}") {
                KeyValue("Stand", "${p.standNumber}, ${p.location}"); KeyValue("Development", p.developmentTypeLabel); KeyValue("Floor area", "${p.floorArea} m²")
                KeyValue("Description", p.description); KeyValue("Fee", "USD ${money(p.fee)}" + (p.billStatus?.takeIf { it.isNotBlank() }?.let { " · $it" } ?: ""))
                KeyValue("Charter deadline", prettyDate(p.dueAt)); KeyValue("Review notes", p.reviewNotes); KeyValue("Decision", p.decisionNotes)
                KeyValue("Plan file", p.drawingName.ifBlank { "Not uploaded yet" })
                KeyValue("Inspections", p.inspectionLog); Row { StatusChip(p.statusLabel, p.status) }
                p.localNote?.let { InfoBox(it) }
            }
            if (p.localNote == null) {
                val me = ctx.me
                val (title, buttons) = when {
                    p.status in listOf("SUBMITTED", "REVIEW") && me.can("plans.review") ->
                        "Technical review (stage 1)" to listOf("recommend" to "Recommend for approval", "return" to "Return for corrections")
                    p.status == "RECOMMEND" && me.can("plans.approve") && p.reviewedById != me.id ->
                        "District Engineer decision (stage 2)" to listOf("approve" to "Approve plan", "reject" to "Reject")
                    p.status in listOf("APPROVED", "BUILDING") && me.can("plans.review") ->
                        "Site inspection (stage 3)" to listOf("inspect" to "Record inspection", "complete" to "Issue completion certificate")
                    else -> null to emptyList()
                }
                if (title != null) ActionPanel(title, listOf(FieldSpec("note", "Notes / findings", "multiline")), buttons) { action, v ->
                    ctx.sdk.markPending(Entities.BUILDING_PLANS, p.id, "Processing")
                    ctx.sdk.enqueue("plan.action", "Plan ${p.reference}: $action", Entities.BUILDING_PLANS, p.id) {
                        put("plan", p.id); put("action", action); put("note", v["note"] ?: "")
                    }
                }
            }
        }
    }
}

@Composable
fun AssetsScreen(ctx: Ctx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val list by ctx.sdk.observe(Entities.ASSETS, Asset.serializer()).collectAsState(initial = emptyList())
    var onlyFaulty by remember { mutableStateOf(false) }
    val shown = if (onlyFaulty) list.filter { it.condition in listOf("POOR", "BROKEN") } else list
    AppScreen("Assets & infrastructure", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ChoicePicker("Show", listOf("ALL" to "All assets", "FAULTY" to "Needing repair"), if (onlyFaulty) "FAULTY" else "ALL") { onlyFaulty = it == "FAULTY" }
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (shown.isEmpty()) item { Empty("No assets.") }
            items(shown.matching(listQuery), key = { it.id }) { a ->
                RowCard(a.name, "${a.assetNumber} · ${a.categoryLabel} · ${a.location} · ${a.departmentLabel}", null, a.conditionLabel,
                    when (a.condition) { "BROKEN" -> "URGENT"; "POOR" -> "PENDING"; else -> "VALID" }, a.localNote, actions = rowActions(ctx, Screen.AssetDetail(a.id))) { ctx.go(Screen.AssetDetail(a.id)) }
            }
        }
    }
}

@Composable
fun AssetDetailScreen(ctx: Ctx, id: String) {
    val asset by ctx.sdk.observeOne(Entities.ASSETS, id, Asset.serializer()).collectAsState(initial = null)
    AppScreen("Asset", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        DeleteRow(ctx, Entities.ASSETS, id)
        val a = asset ?: return@AppScreen Empty("Record not found.")
        ScrollColumn {
            SectionCard("${a.assetNumber} – ${a.name}") {
                KeyValue("Category", a.categoryLabel); KeyValue("Department", a.departmentLabel); KeyValue("Serial / reg.", a.serialNumber)
                KeyValue("Location", withWard(a.location, a.ward)); KeyValue("Cost / book value", "USD ${money(a.cost)} / USD ${money(a.bookValue)}")
                KeyValue("Custodian", a.custodianName); a.nextServiceDue?.let { KeyValue("Next service", prettyDate(it) + if (dueWithin(it, -1)) " – OVERDUE" else "") }
                KeyValue("Status", a.statusLabel); Row { StatusChip(a.conditionLabel, if (a.condition == "BROKEN") "URGENT" else a.condition) }
                a.localNote?.let { InfoBox(it) }
            }
            SectionCard("Maintenance & condition history") {
                if (a.history.isEmpty()) Text("No history.", color = CrdcColors.Muted)
                a.history.forEach { KeyValue("${prettyDate(it.date)} · ${it.condition}", "${it.workDone} (USD ${money(it.cost)})") }
            }
            if (ctx.me.can("assets.manage", "assets.condition")) {
                ActionPanel("Field condition report / repair", listOf(FieldSpec("condition", "Condition now", "choice", Choices.assetConditions, a.condition),
                    FieldSpec("note", "Observation / work done", "multiline"), FieldSpec("cost", "Repair cost (USD)", "number")), listOf("save" to "Save")) { _, v ->
                    ctx.sdk.markPending(Entities.ASSETS, a.id, "Processing")
                    ctx.sdk.enqueue("asset.condition", "Asset ${a.assetNumber} condition", Entities.ASSETS, a.id) {
                        put("asset", a.id); put("condition", v["condition"] ?: a.condition); put("note", v["note"] ?: ""); put("cost", v["cost"]?.ifBlank { "0" } ?: "0")
                    }
                }
            }
        }
    }
}

// ------------------------------------------------------------ internal audit
@Composable
fun FindingDetailScreen(ctx: Ctx, id: String) {
    val fd by ctx.sdk.observeOne(Entities.AUDIT_FINDINGS, id, AuditFinding.serializer()).collectAsState(initial = null)
    AppScreen("Audit finding", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        DeleteRow(ctx, Entities.AUDIT_FINDINGS, id)
        val f = fd ?: return@AppScreen Empty("Record not found.")
        ScrollColumn {
            SectionCard("${f.reference} – ${f.title}") {
                KeyValue("Audit type", f.auditTypeLabel); KeyValue("Department", f.departmentLabel); KeyValue("Risk", f.riskRatingLabel)
                KeyValue("Finding", f.finding); KeyValue("Recommendation", f.recommendation); KeyValue("Management response", f.managementResponse)
                KeyValue("Target date", prettyDate(f.implementationDate)); Row { StatusChip(f.statusLabel, f.status) }
            }
            if (f.status == "OPEN" && ctx.me.can("audit.respond") && (ctx.me.department == f.department || ctx.me.isCeo)) {
                ActionPanel("Management response (Head of Department)", listOf(FieldSpec("response", "Agreed action", "multiline"),
                    FieldSpec("date", "Implementation date (YYYY-MM-DD)")), listOf("respond" to "Submit response")) { _, v ->
                    ctx.sdk.enqueue("finding.respond", "Response to ${f.reference}", Entities.AUDIT_FINDINGS, f.id) {
                        put("finding", f.id); put("response", v["response"] ?: ""); v["date"]?.takeIf { it.length == 10 }?.let { put("date", it) }
                    }
                }
            }
        }
    }
}

@Composable
fun RisksScreen(ctx: Ctx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val list by ctx.sdk.observe(Entities.RISKS, Risk.serializer()).collectAsState(initial = emptyList())
    AppScreen("Risk register", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (list.isEmpty()) item { Empty("No risks recorded.") }
            items(list.sortedByDescending { it.score }.matching(listQuery), key = { it.id }) { r ->
                SectionCard("${r.reference} – ${r.title}") {
                    Text("${r.departmentLabel} · ${r.categoryLabel} · owner ${r.ownerName}", fontSize = 12.sp, color = CrdcColors.Muted)
                    Row { StatusChip("${r.rating} (${r.likelihood}×${r.impact}=${r.score})", if (r.rating in listOf("HIGH", "CRITICAL")) "URGENT" else "PENDING") }
                    KeyValue("Risk", r.description); KeyValue("Controls", r.existingControls); KeyValue("Mitigation", r.mitigation)
                    KeyValue("Review", prettyDate(r.reviewDate)); KeyValue("Status", r.statusLabel)
                }
            }
        }
    }
}

// ----------------------------------------------------------- administration
@Composable
fun MeetingsScreen(ctx: Ctx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val list by ctx.sdk.observe(Entities.MEETINGS, CouncilMeeting.serializer()).collectAsState(initial = emptyList())
    AppScreen("Council meetings", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        zw.gov.chipingerdc.shared.ui.TopAction { PrimaryButton("Resolutions tracker", color = CrdcColors.Blue, onClick = { ctx.go(Screen.Resolutions) }) }
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (list.isEmpty()) item { Empty("No meetings.") }
            items(list.sortedByDescending { it.date }.matching(listQuery), key = { it.id }) { m ->
                RowCard(m.title, "${m.reference} · ${m.meetingTypeLabel}\n${prettyDate(m.date)} · ${m.venue}", null, m.statusLabel, m.status, actions = rowActions(ctx, Screen.MeetingDetail(m.id))) { ctx.go(Screen.MeetingDetail(m.id)) }
            }
        }
    }
}

@Composable
fun MeetingDetailScreen(ctx: Ctx, id: String) {
    val m by ctx.sdk.observeOne(Entities.MEETINGS, id, CouncilMeeting.serializer()).collectAsState(initial = null)
    val res by ctx.sdk.observe(Entities.RESOLUTIONS, Resolution.serializer()).collectAsState(initial = emptyList())
    AppScreen("Meeting", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        DeleteRow(ctx, Entities.MEETINGS, id)
        val mt = m ?: return@AppScreen Empty("Record not found.")
        ScrollColumn {
            SectionCard(mt.title) {
                KeyValue("Type", mt.meetingTypeLabel); KeyValue("Date", prettyDate(mt.date)); KeyValue("Venue", mt.venue); KeyValue("Status", mt.statusLabel)
                KeyValue("Agenda", mt.agenda); KeyValue("Minutes", mt.minutes)
            }
            SectionCard("Resolutions") {
                res.filter { it.meeting == mt.id }.forEach { r -> RowCard(r.number, r.text, null, r.statusLabel, r.status, actions = rowActions(ctx, Screen.ResolutionDetail(r.id))) { ctx.go(Screen.ResolutionDetail(r.id)) } }
            }
        }
    }
}

@Composable
fun ResolutionsScreen(ctx: Ctx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val list by ctx.sdk.observe(Entities.RESOLUTIONS, Resolution.serializer()).collectAsState(initial = emptyList())
    AppScreen("Council resolutions", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (list.isEmpty()) item { Empty("No resolutions.") }
            items(list.matching(listQuery), key = { it.id }) { r ->
                val late = r.dueDate != null && r.status !in listOf("DONE", "RESCINDED") && isPast(r.dueDate + "T23:59:59Z")
                RowCard(r.text.take(80), "${r.number} · ${r.departmentLabel} · ${r.responsibleName}\nDue ${prettyDate(r.dueDate)}${if (late) " – OVERDUE" else ""}",
                    null, r.statusLabel, if (late) "URGENT" else r.status, r.localNote, actions = rowActions(ctx, Screen.ResolutionDetail(r.id))) { ctx.go(Screen.ResolutionDetail(r.id)) }
            }
        }
    }
}

@Composable
fun ResolutionDetailScreen(ctx: Ctx, id: String) {
    val rs by ctx.sdk.observeOne(Entities.RESOLUTIONS, id, Resolution.serializer()).collectAsState(initial = null)
    AppScreen("Resolution", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        DeleteRow(ctx, Entities.RESOLUTIONS, id)
        val r = rs ?: return@AppScreen Empty("Record not found.")
        ScrollColumn {
            SectionCard(r.number) {
                Text(r.text); KeyValue("Meeting", r.meetingTitle); KeyValue("Department", r.departmentLabel); KeyValue("Responsible", r.responsibleName)
                KeyValue("Due", prettyDate(r.dueDate)); KeyValue("Progress", r.progressNote); Row { StatusChip(r.statusLabel, r.status) }
                r.localNote?.let { InfoBox(it) }
            }
            if (r.localNote == null && (r.responsibleId == ctx.me.id || ctx.me.can("meetings.manage") || isHeadOf(ctx, r.department))) {
                ActionPanel("Report implementation", listOf(FieldSpec("status", "Status", "choice", Choices.resolutionStatuses, r.status),
                    FieldSpec("note", "Progress note", "multiline")), listOf("save" to "Save")) { _, v ->
                    ctx.sdk.markPending(Entities.RESOLUTIONS, r.id, "Processing")
                    ctx.sdk.enqueue("resolution.update", "Resolution ${r.number}", Entities.RESOLUTIONS, r.id) {
                        put("resolution", r.id); put("status", v["status"] ?: r.status); put("note", v["note"] ?: "")
                    }
                }
            }
        }
    }
}

@Composable
fun TicketsScreen(ctx: Ctx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val list by ctx.sdk.observe(Entities.ICT_TICKETS, IctTicket.serializer()).collectAsState(initial = emptyList())
    AppScreen("ICT helpdesk", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        zw.gov.chipingerdc.shared.ui.TopAction { PrimaryButton("+ Raise a ticket", onClick = { ctx.go(Screen.NewTicket) }) }
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (list.isEmpty()) item { Empty("No tickets.") }
            items(list.matching(listQuery), key = { it.id }) { t ->
                RowCard(t.subject, "${t.reference} · ${t.categoryLabel} · ${t.raisedByName}", t.priorityLabel, t.statusLabel, t.status, t.localNote, actions = rowActions(ctx, Screen.TicketDetail(t.id))) { ctx.go(Screen.TicketDetail(t.id)) }
            }
        }
    }
}

@Composable
fun NewTicketScreen(ctx: Ctx) {
    var category by remember { mutableStateOf("HW") }
    var subject by remember { mutableStateOf("") }
    var description by remember { mutableStateOf("") }
    var priority by remember { mutableStateOf("NORMAL") }
    AppScreen("Raise ICT ticket", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            ChoicePicker("Category", Choices.ictCategories, category) { category = it }
            Field("Subject", subject, { subject = it }); Field("Describe the problem", description, { description = it }, singleLine = false, minLines = 3)
            ChoicePicker("Priority", Choices.priorities, priority) { priority = it }
            PrimaryButton("Raise ticket", enabled = subject.isNotBlank() && description.isNotBlank(), onClick = {
                val id = ctx.sdk.newId()
                val opt = buildJsonObject {
                    put("id", id); put("reference", "(pending)"); put("subject", subject); put("raised_by_id", ctx.me.id); put("raised_by_name", ctx.me.fullName)
                    put("status", "OPEN"); put("status_label", "Processing"); put("updated_at", ctx.sdk.nowIso())
                }
                ctx.sdk.enqueue("ict.create", "ICT: $subject", Entities.ICT_TICKETS, id, opt) {
                    put("id", id); put("category", category); put("subject", subject); put("description", description); put("priority", priority)
                }
                ctx.back()
            })
        }
    }
}

@Composable
fun TicketDetailScreen(ctx: Ctx, id: String) {
    val tk by ctx.sdk.observeOne(Entities.ICT_TICKETS, id, IctTicket.serializer()).collectAsState(initial = null)
    AppScreen("ICT ticket", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        DeleteRow(ctx, Entities.ICT_TICKETS, id)
        val t = tk ?: return@AppScreen Empty("Record not found.")
        ScrollColumn {
            SectionCard("${t.reference} – ${t.subject}") {
                KeyValue("Raised by", t.raisedByName); KeyValue("Category", t.categoryLabel); KeyValue("Priority", t.priorityLabel)
                Text(t.description); KeyValue("Resolution", t.resolution); Row { StatusChip(t.statusLabel, t.status) }
                t.localNote?.let { InfoBox(it) }
            }
            if (t.localNote == null) {
                val buttons = buildList {
                    if (ctx.me.can("ict.manage") && t.status in listOf("OPEN", "IN_PROGRESS")) { add("take" to "Take ticket"); add("resolve" to "Resolved") }
                    if (t.status == "RESOLVED" && (t.raisedById == ctx.me.id || ctx.me.can("ict.manage"))) add("close" to "Confirm fixed – close")
                }
                if (buttons.isNotEmpty()) ActionPanel("Action", listOf(FieldSpec("note", "Notes", "multiline")), buttons) { action, v ->
                    ctx.sdk.markPending(Entities.ICT_TICKETS, t.id, "Processing")
                    ctx.sdk.enqueue("ict.action", "Ticket ${t.reference}: $action", Entities.ICT_TICKETS, t.id) {
                        put("ticket", t.id); put("action", action); put("note", v["note"] ?: "")
                    }
                }
            }
        }
    }
}

@Composable
fun PoliciesScreen(ctx: Ctx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val list by ctx.sdk.observe(Entities.POLICIES, Policy.serializer()).collectAsState(initial = emptyList())
    AppScreen("Policies & by-laws", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (list.isEmpty()) item { Empty("No policies.") }
            items(list.matching(listQuery), key = { it.id }) { p ->
                SectionCard("${p.title} v${p.version}") {
                    Text("${p.kindLabel} · ${p.departmentLabel}", fontSize = 12.sp, color = CrdcColors.Muted)
                    Text(p.summary); KeyValue("Adopted", prettyDate(p.adoptedOn)); KeyValue("Review by", prettyDate(p.reviewDate) + if (dueWithin(p.reviewDate ?: "", -1)) " – REVIEW OVERDUE" else "")
                    Row { StatusChip(p.statusLabel, if (p.status == "ADOPTED") "ACTIVE" else "PENDING") }
                }
            }
        }
    }
}


/** "Mt Selinda · ward 6", or just the place when no ward is recorded. */
internal fun withWard(place: String, ward: Any?): String =
    if (ward == null || ward.toString().isBlank()) place else "$place · ward $ward"
