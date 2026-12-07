package zw.gov.chipingerdc.council

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import zw.gov.chipingerdc.shared.ui.prettyDate
import zw.gov.chipingerdc.shared.ui.Field
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.datetime.Clock
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toLocalDateTime
import zw.gov.chipingerdc.shared.model.Complaint
import zw.gov.chipingerdc.shared.model.Entities
import zw.gov.chipingerdc.shared.model.StandApplication
import zw.gov.chipingerdc.shared.model.FundsRequest
import zw.gov.chipingerdc.shared.model.Memo
import zw.gov.chipingerdc.shared.model.Receipt
import zw.gov.chipingerdc.shared.model.ServiceRequest
import zw.gov.chipingerdc.shared.model.Task
import zw.gov.chipingerdc.shared.ui.AppScreen
import zw.gov.chipingerdc.shared.ui.CrdcColors
import zw.gov.chipingerdc.shared.ui.Empty
import zw.gov.chipingerdc.shared.ui.IndexModule
import zw.gov.chipingerdc.shared.ui.IndexRow
import zw.gov.chipingerdc.shared.ui.Kpi
import zw.gov.chipingerdc.shared.ui.LocalSiteName
import zw.gov.chipingerdc.shared.ui.RowCard
import zw.gov.chipingerdc.shared.ui.ScrollColumn
import zw.gov.chipingerdc.shared.ui.SectionCard
import zw.gov.chipingerdc.shared.ui.PrimaryButton
import zw.gov.chipingerdc.shared.ui.isPast
import zw.gov.chipingerdc.shared.ui.money
import zw.gov.chipingerdc.shared.ui.moneyTotals

/** Lets tooling (e.g. the screenshot harness) read the menu as shown to the signed-in user. Unused in the app. */
var menuListener: ((List<Pair<String, List<Pair<String, Screen>>>>) -> Unit)? = null

private val SMALL_WORDS = setOf("and", "of", "for", "to", "by", "the", "in", "on", "vs", "a", "at", "per")

/** Menu labels in one style (Title Case), keeping acronyms such as ICT, PAYE and CAMPFIRE as they are. */
private fun menuCase(label: String): String = label.split(" ").mapIndexed { i, w ->
    if (i > 0 && w.lowercase() in SMALL_WORDS) w.lowercase()
    else w.split("-").joinToString("-") { part ->
        val at = part.indexOfFirst { it.isLetter() }
        if (at < 0) part else part.substring(0, at) + part[at].uppercaseChar() + part.substring(at + 1)
    }
}.joinToString(" ")

private data class Tile(val label: String, val screen: Screen, val badge: Int = 0, val add: Screen? = null)

/**
 * The menu: the person's own department (its daily work and its registers in one list),
 * customer care when the person handles complaints, and governance. Personal things –
 * profile, leave, payslips, notifications – are under the profile icon, not here.
 * The CEO and Internal Audit get one section per department.
 */
@Composable
fun CouncilMenu(ctx: Ctx) {
    val me = ctx.me
    val sdk = ctx.sdk
    val tasks by sdk.observe(Entities.TASKS, Task.serializer()).collectAsState(initial = emptyList())
    val complaints by sdk.observe(Entities.COMPLAINTS, Complaint.serializer()).collectAsState(initial = emptyList())
    val requests by sdk.observe(Entities.SERVICE_REQUESTS, ServiceRequest.serializer()).collectAsState(initial = emptyList())
    val funds by sdk.observe(Entities.FUNDS_REQUESTS, FundsRequest.serializer()).collectAsState(initial = emptyList())
    val memos by sdk.observe(Entities.MEMOS, Memo.serializer()).collectAsState(initial = emptyList())
    val approvals = rememberApprovals(ctx)
    val seesAll = me.isCeo || me.can("audit.view_all")

    val myTasks = tasks.count { it.assignedToName == me.fullName && it.status in listOf("OPEN", "IN_PROGRESS") }
    val unacked = complaints.count { it.status !in listOf("RESOLVED", "CLOSED") && it.acknowledgedAt == null }
    val overdueFaults = requests.count { it.status !in listOf("RESOLVED", "CLOSED", "REJECTED") && isPast(it.dueAt) }
    val myFunds = funds.count { it.requestedBy == me.id && (it.isOpen || it.status == "RETURNED") }
    val newMemos = memos.count { it.sender != me.id && it.status == "SENT" }
    val letters by sdk.observe(Entities.CORRESPONDENCE, zw.gov.chipingerdc.shared.model.Correspondence.serializer()).collectAsState(initial = emptyList())
    val calls by sdk.observe(Entities.PHONE_MESSAGES, zw.gov.chipingerdc.shared.model.PhoneMessage.serializer()).collectAsState(initial = emptyList())
    val mail = inTray(me, letters).size
    val openCalls = calls.count { it.status == "NEW" }

    val full = !me.isContractor
    // Day-to-day work, grouped by function (like the apps on the Django admin index)
    val overview = buildList {
        add(Tile("Dashboard", Screen.Home))
        if (me.can(*MAP_CAPS)) add(Tile("Map", Screen.Map))
        if (me.can("gis.view", "gis.manage")) add(Tile("GIS", Screen.Gis))
        if (me.can("reports.executive")) add(Tile("Executive Overview", Screen.Executive))
        if (me.can("dept.overview", "dept.overview_all")) add(Tile("Department Overview", Screen.Department()))
    }
    val office = buildList {
        if (me.can("ceo.followup")) add(Tile("Pending CEO Action", Screen.CeoAwaiting))
        if (me.can("diary.view", "diary.manage")) add(Tile("CEO's Diary – Appointments", Screen.Register("appointments"),
            add = if (me.can("diary.manage")) Screen.RegisterForm("appointments", null) else null))
        if (me.department == "EXEC" && !me.isCeo && me.can("meetings.view")) {
            add(Tile("Council Meetings", Screen.Meetings)); add(Tile("Council Resolutions", Screen.Resolutions))
            if (me.can("policies.view")) add(Tile("Policies & By-laws", Screen.Policies))
        }
    }
    val councilBusiness = buildList {
        if (me.can("resolutions.update") && !me.can("meetings.view")) add(Tile("Council Resolutions – Department", Screen.Resolutions))
        if (me.can("councillors.view", "councillors.manage")) add(Tile("Ward Councillors & Committees", Screen.Register("councillors"),
            add = if (me.can("councillors.manage")) Screen.RegisterForm("councillors", null) else null))
    }
    val communication = buildList {
        if (full || me.can("correspondence.manage")) add(Tile("Incoming Correspondence", Screen.InTray, mail, if (me.can("correspondence.manage")) Screen.NewCorrespondence else null))
        if (full || me.can("memos.send")) add(Tile("Internal Memoranda", Screen.Memos, newMemos, Screen.NewMemo))
        if (full || me.can("calls.log")) add(Tile("Telephone Messages", Screen.PhoneMessages, openCalls, if (me.can("calls.log")) Screen.NewPhoneMessage else null))
    }
    val workflow = buildList {
        if (me.can("contracts.report")) add(Tile("My contract", Screen.MyContract))
        add(Tile("Tasks", Screen.Tasks, myTasks, if (me.can("tasks.assign_any", "tasks.assign_department")) Screen.NewTask else null))
        if (me.can("leave.approve")) add(Tile("Leave Approvals", Screen.Leave))
        if (me.can("contracts.issue")) add(Tile("Contracted Personnel", Screen.Contracts, add = Screen.NewContract))
    }
    val requisitions = buildList {
        if (me.can("funds.request")) add(Tile("Requests for Funds", Screen.Funds, myFunds, Screen.NewFunds))
        if (me.can("requisition.create")) add(Tile("Purchase Requisitions", Screen.Requisitions, add = Screen.NewRequisition))
    }
    val support = buildList {
        if (full || me.can("requests.department")) add(Tile("Service Requests & Faults", Screen.Requests, overdueFaults, Screen.NewRequest))
        if (!me.can("ict.manage") && (full || me.can("ict.raise"))) add(Tile("ICT Service Desk", Screen.Tickets, add = Screen.NewTicket))
    }
    val issuance = buildList {
        if (me.can("certificates.issue")) add(Tile("Letters & Certificates", Screen.Certificates))
        if (me.can("accounts.manage", "growth.manage", "finance.view_all", "receipt.create", "claims.review"))
            add(Tile("Property Beneficiaries Register", Screen.StandRecords))
    }
    fun reg(label: String, key: String, cap: String) = Tile(label, Screen.Register(key), add = if (me.can(cap)) (REGISTERS[key]?.newScreen ?: Screen.RegisterForm(key, null)) else null)
    val finance = buildList {
        if (me.can("finance.view")) add(Tile("Receipts", Screen.Receipts, add = if (me.can("receipt.create")) Screen.NewReceipt else null))
        if (me.can("cashup.submit", "cashup.verify")) add(Tile("Cash-ups", Screen.CashUps))
        if (me.can("accounts.manage", "finance.view_all", "receipt.create")) add(Tile("Client accounts", Screen.Accounts))
        if (me.can("areas.view", "accounts.manage")) add(Tile("Business Centres – Revenue Compliance", Screen.Areas))
        if (me.can("accounts.manage")) add(Tile("Register a Business", Screen.RegisterBusiness()))
        if (me.can("claims.review")) add(Tile("Stand registrations", Screen.Claims))
        if (me.can("leases.view", "leases.manage")) add(Tile("Leases", Screen.Leases))
        if (me.can("licence.view")) add(Tile("Licences", Screen.Licences, add = if (me.can("licence.manage")) Screen.NewLicence else null))
        if (me.can("devlevy.manage")) add(reg("Development levy – communal households", "development_levy", "devlevy.manage"))
        if (me.can("voucher.prepare", "voucher.check", "voucher.approve", "voucher.authorise", "voucher.pay", "finance.view_all"))
            add(Tile("Payment vouchers", Screen.Vouchers, add = if (me.can("voucher.prepare")) Screen.NewVoucher(null) else null))
        if (me.can("payroll.view", "payroll.manage")) {
            add(Tile("Payroll", Screen.Payroll)); add(Tile("Salaries", Screen.Salaries)); add(Tile("Salary Arrears", Screen.Arrears))
            add(Tile("PAYE tax tables", Screen.TaxTables))
        }
        if (me.can("budget.view")) add(Tile("Budget vs actual", Screen.Budget))
        if (me.can("bankrec.view", "bankrec.prepare", "bankrec.approve")) add(reg("Bank Reconciliations", "bank_reconciliations", "bankrec.prepare"))
        if (me.can("valuation.view", "valuation.manage", "valuation.approve"))
            add(Tile("Valuation Roll – Rates", Screen.Register("valuations"),
                add = if (me.can("valuation.manage", "valuation.approve")) Screen.RegisterForm("valuations", null) else null))
        if (me.can("finance.reports", "reports.executive")) add(Tile("Financial reports", Screen.FinanceReport))
        if (me.can("fines.view")) add(Tile("Fines & penalties", Screen.Register("fines"), add = if (me.can("fines.issue")) Screen.NewFine else null))
        if (me.department != "SOCIAL") {
            if (me.can("hunts.view")) add(Tile("CAMPFIRE trophy fees", Screen.Register("trophy_hunts")))
            if (me.can("permits.monitor")) add(Tile("Permit Checkpoint Register", Screen.PermitChecks))
            if (me.can("permits.view")) add(Tile("Sand, mining & forestry permits", Screen.Register("resource_permits")))
            if (me.can("farms.view")) add(Tile("Farms", Screen.Farms))
        }
    }
    // Administration, by functional unit (same units as the website)
    val adminUnits = listOf(
        "Secretariat & Records" to buildList {
            if (me.can("meetings.view")) { add(Tile("Council Meetings", Screen.Meetings)); add(Tile("Council Resolutions", Screen.Resolutions)) }
            if (me.can("policies.view")) add(Tile("Policies & By-laws", Screen.Policies))
            if (me.can("correspondence.manage") || me.isHead || me.isCeo) add(Tile("Correspondence Register", Screen.Correspondence, add = if (me.can("correspondence.manage")) Screen.NewCorrespondence else null))
            if (me.can("records.view", "records.manage")) add(reg("Registry (Records Management)", "record_files", "records.manage"))
        },
        "Human Resources" to buildList {
            if (me.can("hr.view", "hr.manage")) add(reg("Personnel Records", "staff_records", "hr.manage"))
            if (me.can("hr.view") && !me.can("hr.manage")) add(Tile("Staff Directory", Screen.Staff))
            if (me.can("recruitment.manage")) { add(reg("Recruitment – Vacancies", "vacancies", "recruitment.manage")); add(reg("Recruitment – Candidates", "applicants", "recruitment.manage")) }
            if (me.can("training.manage", "hr.view")) add(reg("Training & Development", "trainings", "training.manage"))
            if (me.can("discipline.manage", "discipline.view")) add(reg("Disciplinary & Grievance Register", "disciplinary_cases", "discipline.manage"))
        },
        "Procurement" to buildList {
            if (me.can("procplan.manage")) add(reg("Annual Procurement Plan", "procurement_plan", "procplan.manage"))
            if (me.can("procurement.order", "finance.view_all")) add(Tile("Purchase Orders", Screen.Orders))
            if (me.can("quotations.view", "quotations.manage")) add(reg("Quotations Register", "quotations", "quotations.manage"))
            if (me.can("stores.view", "stores.manage")) {
                add(reg("Stores – Stock Items", "store_items", "stores.manage")); add(reg("Stores Ledger – Receipts & Issues", "store_movements", "stores.manage"))
            }
        },
        "Fleet Management" to buildList {
            if (me.can("fleet.view", "fleet.manage")) {
                add(reg("Fleet Register", "vehicles", "fleet.manage")); add(reg("Vehicle Logbook", "vehicle_trips", "fleet.manage"))
                add(reg("Fuel Register", "fuel_issues", "fleet.manage"))
            }
        },
        "Estates, ICT & Information" to buildList {
            if (me.can("land.view", "land.manage")) add(reg("Land Bank Register", "land_parcels", "land.manage"))
            if (me.can("ict.manage")) add(Tile("ICT Service Desk", Screen.Tickets))
            if (me.can("data.view", "data.manage")) add(Tile("Information Management & Data Quality", Screen.DataHub))
        },
        "Public Relations" to buildList {
            if (me.can("engagements.view", "engagements.manage")) add(reg("Stakeholder Engagement", "engagements", "engagements.manage"))
            if (me.can("notices.manage")) add(reg("Public Notices", "public_notices", "notices.manage"))
        },
    ).map { (unit, tiles) -> "Administration – $unit" to tiles }
    val inAdmin = me.department == "ADMIN"
    val communityStaff = me.can("facilities.view", "facilities.manage", "dept.overview_all")
    val social = buildList {
        // Community Development Officer
        if (me.can("facilities.view", "facilities.manage")) add(reg("Schools & clinics development", "social_facilities", "facilities.manage"))
        if (me.can("welfare.manage")) add(reg("Social welfare – households & assistance", "welfare", "welfare.manage"))
        if (me.can("incidents.view") && communityStaff) add(Tile("Disasters & incidents", Screen.Incidents, add = if (me.can("incidents.manage")) Screen.NewIncident else null))
        if ((me.department == "SOCIAL" || seesAll) && me.can("activities.manage", "activities.verify", "dept.overview_all"))
            add(Tile(when {
                communityStaff -> "Community programmes & campaigns"
                me.can("health.manage") -> "Hygiene promotion campaigns"
                else -> "Environmental campaigns, fireguards & land reclamation"
            }, Screen.Activities, add = if (me.can("activities.manage")) Screen.NewActivity else null))
        // Environmental Health Officer – public health & WASH
        if (me.can("health.view", "health.manage")) add(reg("Public health inspections", "health_inspections", "health.manage"))
        if (me.can("licence.inspect")) add(Tile("Health certificate inspections", Screen.Licences))
        if (me.can("water.view", "water.manage")) add(reg("Water points & boreholes", "water_points", "water.manage"))
        if (me.can("sanitation.view", "sanitation.manage")) add(reg("Public ablutions & waste", "sanitation", "sanitation.manage"))
        if (me.can("burials.view", "burials.manage")) add(reg("Cemeteries – Burial Register", "burials", "burials.manage"))
        // Environmental Management & Agricultural Officer
        if (me.can("wildlife.view", "wildlife.manage")) add(reg("CAMPFIRE – wildlife database", "wildlife", "wildlife.manage"))
        if (me.can("hunts.view", "hunts.manage")) {
            add(reg("CAMPFIRE – hunting quotas", "hunting_quotas", "hunts.manage"))
            add(reg("CAMPFIRE – trophy hunts", "trophy_hunts", "hunts.manage"))
        }
        if (me.can("permits.monitor")) add(Tile("Permit Checkpoint Register", Screen.PermitChecks))
        if (me.can("permits.view", "permits.manage")) add(reg("Sand, mining & forestry permits", "resource_permits", "permits.manage"))
        if (me.can("incidents.view") && !communityStaff && me.can("wildlife.manage")) add(Tile("Human-wildlife conflict & fires", Screen.Incidents, add = Screen.NewIncident))
        if (me.can("farms.view", "farms.manage")) { add(Tile("Farms", Screen.Farms)); add(reg("Farmers & plots", "farms", "farms.manage")) }
        if (me.can("diptanks.view", "diptanks.manage", "farms.view")) add(reg("Dip Tanks – Livestock Dipping", "dip_tanks", "diptanks.manage"))
        if (me.can("pound.view", "pound.manage")) add(reg("Pound Register – Impounded Livestock", "impounded_animals", "pound.manage"))
        if (me.can("livestock.view", "livestock.manage")) add(reg("Livestock Movement Permits", "livestock_permits", "livestock.manage"))
        if (me.can("stands.view") && !me.can("stands.manage")) add(Tile("Housing & stands (Growth Points)", Screen.Stands))
    }
    val growth = buildList {
        if (me.can("areas.view")) add(Tile("Business Centres – Revenue Compliance", Screen.Areas))
        if (me.can("accounts.manage") && me.can("stands.manage")) add(Tile("Register a Business", Screen.RegisterBusiness()))
        if (me.can("stands.manage")) add(Tile("Housing & stand allocation", Screen.Stands, add = Screen.NewStand))
        if (me.can("stands.view", "stands.manage")) add(reg("Stands Available – by Business Centre", "available_stands", "stands.manage"))
        if (me.can("stands.view", "stands.manage")) {
            add(reg("Layout Plans & Stand Surveys", "stand_layouts", "stands.manage"))
            add(reg("Development Compliance Inspections", "development_inspections", "stands.manage"))
        }
        if (me.can("leases.view")) add(Tile("Council premises leases", Screen.Leases))
        if (me.can("plans.view")) add(Tile("Building plans", Screen.Plans))
        if (me.can("projects.view")) add(Tile("Housing & infrastructure projects", Screen.Projects))
    }
    val tech = buildList {
        if (me.can("projects.view")) add(Tile("Projects & infrastructure", Screen.Projects))
        if (me.can("plans.view")) add(Tile("Building plans (development control)", Screen.Plans))
        if (me.can("roads.view", "roads.manage")) add(reg("Road network", "roads", "roads.manage"))
        if (me.can("lighting.view", "lighting.manage")) add(reg("Public lighting", "public_lights", "lighting.manage"))
        if (me.can("works.view", "works.manage")) add(reg("Engineering work orders", "work_orders", "works.manage"))
    }
    val audit = buildList {
        if (me.can("audit.findings_view", "audit.respond")) add(Tile("Audit findings", Screen.Findings))
        if (me.can("auditplan.view", "auditplan.manage")) add(reg("Internal audit plan", "audit_engagements", "auditplan.manage"))
        if (me.can("risks.view", "risks.manage")) add(Tile("Risk register", Screen.Risks))
    }
    val assets = if (me.can("assets.view")) listOf(Tile(if (me.can("assets.manage") || seesAll) "Assets & infrastructure" else "Department assets", Screen.Assets)) else emptyList()

    val byDept = mapOf("FINANCE" to finance, "SOCIAL" to social, "TECH" to tech, "AUDIT" to audit, "GROWTH" to growth)
    val common = listOf(
        "Overview" to overview, "Office of the CEO" to office, "Correspondence & Communication" to communication,
        "Tasks & Staff Matters" to workflow, "Expenditure Requests" to requisitions, "Service Delivery & Support" to support,
        "Records & Certification" to issuance, "Council Business" to councilBusiness,
    )
    val sections = buildList {
        addAll(common)
        if (seesAll) {
            listOf("FINANCE" to "Finance", "ADMIN" to "Administration", "SOCIAL" to "Social Services", "TECH" to "Technical Services", "GROWTH" to "Growth Points",
                "AUDIT" to "Internal Audit")
                .forEach { (code, label) -> if (code == "ADMIN") addAll(adminUnits) else add(label to (byDept[code] ?: emptyList())) }
            add("Assets" to assets)
        } else {
            // the person's own department: its registers
            add(me.departmentLabel to (byDept[me.department] ?: emptyList()) + assets)
            if (me.department != "AUDIT") add("Audit & Risk" to audit)
            // Administration units appear for Administration staff, and for officers elsewhere who hold an Administration function (e.g. Procurement, Fleet)
            adminUnits.forEach { (t, tiles) -> if (inAdmin || t.endsWith("Procurement") || t.endsWith("Fleet Management")) add(t to tiles) }
        }
        if (me.can("complaints.view_all", "complaints.manage", "complaints.department") || complaints.isNotEmpty())
            add("Customer Care" to listOf(Tile(if (me.can("complaints.view_all", "complaints.manage", "complaints.department")) "Complaints, Compliments & Suggestions"
                else "Assigned Complaints", Screen.Complaints, unacked, if (me.can("complaints.manage", "complaints.department", "complaints.view_all")) Screen.NewComplaint else null)))
        if (me.can("fines.issue") && me.department != "FINANCE" && !seesAll)
            add("By-law Enforcement" to listOf(Tile("Fines Issued", Screen.Register("fines"), add = Screen.NewFine)))
        if (me.can("audit.view_trail")) add("Governance" to listOf(Tile("Audit trail", Screen.AuditTrail)))
        // registers an officer may see outside their own department (e.g. the Treasurer checking pound and burial fees)
        add("Other Council Registers" to buildList {
            if (me.can("procplan.view") && !me.can("procplan.manage")) add(reg("Annual Procurement Plan", "procurement_plan", "procplan.manage"))
            if (me.can("welfare.view") && !me.can("welfare.manage")) add(reg("Social welfare – households & assistance", "welfare", "welfare.manage"))
            if (me.can("devlevy.view") && !me.can("devlevy.manage")) add(reg("Development levy – communal households", "development_levy", "devlevy.manage"))
            if (me.can("fleet.view") && me.department == "TECH") { add(reg("Fleet Register – plant & vehicles", "vehicles", "fleet.manage")); add(reg("Vehicle Logbook", "vehicle_trips", "fleet.manage")) }
            if (me.can("stores.view", "stores.manage")) { add(reg("Stores – Stock Items", "store_items", "stores.manage")); add(reg("Stores Ledger – Receipts & Issues", "store_movements", "stores.manage")) }
            if (me.can("burials.view", "burials.manage")) add(reg("Cemeteries – Burial Register", "burials", "burials.manage"))
            if (me.can("pound.view", "pound.manage")) add(reg("Pound Register – Impounded Livestock", "impounded_animals", "pound.manage"))
            if (me.can("diptanks.view", "diptanks.manage")) add(reg("Dip Tanks – Livestock Dipping", "dip_tanks", "diptanks.manage"))
            if (me.can("livestock.view", "livestock.manage", "permits.monitor")) add(reg("Livestock Movement Permits", "livestock_permits", "livestock.manage"))
            if (me.can("valuation.view", "valuation.manage", "valuation.approve")) add(Tile("Valuation Roll – Rates", Screen.Register("valuations")))
            if (me.can("bankrec.view", "bankrec.prepare", "bankrec.approve")) add(reg("Bank Reconciliations", "bank_reconciliations", "bankrec.prepare"))
        })
    }.filter { it.second.isNotEmpty() }.let { secs ->
        val seen = mutableSetOf<Screen>()
        secs.map { (t, tiles) -> t to tiles.filter { seen.add(it.screen) } }.filter { it.second.isNotEmpty() }
    }
    menuListener?.invoke(sections.map { (title, tiles) -> title to tiles.map { it.label to it.screen } })

    var find by remember { mutableStateOf("") }
    Column(Modifier.fillMaxSize().background(Color.White).verticalScroll(rememberScrollState()).padding(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Field("Filter", find, { find = it })
        val shown = sections.map { (title, tiles) -> title to tiles.filter { find.isBlank() || it.label.contains(find.trim(), ignoreCase = true) } }
            .filter { it.second.isNotEmpty() }
        if (shown.isEmpty()) Text("No menu items match \"$find\".", color = CrdcColors.Muted, fontSize = 13.sp)
        // headings are departments (a department's units are sub-headings); every group is listed open, like the Django admin index
        val groupOf = { t: String -> if (t.startsWith("Administration – ") || t == "Assets") "Administration" else t }
        val groups = shown.groupBy { groupOf(it.first) }.toList()
        groups.forEach { (title, parts) ->
            val rows = parts.flatMap { (sub, tiles) ->
                (if (parts.size > 1) listOf(IndexRow(menuCase(sub.substringAfter(" – ")), onOpen = {}, heading = true)) else emptyList()) +
                    tiles.map { t -> IndexRow(menuCase(t.label), t.badge, { ctx.go(t.screen) }, t.add?.let { a -> { ctx.go(a) } }) }
            }
            IndexModule(title, rows)
        }
    }
}

/** What a person sees after logging in: their dashboard. The menu opens from the menu icon. */
@Composable
fun HomeScreen(ctx: Ctx) {
    val me = ctx.me
    val sdk = ctx.sdk
    val receipts by sdk.observe(Entities.RECEIPTS, Receipt.serializer()).collectAsState(initial = emptyList())
    val tasks by sdk.observe(Entities.TASKS, Task.serializer()).collectAsState(initial = emptyList())
    val complaints by sdk.observe(Entities.COMPLAINTS, Complaint.serializer()).collectAsState(initial = emptyList())
    val requests by sdk.observe(Entities.SERVICE_REQUESTS, ServiceRequest.serializer()).collectAsState(initial = emptyList())
    val funds by sdk.observe(Entities.FUNDS_REQUESTS, FundsRequest.serializer()).collectAsState(initial = emptyList())
    val approvals = rememberApprovals(ctx)
    val stands by sdk.observe(Entities.STANDS, StandApplication.serializer()).collectAsState(initial = emptyList())
    val today = Clock.System.now().toLocalDateTime(TimeZone.of("Africa/Harare")).date.toString()
    val myToday = receipts.filter { it.createdAt.startsWith(today) && it.status != "VOIDED" && (it.receivedBy == me.id || it.localNote != null) }
    val myTasks = tasks.filter { it.assignedToName == me.fullName && it.status in listOf("OPEN", "IN_PROGRESS") }
    val openFaults = requests.filter { it.status !in listOf("RESOLVED", "CLOSED", "REJECTED") }
    val openComplaints = complaints.filter { it.status !in listOf("RESOLVED", "CLOSED") }
    val myFunds = funds.filter { it.requestedBy == me.id && (it.isOpen || it.status == "RETURNED") }
    val letters by sdk.observe(Entities.CORRESPONDENCE, zw.gov.chipingerdc.shared.model.Correspondence.serializer()).collectAsState(initial = emptyList())
    val calls by sdk.observe(Entities.PHONE_MESSAGES, zw.gov.chipingerdc.shared.model.PhoneMessage.serializer()).collectAsState(initial = emptyList())
    val mail = inTray(me, letters)
    val openCalls = calls.filter { it.status == "NEW" && (it.forUser == me.id || (it.forUser == null && me.isHead && it.forDepartment == me.department)) }

    val growth = if (me.can("growth.manage")) rememberGrowthSummary(ctx, today) else GrowthSummary()
    AppScreen("Dashboard", sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            Text(me.departmentLabel, fontSize = 13.sp, color = CrdcColors.Muted)
            // 1. key figures – only facts that are not listed again below
            val figures = buildList<@Composable (Modifier) -> Unit> {
                if (me.can("finance.view_all")) add { m ->
                    val all = receipts.filter { it.createdAt.startsWith(today) && it.status != "VOIDED" }
                    Kpi("Council collected today", moneyTotals(all, { it.currency }) { it.amount.toDoubleOrNull() ?: 0.0 }, "${all.size} receipt(s)", CrdcColors.Success, m) { ctx.go(Screen.Receipts) }
                } else if (me.can("receipt.create")) add { m ->
                    Kpi("My collections today", moneyTotals(myToday, { it.currency }) { it.amount.toDoubleOrNull() ?: 0.0 }, "${myToday.size} receipt(s)", modifier = m) { ctx.go(Screen.Receipts) }
                }
                if (me.can("growth.manage")) {
                    add { m ->
                        Kpi("Revenue compliance", if (growth.all.shops > 0) "${growth.all.paid * 100 / growth.all.shops}%" else "–",
                            "USD ${money(growth.all.owed.toString())} owed", CrdcColors.Success, m) { ctx.go(Screen.Areas) }
                    }
                    add { m ->
                        val waiting = stands.filter { it.status in listOf("RECEIVED", "SHORTLISTED") }
                        Kpi("Stand applications waiting", waiting.size.toString(), "${stands.count { it.status == "APPROVED" }} awaiting payment", CrdcColors.Warning, m) { ctx.go(Screen.Stands) }
                    }
                    add { m ->
                        Kpi("Stands available", growth.available.toString(), "${growth.reserved} reserved", CrdcColors.Blue, m) { ctx.go(Screen.Register("available_stands")) }
                    }
                    add { m ->
                        Kpi("Stands not developed", growth.devAction.toString(), "${growth.followUps} follow-up visit(s) due", CrdcColors.Warning, m) {
                            ctx.go(Screen.Register("development_inspections"))
                        }
                    }
                    add { m ->
                        Kpi("Leases expiring (90 days)", growth.expiring.size.toString(), "${growth.expired} expired", if (growth.expiring.isEmpty() && growth.expired == 0) CrdcColors.Green else CrdcColors.Danger, m) { ctx.go(Screen.Leases) }
                    }
                }
                if (!me.isContractor) add { m -> Kpi("Faults / service requests", openFaults.size.toString(), "${openFaults.count { isPast(it.dueAt) }} overdue", CrdcColors.Blue, m) { ctx.go(Screen.Requests) } }
                if (me.can("complaints.view_all", "complaints.manage", "complaints.department") || openComplaints.isNotEmpty()) add { m ->
                    Kpi("Complaints to handle", openComplaints.size.toString(), "${openComplaints.count { it.acknowledgedAt == null }} not acknowledged", if (openComplaints.isEmpty()) CrdcColors.Green else CrdcColors.Danger, m) { ctx.go(Screen.Complaints) }
                }
            }
            zw.gov.chipingerdc.shared.ui.AdaptiveGrid(figures)
            if (me.can("growth.manage") && growth.worst.isNotEmpty()) SectionCard("Business Centres – Highest Arrears") {
                growth.worst.forEach { (a, t) ->
                    RowCard(a.name, "${t.paid} of ${t.shops} paid up · ${t.noLicence} without a valid licence", "USD ${money(t.owed.toString())}",
                        if (t.shops > 0) "${t.paid * 100 / t.shops}% paid" else null, if (t.shops > 0 && t.paid * 100 / t.shops >= 80) "GOOD" else "URGENT") { ctx.go(Screen.AreaBoard(a.id)) }
                }
                Text("All business centres ›", color = CrdcColors.Blue, fontSize = 13.sp, modifier = Modifier.padding(8.dp).clickable { ctx.go(Screen.Areas) })
            }
            if (me.can("growth.manage") && growth.expiring.isNotEmpty()) SectionCard("Leases Expiring Soon (${growth.expiring.size})") {
                growth.expiring.take(4).forEach { (l, d) ->
                    RowCard(l.premisesName, "${l.number} · ${l.lesseeName}", "USD ${money(l.monthlyRent)}/m", "Expires in $d day(s)", "PENDING") { ctx.go(Screen.Leases) }
                }
            }
            if (mail.isNotEmpty()) SectionCard("Incoming Correspondence (${mail.size})") {
                mail.take(5).forEach { c ->
                    RowCard(c.subject, "${c.reference} · from ${c.sender}" + (if (c.receivedByName.isNotBlank()) " · received by ${c.receivedByName}" else ""),
                        null, c.statusLabel, c.status, c.localNote, actions = rowActions(ctx, Screen.CorrespondenceDetail(c.id))) { ctx.go(Screen.CorrespondenceDetail(c.id)) }
                }
                if (mail.size > 5) Text("See all ${mail.size} ›", color = CrdcColors.Blue, fontSize = 13.sp, modifier = Modifier.padding(8.dp).clickable { ctx.go(Screen.InTray) })
            }
            if (openCalls.isNotEmpty() && !me.can("calls.log")) SectionCard("Telephone Messages (${openCalls.size})") {
                openCalls.take(4).forEach { m ->
                    RowCard(m.callerName + (if (m.callerPhone.isNotBlank()) " – ${m.callerPhone}" else ""), m.message, null,
                        if (m.callBack) "Call back" else "New", "PENDING") { ctx.go(Screen.PhoneMessages) }
                }
            }
            // 2. what needs me – each list shows its own count
            if (!me.isContractor || approvals.isNotEmpty()) SectionCard("Pending Approval (${approvals.size})") {
                if (approvals.isEmpty()) Empty("No items pending approval.")
                approvals.take(5).forEach { a -> RowCard(a.ref, "${a.kind} · ${a.text}", null, a.stage, "PENDING") { a.screen?.let(ctx::go) ?: ctx.go(Screen.Approvals) } }
                if (approvals.size > 5) Text("See all ${approvals.size} ›", color = CrdcColors.Blue, fontSize = 13.sp,
                    modifier = Modifier.padding(8.dp).clickable { ctx.go(Screen.Approvals) })
            }
            SectionCard("My tasks (${myTasks.size})") {
                if (myTasks.isEmpty()) Empty("No open tasks.")
                myTasks.take(4).forEach { t -> RowCard(t.title, "${t.reference} · due ${prettyDate(t.dueDate)} · from ${t.assignedByName}", null, t.statusLabel, t.status, actions = rowActions(ctx, Screen.TaskDetail(t.id))) { ctx.go(Screen.TaskDetail(t.id)) } }
            }
            if (myFunds.isNotEmpty()) SectionCard("My requests for funds & purchases (${myFunds.size})") {
                myFunds.forEach { r -> RowCard(r.title, r.statusLabel, "${r.currency} ${money(r.total)}", fundsShortStatus(r.status), r.status, r.localNote, actions = rowActions(ctx, Screen.FundsDetail(r.id))) { ctx.go(Screen.FundsDetail(r.id)) } }
            }
        }
    }
}


/** Figures for the Growth Point Manager's dashboard. */
private data class GrowthSummary(
    val all: zw.gov.chipingerdc.shared.model.AreaTotals = zw.gov.chipingerdc.shared.model.AreaTotals(0, 0, 0, 0.0, 0, 0),
    val worst: List<Pair<zw.gov.chipingerdc.shared.model.TradingArea, zw.gov.chipingerdc.shared.model.AreaTotals>> = emptyList(),
    val available: Int = 0, val reserved: Int = 0,
    val expiring: List<Pair<zw.gov.chipingerdc.shared.model.Lease, Int>> = emptyList(), val expired: Int = 0,
    val devAction: Int = 0, val followUps: Int = 0,
)

@Composable
private fun rememberGrowthSummary(ctx: Ctx, today: String): GrowthSummary {
    val sdk = ctx.sdk
    val areas by sdk.observe(Entities.TRADING_AREAS, zw.gov.chipingerdc.shared.model.TradingArea.serializer()).collectAsState(initial = emptyList())
    val props by sdk.observe(Entities.PROPERTIES, zw.gov.chipingerdc.shared.model.Property.serializer()).collectAsState(initial = emptyList())
    val bills by sdk.observe(Entities.BILLS, zw.gov.chipingerdc.shared.model.Bill.serializer()).collectAsState(initial = emptyList())
    val licences by sdk.observe(Entities.LICENCES, zw.gov.chipingerdc.shared.model.Licence.serializer()).collectAsState(initial = emptyList())
    val leases by sdk.observe(Entities.LEASES, zw.gov.chipingerdc.shared.model.Lease.serializer()).collectAsState(initial = emptyList())
    val stock by sdk.observe(Entities.AVAILABLE_STANDS, zw.gov.chipingerdc.shared.model.AvailableStand.serializer()).collectAsState(initial = emptyList())
    val visits by sdk.observe(Entities.DEVELOPMENT_INSPECTIONS, kotlinx.serialization.json.JsonObject.serializer()).collectAsState(initial = emptyList())
    return remember(areas, props, bills, licences, leases, stock, visits, today) {
        val parentOf = areas.associate { it.id to (it.parent ?: it.id) }
        val byArea = props.filter { it.isActive && it.area != null }.groupBy { parentOf[it.area!!] ?: it.area!! }
            .mapValues { (_, ps) -> zw.gov.chipingerdc.shared.model.areaTotals(ps.map { zw.gov.chipingerdc.shared.model.shopStatus(it, bills, licences, leases, today) }) }
        val all = zw.gov.chipingerdc.shared.model.AreaTotals(byArea.values.sumOf { it.shops }, byArea.values.sumOf { it.paid }, byArea.values.sumOf { it.owing },
            byArea.values.sumOf { it.owed }, byArea.values.sumOf { it.noLicence }, byArea.values.sumOf { it.notOnApp })
        val worst = areas.filter { it.isActive && it.isCentre }.mapNotNull { a -> byArea[a.id]?.let { a to it } }
            .filter { it.second.owed > 0 }.sortedByDescending { it.second.owed }.take(3)
        val active = leases.filter { it.status == "ACTIVE" }.mapNotNull { l -> leaseDaysLeft(l, today)?.let { l to it } }
        GrowthSummary(all, worst, stock.count { it.status == "AVAILABLE" }, stock.count { it.status == "RESERVED" },
            active.filter { it.second in 0..90 }.sortedBy { it.second }, active.count { it.second < 0 },
            // the latest visit to each stand decides whether the owner still has to act
            visits.groupBy { it.s("area") + "|" + it.s("stand_number").trim().uppercase() }.values
                .map { v -> v.maxBy { it.s("date") } }.count { it.s("action") !in listOf("", "COMPLIANT") },
            visits.count { it.s("follow_up_date").let { d -> d.isNotBlank() && d <= today } && it.s("action") != "COMPLIANT" })
    }
}
