package zw.gov.chipingerdc.client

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
import kotlinx.coroutines.launch
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.sp
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import zw.gov.chipingerdc.shared.model.Bill
import zw.gov.chipingerdc.shared.model.Certificate
import zw.gov.chipingerdc.shared.model.Choices
import zw.gov.chipingerdc.shared.model.Entities
import zw.gov.chipingerdc.shared.model.Property
import zw.gov.chipingerdc.shared.model.RevenueHead
import zw.gov.chipingerdc.shared.model.StandBeneficiary
import zw.gov.chipingerdc.shared.model.Tenancy
import zw.gov.chipingerdc.shared.ui.AppScreen
import zw.gov.chipingerdc.shared.ui.ChoicePicker
import zw.gov.chipingerdc.shared.ui.CrdcColors
import zw.gov.chipingerdc.shared.ui.Empty
import zw.gov.chipingerdc.shared.ui.Field
import zw.gov.chipingerdc.shared.ui.KeyValue
import zw.gov.chipingerdc.shared.ui.ListScreen
import zw.gov.chipingerdc.shared.ui.Picker
import zw.gov.chipingerdc.shared.ui.PrimaryButton
import zw.gov.chipingerdc.shared.ui.ScrollColumn
import zw.gov.chipingerdc.shared.ui.SecondaryButton
import zw.gov.chipingerdc.shared.ui.SectionCard
import zw.gov.chipingerdc.shared.ui.StatusChip
import zw.gov.chipingerdc.shared.ui.money
import zw.gov.chipingerdc.shared.ui.prettyDate

private val FEE_HEADS = mapOf("RESIDENCE" to "CERT-RES", "CLEARANCE" to "CERT-CLR", "OWNERSHIP" to "CERT-OWN", "CESSION" to "CESSION")
private val NEEDS_STAND = setOf("CLEARANCE", "OWNERSHIP", "CESSION")
/** Same list as the website. */
private val PURPOSES = listOf("Bank account", "School enrolment", "Passport / national ID", "Employment", "Mobile line registration", "Court / legal",
    "Utility connection", "Other")

@Composable
fun CertificatesScreen(ctx: CCtx) {
    var listQuery by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    val list by ctx.sdk.observe(Entities.CERTIFICATES, Certificate.serializer()).collectAsState(initial = emptyList())
    val bills by ctx.sdk.observe(Entities.BILLS, Bill.serializer()).collectAsState(initial = emptyList())
    AppScreen("Letters & certificates", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ListScreen {
            item { ListSearch(listQuery) { listQuery = it } }
            item { zw.gov.chipingerdc.shared.ui.ObjectTools { PrimaryButton("Request proof of residence", onClick = { ctx.go(CScreen.RequestCertificate) }) } }
            if (list.isEmpty()) item { Empty("No letters or certificates.") }
            items(list.sortedByDescending { it.createdAt }.matching(listQuery), key = { it.id }) { c ->
                val actions = buildList {
                    if (c.status == "ISSUED") add(zw.gov.chipingerdc.shared.ui.ItemAction("View / print") { ctx.go(CScreen.CertificateView(c.id)) })
                    add(zw.gov.chipingerdc.shared.ui.shareAction("${c.kindLabel} ${c.reference} – ${c.statusLabel}\nChipinge Rural District Council"))
                    if (c.canDelete) add(zw.gov.chipingerdc.shared.ui.deleteAction("request ${c.reference}") {
                        ctx.sdk.deleteRecord(Entities.CERTIFICATES, c.id, "Delete ${c.kindLabel} ${c.reference}", it)
                    })
                }
                zw.gov.chipingerdc.shared.ui.LongPressItem(actions, null) { _ -> SectionCard(c.kindLabel.ifBlank { c.kind }) {
                    Text(listOf(c.reference, c.subjectName.takeIf { it.isNotBlank() }?.let { "for $it" } ?: "", c.propertyLabel.ifBlank { c.address }, c.purpose,
                        c.otherPartyName).filter { it.isNotBlank() }.joinToString(" · "),
                        fontSize = 12.sp, color = CrdcColors.Muted)
                    Row { StatusChip(c.statusLabel.ifBlank { "Processing" }, c.status) }
                    when (c.status) {
                        "FEE_DUE" -> if (c.feeBill != null && bills.firstOrNull { it.id == c.feeBill }?.status != "PAID")
                            KeyValue("Fee outstanding", "USD ${money(c.fee ?: "0")}")
                        "ISSUED" -> {
                            KeyValue("No.", c.number)
                            c.validUntil?.let { KeyValue("Valid until", prettyDate(it)) }
                            SecondaryButton("Print", { ctx.go(CScreen.CertificateView(c.id)) })
                        }
                        "REJECTED" -> KeyValue("Reason", c.decisionNote)
                    }
                } }
            }
        }
    }
}

@Composable
fun RequestCertificateScreen(ctx: CCtx) {
    val props by ctx.sdk.observe(Entities.PROPERTIES, Property.serializer()).collectAsState(initial = emptyList())
    val rented by ctx.sdk.observe(Entities.TENANCIES, Tenancy.serializer()).collectAsState(initial = emptyList())
    val heads by ctx.sdk.observe(Entities.REVENUE_HEADS, RevenueHead.serializer()).collectAsState(initial = emptyList())
    var kind by remember { mutableStateOf("RESIDENCE") }
    var standNo by remember { mutableStateOf("") }
    var address by remember { mutableStateOf("") }
    var purposeChoice by remember { mutableStateOf("") }
    var purposeOther by remember { mutableStateOf("") }
    val purpose = if (purposeChoice == "Other") purposeOther.trim() else purposeChoice
    var otherName by remember { mutableStateOf("") }
    var otherId by remember { mutableStateOf("") }
    var date by remember { mutableStateOf("") }
    var cemetery by remember { mutableStateOf("") }
    val people by ctx.sdk.observe(Entities.STAND_BENEFICIARIES, StandBeneficiary.serializer()).collectAsState(initial = emptyList())
    var forWho by remember { mutableStateOf("ME") }
    var sFirst by remember { mutableStateOf(ctx.me.firstName) }
    var sLast by remember { mutableStateOf(ctx.me.lastName) }
    var sName by remember { mutableStateOf("") }
    var sId by remember { mutableStateOf(ctx.me.nationalId) }
    var sPhone by remember { mutableStateOf("") }
    var sRel by remember { mutableStateOf("CHILD") }
    // the stand the resident typed, if it is one of theirs (owned, or rented for a proof of residence)
    val typed = cleanStand(standNo)
    val owned = props.map { it.id to it.standNumber }
    val places = if (kind == "RESIDENCE") owned + rented.filter { it.isActive }.map { it.property to it.standNumber } else owned
    val place = places.firstOrNull { typed.isNotBlank() && cleanStand(it.second) == typed }
    val fee = heads.firstOrNull { it.code == FEE_HEADS[kind] }?.defaultAmount
    val dateOk = date.isBlank() || Regex("""\d{4}-\d{2}-\d{2}""").matches(date)
    val ok = dateOk && when (kind) {
        "RESIDENCE" -> (typed.isNotBlank() || address.isNotBlank()) && sFirst.isNotBlank() && sLast.isNotBlank() && sId.isNotBlank() &&
            (forWho == "ME" || place != null)
        "CESSION" -> typed.isNotBlank() && otherName.isNotBlank() && otherId.isNotBlank()
        else -> typed.isNotBlank()
    }
    AppScreen(if (kind == "RESIDENCE") "Request proof of residence" else "Request a letter or certificate", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        ScrollColumn {
            ChoicePicker("Document", Choices.certificateKinds, kind) { kind = it }
            Field("Stand number", standNo, { standNo = it.uppercase(); forWho = "ME" })
            when (kind) {
                "RESIDENCE" -> {
                    val onStand = people.filter { it.property == place?.first && it.isActive }
                    val whoChoices = listOf("ME" to "Me (${ctx.me.fullName})") + onStand.map { it.id to "${it.fullName} – ${it.relationshipLabel}" } +
                        (if (place != null) listOf("NEW" to "Another person on the property") else emptyList())
                    ChoicePicker("Issued to", whoChoices, forWho) { who ->
                        forWho = who
                        val b = onStand.firstOrNull { it.id == who }
                        when {
                            who == "ME" -> { sFirst = ctx.me.firstName; sLast = ctx.me.lastName; sId = ctx.me.nationalId; sPhone = ctx.me.phone }
                            b != null -> { sFirst = b.fullName.substringBeforeLast(" "); sLast = b.fullName.substringAfterLast(" ", ""); sId = b.nationalId; sPhone = b.phone; sRel = b.relationship }
                            else -> { sFirst = ""; sLast = ""; sId = ""; sPhone = "" }
                        }
                    }
                    Field("First name", sFirst, { sFirst = it })
                    Field("Surname", sLast, { sLast = it })
                    Field("National ID number", sId, { sId = it.uppercase() })
                    if (forWho == "NEW") {
                        Field("Mobile number", sPhone, { sPhone = it })
                        ChoicePicker("Relationship to holder", Choices.relationships2, sRel) { sRel = it }
                    }
                    if (typed.isBlank()) Field("Residential address", address, { address = it })
                }
                "CESSION" -> {
                    Field("New owner – full name", otherName, { otherName = it })
                    Field("New owner – National ID number", otherId, { otherId = it })
                    Field("Date of agreement of sale (YYYY-MM-DD)", date, { date = it })
                }
            }
            if (kind != "CESSION") {
                ChoicePicker("Purpose", listOf("" to "—") + PURPOSES.map { it to it }, purposeChoice) { purposeChoice = it }
                if (purposeChoice == "Other") Field("Purpose (other)", purposeOther, { purposeOther = it })
            }
            fee?.takeIf { (it.toDoubleOrNull() ?: 0.0) > 0 }?.let { KeyValue("Fee", "USD ${money(it)}") }
            PrimaryButton("Submit", enabled = ok, onClick = {
                val id = ctx.sdk.newId()
                val label = Choices.certificateKinds.first { it.first == kind }.second
                val opt = buildJsonObject {
                    put("id", id); put("reference", "(sending)"); put("kind", kind); put("kind_label", label); put("purpose", purpose)
                    put("address", address); put("other_party_name", otherName); put("status", if (kind == "RESIDENCE") "PROCESSING" else "FEE_DUE"); put("status_label", "Submitting")
                    put("property_label", if (typed.isNotBlank()) "Stand $typed" else ""); put("created_at", ctx.sdk.nowIso()); put("updated_at", ctx.sdk.nowIso())
                    put("subject_name", "${sFirst.trim()} ${sLast.trim()}".trim())
                }
                ctx.sdk.enqueue("certificate.request", label, Entities.CERTIFICATES, id, opt) {
                    put("id", id); put("kind", kind); if (typed.isNotBlank()) put("stand_number", typed); put("address", address); put("purpose", purpose)
                    put("other_party_name", otherName); put("other_party_id", otherId); if (date.isNotBlank()) put("event_date", date); put("place", cemetery)
                    if (kind == "RESIDENCE") {
                        put("subject_name", "${sFirst.trim()} ${sLast.trim()}".trim()); put("subject_id", sId.trim()); put("subject_phone", sPhone)
                        when (forWho) {
                            "ME" -> put("for_self", true)
                            "NEW" -> put("subject_relationship", sRel)
                            else -> put("beneficiary", forWho)
                        }
                    }
                }
                if (kind == "RESIDENCE" && forWho == "NEW") ctx.sdk.store.resetCursor(Entities.STAND_BENEFICIARIES)
                listOf(Entities.ACCOUNTS, Entities.BILLS).forEach { ctx.sdk.store.resetCursor(it) }
                ctx.back()
            })
        }
    }
}


/** "Stand 612", " 612 " and "stand no. 612" are all stand 612 (same rule as the council system). */
internal fun cleanStand(value: String): String {
    var v = value.trim().split(Regex("\\s+")).filter { it.isNotEmpty() }.joinToString(" ")
    for (prefix in listOf("stand number", "stand no.", "stand no", "stand")) {
        if (v.lowercase().startsWith("$prefix ")) { v = v.substring(prefix.length + 1); break }
    }
    return v.trim().uppercase()
}
