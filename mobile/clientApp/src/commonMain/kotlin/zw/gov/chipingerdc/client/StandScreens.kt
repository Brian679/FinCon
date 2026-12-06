package zw.gov.chipingerdc.client

import zw.gov.chipingerdc.shared.ui.ListSearch
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import zw.gov.chipingerdc.shared.model.Bill
import zw.gov.chipingerdc.shared.model.Entities
import zw.gov.chipingerdc.shared.model.Lease
import zw.gov.chipingerdc.shared.model.Licence
import zw.gov.chipingerdc.shared.model.Property
import zw.gov.chipingerdc.shared.model.Receipt
import zw.gov.chipingerdc.shared.model.Tenancy
import zw.gov.chipingerdc.shared.ui.AppScreen
import zw.gov.chipingerdc.shared.ui.CrdcColors
import zw.gov.chipingerdc.shared.ui.Empty
import zw.gov.chipingerdc.shared.ui.Field
import zw.gov.chipingerdc.shared.ui.InfoBox
import zw.gov.chipingerdc.shared.ui.KeyValue
import zw.gov.chipingerdc.shared.ui.ListScreen
import zw.gov.chipingerdc.shared.ui.PrimaryButton
import zw.gov.chipingerdc.shared.ui.RowCard
import zw.gov.chipingerdc.shared.ui.ScrollColumn
import zw.gov.chipingerdc.shared.ui.SecondaryButton
import zw.gov.chipingerdc.shared.ui.SectionCard
import zw.gov.chipingerdc.shared.ui.money
import zw.gov.chipingerdc.shared.ui.prettyDate
import zw.gov.chipingerdc.shared.ui.userError

private fun String.amt() = toDoubleOrNull() ?: 0.0
private fun Bill.open() = status in listOf("UNPAID", "PART") && outstanding.amt() > 0

/** A property the resident holds: owned (on a linked account), rented, or leased from the council. */
data class Holding(val propertyId: String, val account: String, val title: String, val subtitle: String, val role: String, val property: Property?)

@Composable
fun observeHoldings(ctx: CCtx): List<Holding> {
    val sdk = ctx.sdk
    val props by sdk.observe(Entities.PROPERTIES, Property.serializer()).collectAsState(initial = emptyList())
    val rented by sdk.observe(Entities.TENANCIES, Tenancy.serializer()).collectAsState(initial = emptyList())
    val leases by sdk.observe(Entities.LEASES, Lease.serializer()).collectAsState(initial = emptyList())
    val out = mutableListOf<Holding>()
    props.sortedBy { it.standNumber }.forEach { p ->
        val kind = if (p.hectares != null || p.landUse == "AGR") "Farm" else "Stand"
        out += Holding(p.id, p.account, "$kind ${p.standNumber}, ${p.location}",
            listOf(p.businessName, p.areaName.ifBlank { p.location }, p.accountNumber).filter { it.isNotBlank() }.joinToString(" · "), "Owner", p)
    }
    rented.filter { it.isActive }.forEach { t ->
        if (out.none { it.propertyId == t.property && it.account == t.tenant })
            out += Holding(t.property, t.tenant, "Stand ${t.standNumber}, ${t.location}",
                listOf(t.businessName, t.areaName.ifBlank { t.location }, t.tenantAccountNumber).filter { it.isNotBlank() }.joinToString(" · "), "Tenant", null)
    }
    leases.forEach { l ->
        if (out.none { it.propertyId == l.premises && it.account == l.lessee })
            out += Holding(l.premises, l.lessee, l.premisesName, "${l.number} · ${l.purpose}", "Lease ${l.number}", null)
    }
    return out
}

/** My properties: every property linked to the resident, with its outstanding balance. */
@Composable
fun MyStandsScreen(ctx: CCtx) {
    var listQuery by remember { mutableStateOf("") }
    val bills by ctx.sdk.observe(Entities.BILLS, Bill.serializer()).collectAsState(initial = emptyList())
    val holdings = observeHoldings(ctx)
    AppScreen("My properties", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        zw.gov.chipingerdc.shared.ui.TopAction { PrimaryButton("Link a property", onClick = { ctx.go(CScreen.LinkProperty) }) }
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            if (holdings.isEmpty()) item { Empty("No linked properties.") }
            items(holdings.filter { listQuery.isBlank() || (it.title + " " + it.subtitle).contains(listQuery.trim(), ignoreCase = true) },
                key = { it.propertyId + it.account }) { h ->
                val owing = bills.filter { it.property == h.propertyId && it.account == h.account && it.open() }.sumOf { it.outstanding.amt() }
                RowCard(h.title, "${h.subtitle}\n${h.role}", "USD ${money(owing.toString())}", null, null) {
                    ctx.go(CScreen.PropertyDetail(h.propertyId, h.account))
                }
            }
        }
    }
}

/** One property: details, outstanding balance, every bill and payment, and its licences. */
@Composable
fun PropertyScreen(ctx: CCtx, propertyId: String, accountId: String) {
    val sdk = ctx.sdk
    val bills by sdk.observe(Entities.BILLS, Bill.serializer()).collectAsState(initial = emptyList())
    val receipts by sdk.observe(Entities.RECEIPTS, Receipt.serializer()).collectAsState(initial = emptyList())
    val licences by sdk.observe(Entities.LICENCES, Licence.serializer()).collectAsState(initial = emptyList())
    val h = observeHoldings(ctx).firstOrNull { it.propertyId == propertyId && it.account == accountId }
    AppScreen(h?.title ?: "Property", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        if (h == null) return@AppScreen Empty("Property not available.")
        val mine = bills.filter { it.property == propertyId && it.account == accountId && it.status != "CANCELLED" }
            .sortedByDescending { it.issueDate }
        val open = mine.filter { it.open() }
        val owing = open.sumOf { it.outstanding.amt() }
        val ids = mine.map { it.id }.toSet()
        val paid = receipts.filter { it.bill in ids && it.status != "VOIDED" }.sortedByDescending { it.createdAt }
        ScrollColumn {
            SectionCard("Outstanding") {
                Text("USD ${money(owing.toString())}", fontSize = 24.sp, fontWeight = FontWeight.Bold,
                    color = if (owing > 0) CrdcColors.Danger else CrdcColors.Green)
                if (open.isNotEmpty()) zw.gov.chipingerdc.shared.ui.ObjectTools { PrimaryButton("Pay", onClick = { ctx.go(CScreen.PayBills(open.map { it.id })) }) }
            }
            SectionCard("Details") {
                val p = h.property
                KeyValue("Holder", h.role)
                if (p != null) {
                    KeyValue("Account", "${p.accountNumber} · ${p.accountName}")
                    KeyValue("Stand / farm", p.standNumber)
                    KeyValue("Location", p.areaName.ifBlank { p.location })
                    p.ward?.let { KeyValue("Ward", it.toString()) }
                    if (p.landUseLabel.isNotBlank()) KeyValue("Land use", p.landUseLabel)
                    p.hectares?.let { KeyValue("Size", "$it ha") }
                    if (p.businessName.isNotBlank()) KeyValue("Business", p.businessName)
                    if (p.monthlyRates.amt() > 0) KeyValue("Monthly rates", "USD ${money(p.monthlyRates)}")
                } else KeyValue("Property", h.subtitle)
                zw.gov.chipingerdc.shared.ui.ObjectTools { SecondaryButton("People on this property", { ctx.go(CScreen.StandPeople(propertyId, h.title)) }) }
            }
            SectionCard("Bills") {
                if (mine.isEmpty()) Text("No bills.", color = CrdcColors.Muted)
                mine.forEach { b ->
                    RowCard(b.description.ifBlank { b.number }, "${b.number} · ${prettyDate(b.issueDate)}" +
                        if (b.outstanding.amt() > 0) " · outstanding USD ${money(b.outstanding)}" else "",
                        "USD ${money(b.amount)}", b.statusLabel.ifBlank { b.status }, if (b.status == "PAID") "PAID" else "WAITING")
                }
            }
            SectionCard("Payments") {
                if (paid.isEmpty()) Text("No payments.", color = CrdcColors.Muted)
                paid.forEach { r ->
                    RowCard(r.revenueHeadName, "${r.number} · ${prettyDate(r.createdAt)} · ${r.methodLabel}", "${r.currency} ${money(r.amount)}") {
                        ctx.go(CScreen.Receipt(r.id))
                    }
                }
            }
            val lics = licences.filter { it.property == propertyId }
            if (lics.isNotEmpty()) SectionCard("Licences") {
                lics.forEach { l ->
                    RowCard(l.businessName, "${l.number} · ${l.licenceTypeLabel}" + (l.expiryDate?.let { " · expires ${prettyDate(it)}" } ?: ""),
                        null, l.statusLabel, l.status)
                }
            }
        }
    }
}

/** Link a property with its 12-digit property code. */
@Composable
fun LinkPropertyForm(ctx: CCtx, onLinked: () -> Unit = {}) {
    var code by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    val digits = code.filter { it.isDigit() }
    Field("Property code", code, { v -> code = v.filter { it.isDigit() || it == ' ' }.take(16); error = null }, number = true)
    error?.let { InfoBox(it, CrdcColors.Danger) }
    PrimaryButton("Link property", busy = busy, enabled = digits.length == 12, onClick = {
        busy = true; error = null
        scope.launch {
            runCatching {
                val r = ctx.sdk.postJson("stands/link-code/", buildJsonObject { put("code", digits); put("id", ctx.sdk.newId()) })
                (r["account"] as? JsonObject)?.let { ctx.sdk.store.upsert(Entities.ACCOUNTS, it) }
                (r["claim"] as? JsonObject)?.let { ctx.sdk.store.upsert(Entities.CLAIMS, it) }
                listOf(Entities.ACCOUNTS, Entities.PROPERTIES, Entities.BILLS, Entities.RECEIPTS, Entities.LICENCES).forEach { ctx.sdk.store.resetCursor(it) }
                code = ""
                ctx.sdk.sync.sync()
            }.onSuccess { onLinked() }.onFailure { error = userError(it) }
            busy = false
        }
    })
}

@Composable
fun LinkPropertyScreen(ctx: CCtx) {
    AppScreen("Link a property", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn { LinkPropertyForm(ctx) { ctx.back() } }
    }
}
