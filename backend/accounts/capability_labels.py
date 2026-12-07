"""Plain-English names for capabilities, for the tick boxes on the Roles page."""

AREAS = {
    "accounts": "Ratepayer accounts", "activities": "Department activity reports", "areas": "Trading areas & shop boards", "assets": "Assets register",
    "audit": "Internal audit", "auditplan": "Annual audit plan", "bank": "Bank accounts & cashbook", "bankrec": "Bank reconciliation",
    "billing": "Billing runs", "budget": "Budget", "burials": "Cemeteries & burials", "calls": "Telephone messages", "cashup": "Cash-ups",
    "ceo": "Office of the CEO", "certificates": "Letters & certificates", "claims": "Stand registration requests", "complaints": "Complaints & feedback",
    "contracts": "Contracted personnel", "correspondence": "Incoming correspondence", "councillors": "Councillors & committees",
    "dashboard": "Dashboard", "data": "Data & information management", "dept": "Department overview", "devlevy": "Development levy (communal)",
    "diary": "CEO's diary", "diptanks": "Dip tanks", "discipline": "Disciplinary cases", "engagements": "Stakeholder engagement",
    "facilities": "Public facilities", "farms": "Agricultural farms", "finance": "Finance", "fines": "Fines & penalties", "fleet": "Fleet & vehicles",
    "funds": "Requests for funds", "gis": "GIS maps & layers", "growth": "Growth points", "health": "Public health inspections", "hr": "Human resources",
    "hunts": "CAMPFIRE hunts & quotas", "ict": "ICT service desk", "incidents": "Incidents & disasters", "land": "Council land bank",
    "leases": "Leases", "leave": "Leave", "licence": "Licences", "lighting": "Public lighting", "livestock": "Livestock movement permits",
    "meetings": "Council meetings", "memos": "Memos", "messages": "SMS & message log", "notices": "Public notices",
    "offences": "Offence schedule", "payments": "Online payments", "payroll": "Payroll", "permits": "Natural-resource permits",
    "plans": "Building plans", "policies": "Policies & by-laws", "pound": "Pound", "procplan": "Procurement plan", "procurement": "Purchase orders",
    "projects": "Projects", "quotations": "Quotations", "receipt": "Receipts", "records": "Records & registry", "recruitment": "Recruitment",
    "reminders": "Reminders to ratepayers", "reports": "Reports", "requests": "Service requests & faults", "requisition": "Purchase requisitions",
    "resolutions": "Council resolutions", "risks": "Risk register", "roads": "Road network", "sanitation": "Sanitation & waste",
    "stands": "Stands & housing", "stores": "Council stores", "supplier": "Suppliers", "tasks": "Tasks", "training": "Training",
    "users": "Staff accounts", "valuation": "Valuation roll", "voucher": "Payment vouchers", "water": "Water points", "welfare": "Social welfare",
    "wildlife": "CAMPFIRE wildlife", "works": "Engineering work orders",
}

ACTIONS = {
    "view": "See", "manage": "Add & change", "approve": "Approve", "issue": "Issue", "create": "Create", "request": "Request",
    "assign": "Assign", "authorise": "Authorise", "check": "Check", "pay": "Pay", "prepare": "Prepare", "verify": "Verify",
    "review": "Review", "allocate": "Allocate", "inspect": "Inspect", "monitor": "Monitor at site", "send": "Send", "run": "Run",
    "log": "Log", "raise": "Raise a ticket", "submit": "Submit", "waive": "Waive", "respond": "Respond", "order": "Order", "update": "Update",
    "view_all": "See all departments", "view_trail": "Audit trail", "findings_manage": "Record findings", "findings_view": "See findings",
    "void_request": "Request a void", "void_approve": "Approve a void", "hod_approve": "Approve as head", "admin_approve": "Approve as Administration",
    "treasurer_approve": "Approve as Treasurer", "ceo_approve": "Approve as CEO", "accountant_approve": "Approve as Accountant",
    "hr_approve": "Approve as HR", "finance_check": "Funds check", "assign_any": "Assign to anyone", "assign_department": "Assign in department",
    "overview": "Own department", "overview_all": "All departments", "department": "Department's", "assigned": "Assigned to me",
    "condition": "Condition reports", "online_view": "See", "followup": "Follow up", "reports": "Reports", "executive": "Executive",
    "apply": "Apply",
}


def area_label(area):
    return AREAS.get(area, area.replace("_", " ").capitalize())


def action_label(action):
    return ACTIONS.get(action, action.replace("_", " ").capitalize() or "Use")


def grouped(caps):
    """[(area label, [(cap, action label), ...]), ...] sorted by area label."""
    out = {}
    for cap in caps:
        area, _, action = cap.partition(".")
        out.setdefault(area_label(area), []).append((cap, action_label(action)))
    return sorted(out.items())
