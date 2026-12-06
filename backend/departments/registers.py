"""Charter registers added per department, built from one pattern (list, add, view, edit + stage actions):

* Technical Services – road network, public lighting, engineering work orders (job cards)
* Administration     – records management (registry files, loans, archiving)
* Social Services    – public health inspections, ablutions & waste (WASH), schools & clinics development
"""
from django import forms as djforms
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.forms import modelform_factory
from django.shortcuts import get_object_or_404, redirect
from django.urls import path, reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.decorators import cap_required
from core.crud import BootstrapFormMixin, GenericCreateView, GenericListView, GenericUpdateView, run_action
from finance.services import _record, notify
from social.models import HealthInspection, SanitationFacility, SocialFacility

from .models import (BankReconciliation, LivestockPermit, ValuationEntry, Burial, Councillor, DipTank, ImpoundedAnimal, StoreItem, StoreMovement, Applicant, AuditEngagement, AvailableStand, DevelopmentInspection, StandLayout, DisciplinaryCase, Engagement, FuelIssue, LandParcel, PublicLight, PublicNotice,
                     Appointment, ProcurementPlanItem, RecordFile, Road, WelfareAssistance, DevelopmentLevy, StaffRecord, StaffTraining, SupplierQuotation, Vacancy, Vehicle, VehicleTrip, WorkOrder)
from .views import ActionDetail

DATE = {"type": "date"}


def _form(model, fields, dates=()):
    widgets = {d: djforms.DateInput(attrs=DATE, format="%Y-%m-%d") for d in dates}
    return modelform_factory(model, form=type("F", (BootstrapFormMixin, djforms.ModelForm), {}), fields=fields, widgets=widgets)


# key: model, url slug, title, view caps, manage caps, list columns, form fields, date fields, filter field, search
SPECS = {
    "available": (AvailableStand, "growth/available-stands", "Stands Available for Allocation – by Business Centre", ("stands.view", "stands.manage"),
                  ("stands.manage",),
                  [("Stand", "stand_number"), ("Business centre", "area"), ("Type", "stand_type"), ("Size (m²)", "size_sqm"), ("Price (USD)", "price"),
                   ("Reserved for", "application"), ("Status", "status")],
                  ["stand_number", "area", "stand_type", "size_sqm", "price", "monthly_rates", "status", "notes"], (), "status", ["stand_number", "area__name"]),
    "layouts": (StandLayout, "growth/layouts", "Layout Plans & Stand Surveys", ("stands.view", "stands.manage"), ("stands.manage",),
                [("Ref.", "reference"), ("Layout", "name"), ("Business centre", "area"), ("Plan no.", "plan_number"), ("Stands", "stands_planned"),
                 ("Surveyor", "surveyor"), ("Status", "status")],
                ["name", "area", "plan_number", "stand_type", "stands_planned", "status", "surveyor", "submitted_on", "approved_on", "surveyed_on",
                 "survey_cost", "gps", "notes"], ("submitted_on", "approved_on", "surveyed_on"), "status",
                ["reference", "name", "plan_number", "area__name", "surveyor"]),
    "devinspections": (DevelopmentInspection, "growth/development-inspections", "Development Compliance Inspections – Allocated Stands",
                       ("stands.view", "stands.manage"), ("stands.manage",),
                       [("Ref.", "reference"), ("Date", "date"), ("Stand", "stand_number"), ("Business centre", "area"), ("Owner", "owner_name"),
                        ("Stage", "stage"), ("Deadline", "develop_by"), ("Action", "action")],
                       ["area", "stand_number", "owner_name", "owner_phone", "date", "stage", "plan_approved", "develop_by", "action",
                        "follow_up_date", "gps", "notes"], ("date", "develop_by", "follow_up_date"), "action",
                       ["reference", "stand_number", "owner_name", "area__name"]),
    "roads": (Road, "technical/roads", "Road network – construction, rehabilitation & maintenance", ("roads.view", "roads.manage"), ("roads.manage",),
              [("Ref.", "reference"), ("Road", "name"), ("No.", "road_number"), ("Ward", "ward"), ("Length (km)", "length_km"), ("Surface", "surface"),
               ("Last graded", "last_graded"), ("Condition", "condition")],
              ["name", "road_number", "ward", "start_point", "start_gps", "end_point", "end_gps", "route", "length_km", "surface", "condition", "last_graded", "bridges_culverts", "notes"],
              ("last_graded",), "condition", ["reference", "name", "road_number", "start_point", "end_point"]),
    "lights": (PublicLight, "technical/lights", "Public lighting – street & high-mast lights", ("lighting.view", "lighting.manage"), ("lighting.manage",),
               [("Ref.", "reference"), ("Type", "light_type"), ("Location", "location"), ("Ward", "ward"), ("Pole", "pole_number"),
                ("Last checked", "last_checked"), ("Status", "status")],
               ["light_type", "location", "ward", "gps", "pole_number", "status", "last_checked", "notes"], ("last_checked",), "status",
               ["reference", "location", "pole_number"]),
    "works": (WorkOrder, "technical/works", "Engineering services – work orders / job cards", ("works.view", "works.manage"), ("works.manage",),
              [("Ref.", "reference"), ("Type", "kind"), ("Work", "title"), ("Location", "location"), ("Assigned to", "assigned_to"), ("Due", "due_date"),
               ("Cost (USD)", "cost"), ("Status", "status")],
              ["kind", "title", "location", "ward", "road", "light", "description", "assigned_to", "due_date"], ("due_date",), "status",
              ["reference", "title", "location"]),
    "records": (RecordFile, "admin/records", "Registry (Records Management)", ("records.view", "records.manage"), ("records.manage",),
                [("File no.", "file_number"), ("Title", "title"), ("Department", "department"), ("Category", "category"), ("Location", "location"),
                 ("With", "borrowed_by"), ("Due back", "due_back"), ("Status", "status"),
                 ("Overdue", lambda r: "OVERDUE" if r.status == "LOAN" and r.due_back and r.due_back < timezone.localdate() else "")],
                ["file_number", "title", "department", "category", "location", "confidential", "opened_on", "retain_until", "notes"],
                ("opened_on", "retain_until"), "status", ["file_number", "title", "category"]),
    "inspections": (HealthInspection, "social/inspections", "Public health inspections", ("health.view", "health.manage"), ("health.manage",),
                    [("Ref.", "reference"), ("Date", "date"), ("Premises", "premises"), ("Type", "premises_type"), ("Ward", "ward"), ("Score", "score"),
                     ("Follow-up", "follow_up_date"), ("Result", "result")],
                    ["premises", "premises_type", "owner", "ward", "location", "gps", "date", "score", "result", "findings", "follow_up_date"],
                    ("date", "follow_up_date"), "result", ["reference", "premises", "owner", "location"]),
    "sanitation": (SanitationFacility, "social/sanitation", "Public ablutions & waste management (WASH)", ("sanitation.view", "sanitation.manage"),
                   ("sanitation.manage",),
                   [("Ref.", "reference"), ("Name", "name"), ("Type", "kind"), ("Ward", "ward"), ("Location", "location"),
                    ("Last serviced", "last_serviced"), ("Collection days", "collection_days"), ("Status", "status")],
                   ["name", "kind", "ward", "location", "gps", "status", "last_serviced", "collection_days", "caretaker", "notes"], ("last_serviced",), "status",
                   ["reference", "name", "location"]),
    "facilities": (SocialFacility, "social/facilities", "Schools & clinics development", ("facilities.view", "facilities.manage"), ("facilities.manage",),
                   [("Ref.", "reference"), ("Name", "name"), ("Type", "kind"), ("Ward", "ward"), ("Learners / population", "population_served"),
                    ("Classrooms / beds", "classrooms_or_beds"), ("Condition", "condition")],
                   ["name", "kind", "ward", "location", "gps", "responsible_authority", "population_served", "classrooms_or_beds", "condition", "needs",
                    "contact"], (), "condition", ["reference", "name", "location", "needs"]),
    # ---- Administration: land & assets, community liaison
    "land": (LandParcel, "admin/land", "Land Bank Register", ("land.view", "land.manage"), ("land.manage",),
             [("Parcel", "parcel_number"), ("Name", "name"), ("Ward", "ward"), ("Location", "location"), ("Hectares", "hectares"), ("Use", "land_use"),
              ("Stands planned", "stands_planned"), ("Status", "status")],
             ["parcel_number", "name", "ward", "location", "gps", "hectares", "land_use", "status", "survey_diagram", "title_deed", "valuation",
              "stands_planned", "notes"], (), "status", ["parcel_number", "name", "location", "survey_diagram"]),
    "engagements": (Engagement, "admin/engagements", "Stakeholder Engagement",
                    ("engagements.view", "engagements.manage"), ("engagements.manage",),
                    [("Ref.", "reference"), ("Date", "date"), ("Meeting", "title"), ("Type", "kind"), ("Ward", "ward"), ("Venue", "venue"),
                     ("Attendance", "attendance"), ("Status", "status")],
                    ["title", "kind", "date", "ward", "venue", "attendance", "issues_raised", "resolutions", "status"], ("date",), "status",
                    ["reference", "title", "venue", "issues_raised"]),
    "notices": (PublicNotice, "admin/notices", "Public Notices", ("notices.view", "notices.manage"), ("notices.manage",),
                [("From", "publish_from"), ("Title", "title"), ("Type", "category"), ("Ward", "ward"), ("Until", "expires_on"), ("Published", "is_published")],
                ["title", "category", "body", "ward", "publish_from", "expires_on", "is_published"], ("publish_from", "expires_on"), "category",
                ["title", "body"]),
    # ---- Internal audit
    "audits": (AuditEngagement, "audit/plan", "Internal audit plan – audit engagements", ("auditplan.view", "auditplan.manage"), ("auditplan.manage",),
               [("Ref.", "reference"), ("Quarter", "quarter"), ("Audit", "title"), ("Type", "audit_type"), ("Department", "department"),
                ("Auditor", "auditor"), ("Status", "status")],
               ["title", "audit_type", "department", "quarter", "auditor", "status", "scope", "conclusion"], (), "status", ["reference", "title", "scope"]),
}
SPECS.update({
    "staff_records": (StaffRecord, "admin/staff-records", "Personnel Records", ("hr.view", "hr.manage"), ("hr.manage",),
                      [("Employee", "employee"), ("Employment", "employment_type"), ("Grade", "grade"), ("Joined", "date_joined"),
                       ("Probation ends", "probation_end"), ("Contract ends", "contract_end")],
                      ["employee", "employment_type", "grade", "date_joined", "probation_end", "contract_end", "qualifications", "next_of_kin_name",
                       "next_of_kin_phone", "notes"], ("date_joined", "probation_end", "contract_end"), "employment_type",
                      ["employee__first_name", "employee__last_name", "grade"]),
    "vehicles": (Vehicle, "admin/vehicles", "Fleet Register", ("fleet.view", "fleet.manage"), ("fleet.manage",),
                 [("Reg. no.", "reg_number"), ("Vehicle", "make_model"), ("Department", "department"), ("Driver", "driver"), ("Odometer (km)", "odometer"),
                  ("Licence expiry", "licence_expiry"), ("Insurance expiry", "insurance_expiry"), ("Status", "status")],
                 ["reg_number", "make_model", "kind", "department", "driver", "odometer", "status", "next_service_km", "next_service_date",
                  "licence_expiry", "insurance_expiry", "notes"], ("next_service_date", "licence_expiry", "insurance_expiry"), "status",
                 ["reg_number", "make_model"]),
    "trips": (VehicleTrip, "admin/vehicle-trips", "Vehicle Logbook", ("fleet.view", "fleet.manage"), ("fleet.manage",),
              [("Date", "date"), ("Vehicle", "vehicle"), ("Driver", "driver"), ("Destination", "destination"), ("Purpose", "purpose"),
               ("Out (km)", "odometer_out"), ("In (km)", "odometer_in")],
              ["vehicle", "driver", "date", "purpose", "destination", "odometer_out", "odometer_in", "notes"], ("date",), None,
              ["vehicle__reg_number", "destination", "purpose"]),
    "fuel": (FuelIssue, "admin/fuel", "Fuel Register", ("fleet.view", "fleet.manage"), ("fleet.manage",),
             [("Date", "date"), ("Vehicle", "vehicle"), ("Litres", "litres"), ("Cost (USD)", "cost"), ("Odometer (km)", "odometer"),
              ("Issued to", "issued_to"), ("Km / litre", lambda f: f.km_per_litre or "—")],
             ["vehicle", "date", "litres", "cost", "odometer", "issued_to", "receipt_number", "funds_request", "notes"], ("date",), None,
             ["vehicle__reg_number", "receipt_number"]),
    "quotations": (SupplierQuotation, "admin/quotations", "Quotations Register", ("quotations.view", "quotations.manage", "procurement.order"),
                   ("quotations.manage",),
                   [("Requisition", "requisition"), ("Request for funds", "funds_request"), ("Supplier", "supplier_name"), ("Quote no.", "quote_number"),
                    ("Amount (USD)", "amount"), ("Delivery (days)", "delivery_days"), ("Selected", "selected")],
                   ["requisition", "funds_request", "supplier", "supplier_name", "quote_number", "amount", "delivery_days", "selected",
                    "selection_reason"], (), None, ["supplier_name", "quote_number", "requisition__number", "funds_request__reference"]),
    "vacancies": (Vacancy, "admin/vacancies", "Recruitment – Vacancies", ("recruitment.manage", "hr.view"), ("recruitment.manage",),
                  [("Ref.", "reference"), ("Post", "title"), ("Department", "department"), ("Positions", "positions"), ("Advertised", "advertised_on"),
                   ("Closing", "closing_date"), ("Status", "status")],
                  ["title", "department", "grade", "positions", "advertised_on", "closing_date", "status", "requirements"], ("advertised_on", "closing_date"),
                  "status", ["reference", "title"]),
    "applicants": (Applicant, "admin/applicants", "Recruitment – Candidates", ("recruitment.manage",), ("recruitment.manage",),
                   [("Applicant", "full_name"), ("Vacancy", "vacancy"), ("Phone", "phone"), ("Interview", "interview_date"), ("Score (%)", "score"),
                    ("Status", "status")],
                   ["vacancy", "full_name", "national_id", "phone", "email", "qualifications", "status", "interview_date", "score", "notes"],
                   ("interview_date",), "status", ["full_name", "national_id", "vacancy__title"]),
    "trainings": (StaffTraining, "admin/trainings", "Training & Development", ("training.manage", "hr.view"), ("training.manage",),
                  [("Employee", "employee"), ("Course", "course"), ("Provider", "provider"), ("Start", "start_date"), ("End", "end_date"),
                   ("Cost (USD)", "cost"), ("Certificate", "certificate_obtained")],
                  ["employee", "course", "provider", "start_date", "end_date", "cost", "certificate_obtained", "notes"], ("start_date", "end_date"), None,
                  ["employee__first_name", "employee__last_name", "course", "provider"]),
    "discipline": (DisciplinaryCase, "admin/discipline", "Disciplinary & Grievance Register (confidential)", ("discipline.manage", "discipline.view"),
                   ("discipline.manage",),
                   [("Ref.", "reference"), ("Employee", "employee"), ("Type", "kind"), ("Opened", "opened_on"), ("Hearing", "hearing_date"),
                    ("Status", "status"), ("Outcome", "outcome")],
                   ["employee", "kind", "opened_on", "description", "hearing_date", "status", "outcome"], ("opened_on", "hearing_date"), "status",
                   ["reference", "employee__first_name", "employee__last_name"]),
})

SPECS.update({
    "procplan": (ProcurementPlanItem, "admin/procurement-plan", "Annual Procurement Plan", ("procplan.view", "procplan.manage"), ("procplan.manage",),
                 [("Ref.", "reference"), ("Period", lambda p: f"Q{p.quarter} {p.year}"), ("Department", "department"), ("Item / project", "description"),
                  ("Category", "category"), ("Method", "method"), ("Estimate (USD)", "estimated_cost"), ("Status", "status")],
                 ["year", "department", "description", "category", "quantity", "estimated_cost", "budget_line", "method", "quarter", "status",
                  "requisition", "supplier_name", "contract_value", "notes"], (), "status",
                 ["reference", "description", "budget_line", "supplier_name"]),
    "welfare": (WelfareAssistance, "social/welfare", "Social Welfare – Vulnerable Households & Assistance", ("welfare.view", "welfare.manage"),
                ("welfare.manage",),
                [("Ref.", "reference"), ("Household head", "household_head"), ("Ward", "ward"), ("Village", "village"), ("Members", "household_size"),
                 ("Vulnerability", "category"), ("Assistance", "assistance"), ("Given", "given_on"), ("Status", "status")],
                ["household_head", "id_number", "phone", "ward", "village", "household_size", "category", "assistance", "quantity", "partner",
                 "assessed_on", "given_on", "status", "notes"], ("assessed_on", "given_on"), "status",
                ["reference", "household_head", "id_number", "village", "partner"]),
})
SPECS["devlevy"] = (DevelopmentLevy, "finance/development-levy", "Development Levy – Communal Households", ("devlevy.view", "devlevy.manage"),
                    ("devlevy.manage",),
                    [("Ref.", "reference"), ("Ward", "ward"), ("Village", "village"), ("Household head", "household_head"),
                     ("Levy (USD)", "amount"), ("Receipt", "receipt_number"), ("Status", "status")],
                    ["year", "ward", "village", "village_head", "household_head", "id_number", "phone", "amount", "paid_on", "receipt_number",
                     "collector", "status", "notes"], ("paid_on",), "status",
                    ["reference", "household_head", "id_number", "village", "village_head", "receipt_number"])
SPECS["diary"] = (Appointment, "ceo/diary", "CEO's Diary – Appointments", ("diary.view", "diary.manage"), ("diary.manage",),
                  [("Date", "date"), ("Time", "start_time"), ("With", "with_whom"), ("Organisation", "organisation"), ("Purpose", "purpose"),
                   ("Venue", "venue"), ("Status", "status")],
                  ["date", "start_time", "end_time", "with_whom", "organisation", "contact_phone", "purpose", "venue", "status", "notes"], ("date",),
                  "status", ["with_whom", "organisation", "purpose", "venue"])
SPECS.update({
    "councillors": (Councillor, "council/councillors", "Ward Councillors & Committees", ("councillors.view", "councillors.manage", "meetings.view"),
                    ("councillors.manage",),
                    [("Ward", "ward"), ("Councillor", "name"), ("Position", "position"), ("Committees", "committees"), ("Phone", "phone"),
                     ("Term ends", "term_end"), ("Serving", "is_active")],
                    ["name", "ward", "position", "phone", "email", "committees", "term_start", "term_end", "is_active", "notes"],
                    ("term_start", "term_end"), "position", ["name", "committees", "phone"]),
    "burials": (Burial, "social/burials", "Cemeteries – Burial Register", ("burials.view", "burials.manage"), ("burials.manage",),
                [("Ref.", "reference"), ("Buried", "date_of_burial"), ("Deceased", "deceased_name"), ("Cemetery", "cemetery"), ("Grave", "grave_number"),
                 ("Next of kin", "next_of_kin"), ("Fee (USD)", "fee"), ("Fee", lambda b: b.fee_status)],
                ["cemetery", "ward", "grave_number", "deceased_name", "deceased_id", "date_of_death", "date_of_burial", "death_certificate",
                 "next_of_kin", "next_of_kin_phone", "account", "fee", "gps", "notes"], ("date_of_death", "date_of_burial"), None,
                ["reference", "deceased_name", "deceased_id", "cemetery", "grave_number", "next_of_kin"]),
    "pound": (ImpoundedAnimal, "social/pound", "Pound Register – Impounded Livestock", ("pound.view", "pound.manage"), ("pound.manage",),
              [("Ref.", "reference"), ("Impounded", "date_impounded"), ("Animals", lambda a: f"{a.number} {a.get_kind_display().lower()}"),
               ("Found at", "where_found"), ("Owner", "owner_name"), ("Days", "days"), ("Fees (USD)", "fees_due"), ("Status", "status")],
              ["date_impounded", "kind", "number", "marks", "where_found", "ward", "pound", "owner_name", "owner_phone", "account", "impounding_fee",
               "daily_fee", "status", "released_on", "notes"], ("date_impounded", "released_on"), "status",
              ["reference", "where_found", "owner_name", "owner_phone", "marks"]),
    "diptanks": (DipTank, "social/dip-tanks", "Dip Tanks – Livestock Dipping", ("diptanks.view", "diptanks.manage", "farms.view"), ("diptanks.manage",),
                 [("Ref.", "reference"), ("Dip tank", "name"), ("Ward", "ward"), ("Cattle", "cattle_registered"), ("Last dipped", "last_dipped"),
                  ("Dipped", lambda d: f"{d.coverage}%" if d.coverage is not None else "—"),
                  ("Dipping", lambda d: "Overdue" if d.dipping_overdue else "Up to date"), ("Status", "status")],
                 ["name", "ward", "village", "gps", "status", "cattle_registered", "cattle_last_dipped", "last_dipped", "dipping_interval_days",
                  "committee_chair", "chair_phone", "notes"], ("last_dipped",), "status", ["reference", "name", "village", "committee_chair"]),
    "stores_items": (StoreItem, "admin/stores-items", "Stores – Stock Items", ("stores.view", "stores.manage"), ("stores.manage",),
                     [("Code", "code"), ("Item", "name"), ("Category", "category"), ("On hand", "quantity_on_hand"), ("Unit", "unit"),
                      ("Reorder at", "reorder_level"), ("Stock", lambda i: "Reorder" if i.below_reorder else "OK")],
                     ["code", "name", "unit", "category", "reorder_level", "location", "is_active", "notes"], (), "category",
                     ["code", "name", "category"]),
    "stores_moves": (StoreMovement, "admin/stores-ledger", "Stores Ledger – Receipts & Issues", ("stores.view", "stores.manage"), ("stores.manage",),
                     [("Ref.", "reference"), ("Date", "date"), ("Item", "item"), ("Entry", "kind"), ("Quantity", "quantity"),
                      ("Balance", "balance_after"), ("Department", "department"), ("Issued to", "issued_to")],
                     ["item", "date", "kind", "quantity", "unit_cost", "department", "issued_to", "purchase_order", "funds_request", "document_number",
                      "notes"], ("date",), "kind", ["reference", "item__name", "item__code", "document_number"]),
    "bankrec": (BankReconciliation, "finance/bank-reconciliations", "Bank Reconciliations", ("bankrec.view", "bankrec.prepare", "bankrec.approve"),
                ("bankrec.prepare",),
                [("Ref.", "reference"), ("Bank account", "bank_account"), ("Statement date", "period_end"), ("Statement (USD)", "statement_balance"),
                 ("Cash book (USD)", "cashbook_balance"), ("Difference", "difference"), ("Status", "status")],
                ["bank_account", "period_end", "statement_balance", "uncredited_deposits", "unpresented_payments", "bank_charges", "bank_interest",
                 "other_items", "explanation"], ("period_end",), "status", ["reference", "bank_account__name", "explanation"]),
    "valuations": (ValuationEntry, "finance/valuation-roll", "Valuation Roll – Rates", ("valuation.view", "valuation.manage", "valuation.approve"),
                   ("valuation.manage", "valuation.approve"),
                   [("Ref.", "reference"), ("Year", "roll_year"), ("Property", "property"), ("Land (USD)", "land_value"),
                    ("Improvements (USD)", "improvements_value"), ("Total (USD)", "total_value"), ("Rates / month", "monthly_rates"), ("Status", "status")],
                   ["property", "roll_year", "land_value", "improvements_value", "rate_in_dollar", "valuer", "effective_from", "notes"], ("effective_from",),
                   "status", ["reference", "property__stand_number", "property__location", "property__account__name", "valuer"]),
    "livestock": (LivestockPermit, "social/livestock-permits", "Livestock Movement Permits", ("livestock.view", "livestock.manage", "permits.monitor"),
                  ("livestock.manage",),
                  [("Ref.", "reference"), ("Travel", "travel_date"), ("Owner", "account"), ("Animals", lambda p: f"{p.number} {p.get_kind_display().lower()}"),
                   ("From ward", "from_ward"), ("To", "destination"), ("Purpose", "purpose"), ("Levy", lambda p: "Paid" if p.levy_paid else f"USD {p.levy:,.2f} due"),
                   ("Status", "status")],
                  ["account", "kind", "number", "marks", "from_ward", "dip_tank", "destination", "purpose", "buyer", "vet_permit_number", "travel_date",
                   "valid_until", "levy_per_head", "notes"], ("travel_date", "valid_until"), "status",
                  ["reference", "account__name", "destination", "buyer", "vet_permit_number", "marks"]),
})
FORMS = {k: _form(v[0], v[6], v[7]) for k, v in SPECS.items()}


def _limit_people(form_cls):
    """Employee / driver pickers list council staff only."""
    User = get_user_model()
    for name in ("employee", "driver", "issued_to"):
        if name in form_cls.base_fields:
            qs = User.objects.filter(user_type=User.UserType.STAFF, is_active=True)
            if name == "employee":
                qs = qs.exclude(role="CONTRACTOR")
            form_cls.base_fields[name].queryset = qs.order_by("first_name")
    if "funds_request" in form_cls.base_fields:
        from workflow.models import FundsRequest

        form_cls.base_fields["funds_request"].queryset = FundsRequest.objects.alive().exclude(status__in=["DRAFT", "CANCELLED", "REJECTED"])
    if "requisition" in form_cls.base_fields:
        from finance.models import Requisition

        form_cls.base_fields["requisition"].queryset = Requisition.objects.exclude(status__in=["DRAFT", "REJECTED", "CANCELLED"])


for _f in FORMS.values():
    _limit_people(_f)


def form_for(key):
    return FORMS[key]


def works_scope(user, qs):
    if user.has_cap("works.view") or user.sees_all_departments():
        return qs
    return qs.filter(assigned_to=user)


def records_scope(user, qs):
    """Registry staff see every file; others see their department's non-confidential files."""
    if user.has_cap("records.manage") or user.sees_all_departments():
        return qs
    return qs.filter(department=user.department, confidential=False)


def trainings_scope(user, qs):
    if user.has_cap("training.manage", "hr.view") or user.sees_all_departments():
        return qs
    return qs.filter(employee=user)


SCOPES = {"works": works_scope, "records": records_scope, "trainings": trainings_scope}


# ------------------------------------------------------------- stage actions
@transaction.atomic
def work_action(user, wo, action, *, assigned_to=None, notes="", materials="", labour_days=None, cost=None):
    if action == "assign":
        if not user.has_cap("works.assign"):
            raise PermissionDenied("Only the District Engineer assigns work orders.")
        wo.assigned_to = get_user_model().objects.get(pk=assigned_to)
        wo.status = WorkOrder.Status.OPEN
        notify([wo.assigned_to], f"Work order {wo.reference}: {wo.title}", wo.location, f"/staff/technical/works/{wo.pk}/")
    elif action in ("start", "done"):
        if wo.assigned_to_id != user.pk and not user.has_cap("works.assign"):
            raise PermissionDenied("This job card is assigned to someone else.")
        if wo.status in (WorkOrder.Status.DONE, WorkOrder.Status.CLOSED):
            raise ValidationError("The work has already been reported as done.")
        wo.status = WorkOrder.Status.IN_PROGRESS if action == "start" else WorkOrder.Status.DONE
        if action == "done":
            wo.completion_notes, wo.materials, wo.completed_at = notes, materials or wo.materials, timezone.now()
            if labour_days not in (None, ""):
                wo.labour_days = labour_days
            if cost not in (None, ""):
                wo.cost = cost
            notify([u for u in get_user_model().objects.filter(is_active=True) if u.has_cap("works.assign")],
                   f"Work done – sign off {wo.reference}", wo.title, f"/staff/technical/works/{wo.pk}/")
    elif action in ("signoff", "reopen"):
        if not user.has_cap("works.assign"):
            raise PermissionDenied("Only the District Engineer signs off work.")
        if wo.status != WorkOrder.Status.DONE:
            raise ValidationError("Only finished work can be signed off.")
        if wo.assigned_to_id == user.pk:
            raise PermissionDenied("Someone else must sign off work you did yourself.")
        wo.status = WorkOrder.Status.CLOSED if action == "signoff" else WorkOrder.Status.IN_PROGRESS
        wo.signed_off_by = user if action == "signoff" else None
        if wo.light_id and action == "signoff":
            PublicLight.objects.filter(pk=wo.light_id).update(status=PublicLight.Status.WORKING, last_checked=timezone.localdate(), updated_at=timezone.now())
        if wo.road_id and action == "signoff" and wo.kind == WorkOrder.Kind.ROAD:
            Road.objects.filter(pk=wo.road_id).update(last_graded=timezone.localdate(), updated_at=timezone.now())
        notify([wo.assigned_to], f"Work order {wo.reference} {'signed off' if action == 'signoff' else 'sent back'}", notes)
    else:
        raise ValidationError("Unknown action.")
    wo.save()
    _record(wo, "Work order", action.upper(), user, notes)
    return wo


@transaction.atomic
def record_action(user, rf, action, *, borrower=None, due_back=None, notes=""):
    if not user.has_cap("records.manage"):
        raise PermissionDenied("Only the registry can move files.")
    if action == "lend":
        if rf.status != RecordFile.Status.IN_REGISTRY:
            raise ValidationError("The file is not in the registry.")
        b = get_user_model().objects.get(pk=borrower)
        if rf.confidential and not (b.is_head or b.department == rf.department):
            raise PermissionDenied("Confidential file: only its department or a head of department may borrow it.")
        rf.status, rf.borrowed_by, rf.borrowed_at = RecordFile.Status.ON_LOAN, b, timezone.now()
        rf.due_back = due_back or timezone.localdate() + timezone.timedelta(days=7)
        notify([b], f"File {rf.file_number} lent to you", f"Please return it by {rf.due_back}.")
    elif action == "return":
        if rf.status != RecordFile.Status.ON_LOAN:
            raise ValidationError("The file is not out on loan.")
        rf.status, rf.borrowed_by, rf.borrowed_at, rf.due_back = RecordFile.Status.IN_REGISTRY, None, None, None
    elif action == "archive":
        rf.status = RecordFile.Status.ARCHIVED
    elif action == "dispose":
        if rf.retain_until and rf.retain_until > timezone.localdate():
            raise ValidationError(f"The file must be kept until {rf.retain_until}.")
        rf.status = RecordFile.Status.DISPOSED
    else:
        raise ValidationError("Unknown action.")
    rf.save()
    _record(rf, "Registry", action.upper(), user, notes)
    return rf


# ---------------------------------------------------------------- web views
def _views(key):
    model, slug, title, view_caps, manage_caps, columns, fields, dates, filt, search = SPECS[key]
    scope_fn = SCOPES.get(key)

    class List(GenericListView):
        pass

    List.model, List.required_caps, List.title, List.columns, List.filter_field, List.search_fields = model, view_caps, title, columns, filt, search
    List.detail_url_name, List.create_url_name, List.create_caps = f"registers:{key}", f"registers:{key}_new", manage_caps
    List.edit_url_name, List.edit_caps = f"registers:{key}_edit", manage_caps
    if scope_fn:
        List.scope = lambda self, qs: scope_fn(self.request.user, qs)

    class New(GenericCreateView):
        pass

    New.model, New.form_class, New.required_caps, New.title, New.detail_url_name = model, FORMS[key], manage_caps, f"New – {title}", f"registers:{key}"
    if key in ("inspections", "devinspections"):
        New.prepare = lambda self, obj: setattr(obj, "inspector", self.request.user)
    if key == "engagements":
        New.prepare = lambda self, obj: setattr(obj, "officer", self.request.user)
    if key == "notices":
        New.prepare = lambda self, obj: setattr(obj, "posted_by", self.request.user)

    class Edit(GenericUpdateView):
        pass

    Edit.model, Edit.form_class, Edit.required_caps, Edit.detail_url_name = model, FORMS[key], manage_caps, f"registers:{key}"

    class Detail(ActionDetail):
        pass

    Detail.model, Detail.required_caps = model, view_caps + (("works.view",) if key == "works" else ())
    def _label(f):
        v = str(model._meta.get_field(f).verbose_name)
        return v[:1].upper() + v[1:]

    Detail.fields = [(_label(f), f) for f in fields if f != "route"] + (
        [("Completion notes", "completion_notes"), ("Materials", "materials"), ("Labour (days)", "labour_days"), ("Cost (USD)", "cost"),
         ("Signed off by", "signed_off_by")] if key == "works" else [("With", "borrowed_by"), ("Due back", "due_back")] if key == "records"
        else [("Inspector", "inspector")] if key in ("inspections", "devinspections") else [("Officer", "officer")] if key == "engagements"
        else [("Posted by", "posted_by")] if key == "notices" else [])
    Detail.edit_url_name, Detail.edit_caps = f"registers:{key}_edit", manage_caps
    if scope_fn:
        Detail.scope = lambda self, qs: scope_fn(self.request.user, qs)
    if key in ("works", "records"):
        Detail.action_url_name = f"registers:{key}_action"
        Detail.actions = _works_actions if key == "works" else _record_actions
    if key in STAGES:
        Detail.action_url_name = f"registers:{key}_stage"
        Detail.actions = lambda self, obj, _k=key: STAGES[_k][0](self.request.user, obj)
        Detail.fields = Detail.fields + STAGES[key][2]
    return slug, List, New, Edit, Detail


def _bankrec_actions(u, r):
    acts = []
    if r.status in ("DRAFT", "RETURNED") and u.has_cap("bankrec.prepare"):
        acts.append({"title": f"Submit for review (difference USD {r.difference:,.2f})", "fields": [],
                     "buttons": [("submit", "Submit to the Treasurer", "primary")]})
    if r.status == "SUBMITTED" and u.has_cap("bankrec.approve") and r.created_by_id != u.pk:
        acts.append({"title": "Review", "fields": [("note", "Comment (required to return)", "textarea", None)],
                     "buttons": [("approve", "Approve", "success"), ("return", "Return for correction", "outline-danger")]})
    return acts


def _valuation_actions(u, v):
    acts = []
    if v.status != "APPROVED" and u.has_cap("valuation.approve") and (v.created_by_id != u.pk or u.is_ceo):
        acts.append({"title": f"Approve – rates become USD {v.monthly_rates:,.2f} a month (now USD {v.property.monthly_rates:,.2f})", "fields": [],
                     "buttons": [("approve", "Approve and update the rates", "success")]})
    if v.status != "APPROVED" and u.has_cap("valuation.manage", "valuation.approve"):
        acts.append({"title": "Owner's objection", "fields": [("objection", "Objection", "textarea", None)], "buttons": [("object", "Record objection", "secondary")]})
    return acts


def _livestock_actions(u, p):
    if p.status != "ISSUED" or not u.has_cap("livestock.manage", "permits.monitor"):
        return []
    buttons = [("complete", "Movement completed", "success")] + ([("cancel", "Cancel permit", "outline-danger")] if u.has_cap("livestock.manage") else [])
    return [{"title": "Valid on the road now" if p.valid_now else ("Levy not yet paid" if not p.levy_paid else "Not valid today"),
             "fields": [("note", "Note", "text", None)], "buttons": buttons}]


def _stage_fn(name):
    def run(*a, **k):
        from . import services

        return getattr(services, name)(*a, **k)
    return run


# key: (actions for the detail page, service function, extra detail fields)
STAGES = {
    "bankrec": (_bankrec_actions, _stage_fn("reconciliation_action"),
                [("Cash book balance", "cashbook_balance"), ("Adjusted bank balance", "adjusted_bank"), ("Adjusted cash book", "adjusted_cashbook"),
                 ("Unexplained difference", "difference"), ("Prepared by", "created_by"), ("Reviewed by", "reviewed_by"), ("Review comment", "review_note")]),
    "valuations": (_valuation_actions, _stage_fn("valuation_action"),
                   [("Total value", "total_value"), ("Annual rates", "annual_rates"), ("Monthly rates", "monthly_rates"), ("Owner's objection", "objection"),
                    ("Approved by", "approved_by"), ("Previous monthly rates", "previous_rates")]),
    "livestock": (_livestock_actions, _stage_fn("livestock_permit_action"),
                  [("Levy (USD)", "levy"), ("Levy paid", "levy_paid"), ("Bill", "bill"), ("Valid on the road today", "valid_now")]),
}


def _staff_choices(dept=None):
    User = get_user_model()
    qs = User.objects.filter(user_type=User.UserType.STAFF, is_active=True)
    if dept:
        qs = qs.filter(department=dept)
    return [(str(u.pk), u.get_full_name() or u.username) for u in qs.order_by("first_name")]


def _works_actions(self, obj):
    u, acts = self.request.user, []
    if obj.status in ("OPEN", "IN_PROGRESS") and u.has_cap("works.assign"):
        acts.append({"title": "Assign", "fields": [("assigned_to", "Give the job to", "select", _staff_choices("TECH"))], "buttons": [("assign", "Assign", "primary")]})
    if obj.status in ("OPEN", "IN_PROGRESS") and (obj.assigned_to_id == u.pk or u.has_cap("works.assign")):
        acts.append({"title": "Report progress", "fields": [("notes", "What was done", "textarea", None), ("materials", "Materials used", "text", None),
                                                           ("labour_days", "Labour (days)", "number", None), ("cost", "Cost (USD)", "number", None)],
                     "buttons": [("start", "Started", "secondary"), ("done", "Work done", "success")]})
    if obj.status == "DONE" and u.has_cap("works.assign") and obj.assigned_to_id != u.pk:
        acts.append({"title": "Sign off (District Engineer)", "fields": [("notes", "Comment", "textarea", None)],
                     "buttons": [("signoff", "Sign off", "success"), ("reopen", "Send back", "outline-danger")]})
    return acts


def _record_actions(self, obj):
    if not self.request.user.has_cap("records.manage"):
        return []
    if obj.status == "IN":
        return [{"title": "Lend the file", "fields": [("borrower", "To", "select", _staff_choices()), ("due_back", "Due back", "date", None)],
                 "buttons": [("lend", "Lend", "primary"), ("archive", "Archive", "secondary"), ("dispose", "Dispose", "outline-danger")]}]
    if obj.status == "LOAN":
        return [{"title": "File returned?", "fields": [], "buttons": [("return", "Returned to registry", "success")]}]
    return []


VIEWS = {k: _views(k) for k in SPECS}


@cap_required("works.manage", "works.view", "works.assign")
@require_POST
def works_action(request, pk):
    wo = get_object_or_404(WorkOrder.objects.alive(), pk=pk)
    run_action(request, work_action, request.user, wo, request.POST.get("action"), assigned_to=request.POST.get("assigned_to"),
               notes=request.POST.get("notes", ""), materials=request.POST.get("materials", ""), labour_days=request.POST.get("labour_days") or None,
               cost=request.POST.get("cost") or None, success="Work order updated.")
    return redirect("registers:works", pk=pk)


@cap_required("records.manage")
@require_POST
def records_action(request, pk):
    rf = get_object_or_404(RecordFile.objects.alive(), pk=pk)
    run_action(request, record_action, request.user, rf, request.POST.get("action"), borrower=request.POST.get("borrower"),
               due_back=request.POST.get("due_back") or None, success="Registry updated.")
    return redirect("registers:records", pk=pk)


app_name = "registers"
urlpatterns = []
for _k, (_slug, _L, _N, _E, _D) in VIEWS.items():
    urlpatterns += [path(f"{_slug}/", _L.as_view(), name=f"{_k}_list"), path(f"{_slug}/new/", _N.as_view(), name=f"{_k}_new"),
                    path(f"{_slug}/<uuid:pk>/", _D.as_view(), name=_k), path(f"{_slug}/<uuid:pk>/edit/", _E.as_view(), name=f"{_k}_edit")]


def _stage_view(key):
    model, view_caps = SPECS[key][0], SPECS[key][3]

    @cap_required(*view_caps)
    @require_POST
    def view(request, pk):
        obj = get_object_or_404(model.objects.alive(), pk=pk)
        data = {k: v for k, v in request.POST.items() if k not in ("csrfmiddlewaretoken", "action")}
        run_action(request, STAGES[key][1], request.user, obj, request.POST.get("action"), success="Updated.", **data)
        return redirect(f"registers:{key}", pk=pk)
    return view


for _k in STAGES:
    urlpatterns.append(path(f"{SPECS[_k][1]}/<uuid:pk>/stage/", _stage_view(_k), name=f"{_k}_stage"))
from .data import data_hub  # noqa: E402

urlpatterns += [path("admin/data/", data_hub, name="data_hub"),
                path("technical/works/<uuid:pk>/action/", works_action, name="works_action"),
                path("admin/records/<uuid:pk>/action/", records_action, name="records_action")]
