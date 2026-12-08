"""Workflows for the departmental registers. Used by the website and the
mobile sync so the same stage-by-stage rules apply everywhere."""
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from core import audit
from core.models import AuditLog, Department
from finance.services import _record, notify

from .models import (  # noqa: I001
    AvailableStand,
    Asset, AssetMaintenance, AuditFinding, BuildingPlan, CommunityActivity, ICTTicket, Incident, Project, Resolution, StandApplication,
)

User = get_user_model()


def _need(user, *caps):
    if not user.has_cap(*caps):
        audit.log(AuditLog.Action.ACCESS_DENIED, user=user, message=f"Needs {', '.join(caps)}")
        raise PermissionDenied("You do not have permission for this action.")


def heads_of(department):
    return [u for u in User.objects.filter(department=department, is_active=True) if u.is_head]


def is_head_of(user, department):
    return user.is_ceo or (user.is_head and user.department == department)


# ----------------------------------------------------------- incidents
@transaction.atomic
def report_incident(user, **data):
    _need(user, "incidents.manage")
    inc = Incident.objects.create(reported_by=user, created_by=user, **data)
    notify(heads_of(Department.SOCIAL_SERVICES) + list(User.objects.filter(role="CEO")), f"Incident: {inc.title}",
           f"{inc.get_incident_type_display()} at {inc.location}, ward {inc.ward or '-'}. {inc.households_affected} household(s) affected.",
           f"/staff/social/incidents/{inc.pk}/")
    return inc


@transaction.atomic
def update_incident(user, inc, *, status=None, response="", **figures):
    _need(user, "incidents.manage")
    if status == Incident.Status.CLOSED and not is_head_of(user, Department.SOCIAL_SERVICES):
        raise PermissionDenied("Only the Director of Social Services can close an incident.")
    if status:
        inc.status = status
    if response:
        stamp = timezone.localtime().strftime("%d %b %H:%M")
        inc.response = (inc.response + f"\n[{stamp} {user.get_full_name()}] {response}").strip()
    for k in ("households_affected", "people_injured", "deaths", "livestock_lost", "crops_hectares"):
        if figures.get(k) not in (None, ""):
            setattr(inc, k, figures[k])
    inc.save()
    return inc


# ---------------------------------------------------------- activities
@transaction.atomic
def plan_activity(user, **data):
    _need(user, "activities.manage")
    data.setdefault("department", user.department)
    return CommunityActivity.objects.create(officer=user, created_by=user, **data)


@transaction.atomic
def report_activity(user, act, *, report, participants):
    _need(user, "activities.manage")
    if act.status not in (CommunityActivity.Status.PLANNED, CommunityActivity.Status.DONE):
        raise ValidationError("This activity can no longer be changed.")
    act.report, act.participants, act.status = report, int(participants or 0), CommunityActivity.Status.DONE
    act.save()
    notify(heads_of(act.department), f"Activity report to verify: {act.title}", f"{act.participants} participant(s)", f"/staff/activities/{act.pk}/")
    return act


@transaction.atomic
def verify_activity(user, act, approve=True, note=""):
    if not is_head_of(user, act.department):
        raise PermissionDenied("Only the head of the department can verify activity reports.")
    if act.status != CommunityActivity.Status.DONE:
        raise ValidationError("Only submitted reports can be verified.")
    if act.officer_id == user.pk:
        raise PermissionDenied("You cannot verify your own report.")
    if approve:
        act.status, act.verified_by = CommunityActivity.Status.VERIFIED, user
    else:
        act.status = CommunityActivity.Status.PLANNED
        act.report = (act.report + f"\n[Returned by {user.get_full_name()}: {note}]").strip()
    act.save()
    _record(act, "HOD verification", "APPROVED" if approve else "REJECTED", user, note)
    notify([act.officer], f"Activity report {'verified' if approve else 'returned'}: {act.title}", note)
    return act


# ------------------------------------------------------- building plans
@transaction.atomic
def submit_building_plan(user, **data):
    from finance.models import Bill, ClientAccount, RevenueHead

    if user.is_client:
        data.update(applicant=user, applicant_name=data.get("applicant_name") or user.get_full_name(), phone=data.get("phone") or user.phone)
    else:
        _need(user, "plans.review")
    plan = BuildingPlan(created_by=user, **data)
    head = RevenueHead.objects.filter(code="BUILD-PLAN").first()
    plan.fee = head.default_amount if head else 0
    plan.save()
    if user.is_client:
        from finance.services import client_own_account

        account = client_own_account(user)
    else:
        account = None
    if head and plan.fee and account is not None:
        plan.bill = Bill.objects.create(account=account, revenue_head=head, amount=plan.fee, description=f"Building plan fee {plan.reference}",
                                        due_date=timezone.localdate() + timezone.timedelta(days=14), created_by=user)
        plan.save(update_fields=["bill", "updated_at"])
        account.recalculate()
    check = _plan_stand_check(plan)
    if check:
        BuildingPlan.objects.filter(pk=plan.pk).update(review_notes=check)
        plan.review_notes = check
    notify([u for u in User.objects.filter(is_active=True) if u.has_cap("plans.review")], f"Building plan submitted: {plan.reference}",
           f"{plan.applicant_name}, stand {plan.stand_number} {plan.location}. {check}".strip(), f"/staff/technical/plans/{plan.pk}/")
    return plan


def _plan_stand_check(plan):
    """For the reviewer: is the stand on the applicant's council account, and is anything owed on it?"""
    from finance.models import Property

    number = (plan.stand_number or "").strip()
    if not number or not plan.applicant_id:
        return ""
    stands = Property.objects.alive().filter(stand_number__iexact=number, account__portal_users=plan.applicant)
    place = (plan.location or "").strip()
    if place:
        here = [p for p in stands if place.lower() in (p.location or "").lower() or (p.area_id and place.lower() in p.area.name.lower())]
        stands = here or list(stands)
    stands = list(stands)
    if not stands:
        return f"Check ownership: stand {number} is not on the applicant's council account."
    owed = sum((b.outstanding for b in stands[0].bills.alive().filter(status__in=["UNPAID", "PART_PAID"])), Decimal(0))
    who = f"Stand {number} is on account {stands[0].account.account_number}."
    return who + (f" USD {owed:,.2f} is owed on the stand." if owed > 0 else " Nothing is owed on the stand.")


@transaction.atomic
def plan_action(user, plan, action, note=""):
    S = BuildingPlan.Status
    if action in ("start_review", "recommend", "return"):
        _need(user, "plans.review")
        if plan.status not in (S.SUBMITTED, S.UNDER_REVIEW):
            raise ValidationError("This plan is not awaiting technical review.")
        plan.reviewed_by = user
        plan.review_notes = (plan.review_notes + "\n" + note).strip() if note else plan.review_notes
        plan.status = {"start_review": S.UNDER_REVIEW, "recommend": S.RECOMMENDED, "return": S.REJECTED}[action]
        if action == "recommend":
            notify([u for u in heads_of(Department.TECHNICAL_SERVICES)], f"Plan {plan.reference} recommended for approval", note,
                   f"/staff/technical/plans/{plan.pk}/")
    elif action in ("approve", "reject"):
        _need(user, "plans.approve")
        if plan.status != S.RECOMMENDED:
            raise ValidationError("The plan must be recommended by a technical officer first.")
        if plan.reviewed_by_id == user.pk:
            raise PermissionDenied("Segregation of duties: the reviewer cannot also approve.")
        if action == "approve" and plan.bill_id and plan.bill.status != "PAID":
            raise ValidationError("The plan approval fee has not been paid.")
        plan.decided_by, plan.decision_notes = user, note
        plan.status = S.APPROVED if action == "approve" else S.REJECTED
        _record(plan, "Engineer decision", "APPROVED" if action == "approve" else "REJECTED", user, note)
    elif action in ("inspect", "complete"):
        _need(user, "plans.review")
        if plan.status not in (S.APPROVED, S.CONSTRUCTION):
            raise ValidationError("Inspections start after approval.")
        stamp = timezone.localdate().isoformat()
        plan.inspection_log = (plan.inspection_log + f"\n{stamp} {user.get_full_name()}: {note}").strip()
        plan.status = S.COMPLETED if action == "complete" else S.CONSTRUCTION
    else:
        raise ValidationError("Unknown action.")
    plan.save()
    from core.messaging import notify_client

    applicant = plan.applicant
    notify_client(users=[applicant] if applicant else [], phone=plan.phone, email=applicant.email if applicant else "", sent_by=user,
                  subject=f"Building plan {plan.reference}: {plan.get_status_display()}", campaign="Building plans",
                  body=note or {"APPROVED": f"Stand {plan.stand_number}, {plan.location}.",
                                "REJECTED": f"Stand {plan.stand_number}, {plan.location}."}.get(plan.status, f"Stand {plan.stand_number}, {plan.location}."))
    return plan


# --------------------------------------------------------------- assets
@transaction.atomic
def report_asset_condition(user, asset, *, condition, note="", work_done="", cost=0, performed_by=""):
    _need(user, "assets.manage", "assets.condition")
    asset.condition = condition
    if condition == Asset.Condition.BROKEN:
        asset.status = Asset.Status.UNDER_REPAIR
    elif asset.status == Asset.Status.UNDER_REPAIR and condition in (Asset.Condition.GOOD, Asset.Condition.FAIR):
        asset.status = Asset.Status.IN_USE
    asset.save()
    m = AssetMaintenance.objects.create(asset=asset, work_done=work_done or f"Condition report: {note}", cost=cost or 0,
                                        performed_by=performed_by or user.get_full_name(), condition_after=condition, created_by=user)
    if condition == Asset.Condition.BROKEN:
        notify(heads_of(asset.department), f"Asset broken down: {asset}", note, f"/staff/assets/{asset.pk}/")
    return m


# ------------------------------------------------------------ ICT desk
@transaction.atomic
def raise_ticket(user, **data):
    _need(user, "ict.raise")
    t = ICTTicket.objects.create(raised_by=user, department=user.department or "ADMIN", created_by=user, **data)
    notify([u for u in User.objects.filter(is_active=True) if u.has_cap("ict.manage")], f"ICT ticket {t.reference}: {t.subject}",
           t.description[:150], f"/staff/ict/{t.pk}/")
    return t


@transaction.atomic
def ticket_action(user, t, action, note=""):
    if action == "close":
        if t.raised_by_id != user.pk and not user.has_cap("ict.manage"):
            raise PermissionDenied
        t.status = ICTTicket.Status.CLOSED
    else:
        _need(user, "ict.manage")
        if action == "take":
            t.assigned_to, t.status = user, ICTTicket.Status.IN_PROGRESS
        elif action == "resolve":
            t.status, t.resolution, t.resolved_at = ICTTicket.Status.RESOLVED, note, timezone.now()
            notify([t.raised_by], f"ICT ticket resolved: {t.subject}", note)
        else:
            raise ValidationError("Unknown action.")
    t.save()
    return t


# --------------------------------------------------------- resolutions
@transaction.atomic
def update_resolution(user, res, *, status, note=""):
    if not (res.responsible_id == user.pk or user.has_cap("meetings.manage") or is_head_of(user, res.department)):
        raise PermissionDenied("Only the responsible officer or head of department can update this resolution.")
    res.status = status
    if note:
        res.progress_note = (res.progress_note + f"\n{timezone.localdate()} {user.get_full_name()}: {note}").strip()
    res.save()
    return res


# --------------------------------------------------------- audit & misc
@transaction.atomic
def respond_finding(user, f, *, response, date=None):
    if not (user.has_cap("audit.respond") and (user.department == f.department or user.is_ceo)):
        raise PermissionDenied("Only the head of the audited department can respond.")
    f.management_response, f.responded_by, f.status = response, user, AuditFinding.Status.RESPONDED
    if date:
        f.implementation_date = date
    f.save()
    notify([f.auditor], f"Management responded: {f.reference}", response[:200])
    return f


@transaction.atomic
def stand_areas(stand_type=None):
    """Areas that still have stands available, with how many: [(area, count)]."""
    from django.db.models import Count

    from finance.models import TradingArea

    qs = AvailableStand.objects.alive().filter(status=AvailableStand.Status.AVAILABLE)
    if stand_type:
        qs = qs.filter(stand_type=stand_type)
    counts = dict(qs.values_list("area").annotate(n=Count("id")))
    # places already promised to approved applicants who are still paying are not free any more
    promised = StandApplication.objects.alive().filter(status=StandApplication.Status.APPROVED, allocated_stand="", area__isnull=False)
    if stand_type:
        promised = promised.filter(stand_type=stand_type)
    for area_id, n in promised.values_list("area").annotate(n=Count("id")):
        if area_id in counts:
            counts[area_id] -= n
    counts = {k: v for k, v in counts.items() if v > 0}
    return [(a, counts[a.pk]) for a in TradingArea.objects.filter(pk__in=counts.keys()).order_by("name")]


def apply_for_stand(user, *, stand_type, preferred_location="", ward=None, notes="", applicant_name="", national_id="", phone="", app_id=None,
                    area=None):
    """Stand application. From the residents' app the waiting-list fee is billed to the applicant's own account and the
    application joins the waiting list once it is paid; one captured at the council office joins at once (fee paid there)."""
    from finance.models import Bill, RevenueHead
    from finance.services import client_own_account

    kwargs = {"id": app_id} if app_id else {}
    # Anyone can join the waiting list – for an area with no stands yet, or for any area. They are told when stands come out.
    if area is not None:
        preferred_location = preferred_location or area.name
        ward = ward or area.ward
    preferred_location = (preferred_location or "").strip() or ANY_AREA
    kwargs["area"] = area
    if user.is_client:
        if StandApplication.objects.alive().filter(applicant=user, status__in=[StandApplication.Status.FEE_DUE, StandApplication.Status.RECEIVED,
                                                                              StandApplication.Status.SHORTLISTED], stand_type=stand_type).exists():
            raise ValidationError("You are already on the waiting list for this type of stand.")
        acc = client_own_account(user)
        st = StandApplication.objects.create(applicant=user, applicant_name=user.get_full_name() or user.username, national_id=user.national_id or national_id,
                                             phone=user.phone or phone, stand_type=stand_type, preferred_location=preferred_location, ward=ward,
                                             notes=notes, account=acc, status=StandApplication.Status.FEE_DUE, created_by=user, **kwargs)
        head = RevenueHead.objects.filter(code="STAND-APP").first()
        fee = head.default_amount if head else 0
        if head and fee > 0:
            st.fee_bill = Bill.objects.create(account=acc, revenue_head=head, amount=fee, created_by=user,
                                              description=f"Stand application {st.reference} – waiting-list fee",
                                              due_date=timezone.localdate() + timezone.timedelta(days=30))
            st.save(update_fields=["fee_bill", "updated_at"])
            acc.recalculate()
            notify([user], f"Stand application {st.reference}", f"Application fee USD {fee:,.2f}, bill {st.fee_bill.number}.")
        else:
            _join_waiting_list(st)
        return st
    _need(user, "stands.manage")
    st = StandApplication.objects.create(applicant_name=applicant_name, national_id=national_id, phone=phone, stand_type=stand_type,
                                         preferred_location=preferred_location, ward=ward, notes=notes, created_by=user, **kwargs)
    _join_waiting_list(st)
    return st


ANY_AREA = "Any area"


def _join_waiting_list(st):
    st.status, st.joined_waiting_list_at = StandApplication.Status.RECEIVED, timezone.now()
    st.save(update_fields=["status", "joined_waiting_list_at", "updated_at"])
    if st.applicant_id:
        notify([st.applicant], f"Stand application {st.reference}: waiting list No. {st.waiting_position}",
               f"{st.get_stand_type_display()} stand, {st.preferred_location}.")
    managers = [u for u in get_user_model().objects.filter(is_active=True) if u.has_cap("stands.allocate")]
    notify(managers, f"New stand application on the waiting list: {st.reference}", f"{st.applicant_name} – {st.preferred_location}",
           f"/staff/growth-points/stands/{st.pk}/")


def stand_issue_percent(st=None):
    """Percentage of the stand price to be paid before the stand number is issued: the one stated in the applicant's
    approval letter, else the council's default (STAND_ISSUE_PERCENT, 60 %)."""
    if st is not None and st.issue_percent:
        return int(st.issue_percent)
    return int(getattr(settings, "STAND_ISSUE_PERCENT", 60))


def stand_issue_share(st=None):
    return Decimal(stand_issue_percent(st)) / Decimal(100)


def stand_amount_required(st):
    """USD that must be paid before the stand number is issued."""
    b = st.deposit_bill
    return (b.amount * stand_issue_share(st)).quantize(Decimal("0.01")) if b is not None else Decimal(0)


def stand_amount_to_issue(st):
    """USD still to pay before the stand number is issued (0 when enough is paid)."""
    b = st.deposit_bill
    if b is None:
        return Decimal(0)
    return max(stand_amount_required(st) - b.amount_paid, Decimal(0))


def _applicant_account(st, user):
    """The account the stand is billed to: the applicant's own, or – for an application captured at the office – the
    account with the applicant's National ID (opened if there is none), so office applicants pay and get the stand the
    same way as those who applied in the app."""
    from finance.models import ClientAccount

    if st.account_id:
        return st.account
    acc = None
    if st.national_id:
        acc = ClientAccount.objects.alive().filter(id_number__iexact=st.national_id.strip()).first()
    if acc is None:
        acc = ClientAccount.objects.create(name=st.applicant_name, id_number=(st.national_id or "").strip().upper(), phone=st.phone,
                                           ward=st.ward, created_by=user)
    st.account = acc
    return acc


def stands_promised(area, stand_type):
    """Approved applicants in ``area`` still paying for a stand of this type – each is owed one stand once paid."""
    return StandApplication.objects.alive().filter(area=area, stand_type=stand_type, status=StandApplication.Status.APPROVED,
                                                   allocated_stand="").count()


def stands_free(area, stand_type):
    """Stands of this type in ``area`` that can still be promised to a new applicant."""
    left = AvailableStand.objects.alive().filter(area=area, stand_type=stand_type, status=AvailableStand.Status.AVAILABLE).count()
    return left - stands_promised(area, stand_type)


def _close_stand_bill(st):
    """An approval that ends without a stand: an unpaid purchase bill is cancelled so the applicant no longer owes it."""
    b = st.deposit_bill
    if b is None or b.status == b.Status.CANCELLED:
        return
    b.refresh_from_db()
    if b.amount_paid > 0:
        raise ValidationError(f"USD {b.amount_paid:,.2f} has already been paid towards this stand – extend the time to pay instead, "
                              "or refund the applicant through Finance first.")
    type(b).objects.filter(pk=b.pk).update(status=b.Status.CANCELLED, updated_at=timezone.now())
    b.account.recalculate()


def settle_stand_fees(account):
    """After a payment: a paid waiting-list fee submits the application (waiting list); once at least half the stand price
    (STAND_ISSUE_SHARE) is paid the stand number is issued and the stand is put on the applicant's account."""
    for st in StandApplication.objects.alive().filter(account=account, status=StandApplication.Status.FEE_DUE, fee_bill__status="PAID"):
        _join_waiting_list(st)
    for st in StandApplication.objects.alive().filter(account=account, status=StandApplication.Status.APPROVED, deposit_bill__isnull=False
                                                      ).select_related("deposit_bill"):
        if st.deposit_bill.status == "PAID" or stand_amount_to_issue(st) <= 0:
            _issue_stand(st)
    # a receipt voided after the stand was allocated: the stand stays allocated, but the manager must follow it up
    for st in StandApplication.objects.alive().filter(account=account, status=StandApplication.Status.ALLOCATED, deposit_bill__isnull=False
                                                      ).select_related("deposit_bill"):
        marker = "[payment voided after allocation]"
        if stand_amount_to_issue(st) > 0 and marker not in st.notes:
            StandApplication.objects.filter(pk=st.pk).update(notes=(st.notes + "\n" + marker).strip())
            notify([u for u in User.objects.filter(is_active=True) if u.has_cap("stands.allocate")],
                   f"Stand {st.allocated_stand}: payment reversed",
                   f"A receipt for {st.reference} ({st.applicant_name}) was voided. Only USD {st.deposit_bill.amount_paid:,.2f} of the "
                   f"USD {stand_amount_required(st):,.2f} required is now paid, but stand {st.allocated_stand} is already allocated.",
                   f"/staff/growth-points/stands/{st.pk}/")


def announce_new_stands(area, stand_type):
    """New stands have come out in ``area``: tell everyone waiting for that type of stand – those who chose this area (or any
    area) that stands are available in their area; those waiting for another area which area the stands are in."""
    from core.messaging import notify_client

    n = AvailableStand.objects.alive().filter(area=area, stand_type=stand_type, status=AvailableStand.Status.AVAILABLE).count()
    if not n:
        return 0
    kind = dict(StandApplication.StandType.choices)[stand_type].lower()
    told = 0
    waiting = StandApplication.objects.alive().filter(stand_type=stand_type, status__in=[StandApplication.Status.RECEIVED,
                                                                                        StandApplication.Status.SHORTLISTED])
    for st in waiting.select_related("applicant", "area"):
        place = (st.preferred_location or "").strip()
        pos = f" You are number {st.waiting_position} on the waiting list." if st.waiting_position else ""
        stands = f"{n} {kind} stand{'s' if n != 1 else ''}"
        if st.area_id == area.pk or (st.area_id is None and place and place != ANY_AREA
                                     and (place.lower() in area.name.lower() or area.name.lower() in place.lower())):
            subject = f"Stands now available in {area.name}"
            body = f"{stands} available in {area.name}.{pos}"
        elif st.area_id is None and place in ("", ANY_AREA):
            subject = f"New stands in {area.name}"
            body = f"{stands} available in {area.name}.{pos}"
        else:
            wanted = st.area.name if st.area_id else place
            subject = f"New stands in {area.name} (not your chosen area)"
            body = f"{stands} available in {area.name}. Your application is for {wanted}.{pos}"
        notify_client(users=[st.applicant] if st.applicant_id else [], phone="" if st.applicant_id else st.phone, subject=subject, body=body,
                      campaign="New stands", link="/portal/stands/")
        told += 1
    return told


def _stands_came_out(sender, instance, created, **kwargs):
    """Signal: an available stand was added (or put back on the market). One announcement per area and type per day, even when
    a whole layout is imported at once."""
    from django.core.cache import cache

    if instance.is_deleted or instance.status != AvailableStand.Status.AVAILABLE:
        return
    if not created and getattr(instance, "_was_status", None) == AvailableStand.Status.AVAILABLE:
        return
    key = f"stands-announced:{instance.area_id}:{instance.stand_type}:{timezone.localdate()}"
    if cache.get(key):
        return
    cache.set(key, 1, 60 * 60 * 24)
    area, kind = instance.area, instance.stand_type
    transaction.on_commit(lambda: announce_new_stands(area, kind))


def stand_action(user, st, action, *, stand="", note="", deposit=None, price=None, percent=None, pay_days=None, area=None):
    """shortlist; approve (reserve one of the available stands in the applicant's area, bill its price and send the
    approval letter – the stand number is issued once ``percent`` of the price is paid); reject.
    ``allocate`` is the same as approve (kept for older apps): every applicant pays before the stand is issued."""
    from core.messaging import notify_client
    from core.models import SequenceCounter

    _need(user, "stands.manage")
    price = price if price not in (None, "") else deposit
    if action in ("shortlist", "approve", "allocate") and st.status == StandApplication.Status.FEE_DUE:
        raise ValidationError("The waiting-list fee has not been paid – the application has not been submitted yet.")
    if action == "shortlist":
        if st.status != StandApplication.Status.RECEIVED:
            raise ValidationError("Only applications on the waiting list can be shortlisted.")
        st.status = StandApplication.Status.SHORTLISTED
        notify_client(users=[st.applicant] if st.applicant_id else [], phone="" if st.applicant_id else st.phone, sent_by=user,
                      subject=f"Stand application {st.reference} shortlisted",
                      body="Your application has been shortlisted. You will be told when a stand is approved for you.", link="/portal/stands/")
    elif action in ("approve", "allocate"):
        if not user.has_cap("stands.allocate"):
            raise PermissionDenied("Only the Growth Point Manager can approve stand applications.")
        if st.status not in (StandApplication.Status.RECEIVED, StandApplication.Status.SHORTLISTED):
            raise ValidationError("This application is not on the waiting list.")
        pct = int(percent) if percent not in (None, "") else stand_issue_percent()
        if not 1 <= pct <= 100:
            raise ValidationError("The percentage to pay before a stand is allocated must be between 1 and 100.")
        days = int(pay_days) if pay_days not in (None, "") else int(getattr(settings, "STAND_PAY_DAYS", 30))
        if not 1 <= days <= 365:
            raise ValidationError("The days to pay must be between 1 and 365.")
        if not st.area_id:
            from finance.models import TradingArea

            chosen = TradingArea.objects.alive().filter(pk=area).first() if area else None
            if chosen is None and st.preferred_location.strip():   # the centre the applicant asked for
                chosen = TradingArea.objects.alive().filter(name__iexact=st.preferred_location.strip()).first()
            if chosen is None:
                raise ValidationError("Choose the business centre the stand will be in.")
            st.area = chosen
        # No stand number is given at approval: the applicant is promised a stand of this type in this centre, and the number
        # is allocated from the stands still available once the set percentage of the price has been paid.
        free = stands_free(st.area, st.stand_type)
        if free <= 0:
            raise ValidationError(f"No {st.get_stand_type_display().lower()} stands are left in {st.area.name} for a new approval "
                                  f"({stands_promised(st.area, st.stand_type)} already promised to approved applicants).")
        first = AvailableStand.objects.alive().filter(area=st.area, stand_type=st.stand_type, status=AvailableStand.Status.AVAILABLE).first()
        amount = Decimal(str(price)) if price not in (None, "") else (first.price if first else Decimal(0))
        if amount <= 0:
            raise ValidationError("Enter the stand price – a stand is allocated once the applicant has paid for it.")
        st.allocated_stand = ""
        st.issue_percent, st.approved_by, st.approved_at = pct, user, timezone.now()
        st.pay_by = timezone.localdate() + timezone.timedelta(days=days)
        st.letter_number = st.letter_number or SequenceCounter.next("SAL", 5)
        from finance.models import Bill, RevenueHead

        acc = _applicant_account(st, user)
        st.deposit_bill = Bill.objects.create(account=acc, revenue_head=RevenueHead.objects.get(code="STAND"), amount=amount, created_by=user,
                                              description=f"Purchase of a {st.get_stand_type_display().lower()} stand – {st.area.name} ({st.reference})",
                                              due_date=st.pay_by)
        acc.recalculate()
        st.status = StandApplication.Status.APPROVED
        st.save()
        need = stand_amount_required(st)
        notify_client(users=[st.applicant] if st.applicant_id else [], phone="" if st.applicant_id else st.phone, sent_by=user,
                      campaign="Stand allocation", subject=f"Stand application {st.reference} approved",
                      body=f"Your application for a {st.get_stand_type_display().lower()} stand at {st.area.name} has been approved "
                           f"(letter {st.letter_number}). Price USD {amount:,.2f}. Pay at least USD {need:,.2f} ({pct}%) by "
                           f"{st.pay_by:%d %B %Y} on account {acc.account_number}. Your stand number will be given to you once "
                           f"this amount is paid.", link=f"/portal/stands/{st.pk}/letter/")
    elif action == "reject":
        if st.status in (StandApplication.Status.ALLOCATED, StandApplication.Status.REJECTED, StandApplication.Status.WITHDRAWN):
            raise ValidationError("This application is already closed.")
        if st.status == StandApplication.Status.APPROVED:
            _close_stand_bill(st)
        st.status = StandApplication.Status.REJECTED
        AvailableStand.objects.filter(application=st, status=AvailableStand.Status.RESERVED).update(status=AvailableStand.Status.AVAILABLE,
                                                                                                    application=None)
        notify_client(users=[st.applicant] if st.applicant_id else [], phone="" if st.applicant_id else st.phone, sent_by=user,
                      subject=f"Stand application {st.reference} not approved", body=note or "Growth Points office.", link="/portal/stands/")
    elif action == "lapse":
        # the applicant did not pay by the date in the letter: the place goes to the next person on the waiting list
        if st.status != StandApplication.Status.APPROVED:
            raise ValidationError("Only an approved application still waiting for payment can lapse.")
        if st.pay_by and st.pay_by >= timezone.localdate():
            raise ValidationError(f"The applicant has until {st.pay_by:%d %B %Y} to pay.")
        _close_stand_bill(st)
        st.status = StandApplication.Status.REJECTED
        AvailableStand.objects.filter(application=st, status=AvailableStand.Status.RESERVED).update(status=AvailableStand.Status.AVAILABLE,
                                                                                                    application=None)
        note = note or f"Approval lapsed – the required amount was not paid by {st.pay_by:%d %B %Y}."
        notify_client(users=[st.applicant] if st.applicant_id else [], phone="" if st.applicant_id else st.phone, sent_by=user,
                      subject=f"Stand application {st.reference} – approval lapsed", body=note, link="/portal/stands/")
    elif action == "extend":
        if st.status != StandApplication.Status.APPROVED:
            raise ValidationError("Only an approved application still waiting for payment can be given more time.")
        days = int(pay_days) if pay_days not in (None, "") else int(getattr(settings, "STAND_PAY_DAYS", 30))
        if not 1 <= days <= 365:
            raise ValidationError("The days to pay must be between 1 and 365.")
        st.pay_by = max(st.pay_by or timezone.localdate(), timezone.localdate()) + timezone.timedelta(days=days)
        if st.deposit_bill_id:
            type(st.deposit_bill).objects.filter(pk=st.deposit_bill_id).update(due_date=st.pay_by, updated_at=timezone.now())
        notify_client(users=[st.applicant] if st.applicant_id else [], phone="" if st.applicant_id else st.phone, sent_by=user,
                      subject=f"Stand application {st.reference} – more time to pay",
                      body=f"Pay at least USD {stand_amount_to_issue(st):,.2f} by {st.pay_by:%d %B %Y} to be allocated your stand.",
                      link=f"/portal/stands/{st.pk}/letter/")
    elif action == "issue":
        # the required amount is paid but no stand was left to allocate automatically: the manager allocates one now
        if not user.has_cap("stands.allocate"):
            raise PermissionDenied("Only the Growth Point Manager can allocate stands.")
        if st.status != StandApplication.Status.APPROVED or stand_amount_to_issue(st) > 0:
            raise ValidationError("A stand is allocated only once the required amount has been paid.")
        _issue_stand(st, user, stand_number=stand)
        return st
    else:
        raise ValidationError("Unknown action.")
    if note:
        st.notes = (st.notes + "\n" + note).strip()
    st.save()
    return st


STAND_LETTER_SALT = "stand-approval-letter"


def stand_letter_context(st, request):
    """Everything the printable approval letter shows (staff site, residents' website and both apps)."""
    from django.templatetags.static import static
    from django.urls import reverse

    av = AvailableStand.objects.filter(application=st).first()
    bill = st.deposit_bill
    return {"st": st, "av": av, "bill": bill, "percent": stand_issue_percent(st), "required": stand_amount_required(st) if bill else Decimal(0),
            "still": stand_amount_to_issue(st) if bill else Decimal(0), "account": st.account, "COUNCIL": settings.COUNCIL,
            "logo": request.build_absolute_uri(static("img/logo.png")),
            "verify_url": request.build_absolute_uri(reverse("letter_verify")) + f"?number={st.letter_number}"}


def _pick_stand(st, stand_number=""):
    """The stand allocated once the applicant has paid: one already reserved for them (older approvals), the number the
    manager chose, or the first stand of the right type still available in the business centre – at the price billed if
    there is one."""
    av = AvailableStand.objects.alive().filter(application=st, status=AvailableStand.Status.RESERVED).first()
    if av:
        return av
    free = AvailableStand.objects.alive().filter(status=AvailableStand.Status.AVAILABLE, stand_type=st.stand_type)
    if st.area_id:
        free = free.filter(area=st.area)
    if stand_number:
        av = free.filter(stand_number__iexact=stand_number.strip()).first()
        if av is None:
            raise ValidationError(f"Stand {stand_number} is not available{f' in {st.area.name}' if st.area_id else ''}.")
        return av
    price = st.deposit_bill.amount if st.deposit_bill_id else None
    return (free.filter(price=price).first() if price else None) or free.first()


def _tell_manager_no_stand(st):
    marker = "[no stand left to allocate]"
    if marker in st.notes:
        return
    StandApplication.objects.filter(pk=st.pk).update(notes=(st.notes + "\n" + marker).strip())
    managers = [u for u in User.objects.filter(is_active=True) if u.has_cap("stands.allocate")]
    notify(managers, f"Stand to allocate: {st.reference}",
           f"{st.applicant_name} has paid for a {st.get_stand_type_display().lower()} stand at "
           f"{st.area.name if st.area_id else st.preferred_location}, but no stand of that type is available. "
           f"Add stands to the register and allocate one.", f"/staff/growth-points/stands/{st.pk}/")


def _issue_stand(st, user=None, stand_number=""):
    """The required share of the price is paid: allocate a stand number from the stands available, put the stand on the
    applicant's account (so rates or the levy are billed on it) and tell the applicant and the revenue office."""
    from core.messaging import notify_client
    from finance.models import Property

    av = None
    if not st.allocated_stand or stand_number:
        av = _pick_stand(st, stand_number)
        if av is None:
            _tell_manager_no_stand(st)
            return False
        st.allocated_stand, st.area = av.stand_number, av.area
    else:
        av = AvailableStand.objects.alive().filter(application=st).first()
    st.status, st.allocated_by, st.allocated_at = StandApplication.Status.ALLOCATED, user or st.allocated_by, timezone.now()
    st.save()
    if av:
        av.status, av.application = AvailableStand.Status.SOLD, st
        av.save()
    prop = None
    if st.account_id:
        location = st.area.name if st.area_id else st.preferred_location
        prop = Property.objects.alive().filter(account=st.account, stand_number=st.allocated_stand, location=location).first()
        if prop is None:
            use = {"RES": "RES", "COM": "COM", "IND": "IND", "INST": "INST"}.get(st.stand_type, "RES")
            prop = Property.objects.create(account=st.account, stand_number=st.allocated_stand, area=st.area, location=location,
                                           ward=(st.area.ward if st.area_id and st.area.ward else st.ward), land_use=use,
                                           size_sqm=av.size_sqm if av else None, monthly_rates=_stand_rates(st, av), valuation=av.price if av else 0,
                                           created_by=user or st.created_by)
    balance = Decimal(0)
    if st.deposit_bill_id:
        bill = st.deposit_bill
        bill.refresh_from_db()
        balance = bill.outstanding
        if prop is not None and bill.property_id is None:
            type(bill).objects.filter(pk=bill.pk).update(property=prop, updated_at=timezone.now())   # the balance shows on the new stand
    owe = f" Balance of the price: USD {balance:,.2f}, on the same account." if balance > 0 else ""
    where = st.area.name if st.area_id else st.preferred_location
    notify_client(users=[st.applicant] if st.applicant_id else [], phone=st.phone, sent_by=user, campaign="Stand allocation",
                  subject=f"Stand {st.allocated_stand} allocated to you",
                  body=f"Payment received. You have been allocated {st.get_stand_type_display().lower()} stand {st.allocated_stand}, "
                       f"{where}{f', {av.size_sqm:,.0f} m²' if av and av.size_sqm else ''} (application {st.reference}).{owe}",
                  link="/portal/stands/")
    if prop is not None:
        revenue = [u for u in User.objects.filter(is_active=True) if u.has_cap("billing.run")]
        notify(revenue, f"New stand on the rates roll: {st.allocated_stand}, {where}",
               f"{prop.get_land_use_display()} stand allocated to {st.account.name} ({st.account.account_number}). "
               f"{'Annual levy' if prop.land_use == 'RES' else 'Rates'} will be billed on it from the next billing run.",
               f"/staff/finance/accounts/{st.account_id}/")
    return True


def _stand_rates(st, av):
    """Monthly rates for a newly allocated stand: what the register says for the stand, else what similar stands in the
    same business centre pay (residential stands are billed the standard annual levy instead)."""
    from statistics import median

    from finance.models import Property

    if av is not None and getattr(av, "monthly_rates", None):
        return av.monthly_rates
    if st.stand_type == "RES" or not st.area_id:
        return Decimal(0)
    rates = [p.monthly_rates for p in Property.objects.alive().filter(area=st.area, land_use=st.stand_type, monthly_rates__gt=0)]
    return Decimal(str(median(rates))).quantize(Decimal("0.01")) if rates else Decimal(0)


@transaction.atomic
def project_update(user, p, *, progress=None, status=None, note=""):
    _need(user, "projects.manage")
    if progress is not None:
        p.progress = max(0, min(100, int(progress)))
    if status:
        p.status = status
    if note:
        p.description = (p.description + f"\n{timezone.localdate()} {user.get_full_name()}: {note}").strip()
    p.save()
    return p



PLAN_FILE_TYPES = (".pdf", ".jpg", ".jpeg", ".png", ".dwg", ".dxf", ".zip")


MAX_PLAN_FILES = 20


def attach_plan_drawing(user, plan, upload):
    """The applicant (or a reviewing officer) uploads one file of the building plan. Any number of files can be sent
    (drawings, site plan, title deeds, photos …) – each is kept; the first one is also the plan's main drawing."""
    return attach_plan_files(user, plan, [upload])[0]


def attach_plan_files(user, plan, uploads):
    from .models import PlanFile

    if not ((user.is_client and plan.applicant_id == user.pk) or user.has_cap("plans.review")):
        raise PermissionDenied("You cannot add files to this plan.")
    uploads = [u for u in uploads if u]
    if not uploads:
        raise ValidationError("Choose at least one file.")
    if plan.files.alive().count() + len(uploads) > MAX_PLAN_FILES:
        raise ValidationError(f"A plan can have at most {MAX_PLAN_FILES} files.")
    for upload in uploads:
        if not (upload.name or "").lower().endswith(PLAN_FILE_TYPES):
            raise ValidationError(f"{upload.name}: send PDF, JPG, PNG, DWG, DXF or ZIP files.")
        if upload.size > 25 * 1024 * 1024:
            raise ValidationError(f"{upload.name} is larger than 25 MB.")
    saved = []
    for upload in uploads:
        pf = PlanFile(plan=plan, name=(upload.name or "file")[:200], size=upload.size or 0, uploaded_by=user, created_by=user)
        pf.file.save(upload.name, upload, save=False)
        pf.save()
        saved.append(pf)
        if not plan.drawing:
            plan.drawing.name = pf.file.name
            plan.save(update_fields=["drawing", "updated_at"])
    names = ", ".join(f.name for f in saved)
    notify([u for u in User.objects.filter(is_active=True) if u.has_cap("plans.review")], f"Plan files received: {plan.reference}",
           f"{plan.applicant_name} uploaded {len(saved)} file(s): {names}", f"/staff/technical/plans/{plan.pk}/")
    audit.log(AuditLog.Action.UPDATE, plan, user=user, message=f"Plan files uploaded: {names}")
    return saved



def admin_alerts(user):
    """What the Administration department must act on now – figures for the dashboard (web and app)."""
    from datetime import timedelta

    from django.utils import timezone

    from workflow.models import Correspondence, PhoneMessage

    from .models import ICTTicket, LeaveRequest, Policy, RecordFile, StaffRecord, Vehicle

    today = timezone.localdate()
    c = user.has_cap
    out = []
    if c("correspondence.manage") or user.sees_all_departments() or (user.is_head and user.department == "ADMIN"):
        late = Correspondence.objects.alive().filter(status__in=["RECEIVED", "ASSIGNED"], response_due__lt=timezone.now()).count()
        out.append(("Letters past reply date", late, "workflow:correspondence"))
    if c("leave.hr_approve"):
        out.append(("Leave pending HR", LeaveRequest.objects.alive().filter(status="PENDING", stage="HR").count(), "departments:leave"))
    if c("hr.view", "hr.manage"):
        out.append(("Staff on leave today", LeaveRequest.objects.alive().filter(status="APPROVED", start_date__lte=today, end_date__gte=today).count(),
                     "departments:leave"))
        out.append(("Contracts ending in 60 days", StaffRecord.objects.alive().filter(contract_end__gte=today,
                                                                                       contract_end__lte=today + timedelta(days=60)).count(),
                    "registers:staff_records_list"))
        out.append(("Probation ending in 30 days", StaffRecord.objects.alive().filter(probation_end__gte=today,
                                                                                       probation_end__lte=today + timedelta(days=30)).count(),
                    "registers:staff_records_list"))
    if c("ict.manage"):
        out.append(("ICT tickets open", ICTTicket.objects.alive().exclude(status__in=["RESOLVED", "CLOSED"]).count(), "departments:tickets"))
    if c("records.manage", "records.view"):
        out.append(("Files overdue for return", RecordFile.objects.alive().filter(status="LOAN", due_back__lt=today).count(), "registers:records_list"))
    if c("policies.manage", "policies.view") and (user.is_head or c("policies.manage")):
        out.append(("Policies due for review", Policy.objects.alive().filter(review_date__lt=today).count(), "departments:policies"))
    if c("fleet.view", "fleet.manage"):
        soon = today + timedelta(days=30)
        v = Vehicle.objects.alive().exclude(status="DISPOSED")
        out.append(("Vehicle licence / insurance due in 30 days",
                    v.filter(licence_expiry__lte=soon).count() + v.filter(insurance_expiry__lte=soon).count(), "registers:vehicles_list"))
    if c("calls.log") or user.is_head:
        out.append(("Phone messages over 24 hours", PhoneMessage.objects.alive().filter(status="NEW", created_at__lt=timezone.now() - timedelta(hours=24)).count(),
                    "workflow:phone_messages"))
    return out


def statutory_alerts():
    """Daily: tell the responsible officers about animals held in the pound over 14 days, dip tanks that are not working
    or overdue for dipping, and stock at or below its reorder level. Each alert is sent once a day at most."""
    from finance.services import notify, users_with_cap

    from .models import DipTank, ImpoundedAnimal, StoreItem

    sent = 0
    held = [a for a in ImpoundedAnimal.objects.alive().filter(status=ImpoundedAnimal.Status.IMPOUNDED) if a.overdue]
    if held:
        notify(users_with_cap("pound.manage"), f"Pound: {len(held)} impoundment(s) over 14 days",
               "; ".join(f"{a.reference} {a.number} {a.get_kind_display().lower()} ({a.days} days, USD {a.fees_due})" for a in held[:8])
               + ". Trace the owners or advertise the animals for public auction under the Pound By-laws.", "/staff/social/pound/")
        sent += 1
    tanks = list(DipTank.objects.alive())
    down = [t for t in tanks if t.status != DipTank.Status.WORKING]
    late = [t for t in tanks if t.dipping_overdue]
    if down or late:
        body = []
        if down:
            body.append("Not working: " + ", ".join(f"{t.name} (Ward {t.ward}) – {t.get_status_display().lower()}" for t in down[:8]))
        if late:
            body.append("Dipping overdue: " + ", ".join(f"{t.name} (Ward {t.ward})" for t in late[:8]))
        notify(users_with_cap("diptanks.manage"), f"Dip tanks: {len(down)} not working, {len(late)} overdue", ". ".join(body) + ".",
               "/staff/social/dip-tanks/")
        sent += 1
    low = [i for i in StoreItem.objects.alive().filter(is_active=True) if i.below_reorder]
    if low:
        notify(users_with_cap("stores.manage"), f"Stores: {len(low)} item(s) at or below the reorder level",
               "; ".join(f"{i.name} – {i.quantity_on_hand} {i.unit}" for i in low[:10]) + ". Raise a requisition to restock.",
               "/staff/admin/stores-items/")
        sent += 1
    return sent


# ------------------------------------------------------------------ bank reconciliation, valuation roll, livestock permits
@transaction.atomic
def reconciliation_action(user, rec, action, note=""):
    """Prepared by an accountant (submit), reviewed by the Treasurer – never the same person (approve / return)."""
    from finance.services import notify, users_with_cap

    from .models import BankReconciliation as BR

    rec = BR.objects.select_for_update().get(pk=rec.pk)
    if action == "submit":
        _need(user, "bankrec.prepare")
        if rec.status not in (BR.Status.DRAFT, BR.Status.RETURNED):
            raise ValidationError("This reconciliation has already been submitted.")
        rec.save()                                               # refresh the cash book balance to the latest postings
        if rec.difference != 0:
            raise ValidationError(f"The reconciliation does not balance: unexplained difference of USD {rec.difference:,.2f}. "
                                  "Find and enter the missing reconciling items first.")
        if (rec.uncredited_deposits or rec.unpresented_payments or rec.bank_charges or rec.bank_interest or rec.other_items) and not rec.explanation.strip():
            raise ValidationError("Explain the reconciling items (dates and references) before submitting.")
        rec.status = BR.Status.SUBMITTED
        notify([u for u in users_with_cap("bankrec.approve") if u.pk != user.pk], f"Bank reconciliation to review: {rec.reference}",
               f"{rec.bank_account.name} at {rec.period_end:%d %b %Y}, prepared by {user.get_full_name()}.", f"/staff/finance/bank-reconciliations/{rec.pk}/")
    elif action in ("approve", "return"):
        _need(user, "bankrec.approve")
        if rec.status != BR.Status.SUBMITTED:
            raise ValidationError("Only a submitted reconciliation can be reviewed.")
        if rec.created_by_id == user.pk:
            raise PermissionDenied("The reconciliation must be reviewed by someone other than the person who prepared it.")
        if action == "return" and not note.strip():
            raise ValidationError("Say what needs correcting.")
        rec.status = BR.Status.APPROVED if action == "approve" else BR.Status.RETURNED
        rec.reviewed_by, rec.reviewed_at, rec.review_note = user, timezone.now(), note
        if rec.created_by_id:
            msg = (f"Approved by {user.get_full_name()}." + (f" Post the bank charges (USD {rec.bank_charges:,.2f}) and interest (USD {rec.bank_interest:,.2f}) "
                   "to the cash book." if rec.bank_charges or rec.bank_interest else "")) if action == "approve" else f"Returned: {note}"
            notify([rec.created_by], f"Bank reconciliation {rec.reference} {'approved' if action == 'approve' else 'returned'}", msg,
                   f"/staff/finance/bank-reconciliations/{rec.pk}/")
    else:
        raise ValidationError("Unknown action.")
    BR.objects.filter(pk=rec.pk).update(status=rec.status, reviewed_by=rec.reviewed_by, reviewed_at=rec.reviewed_at, review_note=rec.review_note,
                                        updated_at=timezone.now())
    rec.refresh_from_db()
    _record(rec, "Bank reconciliation", action.upper(), user, note)
    return rec


@transaction.atomic
def valuation_action(user, v, action, objection="", note=""):
    """Approve a valuation (sets the property's value and monthly rates, and tells the owner) or record an owner's objection."""
    from core.messaging import notify_client
    from finance.models import Property

    from .models import ValuationEntry as VE

    v = VE.objects.select_for_update().select_related("property__account").get(pk=v.pk)
    if action == "object":
        _need(user, "valuation.manage", "valuation.approve")
        if v.status == VE.Status.APPROVED:
            raise ValidationError("The valuation is already approved. Record the objection against next year's roll.")
        if not objection.strip():
            raise ValidationError("Enter the owner's objection.")
        v.status, v.objection = VE.Status.OBJECTION, objection.strip()
    elif action == "approve":
        _need(user, "valuation.approve")
        if v.status == VE.Status.APPROVED:
            raise ValidationError("Already approved.")
        if v.created_by_id == user.pk and not user.is_ceo:
            raise PermissionDenied("The valuation must be approved by someone other than the officer who entered it.")
        prop = Property.objects.select_for_update().get(pk=v.property_id)
        v.previous_rates = prop.monthly_rates
        prop.valuation, prop.monthly_rates = v.total_value, v.monthly_rates
        prop.save(update_fields=["valuation", "monthly_rates", "updated_at"])
        v.status, v.approved_by, v.approved_at = VE.Status.APPROVED, user, timezone.now()
        v.effective_from = v.effective_from or timezone.localdate()
        acc = prop.account
        if acc.phone or acc.portal_users.exists():
            notify_client(users=list(acc.portal_users.all()), phone=acc.phone, sent_by=user, campaign="Valuation roll",
                          account_number=acc.account_number, subject=f"Valuation {v.roll_year} – stand {prop.stand_number}, {prop.location}",
                          body=f"Stand {prop.stand_number}, {prop.location} is valued at USD {v.total_value:,.2f} for {v.roll_year}. Rates from "
                               f"{v.effective_from:%d %b %Y}: USD {v.monthly_rates:,.2f} a month (was USD {v.previous_rates:,.2f}). "
                               "You may object in writing to the Treasurer within 30 days.")
    else:
        raise ValidationError("Unknown action.")
    VE.objects.filter(pk=v.pk).update(status=v.status, objection=v.objection, approved_by=v.approved_by, approved_at=v.approved_at,
                                      effective_from=v.effective_from, previous_rates=v.previous_rates, updated_at=timezone.now())
    v.refresh_from_db()
    _record(v, "Valuation roll", action.upper(), user, note or objection)
    return v


@transaction.atomic
def livestock_permit_action(user, permit, action, note=""):
    from .models import LivestockPermit as LP

    _need(user, "livestock.manage", "permits.monitor")
    permit = LP.objects.select_for_update().get(pk=permit.pk)
    if permit.status != LP.Status.ISSUED:
        raise ValidationError("This permit is already closed.")
    if action == "complete":
        permit.status = LP.Status.USED
    elif action == "cancel":
        _need(user, "livestock.manage")
        if permit.bill_id and permit.bill.amount_paid > 0:
            raise ValidationError("The levy has been paid. Ask Finance to refund or credit it before cancelling.")
        permit.status = LP.Status.CANCELLED
    else:
        raise ValidationError("Unknown action.")
    permit.save()
    _record(permit, "Livestock movement permit", action.upper(), user, note)
    return permit
