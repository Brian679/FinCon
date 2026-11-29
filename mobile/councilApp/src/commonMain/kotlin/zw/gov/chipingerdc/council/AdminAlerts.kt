package zw.gov.chipingerdc.council

import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import zw.gov.chipingerdc.shared.model.Entities
import zw.gov.chipingerdc.shared.ui.IndexModule
import zw.gov.chipingerdc.shared.ui.IndexRow

private fun JsonObject.v(k: String) = (this[k] as? JsonPrimitive)?.takeIf { it !is kotlinx.serialization.json.JsonNull }?.content ?: ""

/** Administration – what needs action now (figures from the data on this device). */
@Composable
fun AdminAlerts(ctx: Ctx) {
    val me = ctx.me
    if (me.department != "ADMIN" && !me.isCeo) return
    @Composable
    fun rows(entity: String): List<JsonObject> {
        val list by ctx.sdk.observe(entity, JsonObject.serializer()).collectAsState(initial = emptyList())
        return list
    }
    val letters = rows(Entities.CORRESPONDENCE)
    val leave = rows(Entities.LEAVE)
    val staffRecords = rows("staff_records")
    val tickets = rows(Entities.ICT_TICKETS)
    val files = rows(Entities.RECORD_FILES)
    val policies = rows(Entities.POLICIES)
    val vehicles = rows("vehicles")
    val calls = rows(Entities.PHONE_MESSAGES)
    val alerts = buildList {
        if (me.can("correspondence.manage") || me.isHead || me.isCeo)
            add(Triple("Letters past reply date", letters.count { it.v("status") in listOf("RECEIVED", "ASSIGNED") && dueWithin(it.v("response_due"), -1) },
                Screen.Correspondence))
        if (me.can("leave.hr_approve")) add(Triple("Leave pending HR", leave.count { it.v("status") == "PENDING" && it.v("stage") == "HR" }, Screen.Leave))
        if (me.can("hr.view", "hr.manage")) {
            add(Triple("Staff on leave today", leave.count { it.v("status") == "APPROVED" && dueWithin(it.v("start_date"), 0) && !dueWithin(it.v("end_date"), -1) },
                Screen.Leave))
            add(Triple("Contracts ending in 60 days", staffRecords.count { it.v("contract_end").isNotBlank() && dueWithin(it.v("contract_end"), 60) &&
                !dueWithin(it.v("contract_end"), -1) }, Screen.Register("staff_records")))
            add(Triple("Probation ending in 30 days", staffRecords.count { it.v("probation_end").isNotBlank() && dueWithin(it.v("probation_end"), 30) &&
                !dueWithin(it.v("probation_end"), -1) }, Screen.Register("staff_records")))
        }
        if (me.can("ict.manage")) add(Triple("ICT tickets open", tickets.count { it.v("status") !in listOf("RESOLVED", "CLOSED") }, Screen.Tickets))
        if (me.can("records.manage", "records.view"))
            add(Triple("Files overdue for return", files.count { it.v("status") == "LOAN" && dueWithin(it.v("due_back"), -1) }, Screen.Register("record_files")))
        if (me.can("policies.manage") || (me.isHead && me.can("policies.view")))
            add(Triple("Policies due for review", policies.count { dueWithin(it.v("review_date"), -1) }, Screen.Policies))
        if (me.can("fleet.view", "fleet.manage"))
            add(Triple("Vehicle licence / insurance due in 30 days", vehicles.count { it.v("status") != "DISPOSED" && dueWithin(it.v("licence_expiry"), 30) } +
                vehicles.count { it.v("status") != "DISPOSED" && dueWithin(it.v("insurance_expiry"), 30) }, Screen.Register("vehicles")))
        if (me.can("calls.log") || me.isHead)
            add(Triple("Telephone Messages over 24 hours", calls.count { it.v("status") == "NEW" && dueWithin(it.v("created_at"), -2) }, Screen.PhoneMessages))
    }
    if (alerts.isEmpty()) return
    IndexModule("Administration – action required", alerts.map { (label, n, screen) -> IndexRow(label, n, { ctx.go(screen) }, null) })
}
