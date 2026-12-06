"""Contracted personnel: access codes issued by a head of department.

The code is the only credential, so it is long (16 characters from a 31-letter alphabet, about 79 bits), shown once,
stored only as a SHA-256 hash, and stops working when the contract ends, is revoked or a new code is issued.
"""
import hashlib
import re
import secrets

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from core import audit
from core.models import AuditLog

from .models import ContractAccess, ContractReport, User

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # no 0/O, 1/I/L
CODE_LENGTH = 16

# Duties a head of department may give contracted personnel. A duty is offered when the department does that work, and
# only the department's own rights for it are granted. Approval, authorisation, payment, payroll, HR-file and
# user-administration rights are never in this list.
FEATURES = [
    ("revenue", "Revenue collection – receipts and cash-up", {"receipt.create", "cashup.submit", "finance.view", "areas.view"}),
    ("accounts", "Client accounts – maintenance and data capture", {"accounts.manage"}),
    ("licensing", "Licensing – shop and business licences", {"licence.view", "licence.manage", "licence.inspect"}),
    ("leases", "Leases", {"leases.view", "leases.manage"}),
    ("valuation", "Valuation roll – property valuation", {"valuation.view", "valuation.manage"}),
    ("fines", "By-law enforcement – fines", {"fines.issue", "fines.view"}),
    ("reminders", "Client reminders and messages", {"reminders.send", "messages.view"}),
    ("stands", "Stands and housing", {"stands.view", "stands.manage", "areas.view", "areas.manage"}),
    ("growth", "Growth point markets, premises and development control", {"growth.manage", "areas.view", "plans.view"}),
    ("land", "Land Bank Register", {"land.view", "land.manage"}),
    ("records", "Registry (Records Management)", {"records.view", "records.manage"}),
    ("correspondence", "Correspondence and telephone messages", {"correspondence.manage", "calls.log"}),
    ("fleet", "Fleet Management – vehicles and trip logs", {"fleet.view", "fleet.manage"}),
    ("assets", "Asset Register – verification and condition", {"assets.view", "assets.condition", "assets.manage"}),
    ("stores", "Council stores – receipts and issues of stock", {"stores.view", "stores.manage"}),
    ("quotations", "Procurement – Quotations Register", {"quotations.view", "quotations.manage"}),
    ("works", "Engineering works, roads and public lighting", {"works.view", "works.manage", "roads.view", "roads.manage",
                                                               "lighting.view", "lighting.manage"}),
    ("projects", "Capital projects – site supervision", {"projects.view", "projects.manage"}),
    ("plans", "Building plans – inspection", {"plans.view", "plans.review"}),
    ("health", "Public health inspections", {"health.view", "health.manage", "licence.inspect"}),
    ("water", "Water points and sanitation", {"water.view", "water.manage", "sanitation.view", "sanitation.manage"}),
    ("wildlife", "CAMPFIRE – wildlife and hunting", {"wildlife.view", "wildlife.manage", "hunts.view"}),
    ("permits", "Natural resource permits", {"permits.view", "permits.manage"}),
    ("permit_checks", "Permit checks – vehicles in and out at collection points", {"permits.view", "permits.monitor"}),
    ("livestock", "Livestock movement permits", {"livestock.view", "livestock.manage"}),
    ("diptanks", "Dip tanks – dipping register", {"diptanks.view", "diptanks.manage"}),
    ("pound", "Pound – impounded animals", {"pound.view", "pound.manage"}),
    ("burials", "Cemeteries – burials register", {"burials.view", "burials.manage"}),
    ("farms", "Agricultural farms", {"farms.view", "farms.manage"}),
    ("community", "Community facilities and incidents", {"facilities.view", "facilities.manage", "incidents.view", "incidents.manage"}),
    ("activities", "Field activities and community programmes", {"activities.manage"}),
    ("data", "Information Management & Data Quality", {"data.view", "data.manage"}),
    ("engagement", "Stakeholder Engagement and Public Notices", {"engagements.view", "engagements.manage", "notices.manage", "notices.view"}),
    ("councillors", "Ward councillors and committees", {"councillors.view", "councillors.manage"}),
    ("diary", "CEO's diary – appointments", {"diary.view", "diary.manage"}),
    ("audit", "Internal audit fieldwork", {"audit.findings_view", "auditplan.view"}),
    ("requests", "Service Requests & Faults (department)", {"requests.department"}),
    ("complaints", "Complaints assigned to them", {"complaints.assigned"}),
    ("memos", "Internal Memoranda", {"memos.send"}),
    ("ict", "ICT Service Desk – raise tickets", {"ict.raise"}),
]
FEATURE_LABELS = {k: label for k, label, _c in FEATURES}

# How each department engages contracted personnel: the engagement, the duties it normally needs and what the person does.
ENGAGEMENTS = {
    "FINANCE": [
        ("revenue_collector", "Revenue collector", ["revenue", "reminders", "memos"],
         "Collect rates, rents, levies and licence fees in the assigned area, issue official receipts and cash up daily."),
        ("debt_collector", "Debt collection agent", ["revenue", "reminders", "accounts"],
         "Follow up arrears, send reminders, agree payment plans and receive payments against client accounts."),
        ("billing_clerk", "Billing and data capture clerk", ["accounts", "reminders"],
         "Capture and clean client account details, property codes and billing information."),
        ("valuer", "Property valuer", ["valuation", "stands"],
         "Value properties for the valuation roll and submit valuations for approval."),
        ("licensing_inspector", "Licensing inspector", ["licensing", "fines"],
         "Inspect businesses for valid licences, record inspections and issue fines for unlicensed trading."),
    ],
    "GROWTH": [
        ("market_supervisor", "Market supervisor", ["growth", "fines", "reminders"],
         "Supervise markets and council premises, remind traders of fees due and enforce by-laws."),
        ("land_surveyor", "Land surveyor", ["stands", "growth"],
         "Survey and peg stands, confirm stand boundaries and update the stands register."),
        ("valuer", "Property valuer", ["valuation", "stands"],
         "Value properties at the growth points for the valuation roll."),
        ("bylaw_officer", "By-law enforcement officer", ["fines", "growth"],
         "Patrol growth points, stop illegal structures and trading, and issue fines."),
    ],
    "TECH": [
        ("building_inspector", "Building inspector", ["plans", "fines"],
         "Inspect building plans and construction sites at each stage and record the findings."),
        ("works_supervisor", "Works / road supervisor", ["works", "projects", "requests"],
         "Supervise road, drainage and lighting works, report progress and attend to faults."),
        ("artisan", "Artisan (builder, electrician, plumber)", ["works", "requests"],
         "Carry out assigned repairs and maintenance and report on each job."),
        ("project_consultant", "Project consultant / engineer", ["projects", "works", "plans"],
         "Design and supervise capital projects and certify work done."),
    ],
    "SOCIAL": [
        ("eht", "Environmental health technician", ["health", "water", "burials", "fines"],
         "Inspect premises, water and sanitation, manage cemeteries and enforce public health by-laws."),
        ("nr_monitor", "Natural resources monitor", ["permit_checks", "livestock", "fines"],
         "Check permits and vehicles in and out at sand and resource collection points, and stop illegal extraction."),
        ("diptank_attendant", "Dip tank attendant", ["diptanks", "livestock"],
         "Run dipping sessions and keep the dipping register for each dip tank."),
        ("pound_keeper", "Pound keeper", ["pound"],
         "Receive impounded animals, keep the pound register and release animals once fees are paid."),
        ("cemetery_attendant", "Cemetery attendant", ["burials"],
         "Allocate graves and keep the burials register."),
        ("community_facilitator", "Community facilitator", ["community", "activities"],
         "Mobilise communities, run programmes and report incidents and facility needs."),
        ("wildlife_monitor", "Wildlife monitor (CAMPFIRE)", ["wildlife", "fines"],
         "Monitor wildlife and hunting, and report human-wildlife conflict."),
        ("wash_technician", "Water and sanitation technician", ["water", "requests"],
         "Repair and maintain boreholes, water points and ablution facilities."),
        ("extension_assistant", "Agricultural extension assistant", ["farms", "livestock", "activities"],
         "Visit farms, record farm details and advise farmers."),
    ],
    "ADMIN": [
        ("registry_clerk", "Registry clerk", ["records", "correspondence"],
         "Register incoming and outgoing correspondence and file records."),
        ("stores_clerk", "Stores clerk", ["stores", "assets"],
         "Receive and issue stock, keep stock cards and verify assets."),
        ("driver", "Driver", ["fleet"],
         "Drive council vehicles and keep the trip log and fuel records."),
        ("ict_technician", "ICT technician", ["ict", "data", "assets"],
         "Maintain computers and the network, and keep ICT assets recorded."),
        ("data_capture", "Data capture clerk", ["data", "records"],
         "Capture and check data for council registers."),
        ("procurement_assistant", "Procurement assistant", ["quotations", "stores"],
         "Obtain quotations from suppliers and record them in the register."),
        ("land_assistant", "Land and assets assistant", ["land", "assets"],
         "Update the land bank and asset registers after field verification."),
    ],
    "AUDIT": [
        ("audit_assistant", "Audit assistant", ["audit"],
         "Carry out fieldwork on the audit plan and gather evidence for findings."),
        ("stocktake", "Stock-take / asset verification", ["audit"],
         "Count stock and verify assets for the audit."),
    ],
    "EXEC": [
        ("consultant", "Consultant", ["memos"],
         "Deliver the agreed study or advisory work to the Chief Executive Officer."),
        ("secretariat", "Secretariat", ["councillors", "diary", "correspondence"],
         "Support council meetings and committees, and manage appointments and correspondence."),
    ],
}
OTHER = ("other", "Other", [], "")


def normalise(code):
    return re.sub(r"[^A-Z0-9]", "", (code or "").upper())


def code_hash(code):
    return hashlib.sha256(normalise(code).encode()).hexdigest()


def looks_like_code(text):
    return len(normalise(text)) == CODE_LENGTH


def _new_code():
    raw = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
    return "-".join(raw[i:i + 4] for i in range(0, CODE_LENGTH, 4))


class RateBasis:
    CHOICES = [("DAY", "Per day"), ("HOUR", "Per hour"), ("MONTH", "Per month"), ("JOB", "Per job / item"), ("LUMP", "Lump sum")]
    UNIT = {"DAY": "days", "HOUR": "hours", "MONTH": "months", "JOB": "jobs", "LUMP": "milestones"}


def engagements(department):
    return ENGAGEMENTS.get(department, []) + [OTHER]


def engagement(department, key):
    return next((e for e in engagements(department) if e[0] == key), None)


def engagement_label(department, key):
    e = engagement(department, key)
    return e[1] if e else ""


def department_caps(department):
    """Everything the department's own staff may do (its permanent roles; not interns or contracted personnel)."""
    from .roles import ANY_DEPARTMENT_ROLES, ROLES, capabilities_for

    caps = set()
    for code, (_l, dept, _lvl) in ROLES.items():
        if dept == department and code not in ANY_DEPARTMENT_ROLES:
            caps |= capabilities_for(code)
    return caps


def _offered(caps, mine):
    """A duty is the department's when it holds one of its working rights, not only a view right
    (Finance can view the fleet but does not run it). View-only duties are offered where they can be viewed."""
    working = {c for c in caps if not c.endswith(".view")}
    return bool(working & mine) if working else bool(caps & mine)


def issue_department(issuer, department=None):
    """Heads engage for their own department; the Chief Executive Officer may engage for any department."""
    if department and department != issuer.department:
        if not issuer.is_ceo:
            raise PermissionDenied("You can engage contracted personnel for your own department only.")
        return department
    return issuer.department


def feature_choices(issuer=None, department=None):
    dept = department or (issuer.department if issuer else None)
    mine = department_caps(dept)
    return [(k, label) for k, label, caps in FEATURES if _offered(caps, mine)]


def _grant(department, features):
    allowed = dict(feature_choices(department=department))
    bad = [f for f in features if f not in allowed]
    if bad:
        raise ValidationError({"features": f"Not part of this department's work: {', '.join(FEATURE_LABELS.get(f, f) for f in bad)}."})
    if not features:
        raise ValidationError({"features": "Choose at least one duty."})
    mine = department_caps(department)
    caps = set()
    for k, _label, fcaps in FEATURES:
        if k in features:
            caps |= fcaps & mine
    return sorted(caps)


def engagement_options(department):
    """For forms and the app: each engagement with its usual duties (only those the department offers)."""
    offered = {k for k, _l in feature_choices(department=department)}
    return [{"key": k, "label": label, "features": [f for f in feats if f in offered], "duties": duties}
            for k, label, feats, duties in engagements(department)]


def _terms(department, engagement, supervisor, rate, rate_basis, contract_value):
    errors = {}
    if engagement and not engagement_label(department, engagement):
        errors["engagement"] = "Choose an engagement for this department."
    if supervisor is not None and (supervisor.user_type != User.UserType.STAFF or supervisor.role == "CONTRACTOR" or not supervisor.is_active
                                   or (supervisor.department != department and not supervisor.is_ceo)):
        errors["supervisor"] = "The supervisor must be a member of staff in this department."
    if rate is not None and rate < 0:
        errors["rate"] = "The rate cannot be negative."
    if rate is not None and not rate_basis:
        errors["rate_basis"] = "Choose how the rate is paid."
    if contract_value is not None and contract_value < 0:
        errors["contract_value"] = "The contract value cannot be negative."
    if errors:
        raise ValidationError(errors)
    return {"engagement": engagement or "", "supervisor": supervisor, "rate": rate, "rate_basis": rate_basis or "",
            "contract_value": contract_value}


def supervisor_choices(department):
    return User.objects.filter(user_type=User.UserType.STAFF, is_active=True, department=department).exclude(role="CONTRACTOR").order_by(
        "first_name", "last_name")


def can_manage(user, contract=None):
    if not user.has_cap("contracts.issue"):
        return False
    return contract is None or user.is_ceo or contract.department == user.department


def scope(user):
    qs = ContractAccess.objects.select_related("user", "issued_by")
    if not user.has_cap("contracts.issue"):
        return qs.none()
    return qs if user.is_ceo else qs.filter(department=user.department)


def can_view(user, contract):
    return can_manage(user, contract) or contract.supervisor_id == user.pk


def can_review(user, contract):
    return can_view(user, contract) and contract.user_id != user.pk


def visible(user):
    """Contracts the user manages (head of department) or supervises."""
    from django.db.models import Q

    qs = ContractAccess.objects.select_related("user", "issued_by", "supervisor")
    if user.has_cap("contracts.issue"):
        return qs if user.is_ceo else qs.filter(Q(department=user.department) | Q(supervisor=user))
    return qs.filter(supervisor=user)


def _require(user, contract=None):
    if not can_manage(user, contract):
        raise PermissionDenied("Only the head of the department can manage contracted personnel.")


def _next_reference():
    year = timezone.localdate().year
    n = ContractAccess.objects.filter(reference__startswith=f"CTR-{year}-").count() + 1
    while ContractAccess.objects.filter(reference=f"CTR-{year}-{n:04d}").exists():
        n += 1
    return f"CTR-{year}-{n:04d}"


def _validate(first_name, last_name, national_id, phone, position, start_date, end_date):
    errors = {}
    for k, v in (("first_name", first_name), ("last_name", last_name), ("national_id", national_id), ("phone", phone), ("position", position)):
        if not str(v or "").strip():
            errors[k] = "This field is required."
    if start_date and end_date and end_date < start_date:
        errors["end_date"] = "The contract cannot end before it starts."
    if end_date and end_date < timezone.localdate():
        errors["end_date"] = "The end date has already passed."
    if not start_date:
        errors["start_date"] = "This field is required."
    if not end_date:
        errors["end_date"] = "This field is required."
    if errors:
        raise ValidationError(errors)


@transaction.atomic
def issue(issuer, *, first_name, last_name, national_id, phone, start_date, end_date, features, position="",
          email="", firm="", scope_of_work="", department=None, engagement="", supervisor=None, rate=None, rate_basis="",
          currency="USD", contract_value=None, deliverables=""):
    """Create the contracted person's account and return (contract, access code). The code is shown once."""
    _require(issuer)
    department = issue_department(issuer, department)
    if not (position or "").strip() and engagement and engagement != "other":
        position = engagement_label(department, engagement)
    _validate(first_name, last_name, national_id, phone, position, start_date, end_date)
    terms = _terms(department, engagement, supervisor, rate, rate_basis, contract_value)
    caps = _grant(department, list(features))
    ref = _next_reference()
    user = User(username=f"contract.{ref.lower()}", first_name=first_name.strip(), last_name=last_name.strip(), email=email or "",
                phone=phone.strip(), national_id=national_id.strip(), role="CONTRACTOR", department=department,
                user_type=User.UserType.STAFF)
    user.set_unusable_password()
    user.save()
    code = _new_code()
    contract = ContractAccess.objects.create(
        reference=ref, user=user, department=department, position=position.strip(), firm=(firm or "").strip(), scope_of_work=scope_of_work or "",
        start_date=start_date, end_date=end_date, features=list(features), caps=caps, code_hash=code_hash(code), code_hint=normalise(code)[-4:],
        issued_by=issuer, currency=currency or "USD", deliverables=deliverables or "", **terms)
    audit.log(AuditLog.Action.CREATE, contract, user=issuer,
              message=f"Contract access {ref} issued to {user.get_full_name()} ({position}), {start_date} to {end_date}: "
                      + ", ".join(FEATURE_LABELS[f] for f in features))
    return contract, code


@transaction.atomic
def update(issuer, contract, *, position=None, firm=None, scope_of_work=None, end_date=None, features=None, phone=None, email=None,
           engagement=None, supervisor=None, rate=None, rate_basis=None, currency=None, contract_value=None, deliverables=None):
    _require(issuer, contract)
    if contract.revoked_at:
        raise ValidationError("This contract has been revoked.")
    if engagement is not None:
        terms = _terms(contract.department, engagement, supervisor, rate, rate_basis or "", contract_value)
        for k, v in terms.items():
            setattr(contract, k, v)
    if currency:
        contract.currency = currency
    if deliverables is not None:
        contract.deliverables = deliverables
    if end_date is not None:
        if end_date < contract.start_date:
            raise ValidationError({"end_date": "The contract cannot end before it starts."})
        contract.end_date = end_date
    if features is not None:
        contract.features = list(features)
        contract.caps = _grant(contract.department, list(features))
    for f, v in (("position", position), ("firm", firm), ("scope_of_work", scope_of_work)):
        if v is not None:
            setattr(contract, f, v)
    contract.save()
    u = contract.user
    if phone is not None:
        u.phone = phone
    if email is not None:
        u.email = email
    u.save(update_fields=["phone", "email"])
    audit.log(AuditLog.Action.UPDATE, contract, user=issuer,
              message=f"Contract access {contract.reference} updated: to {contract.end_date}; " + ", ".join(FEATURE_LABELS[f] for f in contract.features))
    return contract


@transaction.atomic
def reissue_code(issuer, contract):
    """A new code (lost or disclosed code). The old code and every session signed in with it stop working."""
    _require(issuer, contract)
    if contract.revoked_at:
        raise ValidationError("This contract has been revoked.")
    code = _new_code()
    now = timezone.now()
    contract.code_hash, contract.code_hint, contract.code_issued_at = code_hash(code), normalise(code)[-4:], now
    contract.save(update_fields=["code_hash", "code_hint", "code_issued_at"])
    User.objects.filter(pk=contract.user_id).update(tokens_valid_after=now)
    audit.log(AuditLog.Action.UPDATE, contract, user=issuer, message=f"New access code issued for {contract.reference}; the previous code no longer works")
    return code


@transaction.atomic
def revoke(issuer, contract, reason):
    _require(issuer, contract)
    if not (reason or "").strip():
        raise ValidationError("Give the reason for revoking access.")
    if contract.revoked_at:
        return contract
    contract.revoked_at, contract.revoked_by, contract.revoke_reason = timezone.now(), issuer, reason.strip()
    contract.save(update_fields=["revoked_at", "revoked_by", "revoke_reason"])
    u = contract.user
    u.is_active = False
    u.save()          # signs the person out of every device
    _alert_uncashed(contract, f"access revoked ({reason.strip()})")
    audit.log(AuditLog.Action.VOID, contract, user=issuer, message=f"Contract access {contract.reference} revoked: {reason}")
    return contract


MAX_FAILED_CODES = 10          # per IP address …
FAILED_CODE_WINDOW = 15 * 60   # … in 15 minutes


def _ip_key(request):
    from core.audit import _client_ip

    ip = _client_ip(request) if request is not None else "local"
    return f"contract-code-fail:{ip}"


def authenticate_code(code, request=None):
    """The user for a valid, current access code, or None. Repeated wrong codes from one address are blocked for a while."""
    from django.core.cache import cache

    if not looks_like_code(code):
        return None
    key = _ip_key(request)
    if cache.get(key, 0) >= MAX_FAILED_CODES:
        audit.log(AuditLog.Action.LOGIN_FAILED, message="Contract access code attempts blocked (too many wrong codes)", request=request)
        return None
    contract = ContractAccess.objects.select_related("user").filter(code_hash=code_hash(code)).first()
    if contract is None:
        cache.set(key, cache.get(key, 0) + 1, FAILED_CODE_WINDOW)
        audit.log(AuditLog.Action.LOGIN_FAILED, message="Invalid contract access code", request=request)
        return None
    if not contract.is_current:
        audit.log(AuditLog.Action.LOGIN_FAILED, contract.user, user=contract.user, request=request,
                  message=f"Contract access {contract.reference}: {contract.status_label.lower()}")
        return None
    ContractAccess.objects.filter(pk=contract.pk).update(last_used_at=timezone.now())
    audit.log(AuditLog.Action.LOGIN, contract.user, user=contract.user, request=request, message=f"Logged in with contract access code {contract.reference}")
    return contract.user


def collections(contract):
    """Money the person received for the council, by currency: total, cashed up, and still to be cashed up."""
    from django.db.models import Q, Sum

    from finance.models import Receipt

    rows = []
    qs = Receipt.objects.alive().filter(received_by=contract.user, status__in=Receipt.COUNTABLE)
    for cur in qs.values_list("currency", flat=True).distinct():
        r = qs.filter(currency=cur).aggregate(total=Sum("amount"), open=Sum("amount", filter=Q(cashup__isnull=True)))
        rows.append({"currency": cur, "total": r["total"] or 0, "outstanding": r["open"] or 0, "count": qs.filter(currency=cur).count()})
    return rows


def _alert_uncashed(contract, why):
    """Access has ended while collections are not yet cashed up: Finance must bring the cash to account."""
    from finance.services import notify, users_with_cap

    open_ = [r for r in collections(contract) if r["outstanding"]]
    if not open_:
        return
    money = ", ".join(f"{r['currency']} {r['outstanding']:,.2f}" for r in open_)
    notify(users_with_cap("cashup.verify") + [contract.issued_by], f"Uncashed collections – {contract.reference}",
           f"{contract.user.get_full_name()} ({contract.position}): {why}. Collections not yet cashed up: {money}.", f"/staff/contracts/{contract.pk}/")


def notify_ending(today=None):
    """Daily: tell the issuing head (and the person) when a contract is about to end, and when access has stopped."""
    from finance.services import notify

    today = today or timezone.localdate()
    sent = 0
    for c in ContractAccess.objects.filter(revoked_at__isnull=True).select_related("user", "issued_by"):
        left = (c.end_date - today).days
        if left in (14, 3):
            notify([c.issued_by, c.user], f"Contract {c.reference} ends in {left} days",
                   f"{c.user.get_full_name()} – {c.position}: access ends on {c.end_date:%d %b %Y}."
                   + (" Synchronise the app and submit the cash-up before then." if "receipt.create" in c.caps else ""), f"/staff/contracts/{c.pk}/")
            sent += 1
        elif left == -1:
            notify([c.issued_by], f"Contract {c.reference} ended",
                   f"Access for {c.user.get_full_name()} ({c.position}) stopped on {c.end_date:%d %b %Y}.", f"/staff/contracts/{c.pk}/")
            _alert_uncashed(c, "the contract has ended")
            sent += 1
    return sent


# ------------------------------------------------------------ work reports
def _reviewers(contract):
    from finance.services import users_with_cap

    heads = [u for u in users_with_cap("contracts.issue") if u.department == contract.department and not u.is_ceo]
    people = ([contract.supervisor] if contract.supervisor_id else []) + heads
    return list({u.pk: u for u in people if u and u.is_active}.values()) or [contract.issued_by]


@transaction.atomic
def submit_report(user, *, date, work_done, quantity=None, location=""):
    """The contracted person reports work done; the supervisor or head of department confirms it."""
    from decimal import Decimal, InvalidOperation

    from finance.services import notify


    contract = getattr(user, "contract", None)
    if contract is None or not contract.is_current:
        raise PermissionDenied("Only contracted personnel with current access can submit work reports.")
    errors = {}
    if not (work_done or "").strip():
        errors["work_done"] = "Describe the work done."
    if not date:
        errors["date"] = "This field is required."
    elif date > timezone.localdate():
        errors["date"] = "The date cannot be in the future."
    elif date < contract.start_date:
        errors["date"] = "The date is before the contract started."
    try:
        qty = Decimal(str(quantity)) if quantity not in (None, "") else Decimal("1")
    except InvalidOperation:
        qty = None
        errors["quantity"] = "Enter a number."
    if qty is not None and qty <= 0:
        errors["quantity"] = "Enter a number above zero."
    if errors:
        raise ValidationError(errors)
    r = ContractReport.objects.create(contract=contract, date=date, work_done=work_done.strip(), quantity=qty, location=(location or "").strip())
    notify(_reviewers(contract), f"Work report – {contract.reference}",
           f"{user.get_full_name()} ({contract.position}), {date:%d %b %Y}: {r.work_done[:150]}", f"/staff/contracts/{contract.pk}/")
    audit.log(AuditLog.Action.CREATE, r, user=user, message=f"Work report for {contract.reference}, {date}: {qty} {contract.unit}")
    return r


@transaction.atomic
def review_report(user, report, *, confirm, note=""):
    from finance.services import notify

    contract = report.contract
    if not can_review(user, contract):
        raise PermissionDenied("Only the supervisor or head of department can confirm work reports.")
    if report.status != report.Status.SUBMITTED:
        raise ValidationError("This report has already been reviewed.")
    if not confirm and not (note or "").strip():
        raise ValidationError("Give the reason for returning the report.")
    report.status = report.Status.CONFIRMED if confirm else report.Status.RETURNED
    report.reviewed_by, report.reviewed_at, report.review_note = user, timezone.now(), (note or "").strip()
    report.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_note"])
    notify([contract.user], f"Work report {report.get_status_display().lower()} – {report.date:%d %b %Y}",
           report.review_note or report.work_done[:150], "/staff/my-contract/")
    audit.log(AuditLog.Action.APPROVE if confirm else AuditLog.Action.REJECT, report, user=user,
              message=f"Work report {contract.reference} {report.date} {report.get_status_display().lower()}" + (f": {note}" if note else ""))
    return report


def earnings(contract):
    """Confirmed work at the contract rate."""
    from decimal import Decimal

    from django.db.models import Sum

    done = contract.reports.filter(status="CONFIRMED").aggregate(q=Sum("quantity"))["q"] or Decimal("0")
    pending = contract.reports.filter(status="SUBMITTED").count()
    earned = (done * contract.rate) if contract.rate is not None and contract.rate_basis != "LUMP" else None
    return {"confirmed": done, "pending": pending, "earned": earned,
            "balance": (contract.contract_value - earned) if contract.contract_value is not None and earned is not None else None}


def tasks(contract):
    from workflow.models import Task

    return Task.objects.alive().filter(assigned_to=contract.user).order_by("status", "due_date")


def activity(contract, limit=200):
    from core.models import AuditLog as A

    return A.objects.filter(user=contract.user).order_by("-timestamp")[:limit]


def report_dict(r):
    return {"id": r.pk, "date": r.date.isoformat(), "work_done": r.work_done, "location": r.location, "quantity": f"{r.quantity:g}",
            "status": r.status, "status_label": r.get_status_display(), "review_note": r.review_note,
            "reviewed_by": r.reviewed_by.get_full_name() if r.reviewed_by_id else "", "submitted_at": r.submitted_at.isoformat()}


def as_dict(contract, with_activity=False, viewer=None):
    u = contract.user
    e = earnings(contract)
    d = {
        "id": contract.pk, "user_id": u.pk, "reference": contract.reference, "first_name": u.first_name, "last_name": u.last_name, "full_name": u.get_full_name(),
        "national_id": u.national_id, "phone": u.phone, "email": u.email, "department": contract.department,
        "department_label": contract.get_department_display(), "position": contract.position, "firm": contract.firm,
        "scope_of_work": contract.scope_of_work, "start_date": contract.start_date.isoformat(), "end_date": contract.end_date.isoformat(),
        "features": contract.features, "feature_labels": [FEATURE_LABELS.get(f, f) for f in contract.features],
        "status": contract.status, "status_label": contract.status_label, "code_hint": contract.code_hint,
        "issued_by": contract.issued_by.get_full_name(), "issued_at": contract.issued_at.isoformat(),
        "last_used_at": contract.last_used_at.isoformat() if contract.last_used_at else None,
        "revoke_reason": contract.revoke_reason,
        "engagement": contract.engagement, "engagement_label": contract.engagement_label,
        "supervisor": contract.supervisor_id, "supervisor_name": contract.supervisor.get_full_name() if contract.supervisor_id else "",
        "rate": f"{contract.rate:.2f}" if contract.rate is not None else "", "rate_basis": contract.rate_basis,
        "rate_basis_label": contract.get_rate_basis_display() if contract.rate_basis else "", "currency": contract.currency,
        "contract_value": f"{contract.contract_value:.2f}" if contract.contract_value is not None else "",
        "deliverables": contract.deliverables, "unit": contract.unit,
        "confirmed": f"{e['confirmed']:g}", "pending_reports": e["pending"],
        "earned": f"{e['earned']:.2f}" if e["earned"] is not None else "",
        "balance": f"{e['balance']:.2f}" if e["balance"] is not None else "",
        "reports": [report_dict(r) for r in contract.reports.select_related("reviewed_by")[:100]],
        "tasks": [{"id": str(t.pk), "reference": t.reference, "title": t.title, "status": t.status, "status_label": t.get_status_display(),
                   "due_date": t.due_date.isoformat() if t.due_date else ""} for t in tasks(contract)[:50]],
        "can_manage": bool(viewer and can_manage(viewer, contract)),
        "can_review": bool(viewer and can_review(viewer, contract)),
        "is_current": contract.is_current,
    }
    d["collections"] = [{**r, "total": f"{r['total']:.2f}", "outstanding": f"{r['outstanding']:.2f}"} for r in collections(contract)]
    if with_activity:
        d["activity"] = [{"at": a.timestamp.isoformat(), "action": a.get_action_display(), "what": a.model, "message": a.message,
                          "channel": a.channel if hasattr(a, "channel") else ""} for a in activity(contract)]
    return d
