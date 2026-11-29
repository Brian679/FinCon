package zw.gov.chipingerdc.council

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.serialization.json.put
import zw.gov.chipingerdc.shared.model.Choices
import zw.gov.chipingerdc.shared.model.Entities
import zw.gov.chipingerdc.shared.model.FundsRequest
import zw.gov.chipingerdc.shared.model.Requisition
import zw.gov.chipingerdc.shared.ui.ActionPanel
import zw.gov.chipingerdc.shared.ui.AppScreen
import zw.gov.chipingerdc.shared.ui.CrdcColors
import zw.gov.chipingerdc.shared.ui.DecisionPanel
import zw.gov.chipingerdc.shared.ui.Empty
import zw.gov.chipingerdc.shared.ui.FieldSpec
import zw.gov.chipingerdc.shared.ui.InfoBox
import zw.gov.chipingerdc.shared.ui.KeyValue
import zw.gov.chipingerdc.shared.ui.Message
import zw.gov.chipingerdc.shared.ui.MessageKind
import zw.gov.chipingerdc.shared.ui.PrimaryButton
import zw.gov.chipingerdc.shared.ui.ScrollColumn
import zw.gov.chipingerdc.shared.ui.SecondaryButton
import zw.gov.chipingerdc.shared.ui.SectionCard
import zw.gov.chipingerdc.shared.ui.StatusChip
import zw.gov.chipingerdc.shared.ui.bottomRule
import zw.gov.chipingerdc.shared.ui.money
import zw.gov.chipingerdc.shared.ui.prettyDate

/** A row that opens another screen. */
@Composable
fun OpenRow(label: String, detail: String = "", onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().bottomRule().clickable(onClick = onClick).padding(vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f), fontSize = 15.sp, color = CrdcColors.Blue)
        if (detail.isNotBlank()) Text(detail, fontSize = 13.sp, color = CrdcColors.Muted, maxLines = 1, modifier = Modifier.padding(horizontal = 8.dp))
        Text("›", fontSize = 18.sp, color = CrdcColors.Muted)
    }
}

private fun funds(ctx: Ctx, r: FundsRequest, action: String, comment: String, note: String) {
    ctx.sdk.markPending(Entities.FUNDS_REQUESTS, r.id, note)
    ctx.sdk.enqueue("funds.action", "${r.reference}: $action", Entities.FUNDS_REQUESTS, r.id) {
        put("id", r.id); put("action", action); put("comment", comment)
    }
}

private fun canFiles(me: zw.gov.chipingerdc.shared.model.Me, r: FundsRequest) =
    r.localNote == null && r.status !in listOf("PAID", "COMPLETED", "REJECTED", "CANCELLED") &&
        (r.requestedBy == me.id || me.can("procurement.order", "voucher.prepare", "funds.accountant_approve"))

private fun canConfirm(me: zw.gov.chipingerdc.shared.model.Me, r: FundsRequest) =
    r.status == "P_CONF" && r.localNote == null && (r.requestedBy == me.id || me.can("procurement.order"))

// ================================================================ request for funds
@Composable
fun FundsDetailScreen(ctx: Ctx, id: String) {
    val me = ctx.me
    val rr by ctx.sdk.observeOne(Entities.FUNDS_REQUESTS, id, FundsRequest.serializer()).collectAsState(initial = null)
    AppScreen("Request for funds", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        val r = rr ?: return@AppScreen Empty("Not found")
        val mine = r.requestedBy == me.id
        ScrollColumn {
            SectionCard(r.reference) {
                Text(r.title, fontSize = 16.sp, fontWeight = FontWeight.SemiBold)
                KeyValue("Amount", "${r.currency} ${money(r.total)}")
                KeyValue("Requested by", "${r.requestedByName} · ${r.departmentLabel}")
                Row { StatusChip(r.statusLabel, r.status) }
                if (r.isOpen) KeyValue("Now with", r.whereNow + if (r.daysWaiting > 0) " – ${r.daysWaiting} day(s)" else "")
                r.localNote?.let { InfoBox(it) }
                if (r.decisionNote.isNotBlank()) Message(r.decisionNote, if (r.status == "RETURNED") MessageKind.WARNING else MessageKind.ERROR)
            }
            if (r.payeeDiffers) Message("Payment goes to ${r.payeeName}, not to the requester.", MessageKind.ERROR)
            // what this officer can do now
            fundsStage(me, r)?.let { PrimaryButton("Approve or return", onClick = { ctx.go(Screen.FundsPart(r.id, "decide")) }) }
            if (canPreparePayment(me, r)) PrimaryButton("Prepare payment voucher", onClick = { ctx.go(Screen.FundsPart(r.id, "pay")) })
            if (canPayTravel(me, r)) PrimaryButton("Pay T&S", onClick = { ctx.go(Screen.FundsPart(r.id, "paytravel")) })
            if (canConfirm(me, r)) PrimaryButton("Confirm purchase", onClick = { ctx.go(Screen.FundsPart(r.id, "confirm")) })
            if (mine && r.status in listOf("RETURNED", "DRAFT")) PrimaryButton(if (r.status == "DRAFT") "Submit for approval" else "Resubmit for approval",
                enabled = r.requestType !in PURCHASE_TYPES || r.attachments.isNotEmpty(), onClick = { funds(ctx, r, "submit", "", "Submission queued") })
            SectionCard("Open") {
                OpenRow("Track request") { ctx.go(Screen.FundsPart(r.id, "track")) }
                OpenRow("Details & items", "${r.lines.size} item(s)") { ctx.go(Screen.FundsPart(r.id, "details")) }
                OpenRow("Quotations, invoices & evidence", "${r.attachments.size}") { ctx.go(Screen.FundsPart(r.id, "files")) }
                if (r.history.isNotEmpty()) OpenRow("History", "${r.history.size}") { ctx.go(Screen.FundsPart(r.id, "history")) }
            }
            if (r.isOpen && me.id !in r.deciders && (mine || (me.isHead && me.department == r.department)))
                SecondaryButton("Send reminder", { ctx.go(Screen.FundsPart(r.id, "remind")) })
            if (mine && r.status in listOf("P_HOD", "P_PROC", "P_ADMIN", "P_CEO", "P_ACC", "P_TREAS", "RETURNED"))
                SecondaryButton("Cancel request", { funds(ctx, r, "cancel", "", "Cancellation queued") })
        }
    }
}

@Composable
fun FundsPartScreen(ctx: Ctx, id: String, part: String) {
    val me = ctx.me
    val rr by ctx.sdk.observeOne(Entities.FUNDS_REQUESTS, id, FundsRequest.serializer()).collectAsState(initial = null)
    val title = when (part) {
        "track" -> "Track request"; "details" -> "Details & items"; "files" -> "Quotations, invoices & evidence"; "history" -> "History"
        "decide" -> "Approve or return"; "pay" -> "Prepare payment voucher"; "paytravel" -> "Pay T&S"; "confirm" -> "Confirm purchase"; "remind" -> "Send reminder"; else -> "Request"
    }
    AppScreen(title, onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        val r = rr ?: return@AppScreen Empty("Not found")
        ScrollColumn {
            Text("${r.reference} · ${r.title} · ${r.currency} ${money(r.total)}", fontSize = 13.sp, color = CrdcColors.Muted)
            when (part) {
                "track" -> SectionCard("Where is it now?") {
                    if (r.isOpen) Text("Now: ${r.whereNow}", fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                    RouteTracker(r.route)
                }
                "details" -> {
                    SectionCard("Details") {
                        KeyValue("Type", r.requestTypeLabel)
                        KeyValue("Department", r.departmentLabel)
                        KeyValue("Requested by", r.requestedByName)
                        KeyValue("Purpose", r.purpose)
                        if (r.destination.isNotBlank()) KeyValue("Destination", r.destination)
                        if (r.departDate != null) KeyValue("Travel dates", "${r.departDate} – ${r.returnDate ?: ""}")
                        if (r.travellers.isNotBlank()) KeyValue("Officers travelling", r.travellers)
                        r.neededBy?.let { KeyValue("Needed by", it) }
                        KeyValue("Pay to", r.payeeName.ifBlank { r.requestedByName } + " · " + r.paymentMethodLabel)
                        if (r.paymentDetails.isNotBlank()) KeyValue("Bank / mobile money", r.paymentDetails)
                        r.voucherNumber?.takeIf { it.isNotBlank() }?.let { KeyValue("Payment voucher", "$it – ${r.voucherStatus}") }
                    }
                    SectionCard("What is requested") {
                        r.lines.forEach { KeyValue("${it.quantity.removeSuffix(".00")} × ${it.description} @ ${money(it.unitCost)}", money(it.total)) }
                        KeyValue("Total", "${r.currency} ${money(r.total)}")
                    }
                }
                "files" -> FilesCard(ctx.sdk, "funds", r.id, r.attachments, canFiles(me, r),
                    when { r.status == "P_CONF" -> "INVOICE"; r.status in listOf("DRAFT", "RETURNED") && r.requestType in PURCHASE_TYPES -> "QUOTE"; else -> "EVIDENCE" })
                "history" -> SectionCard("History") {
                    r.history.forEach { h ->
                        Column(Modifier.fillMaxWidth().bottomRule().padding(vertical = 6.dp)) {
                            Text("${h.stage} – ${h.decision.lowercase().replaceFirstChar { it.uppercase() }}", fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                            Text("${h.user} · ${prettyDate(h.`when`)}", fontSize = 12.sp, color = CrdcColors.Muted)
                            if (h.comment.isNotBlank()) Text(h.comment, fontSize = 12.sp)
                        }
                    }
                }
                "decide" -> fundsStage(me, r)?.let { stage ->
                    ActionPanel("Your decision – $stage", listOf(FieldSpec("comment", "Comment (required to return or reject)", "multiline")),
                        listOf("approve" to "Approve", "return" to "Return for changes", "reject" to "Reject")) { a, v ->
                        funds(ctx, r, a, v["comment"] ?: "", "Decision queued: $a"); ctx.back()
                    }
                } ?: Empty("Nothing waiting for you.")
                "pay" -> if (canPreparePayment(me, r)) ActionPanel("Payment voucher",
                    listOf(FieldSpec("method", "Payment method", "choice", Choices.fundsPayment, r.paymentMethod)), listOf("pay" to "Prepare payment voucher")) { _, v ->
                    ctx.sdk.markPending(Entities.FUNDS_REQUESTS, r.id, "Payment voucher queued")
                    ctx.sdk.enqueue("funds.action", "${r.reference}: prepare payment", Entities.FUNDS_REQUESTS, r.id) {
                        put("id", r.id); put("action", "pay"); put("method", v["method"] ?: r.paymentMethod)
                    }
                    ctx.back()
                } else Empty("Nothing to do.")
                "paytravel" -> if (canPayTravel(me, r)) {
                    val banks by ctx.sdk.observe(Entities.BANK_ACCOUNTS, zw.gov.chipingerdc.shared.model.BankAccount.serializer()).collectAsState(initial = emptyList())
                    ActionPanel("Pay the T&S", listOf(
                        FieldSpec("method", "Payment method", "choice", Choices.fundsPayment, r.paymentMethod),
                        FieldSpec("bank", "Pay from", "choice", banks.filter { it.currency == r.currency && it.isActive }.map { it.id to it.name }),
                        FieldSpec("ref", "Reference (cash receipt / RTGS / EcoCash)")), listOf("pay" to "Pay T&S")) { _, v ->
                        ctx.sdk.markPending(Entities.FUNDS_REQUESTS, r.id, "Payment queued")
                        ctx.sdk.enqueue("funds.action", "${r.reference}: pay T&S", Entities.FUNDS_REQUESTS, r.id) {
                            put("id", r.id); put("action", "pay_travel"); put("method", v["method"] ?: r.paymentMethod)
                            put("bank_account", v["bank"] ?: ""); put("payment_reference", v["ref"] ?: "")
                        }
                        ctx.back()
                    }
                } else Empty("Nothing to pay.")
                "confirm" -> if (canConfirm(me, r)) {
                    FilesCard(ctx.sdk, "funds", r.id, r.attachments, true, "INVOICE")
                    ActionPanel("Confirm the purchase", listOf(FieldSpec("comment", "Note (e.g. 400 litres delivered to the depot)")),
                        listOf("confirm" to "Confirm purchase")) { _, v -> funds(ctx, r, "confirm", v["comment"] ?: "", "Confirmation queued"); ctx.back() }
                } else Empty("Nothing to confirm.")
                "remind" -> ActionPanel("Reminder", listOf(FieldSpec("comment", "Message (optional)")), listOf("remind" to "Send reminder")) { _, v ->
                    funds(ctx, r, "remind", v["comment"] ?: "", "Reminder queued"); ctx.back()
                }
            }
        }
    }
}

// ===================================================================== requisitions
@Composable
fun RequisitionDetailScreen(ctx: Ctx, id: String) {
    val r by ctx.sdk.observeOne(Entities.REQUISITIONS, id, Requisition.serializer()).collectAsState(initial = null)
    AppScreen("Requisition", onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        val req = r ?: return@AppScreen Empty("Not found")
        ScrollColumn {
            SectionCard(req.number) {
                Text(req.purpose, fontSize = 16.sp, fontWeight = FontWeight.SemiBold)
                KeyValue("Total", "USD ${money(req.total)}")
                KeyValue("Requested by", "${req.requestedByName} · ${req.departmentLabel}")
                Row { StatusChip(req.statusLabel, req.status) }
                if (req.whereNow.isNotBlank()) KeyValue("Now with", req.whereNow)
                req.localNote?.let { InfoBox(it) }
                if (req.rejectionReason.isNotBlank()) Message(req.rejectionReason, MessageKind.ERROR)
            }
            requisitionStage(ctx.me, req)?.let { PrimaryButton("Approve or reject", onClick = { ctx.go(Screen.RequisitionPart(req.id, "decide")) }) }
            if (requisitionReady(req) && ctx.me.can("procurement.order") && req.localNote == null)
                PrimaryButton("Issue purchase order", onClick = { ctx.go(Screen.RequisitionPart(req.id, "order")) })
            SectionCard("Open") {
                OpenRow("Track requisition") { ctx.go(Screen.RequisitionPart(req.id, "track")) }
                OpenRow("Items", "${req.items.size}") { ctx.go(Screen.RequisitionPart(req.id, "items")) }
            }
        }
    }
}

@Composable
fun RequisitionPartScreen(ctx: Ctx, id: String, part: String) {
    val r by ctx.sdk.observeOne(Entities.REQUISITIONS, id, Requisition.serializer()).collectAsState(initial = null)
    val title = when (part) { "track" -> "Track requisition"; "items" -> "Items"; "decide" -> "Approve or reject"; "order" -> "Issue purchase order"; else -> "Requisition" }
    AppScreen(title, onBack = ctx::back, sync = ctx.sync, pending = ctx.pending, onSync = ctx::syncNow) {
        val req = r ?: return@AppScreen Empty("Not found")
        ScrollColumn {
            Text("${req.number} · ${req.purpose} · USD ${money(req.total)}", fontSize = 13.sp, color = CrdcColors.Muted)
            when (part) {
                "track" -> SectionCard("Where is it now?") {
                    if (req.whereNow.isNotBlank()) Text("Now: ${req.whereNow}", fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                    RouteTracker(req.route)
                }
                "items" -> SectionCard("Items") {
                    req.items.forEach { KeyValue("${it.quantity} × ${it.description}", "$${money(it.total)}") }
                    KeyValue("Total", "USD ${money(req.total)}")
                }
                "decide" -> requisitionStage(ctx.me, req)?.let { stage ->
                    DecisionPanel("Your decision: $stage") { ok, comment ->
                        ctx.sdk.markPending(Entities.REQUISITIONS, req.id, "Decision queued")
                        ctx.sdk.enqueue("requisition.decide", "Requisition ${req.number}: ${if (ok) "approve" else "reject"}", Entities.REQUISITIONS, req.id) {
                            put("requisition", req.id); put("approve", ok); put("comment", comment)
                        }
                        ctx.back()
                    }
                } ?: Empty("Nothing waiting for you.")
                "order" -> IssueOrderPanel(ctx, req)
            }
        }
    }
}
