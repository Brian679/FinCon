package zw.gov.chipingerdc.council

import kotlinx.datetime.plus
import kotlinx.datetime.todayIn
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import zw.gov.chipingerdc.shared.ui.prettyDate

/** Administration registers: HR file, recruitment, training, discipline, fleet and supplier quotations. */
private fun JsonObject.v(k: String) = (this[k] as? JsonPrimitive)?.takeIf { it !is kotlinx.serialization.json.JsonNull }?.content ?: ""

private val DEPTS = listOf("ADMIN" to "Administration", "FINANCE" to "Finance", "SOCIAL" to "Social Services", "TECH" to "Technical Services",
    "AUDIT" to "Internal Audit", "EXEC" to "Office of the CEO", "GROWTH" to "Growth Points")

/** True when the date (YYYY-MM-DD) falls on or before today + [days]. */
fun dueWithin(date: String, days: Int): Boolean {
    if (date.length < 10) return false
    val d = runCatching { kotlinx.datetime.LocalDate.parse(date.take(10)) }.getOrNull() ?: return false
    val today = kotlinx.datetime.Clock.System.todayIn(kotlinx.datetime.TimeZone.of("Africa/Harare"))
    return d <= today.plus(days, kotlinx.datetime.DateTimeUnit.DAY)
}

val ADMIN_REGISTERS: List<RegisterSpec> = listOf(
    RegisterSpec("staff_records", "staff_records", "Personnel Records", "personnel record", listOf("hr.view", "hr.manage"), listOf("hr.manage"),
        listOf(RField("employee", "Employee", "employee", required = true),
            RField("employment_type", "Employment", "choice", listOf("PERM" to "Permanent", "CONTRACT" to "Fixed-term contract",
                "TEMP" to "Temporary / casual", "INTERN" to "Intern / attachment")),
            RField("grade", "Grade"), RField("date_joined", "Date joined (YYYY-MM-DD)", "date"), RField("probation_end", "Probation ends (YYYY-MM-DD)", "date"),
            RField("contract_end", "Contract ends (YYYY-MM-DD)", "date"), RField("qualifications", "Qualifications", "multiline"),
            RField("next_of_kin_name", "Next of kin"), RField("next_of_kin_phone", "Next of kin phone"), RField("notes", "Notes", "multiline")),
        line = { it.v("employee_name") to "${it.v("employment_type_label")} · grade ${it.v("grade").ifBlank { "—" }}" +
            (if (it.v("contract_end").isNotBlank()) "\nContract ends ${prettyDate(it.v("contract_end"))}" else "") +
            (if (it.v("probation_end").isNotBlank() && dueWithin(it.v("probation_end"), 30)) " · probation ends ${prettyDate(it.v("probation_end"))}" else "") },
        tone = { if (dueWithin(it.v("contract_end"), 60)) "URGENT" else "ACTIVE" }),
    RegisterSpec("vacancies", "vacancies", "Recruitment – Vacancies", "vacancy", listOf("recruitment.manage", "hr.view"), listOf("recruitment.manage"),
        listOf(RField("title", "Post", required = true), RField("department", "Department", "choice", DEPTS), RField("grade", "Grade"),
            RField("positions", "Positions", "int"), RField("advertised_on", "Advertised (YYYY-MM-DD)", "date"),
            RField("closing_date", "Closing date (YYYY-MM-DD)", "date", required = true),
            RField("status", "Status", "choice", listOf("OPEN" to "Open", "CLOSED" to "Closed – shortlisting", "FILLED" to "Filled", "CANCELLED" to "Cancelled")),
            RField("requirements", "Requirements", "multiline")),
        line = { it.v("title") to "${it.v("reference")} · ${it.v("department_label")} · ${it.v("positions")} post(s)\nCloses ${prettyDate(it.v("closing_date"))}" },
        tone = { when (it.v("status")) { "OPEN" -> "ACTIVE"; "FILLED" -> "CLOSED"; else -> "WAITING" } }),
    RegisterSpec("applicants", "applicants", "Recruitment – Candidates", "candidate", listOf("recruitment.manage"), listOf("recruitment.manage"),
        listOf(RField("vacancy", "Vacancy", "pick", required = true, ref = "vacancies|title"), RField("full_name", "Full name", required = true),
            RField("national_id", "National ID"), RField("phone", "Phone"), RField("email", "Email"), RField("qualifications", "Qualifications", "multiline"),
            RField("status", "Status", "choice", listOf("APPLIED" to "Applied", "SHORTLIST" to "Shortlisted", "INTERVIEW" to "Interviewed",
                "APPOINTED" to "Appointed", "UNSUCCESS" to "Unsuccessful")),
            RField("interview_date", "Interview (YYYY-MM-DD)", "date"), RField("score", "Interview score (%)", "int"), RField("notes", "Notes", "multiline")),
        line = { it.v("full_name") to "${it.v("vacancy_name")}\n${it.v("phone")}" + (if (it.v("score").isNotBlank()) " · score ${it.v("score")}%" else "") },
        tone = { when (it.v("status")) { "APPOINTED" -> "CLOSED"; "UNSUCCESS" -> "REJECTED"; "SHORTLIST", "INTERVIEW" -> "IN_PROGRESS"; else -> "WAITING" } }),
    RegisterSpec("trainings", "trainings", "Training & Development", "training record", listOf("training.manage", "hr.view"), listOf("training.manage"),
        listOf(RField("employee", "Employee", "employee", required = true), RField("course", "Course", required = true), RField("provider", "Provider"),
            RField("start_date", "Start (YYYY-MM-DD)", "date", required = true), RField("end_date", "End (YYYY-MM-DD)", "date"),
            RField("cost", "Cost (USD)", "number"), RField("certificate_obtained", "Certificate obtained", "choice", listOf("false" to "No", "true" to "Yes")), RField("notes", "Notes", "multiline")),
        line = { it.v("course") to "${it.v("employee_name")} · ${it.v("provider")}\n${prettyDate(it.v("start_date"))}" },
        tone = { if (it.v("certificate_obtained") == "true") "CLOSED" else "ACTIVE" }),
    RegisterSpec("disciplinary_cases", "disciplinary_cases", "Disciplinary & Grievance Register", "case", listOf("discipline.manage", "discipline.view"),
        listOf("discipline.manage"),
        listOf(RField("employee", "Employee", "employee", required = true),
            RField("kind", "Type", "choice", listOf("MISCONDUCT" to "Misconduct", "ABSENT" to "Absenteeism / lateness", "PERFORM" to "Poor performance",
                "GRIEVANCE" to "Grievance raised by employee", "OTHER" to "Other")),
            RField("opened_on", "Opened (YYYY-MM-DD)", "date"), RField("description", "Details", "multiline", required = true),
            RField("hearing_date", "Hearing (YYYY-MM-DD)", "date"),
            RField("status", "Status", "choice", listOf("OPEN" to "Open – investigation", "HEARING" to "Hearing scheduled", "CLOSED" to "Closed")),
            RField("outcome", "Outcome", "choice", listOf("PENDING" to "Pending", "VERBAL" to "Verbal warning", "WRITTEN" to "Written warning",
                "FINAL" to "Final written warning", "SUSPEND" to "Suspension", "DISMISS" to "Dismissal", "RESOLVED" to "Resolved / no case"))),
        line = { it.v("employee_name") to "${it.v("reference")} · ${it.v("kind_label")}\nOpened ${prettyDate(it.v("opened_on"))}" +
            (if (it.v("hearing_date").isNotBlank()) " · hearing ${prettyDate(it.v("hearing_date"))}" else "") },
        tone = { when (it.v("status")) { "CLOSED" -> "CLOSED"; "HEARING" -> "IN_PROGRESS"; else -> "WAITING" } }),
    RegisterSpec("appointments", "appointments", "CEO's Diary – Appointments", "appointment", listOf("diary.view", "diary.manage"), listOf("diary.manage"),
        listOf(RField("date", "Date (YYYY-MM-DD)", "date", required = true), RField("start_time", "Start (HH:MM)", required = true),
            RField("end_time", "End (HH:MM)"), RField("with_whom", "With", required = true), RField("organisation", "Organisation"),
            RField("contact_phone", "Contact phone"), RField("purpose", "Purpose", required = true), RField("venue", "Venue"),
            RField("status", "Status", "choice", listOf("SCHEDULED" to "Scheduled", "CONFIRMED" to "Confirmed", "POSTPONED" to "Postponed",
                "CANCELLED" to "Cancelled", "HELD" to "Held")),
            RField("notes", "Briefing notes / outcome", "multiline")),
        line = { "${prettyDate(it.v("date"))} ${it.v("start_time").take(5)} – ${it.v("with_whom")}" to
            "${it.v("purpose")} · ${it.v("venue")}" + (if (it.v("organisation").isNotBlank()) "\n${it.v("organisation")}" else "") },
        tone = { when (it.v("status")) { "CONFIRMED", "HELD" -> "APPROVED"; "CANCELLED" -> "CANCELLED"; "POSTPONED" -> "WAITING"; else -> "PENDING" } },
        sort = { "${it.v("date")} ${it.v("start_time")}" }),
    RegisterSpec("vehicles", "vehicles", "Fleet Register", "vehicle", listOf("fleet.view", "fleet.manage"), listOf("fleet.manage"),
        listOf(RField("reg_number", "Registration number", required = true), RField("make_model", "Make & model", required = true),
            RField("kind", "Type", "choice", listOf("LIGHT" to "Light vehicle", "TRUCK" to "Truck", "PLANT" to "Plant / earth-moving",
                "MOTO" to "Motorcycle", "OTHER" to "Other")),
            RField("department", "Department", "choice", DEPTS), RField("driver", "Driver", "employee"), RField("odometer", "Odometer (km)", "int"),
            RField("status", "Status", "choice", listOf("ACTIVE" to "In service", "REPAIR" to "Under repair", "GROUNDED" to "Grounded", "DISPOSED" to "Disposed")),
            RField("next_service_km", "Next service (km)", "int"), RField("next_service_date", "Next service (YYYY-MM-DD)", "date"),
            RField("licence_expiry", "Licence expiry (YYYY-MM-DD)", "date"), RField("insurance_expiry", "Insurance expiry (YYYY-MM-DD)", "date"),
            RField("notes", "Notes", "multiline")),
        line = { "${it.v("reg_number")} – ${it.v("make_model")}" to "${it.v("department_label")} · ${it.v("odometer")} km · ${it.v("driver_name")}" +
            (if (dueWithin(it.v("licence_expiry"), 30)) "\nLicence due ${prettyDate(it.v("licence_expiry"))}" else "") +
            (if (dueWithin(it.v("insurance_expiry"), 30)) "\nInsurance due ${prettyDate(it.v("insurance_expiry"))}" else "") },
        tone = { when {
            it.v("status") != "ACTIVE" -> "BROKEN"
            dueWithin(it.v("licence_expiry"), 30) || dueWithin(it.v("insurance_expiry"), 30) -> "URGENT"
            else -> "ACTIVE" } }),
    RegisterSpec("vehicle_trips", "vehicle_trips", "Vehicle Logbook", "trip", listOf("fleet.view", "fleet.manage"), listOf("fleet.manage"),
        listOf(RField("vehicle", "Vehicle", "pick", required = true, ref = "vehicles|reg_number"), RField("driver", "Driver", "employee", required = true),
            RField("date", "Date (YYYY-MM-DD)", "date"), RField("purpose", "Purpose", required = true), RField("destination", "Destination", required = true),
            RField("odometer_out", "Odometer out (km)", "int", required = true), RField("odometer_in", "Odometer in (km)", "int"),
            RField("notes", "Notes", "multiline")),
        line = { "${it.v("vehicle_name")} – ${it.v("destination")}" to "${prettyDate(it.v("date"))} · ${it.v("driver_name")}\n${it.v("purpose")}" +
            (if (it.v("odometer_in").isNotBlank()) " · ${(it.v("odometer_in").toIntOrNull() ?: 0) - (it.v("odometer_out").toIntOrNull() ?: 0)} km" else "") },
        tone = { if (it.v("odometer_in").isBlank()) "IN_PROGRESS" else "CLOSED" }),
    RegisterSpec("fuel_issues", "fuel_issues", "Fuel Register", "fuel issue", listOf("fleet.view", "fleet.manage"), listOf("fleet.manage"),
        listOf(RField("vehicle", "Vehicle", "pick", required = true, ref = "vehicles|reg_number"), RField("date", "Date (YYYY-MM-DD)", "date"),
            RField("litres", "Litres", "number", required = true), RField("cost", "Cost (USD)", "number"), RField("odometer", "Odometer (km)", "int", required = true),
            RField("issued_to", "Issued to", "employee", required = true), RField("receipt_number", "Receipt number"), RField("notes", "Notes", "multiline")),
        line = { "${it.v("vehicle_name")} – ${it.v("litres")} l" to "${prettyDate(it.v("date"))} · ${it.v("issued_to_name")} · ${it.v("odometer")} km" +
            (if (it.v("km_per_litre").isNotBlank() && it.v("km_per_litre") != "null") "\n${it.v("km_per_litre")} km per litre" else "") },
        amount = { it.v("cost") }, tone = { "ACTIVE" }),
    RegisterSpec("quotations", "quotations", "Quotations Register", "quotation", listOf("quotations.view", "quotations.manage", "procurement.order"),
        listOf("quotations.manage"),
        listOf(RField("requisition", "Requisition", "pick", ref = "requisitions|number"), RField("supplier", "Supplier", "pick", ref = "suppliers|name"),
            RField("supplier_name", "Supplier name", required = true), RField("quote_number", "Quotation number"),
            RField("amount", "Amount (USD)", "number", required = true), RField("delivery_days", "Delivery (days)", "int"),
            RField("selected", "Selected", "choice", listOf("false" to "No", "true" to "Yes")), RField("selection_reason", "Reason for selection", "multiline")),
        line = { it.v("supplier_name") to "${it.v("requisition_name").ifBlank { it.v("funds_request_name") }} · ${it.v("quote_number")}" +
            (if (it.v("delivery_days").isNotBlank()) " · ${it.v("delivery_days")} days" else "") +
            (if (it.v("selected") == "true") "\nSelected: ${it.v("selection_reason")}" else "") },
        amount = { it.v("amount") }, tone = { if (it.v("selected") == "true") "CLOSED" else "WAITING" }),
)
