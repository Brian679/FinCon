"""Rules for the Social Services registers (CAMPFIRE, natural resources, farms, water)."""
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from core import audit
from core.models import AuditLog
from finance.models import Bill, RevenueHead
from finance.models import q2
from finance.services import _record, _require, client_people, notify, users_with_cap

from .models import Extraction, HuntingQuota, ResourcePermit, TrophyHunt


def _head(code, fallback_category=RevenueHead.Category.FEES):
    return RevenueHead.objects.filter(code=code).first() or RevenueHead.objects.filter(category=fallback_category).first()


# ------------------------------------------------------------------ CAMPFIRE
@transaction.atomic
def book_hunt(user, *, quota, operator, client_name, trophy_fee=None, hunt_id=None, **extra):
    _require(user, "hunts.manage")
    quota = HuntingQuota.objects.select_for_update().get(pk=quota.pk)
    if quota.remaining <= 0:
        raise ValidationError(f"The {quota.year} quota for {quota.get_species_display()} ({quota.quota}) is fully used.")
    fee = q2(trophy_fee or quota.trophy_fee)
    if fee <= 0:
        raise ValidationError("Set the trophy fee.")
    kwargs = {"id": hunt_id} if hunt_id else {}
    allowed = {k: v for k, v in extra.items() if k in ("professional_hunter", "client_nationality", "hunt_date", "community_share_pct", "trophy_details")
               and v not in (None, "")}
    hunt = TrophyHunt.objects.create(quota=quota, operator=operator, client_name=client_name, trophy_fee=fee, recorded_by=user, created_by=user,
                                     **allowed, **kwargs)
    return hunt


@transaction.atomic
def hunt_action(user, hunt, action, *, hunt_date=None, trophy_details=""):
    """``hunted``: the animal was taken – the trophy fee is billed to the safari operator and the hunt is PAID
    by itself when the bill is paid. ``cancel``: frees the quota (only before the hunt)."""
    _require(user, "hunts.manage")
    if action == "hunted":
        if hunt.status != TrophyHunt.Status.BOOKED:
            raise ValidationError("Only a booked hunt can be recorded as hunted.")
        hunt.hunt_date = hunt_date or hunt.hunt_date or timezone.localdate()
        if trophy_details:
            hunt.trophy_details = trophy_details
        hunt.bill = Bill.objects.create(account=hunt.operator, revenue_head=_head("TROPHY"), amount=hunt.trophy_fee, created_by=user,
                                        description=f"Trophy fee {hunt.reference}: {hunt.species_label} – {hunt.client_name}",
                                        due_date=timezone.localdate() + timezone.timedelta(days=30))
        hunt.status = TrophyHunt.Status.HUNTED
        hunt.save()
        hunt.operator.recalculate()
        notify(client_people(hunt.operator), f"Trophy fee due: {hunt.reference}", f"USD {hunt.trophy_fee:,.2f} for {hunt.species_label}")
    elif action == "cancel":
        if hunt.status != TrophyHunt.Status.BOOKED:
            raise ValidationError("Only a booked hunt can be cancelled.")
        hunt.status = TrophyHunt.Status.CANCELLED
        hunt.save()
    else:
        raise ValidationError("Unknown action.")
    _record(hunt, "Trophy hunt", action.upper(), user, trophy_details)
    return hunt


def campfire_by_ward(year=None):
    """Trophy fees by producer ward with the CAMPFIRE community share and the council share."""
    year = year or timezone.localdate().year
    rows = {}
    for h in TrophyHunt.objects.alive().filter(quota__year=year).exclude(status=TrophyHunt.Status.CANCELLED).select_related("quota"):
        r = rows.setdefault(h.quota.ward, {"ward": h.quota.ward, "hunts": 0, "fees": Decimal(0), "paid": Decimal(0), "community": Decimal(0),
                                            "council": Decimal(0)})
        r["hunts"] += 1
        r["fees"] += h.trophy_fee
        if h.status == TrophyHunt.Status.PAID:
            r["paid"] += h.trophy_fee
            r["community"] += h.community_share
            r["council"] += h.council_share
    return sorted(rows.values(), key=lambda r: (r["ward"] is None, r["ward"] or 0))


# ----------------------------------------------------------- natural resources
@transaction.atomic
def decide_permit(user, permit, action, note="", unit_fee=None):
    """approve → the fee is billed and the permit becomes ACTIVE by itself when paid; reject; suspend; reinstate."""
    _require(user, "permits.approve")
    if action in ("approve", "reject"):
        if permit.status != ResourcePermit.Status.APPLIED:
            raise ValidationError("This application has already been decided.")
        if permit.applied_by_id == user.pk:
            raise PermissionDenied("Segregation of duties: someone else must decide a permit you captured.")
    if action == "approve":
        if unit_fee not in (None, ""):
            permit.unit_fee = Decimal(str(unit_fee))
            permit.save()     # recalculates the fee
        permit.bill = Bill.objects.create(account=permit.holder, revenue_head=_head("NAT-RES"), amount=permit.fee, created_by=user,
                                          description=f"{permit.get_permit_type_display()} permit {permit.reference}: "
                                                      f"{permit.quantity_allowed:g} {permit.get_unit_display()} × USD {permit.unit_fee}",
                                          due_date=timezone.localdate() + timezone.timedelta(days=14))
        permit.status = ResourcePermit.Status.APPROVED
        permit.holder.recalculate()
        notify(client_people(permit.holder), f"Permit {permit.reference} approved", f"Fee USD {permit.fee:,.2f}.")
    elif action == "reject":
        if not note:
            raise ValidationError("Give the reason for rejecting.")
        permit.status = ResourcePermit.Status.REJECTED
    elif action == "suspend":
        if permit.status != ResourcePermit.Status.ACTIVE:
            raise ValidationError("Only an active permit can be suspended.")
        if not note:
            raise ValidationError("Give the reason for suspending.")
        permit.status = ResourcePermit.Status.SUSPENDED
    elif action == "reinstate":
        if permit.status != ResourcePermit.Status.SUSPENDED:
            raise ValidationError("Only a suspended permit can be reinstated.")
        permit.status = ResourcePermit.Status.ACTIVE
    else:
        raise ValidationError("Unknown action.")
    permit.decided_by = user
    permit.decision_note = note
    permit.save()
    _record(permit, "Permit decision", action.upper(), user, note)
    return permit


@transaction.atomic
def record_extraction(user, permit, *, quantity, date=None, vehicle_reg="", destination="", notes="", extraction_id=None):
    _require(user, "permits.manage", "permits.monitor")
    permit = ResourcePermit.objects.select_for_update().get(pk=permit.pk)
    date = date or timezone.localdate()
    if permit.status != ResourcePermit.Status.ACTIVE:
        raise ValidationError(f"Permit {permit.reference} is not active ({permit.get_status_display()}). Extraction without an active "
                              "permit is illegal – issue a fine.")
    if not (permit.valid_from <= date <= permit.valid_to):
        raise ValidationError(f"Permit {permit.reference} is valid {permit.valid_from} – {permit.valid_to}.")
    quantity = Decimal(str(quantity))
    if quantity > permit.quantity_left:
        raise ValidationError(f"Only {permit.quantity_left:g} {permit.get_unit_display()} left on this permit – this load is over the "
                              "permitted quantity. Issue a fine for over-extraction.")
    kwargs = {"id": extraction_id} if extraction_id else {}
    now = timezone.now()
    ex = Extraction.objects.create(permit=permit, quantity=quantity, date=date, vehicle_reg=vehicle_reg, destination=destination, notes=notes,
                                   recorded_by=user, checked_in_by=user, checked_in_at=now, checked_out_at=now, collected=True,
                                   created_by=user, **kwargs)
    return ex


def expire_permits(today=None):
    today = today or timezone.localdate()
    return ResourcePermit.objects.alive().filter(status__in=[ResourcePermit.Status.ACTIVE, ResourcePermit.Status.APPROVED],
                                                 valid_to__lt=today).update(status=ResourcePermit.Status.EXPIRED, updated_at=timezone.now())


# ------------------------------------------------------------- payments link
def settle_paid_items(account):
    """Called after every receipt / void on the account: hunts become PAID and permits ACTIVE when their bill
    is paid, and go back if the payment is voided."""
    for h in TrophyHunt.objects.alive().filter(operator=account, status__in=[TrophyHunt.Status.HUNTED, TrophyHunt.Status.PAID]).select_related("bill"):
        paid = h.bill_id and h.bill.status == Bill.Status.PAID
        new = TrophyHunt.Status.PAID if paid else TrophyHunt.Status.HUNTED
        if h.status != new:
            h.status = new
            h.save(update_fields=["status", "updated_at"])
            audit.log(AuditLog.Action.OTHER, h, message=f"Trophy fee {'paid' if paid else 'payment voided'}")
    for p in ResourcePermit.objects.alive().filter(holder=account, status__in=[ResourcePermit.Status.APPROVED, ResourcePermit.Status.ACTIVE]).select_related("bill"):
        if p.bill_id is None:
            continue
        paid = p.bill.status == Bill.Status.PAID
        new = ResourcePermit.Status.ACTIVE if paid else ResourcePermit.Status.APPROVED
        if p.status != new:
            p.status = new
            if paid and not p.issued_at:
                p.issued_at = timezone.now()
            p.save(update_fields=["status", "issued_at", "updated_at"])
            if paid:
                when = f" Collection date: {p.collection_date:%d %b %Y}." if p.collection_date else ""
                notify(client_people(account), f"Permit {p.reference} issued",
                       f"{p.get_permit_type_display()}.{when} Valid until {p.valid_to:%d %b %Y}.", "/portal/permits/")


# Default council fee per unit for applications made in the residents' app (the deciding officer may change it on approval).
PERMIT_TARIFF = {"SAND": ("M3", "3"), "GRAVEL": ("M3", "4"), "CLAY": ("M3", "2"), "MINING": ("MONTH", "75"), "TIMBER": ("M3", "12"),
                 "FIREWOOD": ("CORD", "5"), "THATCH": ("BUNDLE", "0.50"), "OTHER": ("LOAD", "10")}


VEHICLE_FIELDS = ("vehicle_reg", "vehicle_type", "driver_name", "driver_id", "driver_phone", "destination")


def _vehicle(details):
    d = {k: (details.get(k) or "").strip() for k in VEHICLE_FIELDS}
    d["vehicle_reg"] = "".join(d["vehicle_reg"].split()).upper()
    d["driver_id"] = d["driver_id"].upper()
    if d["vehicle_type"] not in dict(ResourcePermit._meta.get_field("vehicle_type").choices):
        d["vehicle_type"] = ""
    return d


@transaction.atomic
def client_apply_permit(user, *, holder, permit_type, location, quantity, ward=None, days=30, permit_id=None, purpose="", collection_date=None,
                        **details):
    """A resident applies in the app or on the website. No approval is needed: the fee is billed at once and the
    permit is issued as soon as it is paid (EcoCash / InnBucks)."""
    if permit_type not in PERMIT_TARIFF:
        raise ValidationError("Choose the type of permit.")
    unit, fee = PERMIT_TARIFF[permit_type]
    quantity = Decimal(str(quantity))
    if quantity <= 0:
        raise ValidationError("Enter the quantity you want to collect.")
    if not (location or "").strip():
        raise ValidationError("Enter where you will collect (river, pit, forest, village).")
    days = max(1, min(int(days or 30), 365))
    today = timezone.localdate()
    if isinstance(collection_date, str):
        from django.utils.dateparse import parse_date

        collection_date = parse_date(collection_date)
    collection_date = collection_date or today
    if collection_date < today:
        raise ValidationError("The collection date cannot be in the past.")
    if collection_date > today + timezone.timedelta(days=90):
        raise ValidationError("Choose a collection date within the next 90 days.")
    kwargs = {"id": permit_id} if permit_id else {}
    permit = ResourcePermit.objects.create(permit_type=permit_type, holder=holder, ward=ward, location=location.strip(), unit=unit,
                                           quantity_allowed=quantity, unit_fee=Decimal(fee), valid_from=collection_date,
                                           valid_to=collection_date + timezone.timedelta(days=days - 1), collection_date=collection_date,
                                           purpose=(purpose or "").strip(), applied_by=user, created_by=user, **_vehicle(details), **kwargs)
    permit.bill = Bill.objects.create(account=holder, revenue_head=_head("NAT-RES"), amount=permit.fee, created_by=user,
                                      description=f"{permit.get_permit_type_display()} permit {permit.reference}: "
                                                  f"{quantity:g} {permit.get_unit_display()} × USD {permit.unit_fee}",
                                      due_date=collection_date)
    permit.status = ResourcePermit.Status.APPROVED          # awaiting payment – issued as soon as it is paid
    permit.save(update_fields=["bill", "status", "updated_at"])
    holder.recalculate()
    return permit


# ------------------------------------------------- check-in / check-out register (natural resources monitors)
def find_permit(number):
    """The permit a holder shows the monitor at the site, by its number (e.g. NRP-2026-00012)."""
    num = "".join((number or "").split()).upper()
    if not num:
        raise ValidationError("Enter the permit number.")
    permit = ResourcePermit.objects.alive().filter(reference__iexact=num).select_related("holder").first()
    if permit is None:
        raise ValidationError(f"No permit with number {num}. Collecting without a permit is illegal – issue a fine.")
    return permit


def permit_problem(permit, today=None):
    """Why this permit cannot be used today, or "" when it is valid (paid, in date, quantity left)."""
    today = today or timezone.localdate()
    if permit.status == ResourcePermit.Status.APPROVED:
        return "This permit is not paid yet – no collection is allowed."
    if permit.status == ResourcePermit.Status.COLLECTED:
        return "Everything on this permit has already been collected."
    if permit.status != ResourcePermit.Status.ACTIVE:
        return f"This permit is {permit.get_status_display().lower()} – no collection is allowed."
    if today < permit.valid_from:
        return f"This permit is valid from {permit.valid_from:%d %b %Y}."
    if today > permit.valid_to:
        return f"This permit expired on {permit.valid_to:%d %b %Y}."
    if permit.quantity_left <= 0:
        return "Nothing is left on this permit."
    return ""


@transaction.atomic
def check_in(user, permit, *, vehicle_reg="", notes="", visit_id=None):
    """The monitor checks a vehicle / collector in at the site after verifying the permit number."""
    _require(user, "permits.monitor", "permits.manage")
    permit = ResourcePermit.objects.select_for_update().get(pk=permit.pk)
    problem = permit_problem(permit)
    if problem:
        raise ValidationError(problem)
    vehicle_reg = "".join((vehicle_reg or "").split()).upper() or permit.vehicle_reg
    if vehicle_reg and permit.extractions.alive().filter(checked_out_at__isnull=True, vehicle_reg=vehicle_reg).exists():
        raise ValidationError(f"{vehicle_reg} is already checked in on this permit – check it out first.")
    kwargs = {"id": visit_id} if visit_id else {}
    now = timezone.now()
    visit = Extraction.objects.create(permit=permit, date=timezone.localdate(), vehicle_reg=vehicle_reg, notes=notes, collected=False,
                                      checked_in_at=now, checked_in_by=user, created_by=user, **kwargs)
    ResourcePermit.objects.filter(pk=permit.pk).update(updated_at=now)
    return visit


@transaction.atomic
def check_out(user, visit, *, quantity=None, collected=True, destination="", notes=""):
    """The vehicle leaves: the monitor enters the quantity loaded and ticks it as collected (or not collected)."""
    _require(user, "permits.monitor", "permits.manage")
    visit = Extraction.objects.select_for_update().select_related("permit").get(pk=visit.pk)
    if visit.checked_out_at:
        raise ValidationError("This vehicle has already been checked out.")
    permit = ResourcePermit.objects.select_for_update().get(pk=visit.permit_id)
    if collected:
        try:
            quantity = Decimal(str(quantity))
        except Exception:
            raise ValidationError("Enter the quantity loaded.")
        if quantity <= 0:
            raise ValidationError("Enter the quantity loaded.")
        if quantity > permit.quantity_left:
            raise ValidationError(f"Only {permit.quantity_left:g} {permit.get_unit_display()} left on this permit – this load is over the "
                                  "permitted quantity. Issue a fine for over-collection.")
        visit.quantity = quantity
    else:
        visit.quantity = None
    visit.collected = bool(collected)
    visit.checked_out_at = timezone.now()
    visit.recorded_by = user
    visit.destination = destination or visit.destination or permit.destination
    if notes:
        visit.notes = f"{visit.notes} {notes}".strip()
    visit.save()
    _after_collection(permit, user)
    return visit


def _after_collection(permit, user):
    permit.refresh_from_db()
    left = permit.quantity_left
    fields = {"updated_at": timezone.now()}
    if left <= 0 and permit.status == ResourcePermit.Status.ACTIVE:
        fields.update(status=ResourcePermit.Status.COLLECTED, collected_at=timezone.now())
        notify(client_people(permit.holder), f"Permit {permit.reference} fully collected",
               f"All {permit.quantity_allowed:g} {permit.get_unit_display()} have been collected.")
    elif left <= permit.quantity_allowed / 10:
        notify(users_with_cap("permits.approve"), f"Permit {permit.reference} almost used up", f"{left:g} {permit.get_unit_display()} left")
    ResourcePermit.objects.filter(pk=permit.pk).update(**fields)


def register_today(day=None):
    """Every check-in / check-out on a day – the monitors' register."""
    day = day or timezone.localdate()
    return Extraction.objects.alive().filter(date=day).select_related("permit", "permit__holder", "checked_in_by", "recorded_by").order_by("-checked_in_at")


def claim_fine(user, reference, id_or_phone):
    """A resident looks up a fine by its number and their ID or phone number; the offender's account is then linked to
    their profile so the fine appears in the app and can be paid."""
    from finance.models import Fine

    ref = (reference or "").strip().upper()
    key = "".join((id_or_phone or "").split()).upper()
    fine = Fine.objects.alive().filter(reference__iexact=ref).select_related("account").first()
    if fine is None or not key:
        raise ValidationError("No fine with that number – check the fine slip / SMS.")
    known = {"".join(v.split()).upper() for v in (fine.national_id, fine.phone, fine.account.id_number, fine.account.phone) if v}
    if key not in known:
        raise PermissionDenied("The ID or phone number does not match this fine.")
    fine.account.portal_users.add(user)
    type(fine.account).objects.filter(pk=fine.account_id).update(updated_at=timezone.now())
    return fine


PERMIT_LINK_SALT = "crdc-permit"


def permit_status_word(permit, today=None):
    today = today or timezone.localdate()
    if permit.status == ResourcePermit.Status.COLLECTED:
        return "COLLECTED"
    if permit.status == ResourcePermit.Status.ACTIVE and permit.valid_to < today:
        return "EXPIRED"
    if permit.status == ResourcePermit.Status.ACTIVE:
        return "VALID"
    if permit.status == ResourcePermit.Status.APPROVED:
        return "NOT PAID"
    return permit.get_status_display().upper()


# Site conditions printed on each kind of permit (the officer adds site-specific ones in "Conditions").
PERMIT_CONDITIONS = {
    "SAND": ["Collection is allowed in daylight hours only (06:00 to 18:00).",
             "Do not dig within 30 metres of a river bank, bridge, road, water point, grave or homestead, or deeper than 1.5 metres unless the monitor allows.",
             "Pits must be backfilled and levelled and the site rehabilitated after collection."],
    "GRAVEL": ["Extraction is allowed in daylight hours only, from the borrow pit or quarry face shown by the monitor.",
               "No blasting without written approval of the Council and the Ministry of Mines.",
               "The pit must be sloped, levelled and rehabilitated when extraction ends."],
    "CLAY": ["Clay may be dug only at the site shown by the monitor, away from river banks and water points.",
             "Firewood for kilns must be collected under a separate firewood permit.",
             "Pits must be backfilled and the site rehabilitated."],
    "MINING": ["Work only within the pegged area; no alluvial mining in river channels or on river banks.",
               "No use of mercury or cyanide on site; all pits and shafts must be fenced or backfilled.",
               "The site must be rehabilitated when work ends."],
    "TIMBER": ["Only trees marked by the Council's officer may be felled; indigenous protected species may not be cut.",
               "Stumps must be left at least 30 cm high to allow regrowth; no felling within 30 metres of a river bank.",
               "Every load must carry this permit; timber may not be moved at night."],
    "FIREWOOD": ["Only dead wood may be collected; no cutting of live trees.",
                 "Charcoal burning is allowed only at the site shown by the monitor, with fire breaks in place.",
                 "Every load must carry this permit."],
    "THATCH": ["Cut only at the site stated; no burning of grass to harvest.",
               "Leave the root crowns to allow regrowth."],
    "OTHER": ["Collection is allowed in daylight hours only, at the site shown by the monitor.",
              "The site must be left clean and rehabilitated after collection."],
}


def permit_context(permit, request):
    """Everything the printable A4 permit shows (staff site, residents' website and the client app)."""
    from django.conf import settings
    from django.templatetags.static import static
    from django.urls import reverse

    from finance.models import Receipt

    receipts = list(Receipt.objects.alive().filter(bill=permit.bill, status__in=Receipt.COUNTABLE).values_list("number", flat=True)) \
        if permit.bill_id else []
    issuer = permit.decided_by
    return {"p": permit, "status_word": permit_status_word(permit), "receipts": receipts, "type_conditions": PERMIT_CONDITIONS.get(permit.permit_type, PERMIT_CONDITIONS["OTHER"]),
            "issuer_name": (issuer.get_full_name() or issuer.username) if issuer else "",
            "issuer_title": getattr(issuer, "role_label", "") if issuer else "",
            "visits": list(permit.extractions.alive().order_by("checked_in_at", "created_at")),
            "logo": request.build_absolute_uri(static("img/logo.png")), "COUNCIL": settings.COUNCIL,
            "verify_url": request.build_absolute_uri(reverse("permit_verify")) + f"?number={permit.reference}"}
