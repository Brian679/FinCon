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

from .models import ContractAccess, User

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # no 0/O, 1/I/L
CODE_LENGTH = 16

# Features a head of department may give contracted personnel. A feature is offered only when the head holds at least
# one of its capabilities, and only the capabilities the head holds are granted. Approval, payment, payroll, HR-file and
# user-administration rights are never in this list.
FEATURES = [
    ("revenue", "Revenue collection – receipts and cash-up", {"receipt.create", "cashup.submit", "finance.view", "areas.view"}),
    ("accounts", "Client accounts – maintenance", {"accounts.manage"}),
    ("licensing", "Licensing", {"licence.view", "licence.manage", "licence.inspect"}),
    ("leases", "Leases", {"leases.view"}),
    ("fines", "By-law enforcement – fines", {"fines.issue", "fines.view"}),
    ("reminders", "Client reminders and messages", {"reminders.send", "messages.view"}),
    ("stands", "Stands and housing", {"stands.view", "stands.manage", "areas.view"}),
    ("land", "Land Bank Register", {"land.view", "land.manage"}),
    ("records", "Registry (Records Management)", {"records.view", "records.manage"}),
    ("correspondence", "Correspondence and telephone messages", {"correspondence.manage", "calls.log"}),
    ("fleet", "Fleet Management", {"fleet.view", "fleet.manage"}),
    ("assets", "Asset Register", {"assets.view", "assets.condition", "assets.manage"}),
    ("works", "Engineering works, roads and public lighting", {"works.view", "works.manage", "roads.view", "roads.manage",
                                                               "lighting.view", "lighting.manage"}),
    ("projects", "Capital projects", {"projects.view", "projects.manage"}),
    ("plans", "Building plans – inspection", {"plans.view", "plans.review"}),
    ("health", "Public health, water and sanitation", {"health.view", "health.manage", "water.view", "water.manage",
                                                       "sanitation.view", "sanitation.manage"}),
    ("wildlife", "CAMPFIRE – wildlife and hunting", {"wildlife.view", "wildlife.manage", "hunts.view"}),
    ("permits", "Natural resource permits", {"permits.view", "permits.manage"}),
    ("farms", "Agricultural farms", {"farms.view", "farms.manage"}),
    ("community", "Community facilities and incidents", {"facilities.view", "facilities.manage", "incidents.view", "incidents.manage"}),
    ("data", "Information Management & Data Quality", {"data.view", "data.manage"}),
    ("engagement", "Stakeholder Engagement and Public Notices", {"engagements.view", "engagements.manage", "notices.manage", "notices.view"}),
    ("quotations", "Procurement – Quotations Register", {"quotations.view", "quotations.manage"}),
    ("audit", "Internal audit fieldwork", {"audit.findings_view", "auditplan.view"}),
    ("requests", "Service Requests & Faults (department)", {"requests.department"}),
    ("complaints", "Complaints assigned to them", {"complaints.assigned"}),
    ("memos", "Internal Memoranda", {"memos.send"}),
    ("ict", "ICT Service Desk – raise tickets", {"ict.raise"}),
]
FEATURE_LABELS = {k: label for k, label, _c in FEATURES}


def normalise(code):
    return re.sub(r"[^A-Z0-9]", "", (code or "").upper())


def code_hash(code):
    return hashlib.sha256(normalise(code).encode()).hexdigest()


def looks_like_code(text):
    return len(normalise(text)) == CODE_LENGTH


def _new_code():
    raw = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
    return "-".join(raw[i:i + 4] for i in range(0, CODE_LENGTH, 4))


def _offered(caps, mine):
    """A head offers a feature from their own work: they must hold one of its working rights, not only a view right
    (the Treasurer can view the fleet but does not run it). View-only features are offered to those who hold them."""
    working = {c for c in caps if not c.endswith(".view")}
    return bool(working & mine) if working else bool(caps & mine)


def feature_choices(issuer):
    mine = issuer.capabilities
    return [(k, label) for k, label, caps in FEATURES if _offered(caps, mine)]


def _grant(issuer, features):
    allowed = dict(feature_choices(issuer))
    bad = [f for f in features if f not in allowed]
    if bad:
        raise ValidationError(f"You cannot give these features: {', '.join(bad)}.")
    if not features:
        raise ValidationError("Choose at least one feature.")
    mine = issuer.capabilities
    caps = set()
    for k, _label, fcaps in FEATURES:
        if k in features:
            caps |= fcaps & mine
    return sorted(caps)


def can_manage(user, contract=None):
    if not user.has_cap("contracts.issue"):
        return False
    return contract is None or user.is_ceo or contract.department == user.department


def scope(user):
    qs = ContractAccess.objects.select_related("user", "issued_by")
    if not user.has_cap("contracts.issue"):
        return qs.none()
    return qs if user.is_ceo else qs.filter(department=user.department)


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
def issue(issuer, *, first_name, last_name, national_id, phone, position, start_date, end_date, features,
          email="", firm="", scope_of_work=""):
    """Create the contracted person's account and return (contract, access code). The code is shown once."""
    _require(issuer)
    _validate(first_name, last_name, national_id, phone, position, start_date, end_date)
    caps = _grant(issuer, list(features))
    ref = _next_reference()
    user = User(username=f"contract.{ref.lower()}", first_name=first_name.strip(), last_name=last_name.strip(), email=email or "",
                phone=phone.strip(), national_id=national_id.strip(), role="CONTRACTOR", department=issuer.department,
                user_type=User.UserType.STAFF)
    user.set_unusable_password()
    user.save()
    code = _new_code()
    contract = ContractAccess.objects.create(
        reference=ref, user=user, department=issuer.department, position=position.strip(), firm=firm.strip(), scope_of_work=scope_of_work,
        start_date=start_date, end_date=end_date, features=list(features), caps=caps, code_hash=code_hash(code), code_hint=normalise(code)[-4:],
        issued_by=issuer)
    audit.log(AuditLog.Action.CREATE, contract, user=issuer,
              message=f"Contract access {ref} issued to {user.get_full_name()} ({position}), {start_date} to {end_date}: "
                      + ", ".join(FEATURE_LABELS[f] for f in features))
    return contract, code


@transaction.atomic
def update(issuer, contract, *, position=None, firm=None, scope_of_work=None, end_date=None, features=None, phone=None, email=None):
    _require(issuer, contract)
    if contract.revoked_at:
        raise ValidationError("This contract has been revoked.")
    if end_date is not None:
        if end_date < contract.start_date:
            raise ValidationError({"end_date": "The contract cannot end before it starts."})
        contract.end_date = end_date
    if features is not None:
        contract.features = list(features)
        contract.caps = _grant(issuer, list(features))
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


def activity(contract, limit=200):
    from core.models import AuditLog as A

    return A.objects.filter(user=contract.user).order_by("-timestamp")[:limit]


def as_dict(contract, with_activity=False):
    u = contract.user
    d = {
        "id": contract.pk, "reference": contract.reference, "first_name": u.first_name, "last_name": u.last_name, "full_name": u.get_full_name(),
        "national_id": u.national_id, "phone": u.phone, "email": u.email, "department": contract.department,
        "department_label": contract.get_department_display(), "position": contract.position, "firm": contract.firm,
        "scope_of_work": contract.scope_of_work, "start_date": contract.start_date.isoformat(), "end_date": contract.end_date.isoformat(),
        "features": contract.features, "feature_labels": [FEATURE_LABELS.get(f, f) for f in contract.features],
        "status": contract.status, "status_label": contract.status_label, "code_hint": contract.code_hint,
        "issued_by": contract.issued_by.get_full_name(), "issued_at": contract.issued_at.isoformat(),
        "last_used_at": contract.last_used_at.isoformat() if contract.last_used_at else None,
        "revoke_reason": contract.revoke_reason,
    }
    d["collections"] = [{**r, "total": f"{r['total']:.2f}", "outstanding": f"{r['outstanding']:.2f}"} for r in collections(contract)]
    if with_activity:
        d["activity"] = [{"at": a.timestamp.isoformat(), "action": a.get_action_display(), "what": a.model, "message": a.message,
                          "channel": a.channel if hasattr(a, "channel") else ""} for a in activity(contract)]
    return d
