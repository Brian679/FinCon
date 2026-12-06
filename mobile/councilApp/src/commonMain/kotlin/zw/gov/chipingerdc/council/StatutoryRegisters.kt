package zw.gov.chipingerdc.council

import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import zw.gov.chipingerdc.shared.ui.prettyDate

/** Statutory council functions: ward councillors, cemeteries, the pound, dip tanks and council stores (same registers as the website). */
private fun JsonObject.v(k: String) = (this[k] as? JsonPrimitive)?.takeIf { it !is JsonNull }?.content ?: ""

private val DEPTS = listOf("ADMIN" to "Administration", "FINANCE" to "Finance", "SOCIAL" to "Social Services", "TECH" to "Technical Services",
    "AUDIT" to "Internal Audit", "EXEC" to "Office of the CEO", "GROWTH" to "Growth Points")

val STATUTORY_REGISTERS: List<RegisterSpec> = listOf(
    RegisterSpec("councillors", "councillors", "Ward Councillors & Committees", "councillor", listOf("councillors.view", "councillors.manage", "meetings.view"),
        listOf("councillors.manage"),
        listOf(RField("name", "Full name", required = true), RField("ward", "Ward", "int", required = true),
            RField("position", "Position", "choice", listOf("MEMBER" to "Councillor", "CHAIR" to "Council Chairperson", "VICE" to "Vice Chairperson",
                "CCHAIR" to "Committee Chairperson", "PR" to "Proportional representation (women's quota)")),
            RField("phone", "Phone"), RField("email", "Email"), RField("committees", "Committees"),
            RField("term_start", "Term starts (YYYY-MM-DD)", "date"), RField("term_end", "Term ends (YYYY-MM-DD)", "date"),
            RField("is_active", "Serving", "bool"), RField("notes", "Notes", "multiline")),
        line = { "Ward ${it.v("ward")} – Cllr ${it.v("name")}" to "${it.v("position_label")}" + (if (it.v("committees").isNotBlank()) " · ${it.v("committees")}" else "") +
            (if (it.v("phone").isNotBlank()) "\n${it.v("phone")}" else "") },
        tone = { if (it.v("is_active") == "true") "ACTIVE" else "CLOSED" }, sort = { it.v("ward").padStart(3, '0') }),
    RegisterSpec("burials", "burials", "Cemeteries – Burial Register", "burial", listOf("burials.view", "burials.manage"), listOf("burials.manage"),
        listOf(RField("cemetery", "Cemetery", required = true), RField("ward", "Ward", "int"), RField("grave_number", "Grave number", required = true),
            RField("deceased_name", "Name of the deceased", required = true), RField("deceased_id", "Deceased's National ID"),
            RField("date_of_death", "Date of death (YYYY-MM-DD)", "date", required = true),
            RField("date_of_burial", "Date of burial (YYYY-MM-DD)", "date", required = true), RField("death_certificate", "Death certificate / burial order no."),
            RField("next_of_kin", "Next of kin", required = true), RField("next_of_kin_phone", "Next of kin's phone"),
            RField("account", "Fee charged to (council account)", "account"), RField("fee", "Burial fee (USD)", "number"),
            RField("gps", "Grave location", "gps"), RField("notes", "Notes", "multiline")),
        line = { it.v("deceased_name") to "${it.v("reference")} · ${it.v("cemetery")}, grave ${it.v("grave_number")}\nBuried ${prettyDate(it.v("date_of_burial"))} · next of kin ${it.v("next_of_kin")}" },
        amount = { it.v("fee").takeIf { f -> (f.toDoubleOrNull() ?: 0.0) > 0 } },
        extra = { listOf("Burial fee" to it.v("fee_status")) },
        tone = { when (it.v("fee_status")) { "Unpaid", "Part paid", "Not billed" -> "WAITING"; else -> "CLOSED" } }),
    RegisterSpec("impounded_animals", "impounded_animals", "Pound Register – Impounded Livestock", "impounded animal", listOf("pound.view", "pound.manage"),
        listOf("pound.manage"),
        listOf(RField("date_impounded", "Date impounded (YYYY-MM-DD)", "date"),
            RField("kind", "Animal", "choice", listOf("CATTLE" to "Cattle", "GOATS" to "Goats", "SHEEP" to "Sheep", "DONKEYS" to "Donkeys", "PIGS" to "Pigs",
                "OTHER" to "Other"), required = true),
            RField("number", "Number of animals", "int", required = true), RField("marks", "Brand / ear marks, colour"),
            RField("where_found", "Where found", required = true), RField("ward", "Ward", "int"), RField("pound", "Pound"),
            RField("owner_name", "Owner"), RField("owner_phone", "Owner's phone"), RField("account", "Owner's council account (fees are charged to it)", "account"),
            RField("impounding_fee", "Impounding fee per animal (USD)", "number"), RField("daily_fee", "Keep per animal per day (USD)", "number"),
            RField("status", "Status", "choice", listOf("IMPOUNDED" to "In the pound", "RELEASED" to "Released to the owner", "SOLD" to "Sold at public auction",
                "DIED" to "Died")),
            RField("released_on", "Released on (YYYY-MM-DD)", "date"), RField("notes", "Notes", "multiline")),
        line = { "${it.v("number")} ${it.v("kind_label").lowercase()} – ${it.v("where_found")}" to
            "${it.v("reference")} · impounded ${prettyDate(it.v("date_impounded"))} · ${it.v("days")} day(s)" +
            (if (it.v("owner_name").isNotBlank()) "\nOwner ${it.v("owner_name")}" else "") +
            (if (it.v("overdue") == "true") "\nOver 14 days – may be advertised for auction" else "") },
        amount = { it.v("fees_due") },
        tone = { when { it.v("overdue") == "true" -> "URGENT"; it.v("status") == "IMPOUNDED" -> "WAITING"; else -> "CLOSED" } }),
    RegisterSpec("dip_tanks", "dip_tanks", "Dip Tanks – Livestock Dipping", "dip tank", listOf("diptanks.view", "diptanks.manage", "farms.view"),
        listOf("diptanks.manage"),
        listOf(RField("name", "Dip tank", required = true), RField("ward", "Ward", "int", required = true), RField("village", "Village"), RField("gps", "Location", "gps"),
            RField("status", "Status", "choice", listOf("WORKING" to "Working", "REPAIR" to "Needs repair", "NOWATER" to "No water",
                "NOCHEM" to "No dipping chemical", "CLOSED" to "Closed")),
            RField("cattle_registered", "Cattle registered", "int"), RField("cattle_last_dipped", "Cattle at the last dipping", "int"),
            RField("last_dipped", "Last dipped (YYYY-MM-DD)", "date"), RField("dipping_interval_days", "Days between dippings", "int"),
            RField("committee_chair", "Dip tank committee chairperson"), RField("chair_phone", "Chairperson's phone"), RField("notes", "Notes", "multiline")),
        line = { "${it.v("name")} (Ward ${it.v("ward")})" to "${it.v("reference")} · ${it.v("cattle_registered")} cattle" +
            (if (it.v("coverage").isNotBlank()) " · ${it.v("coverage")}% dipped" else "") +
            (if (it.v("last_dipped").isNotBlank()) "\nLast dipped ${prettyDate(it.v("last_dipped"))}" else "\nNot yet dipped") +
            (if (it.v("dipping_overdue") == "true") " · dipping overdue" else "") },
        tone = { when { it.v("status") != "WORKING" -> "URGENT"; it.v("dipping_overdue") == "true" -> "WAITING"; else -> "ACTIVE" } }),
    RegisterSpec("store_items", "store_items", "Stores – Stock Items", "stock item", listOf("stores.view", "stores.manage"), listOf("stores.manage"),
        listOf(RField("code", "Item code", required = true), RField("name", "Item", required = true), RField("unit", "Unit"), RField("category", "Category"),
            RField("reorder_level", "Reorder level", "number"), RField("location", "Store"), RField("is_active", "In use", "bool"), RField("notes", "Notes", "multiline")),
        line = { "${it.v("code")} ${it.v("name")}" to "${it.v("quantity_on_hand")} ${it.v("unit")} on hand · reorder at ${it.v("reorder_level")}" +
            (if (it.v("category").isNotBlank()) "\n${it.v("category")}" else "") },
        extra = { listOf("On hand" to "${it.v("quantity_on_hand")} ${it.v("unit")}") },
        tone = { if (it.v("below_reorder") == "true") "URGENT" else "ACTIVE" }, sort = { it.v("name") }),
    RegisterSpec("store_movements", "store_movements", "Stores Ledger – Receipts & Issues", "stores entry", listOf("stores.view", "stores.manage"),
        listOf("stores.manage"),
        listOf(RField("item", "Item", "pick", required = true, ref = "store_items|name"), RField("date", "Date (YYYY-MM-DD)", "date"),
            RField("kind", "Entry", "choice", listOf("IN" to "Received into stores", "OUT" to "Issued from stores", "ADJ" to "Stock-take adjustment (+/-)"), required = true),
            RField("quantity", "Quantity", "number", required = true), RField("unit_cost", "Unit cost (USD)", "number"),
            RField("department", "Issued to department", "choice", DEPTS), RField("issued_to", "Issued to (officer)", "employee"),
            RField("document_number", "Delivery note / issue voucher no."), RField("notes", "Notes", "multiline")),
        line = { "${it.v("item_name")} – ${it.v("kind_label")}" to "${it.v("reference")} · ${prettyDate(it.v("date"))} · ${it.v("quantity")}" +
            " · balance ${it.v("balance_after")}" + (if (it.v("issued_to_name").isNotBlank()) "\n${it.v("department_label")} – ${it.v("issued_to_name")}" else "") },
        editable = { false }, tone = { if (it.v("kind") == "OUT") "IN_PROGRESS" else "ACTIVE" }),
)
