package zw.gov.chipingerdc.council

import zw.gov.chipingerdc.shared.ui.ListSearch
import zw.gov.chipingerdc.shared.ui.matching
import zw.gov.chipingerdc.shared.ui.bottomRule
import zw.gov.chipingerdc.shared.ui.Progress
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.graphics.Color
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.clickable
import androidx.compose.foundation.background
import zw.gov.chipingerdc.shared.model.AreaTotals
import zw.gov.chipingerdc.shared.model.areaTotals
import zw.gov.chipingerdc.shared.model.licenceWords
import zw.gov.chipingerdc.shared.model.shopStatus

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Checkbox
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.datetime.Clock
import kotlinx.datetime.TimeZone
import kotlinx.datetime.daysUntil
import kotlinx.datetime.toLocalDateTime
import kotlinx.serialization.json.add
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import zw.gov.chipingerdc.shared.model.AccountClaim
import zw.gov.chipingerdc.shared.model.Bill
import zw.gov.chipingerdc.shared.model.Entities
import zw.gov.chipingerdc.shared.model.Lease
import zw.gov.chipingerdc.shared.model.Licence
import zw.gov.chipingerdc.shared.model.Property
import zw.gov.chipingerdc.shared.model.TradingArea
import zw.gov.chipingerdc.shared.ui.ActionPanel
import zw.gov.chipingerdc.shared.ui.AppScreen
import zw.gov.chipingerdc.shared.ui.ChoicePicker
import zw.gov.chipingerdc.shared.ui.CrdcColors
import zw.gov.chipingerdc.shared.ui.Empty
import zw.gov.chipingerdc.shared.ui.Field
import zw.gov.chipingerdc.shared.ui.FieldSpec
import zw.gov.chipingerdc.shared.ui.InfoBox
import zw.gov.chipingerdc.shared.ui.KeyValue
import zw.gov.chipingerdc.shared.ui.Kpi
import zw.gov.chipingerdc.shared.ui.ListScreen
import zw.gov.chipingerdc.shared.ui.PrimaryButton
import zw.gov.chipingerdc.shared.ui.RowCard
import zw.gov.chipingerdc.shared.ui.ScrollColumn
import zw.gov.chipingerdc.shared.ui.SectionCard
import zw.gov.chipingerdc.shared.ui.googleMapsLink
import zw.gov.chipingerdc.shared.ui.LocationRow
import zw.gov.chipingerdc.shared.ui.StatusChip
import zw.gov.chipingerdc.shared.ui.money
import zw.gov.chipingerdc.shared.ui.prettyDate


/** Overview of every trading area: how many shops are paid up and how many still owe, per growth point. */
@Composable
fun AreasScreen(ctx: Ctx) {
    val sdk = ctx.sdk
    val areas by sdk.observe(Entities.TRADING_AREAS, TradingArea.serializer()).collectAsState(initial = emptyList())
    val props by sdk.observe(Entities.PROPERTIES, Property.serializer()).collectAsState(initial = emptyList())
    val bills by sdk.observe(Entities.BILLS, Bill.serializer()).collectAsState(initial = emptyList())
    val licences by sdk.observe(Entities.LICENCES, Licence.serializer()).collectAsState(initial = emptyList())
    val leases by sdk.observe(Entities.LEASES, Lease.serializer()).collectAsState(initial = emptyList())
    val today = Clock.System.now().toLocalDateTime(TimeZone.of("Africa/Harare")).date.toString()
    val parentOf = areas.associate { it.id to (it.parent ?: it.id) }
    val byArea = props.filter { it.isActive && it.area != null }.groupBy { parentOf[it.area!!] ?: it.area!! }
        .mapValues { (_, ps) -> areaTotals(ps.map { shopStatus(it, bills, licences, leases, today) }) }
    val sectionsOf = areas.filter { it.isSection && it.isActive }.groupBy { it.parent }
    val all = AreaTotals(byArea.values.sumOf { it.shops }, byArea.values.sumOf { it.paid }, byArea.values.sumOf { it.owing },
        byArea.values.sumOf { it.owed }, byArea.values.sumOf { it.noLicence }, byArea.values.sumOf { it.notOnApp })
    var sort by remember { mutableStateOf("OWED") }
    val rows = areas.filter { it.isActive && it.isCentre }.map { it to (byArea[it.id] ?: AreaTotals(0, 0, 0, 0.0, 0, 0)) }.let { list ->
        when (sort) {
            "NAME" -> list.sortedBy { it.first.name }
            "PAID" -> list.sortedByDescending { if (it.second.shops == 0) -1.0 else it.second.paid.toDouble() / it.second.shops }
            else -> list.sortedByDescending { it.second.owed }
        }
    }
    AppScreen("Business Centres – Revenue Compliance", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ListScreen {
            item {
                Column(Modifier.padding(horizontal = 12.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Kpi("Business centres", rows.size.toString(), "${all.shops} shops / stands", CrdcColors.Blue, Modifier.weight(1f))
                        Kpi("Paid up", all.paid.toString(), if (all.shops > 0) "${all.paid * 100 / all.shops}% of shops" else null, CrdcColors.Success, Modifier.weight(1f))
                    }
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Kpi("Not paid up", all.owing.toString(), "USD ${money(all.owed.toString())} owed", CrdcColors.Danger, Modifier.weight(1f))
                        Kpi("No valid licence", all.noLicence.toString(), "${all.notOnApp} not on the app", CrdcColors.Warning, Modifier.weight(1f))
                    }
                    ChoicePicker("Sort business centres by", listOf("OWED" to "Most money owed first", "PAID" to "Best paid first", "NAME" to "Name"), sort) { sort = it }
                }
            }
            item { AreaHeaderRow() }
            if (rows.isEmpty()) item { Empty("No business centres.") }
            items(rows, key = { it.first.id }) { (a, t) -> AreaRow(a, t, sectionsOf[a.id].orEmpty().map { it.kindLabel }.distinct()) { ctx.go(Screen.AreaBoard(a.id)) } }
            item { AreaRow(null, all, emptyList(), null) }
        }
    }
}

@Composable
private fun AreaHeaderRow() {
    Row(Modifier.fillMaxWidth().background(CrdcColors.Darkened).bottomRule(CrdcColors.Border).padding(horizontal = 10.dp, vertical = 8.dp)) {
        Text("BUSINESS CENTRE", Modifier.weight(2.2f), fontSize = 11.sp, color = CrdcColors.Medium)
        listOf("SHOPS", "PAID UP", "NOT PAID", "OWED USD").forEach { Text(it, Modifier.weight(1f), fontSize = 11.sp, color = CrdcColors.Medium, textAlign = TextAlign.End) }
    }
}

@Composable
private fun AreaRow(a: TradingArea?, t: AreaTotals, sections: List<String>, onClick: (() -> Unit)?) {
    Row(Modifier.fillMaxWidth().background(if (a == null) CrdcColors.Darkened else Color.White)
        .then(if (onClick != null) Modifier.clickable { onClick() } else Modifier).bottomRule().padding(horizontal = 10.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(2.2f)) {
            Text(a?.name ?: "All business centres", color = if (a != null) CrdcColors.Blue else CrdcColors.Body, fontSize = 14.sp,
                fontWeight = if (a == null) FontWeight.Bold else FontWeight.Normal)
            if (t.shops > 0) Progress(t.paid * 100 / t.shops)
            if (sections.isNotEmpty()) Text(sections.joinToString(" · "), fontSize = 11.sp, color = CrdcColors.Blue)
            if (a != null) listOfNotNull(a.ward?.let { "Ward $it" }, if (t.noLicence > 0) "${t.noLicence} without licence" else null)
                .joinToString(" · ").takeIf { it.isNotBlank() }?.let { Text(it, fontSize = 11.sp, color = CrdcColors.Muted) }
        }
        val w = if (a == null) FontWeight.Bold else FontWeight.Normal
        Text(t.shops.toString(), Modifier.weight(1f), textAlign = TextAlign.End, fontSize = 14.sp, fontWeight = w)
        Text(t.paid.toString(), Modifier.weight(1f), textAlign = TextAlign.End, fontSize = 14.sp, color = CrdcColors.Success, fontWeight = w)
        Text(t.owing.toString(), Modifier.weight(1f), textAlign = TextAlign.End, fontSize = 14.sp, color = if (t.owing > 0) CrdcColors.Danger else CrdcColors.Body, fontWeight = w)
        Text(money(t.owed.toString()).removeSuffix(".00"), Modifier.weight(1f), textAlign = TextAlign.End, fontSize = 13.sp, fontWeight = w)
    }
}

@Composable
fun AreaBoardScreen(ctx: Ctx, areaId: String) {
    val sdk = ctx.sdk
    val area by sdk.observeOne(Entities.TRADING_AREAS, areaId, TradingArea.serializer()).collectAsState(initial = null)
    val props by sdk.observe(Entities.PROPERTIES, Property.serializer()).collectAsState(initial = emptyList())
    val bills by sdk.observe(Entities.BILLS, Bill.serializer()).collectAsState(initial = emptyList())
    val licences by sdk.observe(Entities.LICENCES, Licence.serializer()).collectAsState(initial = emptyList())
    val leases by sdk.observe(Entities.LEASES, Lease.serializer()).collectAsState(initial = emptyList())
    val today = Clock.System.now().toLocalDateTime(TimeZone.of("Africa/Harare")).date.toString()
    val allAreas by sdk.observe(Entities.TRADING_AREAS, TradingArea.serializer()).collectAsState(initial = emptyList())
    val sections = allAreas.filter { it.parent == areaId && it.isActive }.sortedBy { it.name }
    var section by remember { mutableStateOf("ALL") }
    val inScope = setOf(areaId) + sections.map { it.id }
    val sectionName = { p: Property -> if (p.area == areaId) "Commercial" else sections.firstOrNull { it.id == p.area }?.kindLabel ?: "" }
    var find by remember { mutableStateOf("") }
    var kind by remember { mutableStateOf("ALL") }
    val kinds = props.filter { it.area in inScope && it.businessTypeName.isNotBlank() }.map { it.businessTypeName }.distinct().sorted()
    val term = find.trim().lowercase()
    val rows = props.filter { it.area in inScope && it.isActive && (section == "ALL" || it.area == section) }
        .filter { kind == "ALL" || it.businessTypeName == kind }
        .filter { p -> term.isEmpty() || listOf(p.standNumber, p.businessName, p.accountName, p.accountNumber, p.accountPhone, p.businessTypeName)
            .any { it.lowercase().contains(term) } }
        .sortedWith(compareBy({ it.area != areaId }, { it.standNumber })).map { shopStatus(it, bills, licences, leases, today) }
    var show by remember { mutableStateOf("ALL") }
    var filtersOpen by remember { mutableStateOf(false) }
    val selected = remember { mutableStateListOf<String>() }
    var extra by remember { mutableStateOf("") }
    var sentNote by remember { mutableStateOf<String?>(null) }
    val shown = when (show) {
        "OWING" -> rows.filter { !it.ok }
        "PAID" -> rows.filter { it.ok }
        "UNREG" -> rows.filter { !it.property.registered }
        else -> rows
    }
    AppScreen(area?.name ?: "Business centre", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        DeleteRow(ctx, Entities.TRADING_AREAS, areaId)
        ListScreen {
            item {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Kpi("Paid up", rows.count { it.ok }.toString(), "of ${rows.size} stands", CrdcColors.Success, Modifier.weight(1f))
                    Kpi("Not paid up", rows.count { !it.ok }.toString(), "USD ${money(rows.sumOf { it.total }.toString())}", CrdcColors.Danger, Modifier.weight(1f))
                    Kpi("Not on app", rows.count { !it.property.registered }.toString(), null, CrdcColors.Blue, Modifier.weight(1f))
                }
            }
            area?.gps?.takeIf { it.isNotBlank() }?.let { g -> item { LocationRow(g) } }
            if (ctx.me.can("accounts.manage")) item {
                zw.gov.chipingerdc.shared.ui.MoreActions(listOf(zw.gov.chipingerdc.shared.ui.ItemAction("+ Register a business") { ctx.go(Screen.RegisterBusiness(areaId)) }))
            }
            item {
                val active = listOf(kind != "ALL", section != "ALL", show != "ALL").count { it }
                zw.gov.chipingerdc.shared.ui.SearchWithFilter("Search stand, shop, owner or phone", find, { find = it }, active, filtersOpen,
                    { filtersOpen = !filtersOpen }, onClear = { kind = "ALL"; section = "ALL"; show = "ALL" }) {
                    ChoicePicker("Show", listOf("ALL" to "All stands", "OWING" to "Not paid up", "PAID" to "Paid up", "UNREG" to "Not registered on app"), show) { show = it }
                    if (kinds.isNotEmpty()) ChoicePicker("Type of business", listOf("ALL" to "Every type of business") + kinds.map { it to it }, kind) { kind = it }
                    if (sections.isNotEmpty())
                        ChoicePicker("Section", listOf("ALL" to "Every section", areaId to "Commercial (centre)") + sections.map { it.id to "${it.kindLabel} – ${it.name}" }, section) { section = it }
                }
            }
            if (shown.isEmpty()) item { Empty("No stands.") }
            items(shown, key = { it.property.id }) { r ->
                val p = r.property
                Row(verticalAlignment = Alignment.CenterVertically) {
                    if (ctx.me.can("reminders.send")) Checkbox(checked = p.id in selected, onCheckedChange = { if (it) selected.add(p.id) else selected.remove(p.id) })
                    Row(Modifier.weight(1f)) {
                        RowCard(
                            "${p.standNumber} · ${p.businessName.ifBlank { p.accountName }}" + if (sections.isNotEmpty()) " · ${sectionName(p)}" else "",
                            buildString {
                                if (p.businessTypeName.isNotBlank()) append("${p.businessTypeName}\n")
                                append("${p.accountName} (${p.accountNumber}) ${p.accountPhone}")
                                if (r.rates > 0) append("\nRates USD ${money(r.rates.toString())}")
                                if (r.levies > 0) append(" · Levies USD ${money(r.levies.toString())}")
                                if (r.rent > 0) append(" · Rent USD ${money(r.rent.toString())}")
                                licenceWords[r.licence]?.takeIf { it.isNotBlank() }?.let { append("\n$it") }
                                if (!p.registered) append(" · not on app")
                            },
                            if (r.total > 0.005) "USD ${money(r.total.toString())}" else null,
                            when { r.ok -> "PAID UP"; r.total > 0.005 -> "OWING"; else -> "NO VALID LICENCE" }, if (r.ok) "PAID" else "URGENT",
                        ) { ctx.go(Screen.AccountDetail(p.account)) }
                    }
                }
                googleMapsLink(p.gps)?.let { link ->
                    val uri = androidx.compose.ui.platform.LocalUriHandler.current
                    Text("Stand ${p.standNumber} on Google Maps", color = CrdcColors.Blue, fontSize = 13.sp,
                        modifier = Modifier.fillMaxWidth().clickable { uri.openUri(link) }.padding(start = 48.dp, top = 2.dp, bottom = 4.dp))
                }
                if (r.total > 0.005 && ctx.me.can("receipt.create")) {
                    val bill = bills.filter { it.property == p.id && it.status in listOf("UNPAID", "PART") }.minByOrNull { it.dueDate ?: "" }
                    Text("✚ Record payment for this shop", color = CrdcColors.Green, fontSize = 13.sp,
                        modifier = Modifier.fillMaxWidth().clickable { ctx.go(Screen.NewReceiptFor(p.account, bill?.id)) }.bottomRule()
                            .padding(start = 48.dp, top = 2.dp, bottom = 8.dp))
                }
            }
            if (ctx.me.can("reminders.send")) item {
                SectionCard("Send payment reminders") {
                    Text(if (selected.isEmpty()) "No stands ticked – reminders go to every stand in this business centre that owes money or has no valid licence."
                    else "${selected.size} stand(s) ticked.", fontSize = 12.sp, color = CrdcColors.Muted)
                    Field("Extra line (optional)", extra, { extra = it })
                    sentNote?.let { InfoBox(it, CrdcColors.Success) }
                    PrimaryButton("Send by SMS & app notification", color = CrdcColors.Warning, onClick = {
                        sdk.enqueue("reminders.send", "Reminders – ${area?.name ?: ""}") {
                            if (selected.isEmpty()) put("area", areaId) else putJsonArray("properties") { selected.forEach { add(it) } }
                            put("extra", extra); put("campaign", "Reminder – ${area?.name ?: ""} (mobile)")
                        }
                        sentNote = "Reminders sent. Owners not on the app are invited to register."
                        selected.clear()
                    })
                }
            }
        }
    }
}

@Composable
fun ClaimsScreen(ctx: Ctx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val list by ctx.sdk.observe(Entities.CLAIMS, AccountClaim.serializer()).collectAsState(initial = emptyList())
    AppScreen("Stand registration requests", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (list.isEmpty()) item { Empty("No requests.") }
            items(list.sortedByDescending { it.status == "PENDING" }.matching(listQuery), key = { it.id }) { c ->
                RowCard("Stand ${c.standNumber} · ${c.areaName.ifBlank { c.location }}", "${c.reference} · ${c.userName} · ${c.businessName}\n" +
                    (if (c.matched.isNotBlank()) "Matches register: ${c.matched}" else "Not found in register"),
                    null, c.statusLabel, c.status, c.localNote, actions = rowActions(ctx, Screen.ClaimDetail(c.id))) { ctx.go(Screen.ClaimDetail(c.id)) }
            }
        }
    }
}

@Composable
fun ClaimDetailScreen(ctx: Ctx, id: String) {
    val c by ctx.sdk.observeOne(Entities.CLAIMS, id, AccountClaim.serializer()).collectAsState(initial = null)
    AppScreen("Stand claim", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        DeleteRow(ctx, Entities.CLAIMS, id)
        val cl = c ?: return@AppScreen Empty("Record not found.")
        ScrollColumn {
            SectionCard(cl.reference) {
                KeyValue("Client", cl.userName)
                KeyValue("Claim", cl.claimTypeLabel)
                KeyValue("Stand", "${cl.standNumber} · ${cl.areaName.ifBlank { cl.location }}")
                KeyValue("Business", cl.businessName)
                KeyValue("ID / phone given", "${cl.idNumber} · ${cl.phone}")
                KeyValue("Notes", cl.notes)
                KeyValue("Register match", cl.matched.ifBlank { "Not found in register" })
                KeyValue("Decision", cl.decisionNote)
                Row { StatusChip(cl.statusLabel, cl.status) }
                cl.localNote?.let { InfoBox(it) }
            }
            if (cl.status == "PENDING" && cl.localNote == null && ctx.me.can("claims.review")) {
                val buttons = buildList {
                    if (cl.matchedProperty != null) add("link" to "Approve – link to matched stand owner")
                    else add("create" to "Approve – register new account & stand")
                    add("reject" to "Reject")
                }
                ActionPanel("Verify & decide", listOf(FieldSpec("monthly_rates", "Monthly rates for a new stand (USD)", "number"),
                    FieldSpec("note", "Note to client", "multiline")), buttons) { action, v ->
                    ctx.sdk.markPending(Entities.CLAIMS, cl.id, "Processing")
                    ctx.sdk.enqueue("claim.decide", "Stand claim ${cl.reference}", Entities.CLAIMS, cl.id) {
                        put("claim", cl.id); put("approve", action != "reject"); put("create_account", action == "create")
                        put("note", v["note"] ?: ""); v["monthly_rates"]?.takeIf { it.isNotBlank() }?.let { put("monthly_rates", it) }
                    }
                }
            }
        }
    }
}

@Composable
fun LeasesScreen(ctx: Ctx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    var tab by remember { mutableStateOf("ACTIVE") }
    val list by ctx.sdk.observe(Entities.LEASES, Lease.serializer()).collectAsState(initial = emptyList())
    val today = Clock.System.now().toLocalDateTime(TimeZone.of("Africa/Harare")).date.toString()
    val withDays = list.map { it to leaseDaysLeft(it, today) }
    fun inTab(k: String, l: Lease, d: Int?) = when (k) {
        "ACTIVE" -> l.status == "ACTIVE" && (d == null || d >= 0)
        "EXPIRING" -> l.status == "ACTIVE" && d != null && d in 0..90
        "EXPIRED" -> l.status != "ACTIVE" || (d != null && d < 0)
        else -> true
    }
    val shown = withDays.filter { (l, d) -> inTab(tab, l, d) }.sortedBy { it.first.endDate }
    AppScreen("Leases of Council Premises", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        Tabs(listOf("ACTIVE" to "Active (${withDays.count { (l, d) -> inTab("ACTIVE", l, d) }})",
            "EXPIRING" to "Expiring Soon (${withDays.count { (l, d) -> inTab("EXPIRING", l, d) }})",
            "EXPIRED" to "Ended", "ALL" to "All"), tab) { tab = it }
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (shown.isEmpty()) item { Empty("No leases.") }
            items(shown.filter { it.first in list.matching(listQuery) }, key = { it.first.id }) { (l, d) ->
                val expiry = when {
                    l.status != "ACTIVE" || d == null -> null
                    d < 0 -> "Expired ${-d} day(s) ago – renew or end the lease"
                    d <= 90 -> "Expires in $d day(s)"
                    else -> null
                }
                RowCard(l.premisesName, "${l.number} · ${l.lesseeName} · ${l.purpose}\n${prettyDate(l.startDate)} – ${prettyDate(l.endDate)}",
                    "USD ${money(l.monthlyRent)}/m", if (expiry != null && d!! < 0) "Expired" else l.statusLabel, if (expiry != null && d!! < 0) "EXPIRED" else l.status, expiry)
            }
        }
    }
}

/** Days from [today] to the lease's end date (negative once it has ended); null if the date is missing. */
fun leaseDaysLeft(l: Lease, today: String): Int? = runCatching {
    kotlinx.datetime.LocalDate.parse(today).daysUntil(kotlinx.datetime.LocalDate.parse(l.endDate.take(10)))
}.getOrNull()
