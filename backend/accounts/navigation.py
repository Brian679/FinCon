"""Sidebar navigation built from the user's capabilities."""
from django.urls import NoReverseMatch, reverse

from core.models import Department


# Django-admin style "Add" links next to sidebar entries (list url name -> add url name)
ADD_LINKS = {
    "accounts:contracts": ("accounts:contract_new", "contracts.issue"),
    "registers:diary_list": ("registers:diary_new", "diary.manage"),
    "finance:business_types": ("finance:business_type_new", ("licence.approve", "billing.run")),
    "finance:receipts": ("finance:receipt_new", "receipt.create"), "finance:accounts": ("finance:account_new", "accounts.manage"),
    "finance:licences": ("finance:licence_new", "licence.manage"), "finance:vouchers": ("finance:voucher_new", "voucher.prepare"),
    "finance:suppliers": ("finance:supplier_new", "supplier.manage"), "finance:requisitions": ("finance:requisition_new", None),
    "finance:cashups": ("finance:cashup_new", "cashup.submit"), "finance:area_list": ("finance:area_new", "areas.manage"),
    "finance:leases": ("finance:lease_new", "leases.manage"), "finance:messages": ("finance:broadcast", "reminders.send"),
    "workflow:tasks": ("workflow:task_new", ("tasks.assign_any", "tasks.assign_department")), "workflow:complaints": ("workflow:complaint_new", ("complaints.manage", "complaints.department", "complaints.view_all")),
    "workflow:requests": ("workflow:request_new", None), "workflow:correspondence": ("workflow:letter_new", "correspondence.manage"),
    "workflow:in_tray": ("workflow:letter_new", "correspondence.manage"),
    "departments:leave": ("departments:leave_new", None), "departments:stands": ("departments:stand_new", "stands.manage"),
    "departments:projects": ("departments:project_new", "projects.manage"), "departments:findings": ("departments:finding_new", "audit.findings_manage"),
    "departments:incidents": ("departments:incident_new", "incidents.manage"), "departments:activities": ("departments:activity_new", "activities.manage"),
    "departments:plans": ("departments:plan_new", "plans.review"), "departments:assets": ("departments:asset_new", "assets.manage"),
    "departments:risks": ("departments:risk_new", "risks.manage"), "departments:meetings": ("departments:meeting_new", "meetings.manage"),
    "departments:tickets": ("departments:ticket_new", None), "departments:policies": ("departments:policy_new", "policies.manage"),
    "accounts:users": ("accounts:user_new", "users.manage"),
    "finance:fines": ("finance:fine_new", "fines.issue"), "social:wildlife_list": ("social:wildlife_new", "wildlife.manage"),
    "social:hunts": ("social:hunt_new", "hunts.manage"), "social:permits": ("social:permit_new", "permits.manage"),
    "social:farms": ("social:farm_new", "farms.manage"), "social:water_list": ("social:water_new", "water.manage"),
    "social:quotas": ("social:quota_new", "hunts.manage"),
    "registers:roads_list": ("registers:roads_new", "roads.manage"), "registers:lights_list": ("registers:lights_new", "lighting.manage"),
    "registers:works_list": ("registers:works_new", "works.manage"), "registers:records_list": ("registers:records_new", "records.manage"),
    "registers:inspections_list": ("registers:inspections_new", "health.manage"),
    "registers:layouts_list": ("registers:layouts_new", "stands.manage"),
    "registers:devinspections_list": ("registers:devinspections_new", "stands.manage"),
    "registers:sanitation_list": ("registers:sanitation_new", "sanitation.manage"),
    "registers:facilities_list": ("registers:facilities_new", "facilities.manage"),
    "registers:land_list": ("registers:land_new", "land.manage"), "registers:engagements_list": ("registers:engagements_new", "engagements.manage"),
    "registers:notices_list": ("registers:notices_new", "notices.manage"), "registers:audits_list": ("registers:audits_new", "auditplan.manage"),
    "workflow:memos": ("workflow:memo_new", None), "workflow:funds": ("workflow:fund_new", None),
    "portal:complaints": ("portal:complaint_new", None), "portal:requests": ("portal:request_new", None),
    "portal:properties": ("portal:link_code", None), "portal:plans": ("portal:plan_new", None), "portal:stands": ("portal:stand_new", None),
    "portal:certificates": ("portal:certificate_new", None), "portal:fines": ("portal:fine_find", None), "portal:permits": ("portal:permit_apply", None),
}

_current_user = None


def _item(label, name, *args):
    try:
        item = {"label": label, "url": reverse(name, args=args)}
    except NoReverseMatch:
        return None
    add = ADD_LINKS.get(name)
    if add:
        caps = add[1]
        if caps is None or (_current_user is not None and _current_user.has_cap(*((caps,) if isinstance(caps, str) else caps))):
            try:
                item["add"] = reverse(add[0])
            except NoReverseMatch:
                pass
    return item


def build_nav(user):
    global _current_user
    _current_user = user
    if user.is_client:
        return [
            {"title": "My council", "items": [
                _item("Home", "portal:dashboard"),
            ]},
            {"title": "Payments", "items": [
                _item("My bills", "portal:bills"),
                _item("Payment history", "portal:receipts"),
                _item("Statements", "portal:accounts"),
            ]},
            {"title": "My property", "items": [
                _item("My properties", "portal:properties"),
                _item("Stand applications", "portal:stands"),
                _item("Building plans", "portal:plans"),
            ]},
            {"title": "Licences & permits", "items": [
                _item("Licences", "portal:licences"),
                _item("Permits", "portal:permits"),
                _item("Fines", "portal:fines"),
            ]},
            {"title": "Letters & certificates", "items": [
                _item("Proof of residence", "portal:certificates"),
            ]},
            {"title": "Help & feedback", "items": [
                _item("Report a problem", "portal:requests"),
                _item("Feedback", "portal:complaints"),
                _item("Council notices", "portal:notices"),
            ]},
        ]
    c = user.has_cap
    D = Department
    sees_all = user.sees_all_departments()
    dept = user.department
    role = user.role
    sections = []

    # ---- The person's own department: its day-to-day work and its registers in one place.
    # (Personal things – profile, leave, payslips, notifications – are under the profile icon.)
    general = [_item("Dashboard", "core:dashboard")]
    from core.geo import available_layers

    if available_layers(user):
        general.append(_item("Map", "core:map"))
    if user.is_ceo or c("reports.executive"):
        general.append(_item("Executive overview", "core:executive"))
    if c("ceo.followup"):
        general.append(_item("Awaiting the CEO", "core:ceo_awaiting"))
    if c("diary.view", "diary.manage"):
        general.append(_item("CEO's Diary – Appointments", "registers:diary_list"))
    if c("dept.overview", "dept.overview_all"):
        general.append(_item("Department overview", "departments:overview"))
    full = user.role != "CONTRACTOR"      # contracted personnel see only the features they were given
    general += [
        _item("Incoming Correspondence", "workflow:in_tray") if full or c("correspondence.manage") else None,
        _item("Telephone Messages", "workflow:phone_messages") if full or c("calls.log") else None,
        _item("Tasks", "workflow:tasks"),
        _item("Internal Memoranda", "workflow:memos") if full or c("memos.send") else None,
        _item("Requests for Funds", "workflow:funds") if c("funds.request") else None,
        _item("Purchase Requisitions", "finance:requisitions") if c("requisition.create") else None,
        _item("Service Requests & Faults", "workflow:requests") if full or c("requests.department") else None,
        _item("ICT Service Desk", "departments:tickets") if not c("ict.manage") and (full or c("ict.raise")) else None,
    ]
    if c("leave.approve", "leave.hr_approve", "leave.ceo_approve"):
        general.append(_item("Leave Approvals", "departments:leave"))
    if c("contracts.issue"):
        general.append(_item("Contracted Personnel", "accounts:contracts"))
    if c("certificates.issue"):
        general.append(_item("Letters & Certificates – Issuance", "finance:certificates"))
    if c("accounts.manage", "growth.manage", "land.manage", "finance.view_all", "land.view", "claims.review", "certificates.issue", "receipt.create"):
        general.append(_item("Stands, houses & farms (owners & beneficiaries)", "finance:stands"))
    if c("resolutions.update") and not c("meetings.view"):
        general.append(_item("Council resolutions for the department", "departments:resolutions"))
    sections.append({"title": user.get_department_display() or "My department", "items": general, "own": True})

    # ---- Complaints are confidential: customer care, the CEO, heads (their department) and officers given one.
    if c("complaints.view_all", "complaints.manage", "complaints.department"):
        sections.append({"title": "Customer care", "items": [_item("Complaints, compliments & suggestions", "workflow:complaints")]})
    else:
        from workflow.models import Complaint

        if Complaint.objects.alive().filter(assigned_to=user).exists():
            sections.append({"title": "Customer care", "items": [_item("Complaints given to me", "workflow:complaints")]})

    def show(code):
        return dept == code or sees_all

    # ---- Finance department
    if c("finance.view") and show(D.FINANCE):
        fin = []
        if c("receipt.create"):
            fin.append(_item("Receipting counter", "finance:receipt_new"))
        fin.append(_item("Receipts (income)", "finance:receipts"))
        if c("accounts.manage", "finance.view_all"):
            fin += [_item("Client accounts", "finance:accounts"), _item("Bills", "finance:bills")]
        if c("areas.view", "accounts.manage"):
            fin.append(_item("Business Centres – Revenue Compliance", "finance:areas"))
        if c("claims.review"):
            fin.append(_item("Stand registration requests", "finance:claims"))
        if c("leases.view", "leases.manage"):
            fin.append(_item("Leases", "finance:leases"))
        if c("billing.run"):
            fin.append(_item("Billing runs", "finance:billing_runs"))
        if c("messages.view", "reminders.send"):
            fin.append(_item("Messages & reminders", "finance:messages"))
        if c("cashup.submit", "cashup.verify"):
            fin.append(_item("Cash-ups", "finance:cashups"))
        if c("licence.view"):
            fin += [_item("Licences", "finance:licences"), _item("Business Types & Licence Fees", "finance:business_types")]
        if c("voucher.prepare", "voucher.check", "voucher.approve", "voucher.authorise", "finance.view_all"):
            fin.append(_item("Payment vouchers (expenditure)", "finance:vouchers"))
        if c("budget.view", "budget.manage"):
            fin.append(_item("Budget vs actual", "finance:budget"))
        if c("bank.manage", "finance.view_all"):
            fin += [_item("Bank accounts & cashbook", "finance:banks"), _item("Exchange rates", "finance:rates")]
        if c("payments.online_view"):
            fin.append(_item("Online payments", "finance:online_payments"))
        if c("finance.reports"):
            fin.append(_item("Financial reports", "finance:reports"))
        if c("fines.view"):
            fin.append(_item("Fines & penalties", "finance:fines"))
        if c("hunts.view") and dept != D.SOCIAL_SERVICES:
            fin.append(_item("CAMPFIRE trophy fees", "social:hunts"))
        if c("permits.view") and dept != D.SOCIAL_SERVICES:
            fin.append(_item("Sand, mining & forestry permits", "social:permits"))
        if c("farms.view") and dept != D.SOCIAL_SERVICES:
            fin.append(_item("Farms", "social:farm_schemes"))
        if c("payroll.view", "payroll.manage"):
            fin += [_item("Payroll", "payroll:payroll"), _item("Salaries", "payroll:salaries"), _item("Salaries owed to staff", "payroll:arrears"),
                    _item("PAYE tax tables", "payroll:tax")]
        sections.append({"title": "Finance", "items": fin})


    # ---- Administration department
    # ---- Administration, by functional unit
    if show(D.ADMINISTRATION) or (dept == D.EXECUTIVE and c("meetings.view")) or c("procurement.order", "fleet.view", "quotations.view"):
        units = []
        sec = []
        if c("meetings.view"):
            sec += [_item("Council Meetings", "departments:meetings"), _item("Council Resolutions", "departments:resolutions")]
        if c("policies.view"):
            sec.append(_item("Policies & By-laws", "departments:policies"))
        if c("correspondence.manage"):
            sec.append(_item("Correspondence Register", "workflow:correspondence"))
        if c("records.view", "records.manage"):
            sec.append(_item("Registry (Records Management)", "registers:records_list"))
        units.append(("Administration – Secretariat & Records", sec))
        hr = []
        if c("hr.view", "hr.manage"):
            hr.append(_item("Personnel Records", "registers:staff_records_list"))
        if c("hr.view") and not c("hr.manage"):
            hr.append(_item("Staff Directory", "departments:staff"))
        if c("recruitment.manage"):
            hr += [_item("Recruitment – Vacancies", "registers:vacancies_list"), _item("Recruitment – Candidates", "registers:applicants_list")]
        if c("training.manage", "hr.view"):
            hr.append(_item("Training & Development", "registers:trainings_list"))
        if c("discipline.manage", "discipline.view"):
            hr.append(_item("Disciplinary & Grievance Register", "registers:discipline_list"))
        units.append(("Administration – Human Resources", hr))
        proc = []
        if c("procurement.order", "finance.view_all"):
            proc.append(_item("Purchase Orders", "finance:orders"))
        if c("quotations.view", "quotations.manage"):
            proc.append(_item("Quotations Register", "registers:quotations_list"))
        if c("supplier.manage", "finance.view_all"):
            proc.append(_item("Supplier Register", "finance:suppliers"))
        units.append(("Administration – Procurement", proc))
        fleet = []
        if c("fleet.view", "fleet.manage"):
            fleet += [_item("Fleet Register", "registers:vehicles_list"), _item("Vehicle Logbook", "registers:trips_list"),
                      _item("Fuel Register", "registers:fuel_list")]
        units.append(("Administration – Fleet Management", fleet))
        est = []
        if c("land.view", "land.manage"):
            est.append(_item("Land Bank Register", "registers:land_list"))
        if c("ict.manage"):
            est.append(_item("ICT Service Desk", "departments:tickets"))
        if c("data.view", "data.manage"):
            est.append(_item("Information Management & Data Quality", "registers:data_hub"))
        units.append(("Administration – Estates, ICT & Information", est))
        pr = []
        if c("engagements.view", "engagements.manage"):
            pr.append(_item("Stakeholder Engagement", "registers:engagements_list"))
        if c("notices.manage"):
            pr.append(_item("Public Notices", "registers:notices_list"))
        units.append(("Administration – Public Relations", pr))
        for title, items in units:
            if [i for i in items if i]:
                sections.append({"title": title, "items": items})

    # ---- Assets register (each department sees its own assets)
    if c("assets.view"):
        asset_label = "Assets & infrastructure" if (c("assets.manage") or sees_all) else "My department's assets"
        sections.append({"title": "Assets", "items": [_item(asset_label, "departments:assets")]})

    # ---- Social services: one block per officer's functions (the Director sees all of them)
    if show(D.SOCIAL_SERVICES):
        community = []
        if c("facilities.view", "facilities.manage"):
            community.append(_item("Schools & clinics development", "registers:facilities_list"))
        community_staff = c("facilities.view", "facilities.manage", "dept.overview_all") or role in ("SAFETY_OFFICER",)
        if c("incidents.view") and community_staff:
            community.append(_item("Disasters & incidents (public safety)", "departments:incidents"))
        if c("activities.manage", "activities.verify", "dept.overview_all") and (dept == D.SOCIAL_SERVICES or sees_all) and community_staff:
            community.append(_item("Community programmes & campaigns", "departments:activities"))
        if c("stands.view") and not c("stands.manage"):
            community.append(_item("Housing & stand allocation (Growth Points)", "departments:stands"))
        if community:
            sections.append({"title": "Community services", "items": community})
        health = []
        if c("health.view", "health.manage"):
            health.append(_item("Public health inspections", "registers:inspections_list"))
        if c("licence.inspect"):
            health.append(_item("Health certificate inspections", "finance:licences"))
        if c("water.view", "water.manage"):
            health.append(_item("Water points & boreholes", "social:water_list"))
        if c("sanitation.view", "sanitation.manage"):
            health.append(_item("Public ablutions & waste management", "registers:sanitation_list"))
        if c("health.manage") and not community_staff:
            health.append(_item("Hygiene promotion campaigns", "departments:activities"))
        if health:
            sections.append({"title": "Public health & WASH", "items": health})
        natres = []
        if c("wildlife.view", "wildlife.manage"):
            natres.append(_item("CAMPFIRE – wildlife database", "social:wildlife_list"))
        if c("hunts.view", "hunts.manage"):
            natres += [_item("CAMPFIRE – hunting quotas", "social:quotas"), _item("CAMPFIRE – trophy hunts", "social:hunts"),
                       _item("CAMPFIRE revenue by ward", "social:campfire")]
        if c("permits.monitor"):
            natres.append(_item("Permit check-in / check-out", "social:permit_checks"))
        if c("permits.view", "permits.manage"):
            natres.append(_item("Sand, mining & forestry permits", "social:permits"))
        if c("wildlife.manage", "permits.manage") and c("incidents.view"):
            natres.append(_item("Human-wildlife conflict & fires", "departments:incidents"))
        if c("wildlife.manage") and not community_staff:
            natres.append(_item("Environmental campaigns, fireguards & land reclamation", "departments:activities"))
        if natres:
            sections.append({"title": "Environment & natural resources", "items": natres})
        if c("farms.view", "farms.manage"):
            sections.append({"title": "Agriculture", "items": [_item("Farms", "social:farm_schemes"), _item("Farmers & plots", "social:farms")]})

    # ---- Growth Points: the Growth Point Manager oversees every growth point
    if show(D.GROWTH_POINTS) or c("growth.manage"):
        gp = []
        if c("areas.view"):
            gp += [_item("Growth points – shops, houses & stands", "finance:areas"), _item("Growth point list", "finance:area_list")]
        if c("stands.manage"):
            gp.append(_item("Housing & stand allocation", "departments:stands"))
            gp.append(_item("Stands Available – by Business Centre", "registers:available_list"))
        if c("stands.view", "stands.manage"):
            gp.append(_item("Layout Plans & Stand Surveys", "registers:layouts_list"))
            gp.append(_item("Development Compliance Inspections", "registers:devinspections_list"))
        if c("leases.view"):
            gp.append(_item("Council premises leases", "finance:leases"))
        if c("plans.view") and dept == D.GROWTH_POINTS:
            gp.append(_item("Building plans at growth points", "departments:plans"))
        if c("projects.view") and dept == D.GROWTH_POINTS:
            gp.append(_item("Housing & infrastructure projects", "departments:projects"))
        if gp:
            sections.append({"title": "Growth Points", "items": gp})
    if c("fines.issue") and dept not in (D.FINANCE,) and not sees_all:
        sections.append({"title": "By-law enforcement", "items": [_item("Fines I have issued", "finance:fines")]})

    # ---- Technical services
    if show(D.TECHNICAL_SERVICES):
        tech = []
        if c("projects.view"):
            tech.append(_item("Projects & infrastructure", "departments:projects"))
        if c("plans.view"):
            tech.append(_item("Building plans (development control)", "departments:plans"))
        if c("roads.view", "roads.manage"):
            tech.append(_item("Road network", "registers:roads_list"))
        if c("lighting.view", "lighting.manage"):
            tech.append(_item("Public lighting", "registers:lights_list"))
        if c("works.view", "works.manage"):
            tech.append(_item("Engineering work orders (job cards)", "registers:works_list"))
        if tech:
            sections.append({"title": "Technical services", "items": tech})

    # ---- Internal audit (audit findings addressed to my department for heads)
    audit_items = []
    if c("audit.findings_view") or c("audit.respond"):
        audit_items.append(_item("Internal audit findings" if c("audit.findings_view") else "Audit findings for my department", "departments:findings"))
    if c("auditplan.view", "auditplan.manage"):
        audit_items.append(_item("Internal audit plan", "registers:audits_list"))
    if c("risks.view", "risks.manage"):
        audit_items.append(_item("Risk register", "departments:risks"))
    if audit_items:
        own = dept == D.INTERNAL_AUDIT or sees_all
        sections.append({"title": "Internal audit" if own else "Audit & risks – my department", "items": audit_items})

    gov = []
    if c("audit.view_trail"):
        gov.append(_item("Audit trail", "core:audit_trail"))
    if c("users.manage", "users.view"):
        gov.append(_item("User management", "accounts:users"))
    if c("users.manage"):
        gov.append(_item("System administration (restricted)", "admin:index"))
    if gov:
        sections.append({"title": "Governance", "items": gov})

    for sec in sections:
        sec["items"] = [i for i in sec["items"] if i]
    # Everyone except the CEO / Internal Audit: fold their own department's registers into their department section.
    if not sees_all:
        own_titles = {D.FINANCE: ("Finance", "Procurement", "Assets"), D.ADMINISTRATION: ("Administration", "Procurement", "Assets", "Staff development"),
                      D.SOCIAL_SERVICES: ("Social services", "Assets"), D.TECHNICAL_SERVICES: ("Technical services", "Assets"),
                      D.INTERNAL_AUDIT: ("Internal audit",), D.GROWTH_POINTS: ("Growth Points", "Assets")}.get(dept, ())
        head = sections[0]
        rest = []
        for sec in sections[1:]:
            if sec["title"] in own_titles or sec["title"].startswith("Audit & risks"):
                head["items"] += [i for i in sec["items"] if i["url"] != head["items"][0]["url"]]
            else:
                rest.append(sec)
        sections = [head] + rest
    seen = set()
    for sec in sections:
        kept = []
        for it in sec["items"]:
            if it and it["url"] not in seen:
                seen.add(it["url"])
                kept.append(it)
        sec["items"] = kept
    sections = [sec for sec in sections if sec["items"]]
    # Menu headings are departments; a department's units (e.g. Administration – Fleet Management) are sub-headings inside it.
    for sec in sections:
        t = sec["title"]
        if t.startswith("Administration – ") or t == "Assets":
            sec["group"], sec["sub"] = "Administration", t.split(" – ", 1)[-1]
        elif t in SOCIAL_UNITS:
            sec["group"], sec["sub"] = "Social Services", t
        else:
            sec["group"], sec["sub"] = t, ""
    return sections


SOCIAL_UNITS = ("Community services", "Public health & WASH", "Environment & natural resources", "Agriculture")


def grouped(sections):
    """[{title, sections}] – consecutive sections of the same department under one heading."""
    out = []
    for sec in sections:
        g = sec.get("group", sec["title"])
        if out and out[-1]["title"] == g:
            out[-1]["sections"].append(sec)
        else:
            out.append({"title": g, "sections": [sec]})
    for g in out:
        if len(g["sections"]) == 1:
            g["sections"][0]["sub"] = ""
    return out
