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
    notify([u for u in User.objects.filter(is_active=True) if u.has_cap("plans.review")], f"Building plan submitted: {plan.reference}",
           f"{plan.applicant_name}, stand {plan.stand_number} {plan.location}", f"/staff/technical/plans/{plan.pk}/")
    return plan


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


def settle_stand_fees(account):
    """After a payment: a paid waiting-list fee submits the application (waiting list); once at least half the stand price
    (STAND_ISSUE_SHARE) is paid the stand number is issued and the stand is put on the applicant's account."""
    for st in StandApplication.objects.alive().filter(account=account, status=StandApplication.Status.FEE_DUE, fee_bill__status="PAID"):
        _join_waiting_list(st)
    for st in StandApplication.objects.alive().filter(account=account, status=StandApplication.Status.APPROVED, deposit_bill__isnull=False
                                                      ).select_related("deposit_bill"):
        if st.deposit_bill.status == "PAID" or stand_amount_to_issue(st) <= 0:
            _issue_stand(st)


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


def stand_action(user, st, action, *, stand="", note="", deposit=None, price=None, percent=None, pay_days=None):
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
            raise ValidationError("The percentage to pay before the stand is issued must be between 1 and 100.")
        days = int(pay_days) if pay_days not in (None, "") else int(getattr(settings, "STAND_PAY_DAYS", 30))
        free = AvailableStand.objects.alive().filter(status=AvailableStand.Status.AVAILABLE)
        av = None
        if stand:
            av = free.filter(stand_number__iexact=stand.strip()).filter(**({"area": st.area} if st.area_id else {})).first()
            if av is None and st.area_id:
                raise ValidationError(f"Stand {stand} is not available in {st.area.name}.")
        elif st.area_id:
            av = free.filter(area=st.area, stand_type=st.stand_type).first()
            if av is None:
                raise ValidationError(f"No stands left in {st.area.name}.")
        else:
            raise ValidationError("Enter the stand number.")
        number = av.stand_number if av else stand.strip()
        amount = Decimal(str(price)) if price not in (None, "") else (av.price if av else Decimal(0))
        if amount <= 0:
            raise ValidationError("Enter the stand price – the stand is issued once the applicant has paid for it.")
        st.allocated_stand = number
        if av:
            av.status, av.application = AvailableStand.Status.RESERVED, st
            av.save()
            if not st.area_id:  # an applicant who named no business centre is given the centre of the stand approved
                st.area = av.area
        st.issue_percent, st.approved_by, st.approved_at = pct, user, timezone.now()
        st.pay_by = timezone.localdate() + timezone.timedelta(days=days)
        st.letter_number = st.letter_number or SequenceCounter.next("SAL", 5)
        from finance.models import Bill, RevenueHead

        acc = _applicant_account(st, user)
        st.deposit_bill = Bill.objects.create(account=acc, revenue_head=RevenueHead.objects.get(code="STAND"), amount=amount, created_by=user,
                                              description=f"Purchase of stand {number} – {st.area.name if st.area_id else st.preferred_location} ({st.reference})",
                                              due_date=st.pay_by)
        acc.recalculate()
        st.status = StandApplication.Status.APPROVED
        st.save()
        need = stand_amount_required(st)
        notify_client(users=[st.applicant] if st.applicant_id else [], phone="" if st.applicant_id else st.phone, sent_by=user,
                      campaign="Stand allocation", subject=f"Stand application {st.reference} approved – letter {st.letter_number}",
                      body=f"{st.get_stand_type_display()} stand {number}, {st.area.name if st.area_id else st.preferred_location}"
                           f"{f', {av.size_sqm:,.0f} m²' if av and av.size_sqm else ''}. Price USD {amount:,.2f}. "
                           f"Pay at least USD {need:,.2f} ({pct}%) by {st.pay_by:%d %B %Y} to be issued the stand "
                           f"(account {acc.account_number}).", link="/portal/stands/")
    elif action == "reject":
        if st.status in (StandApplication.Status.ALLOCATED, StandApplication.Status.REJECTED, StandApplication.Status.WITHDRAWN):
            raise ValidationError("This application is already closed.")
        st.status = StandApplication.Status.REJECTED
        AvailableStand.objects.filter(application=st, status=AvailableStand.Status.RESERVED).update(status=AvailableStand.Status.AVAILABLE,
                                                                                                    application=None)
        notify_client(users=[st.applicant] if st.applicant_id else [], phone="" if st.applicant_id else st.phone, sent_by=user,
                      subject=f"Stand application {st.reference} not approved", body=note or "Growth Points office.", link="/portal/stands/")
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


def _issue_stand(st, user=None):
    """The stand is paid for (or allocated at the office): issue the stand number and put the stand on the applicant's account."""
    from core.messaging import notify_client
    from finance.models import Property

    st.status, st.allocated_by, st.allocated_at = StandApplication.Status.ALLOCATED, user or st.allocated_by, timezone.now()
    st.save()
    av = AvailableStand.objects.filter(application=st).first()
    if av:
        av.status = AvailableStand.Status.SOLD
        av.save()
    prop = None
    if st.account_id:
        prop = Property.objects.alive().filter(account=st.account, stand_number=st.allocated_stand).first()
        if prop is None:
            use = {"RES": "RES", "COM": "COM", "IND": "IND", "INST": "INST"}.get(st.stand_type, "RES")
            prop = Property.objects.create(account=st.account, stand_number=st.allocated_stand, area=st.area,
                                           location=(st.area.name if st.area_id else st.preferred_location),
                                           ward=st.ward, land_use=use, size_sqm=av.size_sqm if av else None, created_by=user or st.created_by)
    balance = Decimal(0)
    if st.deposit_bill_id:
        bill = st.deposit_bill
        bill.refresh_from_db()
        balance = bill.outstanding
        if prop is not None and bill.property_id is None:
            type(bill).objects.filter(pk=bill.pk).update(property=prop, updated_at=timezone.now())   # the balance shows on the new stand
    owe = f" Balance USD {balance:,.2f}." if balance > 0 else ""
    notify_client(users=[st.applicant] if st.applicant_id else [], phone=st.phone, sent_by=user, campaign="Stand allocation",
                  subject=f"Stand {st.allocated_stand} allocated",
                  body=f"Stand {st.allocated_stand}, {st.area or st.preferred_location}. Application {st.reference}.{owe}")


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
