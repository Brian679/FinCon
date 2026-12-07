"""Finance business rules and workflows.

Views, the REST API and the mobile sync engine all call these functions so
the rules (permissions, segregation of duties, audit trail, notifications)
are enforced identically everywhere.
"""
from calendar import monthrange
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from core import audit, sla
from core.models import AuditLog, Notification, SequenceCounter

ZERO_D = Decimal("0.00")

from .models import (  # noqa: E402
    ApprovalRecord,
    BankAccount,
    Bill,
    CashUp,
    ClientAccount,
    Licence,
    OnlinePayment,
    PaymentVoucher,
    Property,
    PurchaseOrder,
    Receipt,
    Requisition,
    RevenueHead,
    q2,
)

User = get_user_model()


def _require(user, *caps):
    if not (user and user.is_authenticated and user.has_cap(*caps)):
        audit.log(AuditLog.Action.ACCESS_DENIED, message=f"Needs {', '.join(caps)}", user=user)
        raise PermissionDenied(f"You need one of these permissions: {', '.join(caps)}")


def _record(obj, stage, decision, user, comment=""):
    ApprovalRecord.objects.create(
        content_type=ContentType.objects.get_for_model(obj), object_id=str(obj.pk),
        stage=stage, decision=decision, user=user, comment=comment,
    )
    d = decision.upper()
    action = (AuditLog.Action.REJECT if d.startswith("REJECT") else AuditLog.Action.APPROVE if d in ("APPROVED", "VERIFIED")
              else AuditLog.Action.PAYMENT if d == "PAID" else AuditLog.Action.UPDATE)
    label = {"PREPARED": "prepared", "APPROVED": "approved", "REJECTED": "rejected", "REQUESTED": "requested", "VERIFIED": "verified",
             "QUERIED": "queried", "PAID": "paid"}.get(d, decision.lower())
    audit.log(action, obj, user=user, message=f"{stage}: {label}. {comment}".strip())


def notify(users, title, body="", link=""):
    for u in {u for u in users if u is not None}:
        Notification.objects.create(recipient=u, title=title, body=body, link=link)


def users_with_cap(cap, department=None):
    qs = User.objects.filter(is_active=True, user_type=User.UserType.STAFF)
    if department:
        qs = qs.filter(department=department)
    return [u for u in qs if u.has_cap(cap)]


def default_bank_account(currency):
    """The council's main account for a currency: income is credited and salaries are paid from it unless another is chosen."""
    acc = BankAccount.objects.alive().filter(currency=currency, is_active=True).order_by("opening_date", "name").first()
    if acc is None:
        raise ValidationError(f"No active {currency} bank account is set up.")
    return acc


# --------------------------------------------------------------------- revenue
@transaction.atomic
def issue_receipt(user, *, revenue_head, amount, payer_name="", account=None, bill=None, currency="USD",
                  method=Receipt.Method.CASH, reference="", bank_account=None, description="",
                  channel=Receipt.Channel.COUNTER, offline_created_at=None, device_id="", receipt_id=None):
    if channel in (Receipt.Channel.COUNTER, Receipt.Channel.FIELD):
        _require(user, "receipt.create")
    amount = q2(amount)
    if amount <= 0:
        raise ValidationError("Amount must be greater than zero.")
    if bill is not None:
        account = account or bill.account
        if bill.account_id != account.pk:
            raise ValidationError("The bill does not belong to this account.")
        if revenue_head is None or revenue_head.pk != bill.revenue_head_id:
            # Income is always booked to the head of the bill being paid, so reports by revenue head stay correct.
            revenue_head = bill.revenue_head
        if bill.status == Bill.Status.CANCELLED:
            raise ValidationError("This bill has been cancelled.")
    if account is not None and account.status == ClientAccount.Status.CLOSED:
        raise ValidationError("This account is closed.")
    if bill is None and account is not None and revenue_head is not None:
        # No bill chosen: the payment settles the oldest open bill of this revenue head (levy pays the levy, rent pays the rent),
        # so income is never booked to one head while clearing a bill of another.
        bill = (account.bills.alive().filter(revenue_head=revenue_head, status__in=[Bill.Status.UNPAID, Bill.Status.PART_PAID])
                .order_by("due_date", "created_at").first())
    if method != Receipt.Method.CASH and not reference and channel == Receipt.Channel.COUNTER:
        raise ValidationError("A transaction reference is required for non-cash payments.")
    kwargs = {}
    if receipt_id:
        kwargs["id"] = receipt_id
    if bank_account is None:
        bank_account = default_bank_account(currency)
    elif bank_account.currency != currency:
        raise ValidationError("The bank account currency does not match the receipt currency.")
    receipt = Receipt(
        account=account, bill=bill, payer_name=payer_name or (account.name if account else ""),
        revenue_head=revenue_head, description=description or revenue_head.name, currency=currency,
        amount=amount, method=method, reference=reference, bank_account=bank_account, channel=channel,
        received_by=user if user and user.is_authenticated and user.is_staff_member else None,
        offline_created_at=offline_created_at, device_id=device_id, created_by=user, **kwargs,
    )
    if not receipt.payer_name:
        raise ValidationError("Payer name is required for walk-in receipts.")
    receipt.full_clean(exclude=["number", "exchange_rate", "base_amount"])
    receipt.save()
    audit.log(AuditLog.Action.PAYMENT, receipt, user=user,
              message=f"Receipt {receipt.number}: {currency} {amount} via {receipt.get_method_display()} ({receipt.get_channel_display()})")
    if account is not None:
        account.recalculate()
        _maybe_issue_licences(account)
        settle_paid_items(account)
        notify_payment(receipt)
    return receipt


def client_people(account, *extra):
    """Everyone who follows this account on the client app / portal."""
    people = list(account.portal_users.filter(is_active=True)) if account is not None else []
    return [u for u in {*people, *extra} if u is not None]


def notify_payment(receipt, extra_users=()):
    """Tell the shop / stand owner on their phone (app notification + SMS) that the council
    received their payment and what is still owing - wherever the payment was taken."""
    from core.messaging import notify_client

    account = receipt.account
    if account is None:
        return 0
    account.refresh_from_db(fields=["balance"])
    prop = receipt.bill.property if receipt.bill_id and receipt.bill.property_id else None
    what = (f" for farm {prop.stand_number}" if prop.hectares else f" for stand {prop.stand_number}") + (f" ({prop.business_name})" if prop and prop.business_name else "") if prop else ""
    where = {Receipt.Channel.COUNTER: "at the council offices", Receipt.Channel.FIELD: "by a council revenue collector"}.get(receipt.channel, "online")
    left = "Account balance: USD 0.00." if account.balance <= 0 else f"Account balance: USD {account.balance:,.2f}."
    body = (f"Receipt {receipt.number}: {receipt.currency} {receipt.amount:,.2f}{what} paid {where} on "
            f"{timezone.localtime(receipt.created_at).strftime('%d %b %Y %H:%M')}. {left}")
    issued = [lic for lic in account.licences.alive().filter(status=Licence.Status.ISSUED, issue_date=timezone.localdate())]
    if issued:
        body += " Licence issued: " + ", ".join(f"{lic.number} ({lic.business_name})" for lic in issued) + "."
    sms_to = account.phone if receipt.channel in (Receipt.Channel.COUNTER, Receipt.Channel.FIELD) else ""
    return notify_client(users=client_people(account, *extra_users), phone=sms_to, subject=f"Payment received – {account.account_number}",
                         body=body, account_number=account.account_number, sent_by=receipt.received_by, campaign="Payment confirmation",
                         link=f"/portal/receipts/{receipt.pk}/")


@transaction.atomic
def request_void(user, receipt, reason):
    _require(user, "receipt.void_request", "receipt.void_approve")
    if receipt.status != Receipt.Status.VALID:
        raise ValidationError("Only valid receipts can be voided.")
    if not reason:
        raise ValidationError("A reason is required.")
    receipt.status = Receipt.Status.VOID_REQUESTED
    receipt.void_reason = reason
    receipt.void_requested_by = user
    receipt.save()
    _record(receipt, "Void request", "REQUESTED", user, reason)
    notify(users_with_cap("receipt.void_approve", "FINANCE"), f"Void requested: {receipt.number}", reason)
    return receipt


@transaction.atomic
def decide_void(user, receipt, approve: bool, comment=""):
    _require(user, "receipt.void_approve")
    if receipt.status != Receipt.Status.VOID_REQUESTED:
        raise ValidationError("There is no pending void request on this receipt.")
    if receipt.void_requested_by_id == user.pk or receipt.received_by_id == user.pk:
        raise PermissionDenied("Segregation of duties: you cannot approve a void on a receipt you issued or requested.")
    if approve:
        receipt.status = Receipt.Status.VOIDED
        receipt.voided_by = user
        receipt.voided_at = timezone.now()
        audit.log(AuditLog.Action.VOID, receipt, user=user, message=f"Receipt voided: {receipt.void_reason}. {comment}")
    else:
        receipt.status = Receipt.Status.VALID
    receipt.save()
    _record(receipt, "Void approval", "APPROVED" if approve else "REJECTED", user, comment)
    if receipt.account:
        receipt.account.recalculate()
        if approve:
            _withdraw_unpaid_licences(receipt.account, user, receipt)
            settle_paid_items(receipt.account)
    notify([receipt.void_requested_by], f"Void {'approved' if approve else 'rejected'}: {receipt.number}", comment)
    return receipt


@transaction.atomic
def create_bill(user, *, account, revenue_head, amount, description="", due_date=None, period="", property=None):
    _require(user, "billing.run", "licence.manage")
    bill = Bill.objects.create(
        account=account, revenue_head=revenue_head, amount=q2(amount), property=property, period=period,
        description=description or revenue_head.name, due_date=due_date or timezone.localdate() + timezone.timedelta(days=30),
        created_by=user,
    )
    account.recalculate()
    return bill


@transaction.atomic
def cancel_bill(user, bill, reason):
    _require(user, "billing.run")
    if bill.amount_paid > 0:
        raise ValidationError("A bill with payments allocated cannot be cancelled. Void the receipts or raise a credit.")
    bill.status = Bill.Status.CANCELLED
    bill.cancel_reason = reason
    bill.save()
    audit.log(AuditLog.Action.VOID, bill, user=user, message=f"Bill cancelled: {reason}")
    bill.account.recalculate()
    return bill


def run_rates_billing(user, year: int, month: int, revenue_head=None):
    """Billing run for the month's half-year (kept for the billing screens / jobs): see run_property_billing."""
    return run_property_billing(user, year, 1 if month <= 6 else 2)


HALVES = {1: ("H1", "Jan–Jun", 1), 2: ("H2", "Jul–Dec", 7)}


@transaction.atomic
def run_property_billing(user, year: int, half: int = 1):
    """The council's billing schedule. Idempotent – run it as often as you like.

    * Residential stands: one **annual levy** a year (the stand's rate × 12), due 31 March.
    * Farms: the annual **farm levy** per hectare (see run_levy_billing), due 31 March.
    * Commercial, industrial and institutional stands: **rates every six months** – January–June and July–December
      (the stand's rate × 6), due at the end of the half's first month.
    Any unpaid balance on the same stand is **brought forward** and printed on the new bill."""
    _require(user, "billing.run")
    created = skipped = 0
    no_rates = []
    res_head = RevenueHead.objects.get(code="RES-LEVY")
    rates_head = RevenueHead.objects.get(code="RATES")
    tag, label, first_month = HALVES[half]
    props = Property.objects.alive().filter(is_active=True, account__status=ClientAccount.Status.ACTIVE).select_related("account")
    for prop in props:
        farm = prop.land_use == Property.LandUse.AGRICULTURAL or (prop.hectares or 0) > 0
        if farm:
            continue                                              # farm levy below
        if prop.land_use == Property.LandUse.RESIDENTIAL:
            head, period = res_head, f"{year:04d}"
            amount = q2(prop.monthly_rates * 12) if prop.monthly_rates else res_head.default_amount
            what, due = f"Residential levy {year} – {prop}", date(year, 3, 31)
        else:
            head, period = rates_head, f"{year:04d}-{tag}"
            amount = q2(prop.monthly_rates * 6)
            what, due = f"Rates {label} {year} – {prop}", date(year, first_month, monthrange(year, first_month)[1])
        if not amount or amount <= 0:
            no_rates.append(prop)                                 # a commercial stand with no rates set is never billed – report it
            continue
        if Bill.objects.alive().filter(property=prop, revenue_head=head, period=period).exclude(status=Bill.Status.CANCELLED).exists():
            skipped += 1
            continue
        forward = q2(sum((b.outstanding for b in Bill.objects.alive().filter(property=prop, account=prop.account,
                                                                              status__in=[Bill.Status.UNPAID, Bill.Status.PART_PAID])), Decimal(0)))
        Bill.objects.create(account=prop.account, property=prop, revenue_head=head, period=period, amount=amount, description=what,
                            due_date=max(due, timezone.localdate()), brought_forward=forward, created_by=user)
        prop.account.recalculate()
        created += 1
    farm_head = RevenueHead.objects.filter(code="FARM-LEVY").first()
    if farm_head:
        c2, s2 = run_levy_billing(user, farm_head, year)
        created, skipped = created + c2, skipped + s2
    audit.log(AuditLog.Action.OTHER, user=user, model_label="finance.Bill",
              message=f"Billing run {year} {label}: {created} bills raised, {skipped} already billed"
                      + (f", {len(no_rates)} stand(s) not billed – no rates set" if no_rates else ""))
    if no_rates:
        listed = "; ".join(f"{p} ({p.account.account_number})" for p in no_rates[:15]) + (" …" if len(no_rates) > 15 else "")
        notify([user], f"{len(no_rates)} stand(s) not billed – no rates set",
               f"Set the monthly rates (or the type of business) on these stands and run the billing again: {listed}", "/staff/finance/areas/")
    run_licence_renewals(user, year, half)
    return created, skipped


def _old_monthly_rates_billing(user, year: int, month: int, revenue_head=None):
    """Former monthly rates run (no longer used)."""
    _require(user, "billing.run")
    revenue_head = revenue_head or RevenueHead.objects.get(code="RATES")
    period = f"{year:04d}-{month:02d}"
    due = date(year, month, monthrange(year, month)[1])
    created = skipped = 0
    for prop in Property.objects.alive().filter(is_active=True, monthly_rates__gt=0, account__status=ClientAccount.Status.ACTIVE).select_related("account"):
        exists = Bill.objects.alive().filter(account=prop.account, property=prop, revenue_head=revenue_head, period=period).exclude(
            status=Bill.Status.CANCELLED).exists()
        if exists:
            skipped += 1
            continue
        Bill.objects.create(account=prop.account, property=prop, revenue_head=revenue_head, period=period,
                            amount=prop.monthly_rates, description=f"Rates {period} - {prop}", due_date=due, created_by=user)
        prop.account.recalculate()
        created += 1
    audit.log(AuditLog.Action.OTHER, user=user, model_label="finance.Bill",
              message=f"Rates billing run for {period}: {created} bills raised, {skipped} already billed")
    return created, skipped


@transaction.atomic
def submit_cashup(user, *, currency, declared_cash, notes="", cashier=None):
    """The cashier declares the cash in hand. ``cashier``: Finance records the cash-up for contracted personnel whose access
    has ended (they can no longer log in); someone else must still verify it."""
    if cashier is not None and cashier != user:
        _require(user, "cashup.verify")
        contract = getattr(cashier, "contract", None) if cashier.role == "CONTRACTOR" else None
        if contract is None or contract.is_current:
            raise PermissionDenied("Only the cash-up of contracted personnel whose access has ended can be recorded for them.")
        notes = f"Recorded by {user.get_full_name()} after access ended. {notes}".strip()
    else:
        cashier = user
        _require(user, "cashup.submit", "receipt.create")
    receipts = Receipt.objects.alive().filter(received_by=cashier, cashup__isnull=True, currency=currency, status__in=Receipt.COUNTABLE)
    expected_cash = q2(sum((r.amount for r in receipts if r.method == Receipt.Method.CASH), Decimal(0)))
    expected_other = q2(sum((r.amount for r in receipts if r.method != Receipt.Method.CASH), Decimal(0)))
    if not receipts.exists():
        raise ValidationError(f"There are no {currency} receipts waiting to be cashed up.")
    cashup = CashUp.objects.create(cashier=cashier, currency=currency, declared_cash=q2(declared_cash), expected_cash=expected_cash,
                                   expected_other=expected_other, variance=q2(declared_cash) - expected_cash, notes=notes, created_by=user)
    receipts.update(cashup=cashup, updated_at=timezone.now())
    if cashup.variance != 0:
        notify(users_with_cap("cashup.verify", "FINANCE"), f"Cash-up variance {currency} {cashup.variance}",
               f"{cashier} declared {declared_cash}, expected {expected_cash}")
    return cashup


@transaction.atomic
def verify_cashup(user, cashup, ok: bool, notes=""):
    _require(user, "cashup.verify")
    if cashup.cashier_id == user.pk or cashup.created_by_id == user.pk:
        raise PermissionDenied("You cannot verify a cash-up you submitted.")
    cashup.status = CashUp.Status.VERIFIED if ok else CashUp.Status.QUERIED
    cashup.verified_by = user
    cashup.verified_at = timezone.now()
    if notes:
        cashup.notes = (cashup.notes + "\n" + notes).strip()
    cashup.save()
    _record(cashup, "Cash-up verification", "VERIFIED" if ok else "QUERIED", user, notes)
    return cashup


# -------------------------------------------------------------------- licences
def licence_period(day=None):
    """Business licences run for six months: January–June or July–December, renewed every half-year."""
    day = day or timezone.localdate()
    return (date(day.year, 1, 1), date(day.year, 6, 30)) if day.month <= 6 else (date(day.year, 7, 1), date(day.year, 12, 31))


def run_licence_renewals(user, year: int, half: int):
    """Start of each half-year: every business whose licence ran out at the end of the last half gets its renewal licence and
    fee bill for the new half (idempotent). It is issued by itself as soon as the fee (and, for a shop, rent and levy) is paid."""
    start = date(year, 1, 1) if half == 1 else date(year, 7, 1)
    created = 0
    latest = {}
    for lic in Licence.objects.alive().filter(licence_type__in=AUTO_ISSUE_LICENCES, status__in=[Licence.Status.ISSUED, Licence.Status.EXPIRED],
                                              expiry_date__lt=start).select_related("account", "property").order_by("expiry_date"):
        latest[(lic.account_id, lic.property_id, lic.licence_type, lic.business_name)] = lic
    for lic in latest.values():
        if lic.account.status == ClientAccount.Status.CLOSED or (lic.property_id and not lic.property.is_active):
            continue
        newer = Licence.objects.alive().filter(account=lic.account, property=lic.property, licence_type=lic.licence_type,
                                               business_name=lic.business_name).exclude(pk=lic.pk).filter(
            models.Q(expiry_date__gte=start) | models.Q(status__in=[Licence.Status.APPLIED, Licence.Status.INSPECTION, Licence.Status.INSPECTED,
                                                                    Licence.Status.APPROVED]))
        if Licence.objects.alive().filter(renewal_of=lic).exists() or newer.exists():
            continue
        apply_licence(user, account=lic.account, licence_type=lic.licence_type, business_name=lic.business_name, premises=lic.premises,
                      business_activity=lic.business_activity, ward=lic.ward, renewal_of=lic, property=lic.property)
        created += 1
    return created


RENEW_WINDOW_DAYS = 45


def licence_can_renew(lic):
    """A licence can be renewed online when it has run out, or runs out within RENEW_WINDOW_DAYS, and no renewal is
    already under way."""
    if lic.is_deleted or lic.status not in (Licence.Status.ISSUED, Licence.Status.EXPIRED):
        return False
    if lic.status == Licence.Status.ISSUED and lic.expiry_date and lic.expiry_date > timezone.localdate() + timezone.timedelta(days=RENEW_WINDOW_DAYS):
        return False
    return not Licence.objects.alive().filter(renewal_of=lic).exclude(status=Licence.Status.REJECTED).exists()


@transaction.atomic
def renew_licence(user, lic, licence_id=None):
    """The holder (or licensing staff) renews a licence: a new licence for the next period, billed at once and issued
    by itself when the fee (and, for a shop, its lease and levy) is paid."""
    if user.is_client and not user.client_accounts.filter(pk=lic.account_id).exists():
        raise PermissionDenied("This licence is not on your account.")
    if not licence_can_renew(lic):
        if lic.status == Licence.Status.ISSUED and lic.expiry_date and lic.expiry_date > timezone.localdate():
            raise ValidationError(f"This licence is valid until {lic.expiry_date:%d %b %Y}. You can renew it from "
                                  f"{lic.expiry_date - timezone.timedelta(days=RENEW_WINDOW_DAYS):%d %b %Y}.")
        raise ValidationError("A renewal for this licence has already been started – see your licences.")
    return apply_licence(user, account=lic.account, licence_type=lic.licence_type, business_name=lic.business_name, premises=lic.premises,
                         business_activity=lic.business_activity, ward=lic.ward, renewal_of=lic, property=lic.property, licence_id=licence_id)


@transaction.atomic
def apply_licence(user, *, account, licence_type, business_name, premises, business_activity="", ward=None, renewal_of=None, licence_id=None,
                  property=None):
    if user.is_client:
        if not user.client_accounts.filter(pk=account.pk).exists():
            raise PermissionDenied("This account is not linked to your profile.")
    else:
        _require(user, "licence.manage")
    head = RevenueHead.objects.filter(code=f"LIC-{licence_type}").first() or RevenueHead.objects.filter(category=RevenueHead.Category.LICENCE).first()
    if property is None and licence_type == Licence.LicenceType.SHOP:
        # a shop licence belongs to the shop's stand: link it when the account has exactly one business stand
        stands = account.properties.alive().exclude(business_name="")
        property = stands.first() if stands.count() == 1 else None
    automatic = licence_type in AUTO_ISSUE_LICENCES
    needs_inspection = not automatic and licence_type in (Licence.LicenceType.HEALTH, Licence.LicenceType.LIQUOR)
    kwargs = {"id": licence_id} if licence_id else {}
    lic = Licence.objects.create(
        licence_type=licence_type, account=account, business_name=business_name, premises=premises,
        business_activity=business_activity, ward=ward or account.ward, applicant=user, revenue_head=head, property=property,
        fee=(property.business_type.licence_fee if property is not None and property.business_type_id and property.business_type.licence_fee
             and licence_type in (Licence.LicenceType.SHOP, Licence.LicenceType.BUSINESS) else head.default_amount if head else 0),
        renewal_of=renewal_of, created_by=user,
        status=Licence.Status.APPROVED if automatic else Licence.Status.INSPECTION if needs_inspection else Licence.Status.APPLIED,
        due_at=sla.due_from_standard("process-applications"), **kwargs,
    )
    if automatic:
        # No approvals: the fee is billed straight away and the licence is issued by itself once everything is paid.
        if lic.fee and lic.fee > 0:
            lic.bill = Bill.objects.create(account=account, property=property, revenue_head=head, amount=lic.fee,
                                           description=f"{lic.get_licence_type_display()} {lic.number} - {lic.business_name}",
                                           due_date=timezone.localdate() + timezone.timedelta(days=30), created_by=user)
            lic.save(update_fields=["bill", "updated_at"])
        audit.log(AuditLog.Action.CREATE, lic, user=user, message="Licence fee billed – issued automatically when fully paid")
        account.recalculate()
        _maybe_issue_licences(account)
        lic.refresh_from_db()
        if lic.status == Licence.Status.APPROVED:
            notify(client_people(account, user if user.is_client else None), f"Licence {lic.number} billed", licence_dues_message(lic))
    elif needs_inspection:
        notify(users_with_cap("licence.inspect"), f"Inspection required: {lic.business_name}", lic.premises)
    else:
        notify(users_with_cap("licence.approve", "FINANCE"), f"Licence application: {lic.business_name}")
    return lic


# Licences issued automatically as soon as everything is paid – no inspection or Treasurer approval.
# Health certificates and liquor recommendations still need an inspection / council decision.
AUTO_ISSUE_LICENCES = (Licence.LicenceType.SHOP, Licence.LicenceType.HAWKER, Licence.LicenceType.BUSINESS,
                       Licence.LicenceType.TRANSPORT, Licence.LicenceType.ADVERT)


def licence_bills(lic):
    """The unpaid bills that hold this licence up: the licence fee and, for a shop, its lease (rent) and levy bills.
    Paying all of them issues the licence."""
    bills = []
    if lic.bill_id and not lic.bill.is_deleted and lic.bill.status not in (Bill.Status.PAID, Bill.Status.CANCELLED) and lic.bill.outstanding > 0:
        bills.append(lic.bill)
    if lic.licence_type == Licence.LicenceType.SHOP:
        dues = Bill.objects.alive().filter(status__in=[Bill.Status.UNPAID, Bill.Status.PART_PAID],
                                           revenue_head__category__in=[RevenueHead.Category.RENT, RevenueHead.Category.LEVY])
        # the shop's own lease and levy (a house or farm levy on the same account does not hold up a shop licence)
        dues = dues.filter(property=lic.property) if lic.property_id else dues.filter(account=lic.account).exclude(
            property__land_use__in=[Property.LandUse.RESIDENTIAL, Property.LandUse.AGRICULTURAL])
        bills += [b for b in dues.select_related("revenue_head").order_by("due_date", "created_at") if b.outstanding > 0 and b not in bills]
    return bills


def licence_outstanding(lic):
    """What must still be paid before this licence is issued: [(label, amount)].

    The licence fee always; for a shop also every unpaid lease (rent) and levy bill on the shop."""
    out = []
    if lic.bill_id and lic.bill.status not in (Bill.Status.PAID, Bill.Status.CANCELLED):
        out.append(("Licence fee", lic.bill.outstanding))
    if lic.licence_type == Licence.LicenceType.SHOP:
        dues = [b for b in licence_bills(lic) if b.pk != lic.bill_id]
        for cat, label in ((RevenueHead.Category.RENT, "Lease / rent"), (RevenueHead.Category.LEVY, "Levy")):
            amt = sum((b.outstanding for b in dues if b.revenue_head.category == cat), Decimal(0))
            if amt > 0:
                out.append((label, q2(amt)))
    return out


def licence_dues_message(lic):
    owing = licence_outstanding(lic)
    if not owing:
        return "Fully paid."
    parts = ", ".join(f"{label} USD {amt:,.2f}" for label, amt in owing)
    return f"{lic.business_name}. Outstanding: {parts}."


@transaction.atomic
def inspect_licence(user, lic, passed: bool, notes):
    _require(user, "licence.inspect")
    if lic.status != Licence.Status.INSPECTION:
        raise ValidationError("This application is not awaiting inspection.")
    lic.status = Licence.Status.INSPECTED if passed else Licence.Status.FAILED
    lic.inspected_by = user
    lic.inspection_notes = notes
    lic.save()
    _record(lic, "Inspection", "PASSED" if passed else "FAILED", user, notes)
    notify([lic.applicant], f"Inspection {'passed' if passed else 'failed'}: {lic.business_name}", notes)
    if passed:
        notify(users_with_cap("licence.approve", "FINANCE"), f"Licence ready for approval: {lic.business_name}")
    return lic


@transaction.atomic
def decide_licence(user, lic, approve: bool, reason="", fee=None):
    _require(user, "licence.approve")
    if lic.status not in (Licence.Status.APPLIED, Licence.Status.INSPECTED):
        raise ValidationError("This application is not ready for a decision.")
    if not approve:
        lic.status = Licence.Status.REJECTED
        lic.rejection_reason = reason
        lic.save()
        _record(lic, "Licence decision", "REJECTED", user, reason)
        notify(client_people(lic.account, lic.applicant), f"Licence application rejected: {lic.business_name}", reason)
        return lic
    if fee is not None:
        lic.fee = q2(fee)
    lic.approved_by = user
    lic.status = Licence.Status.APPROVED
    if lic.fee and lic.fee > 0:
        lic.bill = Bill.objects.create(account=lic.account, property=lic.property, revenue_head=lic.revenue_head, amount=lic.fee,
                                       description=f"{lic.get_licence_type_display()} {lic.number} - {lic.business_name}",
                                       due_date=timezone.localdate() + timezone.timedelta(days=30), created_by=user)
    lic.save()
    _record(lic, "Licence decision", "APPROVED", user, reason)
    lic.account.recalculate()
    _maybe_issue_licences(lic.account)
    lic.refresh_from_db()
    if lic.status == Licence.Status.APPROVED:
        notify(client_people(lic.account, lic.applicant), f"Licence {lic.number} approved",
               f"{lic.business_name}. Fee USD {lic.fee:,.2f}, bill {lic.bill.number if lic.bill else ''}.")
    return lic


def _maybe_issue_licences(account):
    """Issue approved licences as soon as everything is paid: the fee, and for a shop its lease and levy too."""
    lics = Licence.objects.alive().filter(status=Licence.Status.APPROVED).filter(
        models.Q(account=account) | models.Q(property__account=account) | models.Q(property__bills__account=account)).distinct()
    for lic in lics.select_related("bill", "property"):
        account = lic.account
        Licence.objects.filter(pk=lic.pk).update(updated_at=timezone.now())   # apps re-sync "still to pay"
        if not licence_outstanding(lic):
            today = timezone.localdate()
            lic.status = Licence.Status.ISSUED
            lic.issue_date = today
            lic.expiry_date = licence_period(today)[1]
            lic.save()
            audit.log(AuditLog.Action.APPROVE, lic, message="Licence issued on payment of fee")
            notify(client_people(account, lic.applicant), f"Licence {lic.number} issued", f"{lic.business_name}. Valid until {lic.expiry_date:%d %b %Y}.")


def expire_licences():
    today = timezone.localdate()
    qs = Licence.objects.alive().filter(status=Licence.Status.ISSUED, expiry_date__lt=today)
    n = 0
    for lic in qs:
        lic.status = Licence.Status.EXPIRED
        lic.save()
        n += 1
    return n


# ------------------------------------------------------------------ procurement
def _hod_of(department):
    return [u for u in User.objects.filter(is_active=True, department=department) if u.is_head]


@transaction.atomic
def submit_requisition(user, req):
    if req.requested_by_id != user.pk:
        raise PermissionDenied("Only the requester can submit this requisition.")
    if req.status != Requisition.Status.DRAFT:
        raise ValidationError("Only draft requisitions can be submitted.")
    req.recalc_total()
    if req.total <= 0:
        raise ValidationError("Add at least one item before submitting.")
    if user.is_head:
        # A head of department's own requisition skips the HOD stage.
        _record(req, "Submission (HOD)", "SUBMITTED", user)
        req.status = Requisition.Status.SUBMITTED
        _requisition_to_next(req, Requisition.Status.HOD_APPROVED, user)
    else:
        req.status = Requisition.Status.SUBMITTED
        _record(req, "Submission", "SUBMITTED", user)
        notify(_hod_of(req.department), f"Requisition {req.number} awaiting your approval", req.purpose[:120])
    req.save()
    return req


def _requisition_people(req, status):
    if status == Requisition.Status.SUBMITTED:
        return [u for u in _hod_of(req.department) if u.pk != req.requested_by_id]
    cap = STAGES[status][0]
    return [u for u in users_with_cap(cap) if u.pk != req.requested_by_id]


def _requisition_to_next(req, status, actor):
    """Move to `status`, skipping stages nobody else can decide (the requester's own office, or the CEO's own requisition)."""
    approved = set(ApprovalRecord.for_object(req).filter(decision="APPROVED").values_list("user_id", flat=True))
    while status in STAGES:
        people = _requisition_people(req, status)
        if status == Requisition.Status.ADMIN_APPROVED and not req.needs_ceo:
            people = []
        if [p for p in people if p.pk not in approved]:
            break
        _record(req, STAGES[status][2], "SKIPPED", actor, "Not needed (own office / already approved).")
        status = STAGES[status][1]
    req.status = status
    req.save()
    if status in STAGES:
        notify(_requisition_people(req, status), f"Requisition {req.number} (USD {req.total}) awaits your approval – {STAGES[status][2]}",
               req.purpose[:120])
    return req


STAGES = {
    # current status: (capability, next status, stage label)
    # HOD -> Procurement -> Administration Officer -> CEO -> Accountant -> Treasurer
    Requisition.Status.SUBMITTED: ("requisition.hod_approve", Requisition.Status.HOD_APPROVED, "Head of Department's Office"),
    Requisition.Status.HOD_APPROVED: ("procurement.approve", Requisition.Status.PROCUREMENT_APPROVED, "Procurement Office"),
    Requisition.Status.PROCUREMENT_APPROVED: ("funds.admin_approve", Requisition.Status.ADMIN_APPROVED, "HR & Administration Office"),
    Requisition.Status.ADMIN_APPROVED: ("requisition.authorise", Requisition.Status.AUTHORISED, "CEO's Office"),
    Requisition.Status.AUTHORISED: ("requisition.finance_check", Requisition.Status.FINANCE_CHECKED, "Accounts Office – funds check"),
    Requisition.Status.FINANCE_CHECKED: ("requisition.approve", Requisition.Status.APPROVED, "Treasurer's Office"),
}
REQUISITION_ORDER = [Requisition.Status.SUBMITTED, Requisition.Status.HOD_APPROVED, Requisition.Status.PROCUREMENT_APPROVED,
                     Requisition.Status.ADMIN_APPROVED, Requisition.Status.AUTHORISED, Requisition.Status.FINANCE_CHECKED]


def requisition_next_action(user, req):
    stage = STAGES.get(req.status)
    if not stage:
        return None
    cap, _next, label = stage
    if not user.has_cap(cap):
        return None
    if req.status == Requisition.Status.SUBMITTED and not (user.department == req.department or user.is_ceo):
        return None
    return label


@transaction.atomic
def decide_requisition(user, req, approve: bool, comment=""):
    stage = STAGES.get(req.status)
    if not stage:
        raise ValidationError("This requisition is not awaiting a decision.")
    cap, next_status, label = stage
    _require(user, cap)
    if req.status == Requisition.Status.SUBMITTED and user.department != req.department and not user.is_ceo:
        raise PermissionDenied("Only the head of the requesting department can approve at this stage.")
    if req.requested_by_id == user.pk:
        raise PermissionDenied("Segregation of duties: you cannot approve your own requisition.")
    if ApprovalRecord.for_object(req).filter(user=user, decision="APPROVED").exists():
        raise PermissionDenied("Segregation of duties: you have already approved this requisition at another stage.")
    if not approve:
        req.status = Requisition.Status.REJECTED
        req.rejection_reason = comment
        req.save()
        _record(req, label, "REJECTED", user, comment)
        notify([req.requested_by], f"Requisition {req.number} rejected", comment)
        return req
    if req.status == Requisition.Status.AUTHORISED and req.budget_line_id:
        available = req.budget_line.available()
        if req.total > available:
            raise ValidationError(f"Insufficient budget on {req.budget_line.vote_code}: available USD {available}, requested USD {req.total}.")
    _record(req, label, "APPROVED", user, comment)
    _requisition_to_next(req, next_status, user)
    if req.is_ready_for_order:
        notify([req.requested_by] + users_with_cap("procurement.order"), f"Requisition {req.number} approved - ready for purchase order")
    return req


@transaction.atomic
def raise_purchase_order(user, req, supplier, amount=None, expected_delivery=None, notes=""):
    _require(user, "procurement.order")
    if not req.is_ready_for_order:
        raise ValidationError("The requisition has not been fully approved.")
    if supplier.status != supplier.Status.ACTIVE:
        raise ValidationError("The supplier is not active.")
    _check_quotations(req, supplier)
    amount = q2(amount or req.total)
    if amount > req.total:
        raise ValidationError("The order amount cannot exceed the approved requisition total.")
    po = PurchaseOrder.objects.create(requisition=req, supplier=supplier, amount=amount, expected_delivery=expected_delivery,
                                      notes=notes, created_by=user)
    req.status = Requisition.Status.ORDERED
    req.save()
    return po


def _check_quotations(req, supplier):
    """Purchases at or above the quotation threshold need three quotations and the order goes to the selected supplier."""
    from django.conf import settings as _s

    threshold = Decimal(str(getattr(_s, "QUOTATIONS_THRESHOLD", 1000)))
    quotes = req.quotations.filter(is_deleted=False)
    chosen = quotes.filter(selected=True).first()
    if req.total >= threshold:
        if quotes.count() < 3:
            raise ValidationError(f"Purchases of USD {threshold:,.0f} or more need three supplier quotations ({quotes.count()} recorded).")
        if chosen is None:
            raise ValidationError("Select the winning quotation (with the reason) before raising the purchase order.")
    if chosen is not None and chosen.supplier_id and chosen.supplier_id != supplier.pk:
        raise ValidationError(f"The order must go to the selected supplier ({chosen.supplier_name}).")


@transaction.atomic
def receive_goods(user, po, notes=""):
    _require(user, "procurement.order", "voucher.prepare")
    if po.status != PurchaseOrder.Status.ISSUED:
        raise ValidationError("Only issued orders can be received.")
    po.status = PurchaseOrder.Status.DELIVERED
    po.delivered_at = timezone.now()
    po.received_by = user
    if notes:
        po.notes = (po.notes + "\n" + notes).strip()
    po.save()
    _record(po, "Goods received", "RECEIVED", user, notes)
    return po


# --------------------------------------------------------------- expenditure
@transaction.atomic
def _clean_lines(lines):
    """[(description, quantity, unit, unit_price)] – every item named, counted and priced."""
    from .models import VoucherLine

    out = []
    for ln in lines or []:
        desc = str(ln.get("description") or "").strip()
        if not desc and not ln.get("quantity") and not ln.get("unit_price"):
            continue
        try:
            qty, price = Decimal(str(ln.get("quantity"))), Decimal(str(ln.get("unit_price")))
        except Exception:
            raise ValidationError(f"Enter the quantity and unit price for '{desc or 'the item'}'.")
        unit = ln.get("unit") or VoucherLine.Unit.EACH
        if not desc:
            raise ValidationError("Every line needs the item or service being paid for.")
        if qty <= 0 or price <= 0:
            raise ValidationError(f"The quantity and unit price of '{desc}' must be more than zero.")
        if unit not in VoucherLine.Unit.values:
            raise ValidationError(f"'{unit}' is not a unit of measure.")
        out.append((desc[:255], qty, unit, q2(price)))
    return out


def prepare_voucher(user, *, lines=None, **data):
    """A payment voucher lists what is being paid for (item, quantity, unit, unit price); its amount is the total of the lines."""
    from .models import VoucherLine

    _require(user, "voucher.prepare")
    po = data.get("purchase_order")
    items = _clean_lines(lines)
    if not items and po is not None:
        po_items = [(i.description, i.quantity, VoucherLine.Unit.EACH, q2(i.unit_cost)) for i in po.requisition.items.all()]
        po_total = q2(sum((q * p for _d, q, _u, p in po_items), Decimal(0)))
        if not data.get("amount") or q2(data["amount"]) == po_total:
            items = po_items          # a part payment of an order keeps the amount entered (one lump-sum line)
    if items:
        data["amount"] = q2(sum((q * p for _d, q, _u, p in items), Decimal(0)))
    elif data.get("amount"):
        items = [(str(data.get("description") or "Payment")[:255], Decimal(1), VoucherLine.Unit.LOT, q2(data["amount"]))]
    else:
        raise ValidationError("List what is being paid for: item, quantity, unit and unit price.")
    if po is not None:
        if po.status != PurchaseOrder.Status.DELIVERED:
            raise ValidationError("Goods/services must be received before payment.")
        if po.vouchers.exclude(status__in=[PaymentVoucher.Status.REJECTED, PaymentVoucher.Status.CANCELLED]).exists():
            raise ValidationError(f"Purchase order {po.number} already has a payment voucher.")
        if data.get("supplier") is not None and data["supplier"].pk != po.supplier_id:
            raise ValidationError("The payee must be the supplier on the purchase order.")
        if data.get("amount") is not None and Decimal(str(data["amount"])) > po.amount:
            raise ValidationError(f"The voucher cannot exceed the purchase order amount ({po.currency} {po.amount}).")
        data.setdefault("amount", po.amount)
        data["currency"] = po.currency
        data.setdefault("supplier", po.supplier)
        data.setdefault("budget_line", po.requisition.budget_line)
        data.setdefault("department", po.requisition.department)
    supplier = data.get("supplier")
    if supplier is not None:
        if supplier.status != supplier.Status.ACTIVE:
            raise ValidationError("Payments cannot be made to a suspended or blacklisted supplier.")
        data.setdefault("payee_name", supplier.name)
    voucher = PaymentVoucher(prepared_by=user, created_by=user, **data)
    voucher.full_clean(exclude=["number", "exchange_rate", "base_amount", "prepared_by"])
    voucher.save()
    VoucherLine.objects.bulk_create([VoucherLine(voucher=voucher, description=d, quantity=q, unit=u, unit_price=p) for d, q, u, p in items])
    _record(voucher, "Preparation", "PREPARED", user)
    notify(users_with_cap("voucher.authorise"), f"Payment voucher {voucher.number} needs CEO authorisation", f"{voucher.payee_name} {voucher.currency} {voucher.amount}")
    return voucher


VOUCHER_STAGES = {
    # prepared by the accounts office -> CEO -> Treasurer -> pay
    PaymentVoucher.Status.PREPARED: ("voucher.authorise", PaymentVoucher.Status.AUTHORISED, "Authorisation (CEO)"),
    PaymentVoucher.Status.AUTHORISED: ("voucher.approve", PaymentVoucher.Status.APPROVED, "Approval (Treasurer)"),
}


def voucher_next_action(user, voucher):
    stage = VOUCHER_STAGES.get(voucher.status)
    if not stage:
        return None
    return stage[2] if user.has_cap(stage[0]) else None


@transaction.atomic
def decide_voucher(user, voucher, approve: bool, comment=""):
    stage = VOUCHER_STAGES.get(voucher.status)
    if not stage:
        raise ValidationError("This voucher is not awaiting a decision.")
    cap, next_status, label = stage
    _require(user, cap)
    if voucher.prepared_by_id == user.pk:
        raise PermissionDenied("Segregation of duties: you cannot approve a voucher you prepared.")
    if ApprovalRecord.for_object(voucher).filter(user=user, decision="APPROVED").exists():
        raise PermissionDenied("Segregation of duties: you have already approved this voucher at another stage.")
    if not approve:
        voucher.status = PaymentVoucher.Status.REJECTED
        voucher.rejection_reason = comment
        voucher.save()
        _record(voucher, label, "REJECTED", user, comment)
        notify([voucher.prepared_by], f"Voucher {voucher.number} rejected", comment)
        _funds_follow(voucher, user)
        return voucher
    if voucher.status == PaymentVoucher.Status.PREPARED and voucher.budget_line_id:
        # Funds check excludes this voucher's own commitment.
        available = voucher.budget_line.available() + voucher.base_amount
        if voucher.base_amount > available:
            raise ValidationError(f"Insufficient budget on {voucher.budget_line.vote_code}: available USD {available}.")
    voucher.status = next_status
    voucher.save()
    _record(voucher, label, "APPROVED", user, comment)
    if voucher.status == PaymentVoucher.Status.AUTHORISED:
        notify(users_with_cap("voucher.approve", "FINANCE"), f"Voucher {voucher.number} awaiting Treasurer approval")
    if voucher.is_ready_for_payment:
        notify([voucher.prepared_by] + users_with_cap("voucher.pay", "FINANCE"), f"Voucher {voucher.number} ready for payment")
    _funds_follow(voucher, user)
    return voucher


def _funds_follow(voucher, user):
    from workflow.funds import voucher_changed

    voucher_changed(voucher, user)


@transaction.atomic
def pay_voucher(user, voucher, *, bank_account, payment_reference):
    _require(user, "voucher.pay")
    if voucher.funds_requests.filter(requested_by=user).exists():
        raise PermissionDenied("Segregation of duties: you cannot release a payment for your own request.")
    if voucher.prepared_by_id == user.pk:
        raise PermissionDenied("Segregation of duties: you cannot release payment of a voucher you prepared.")
    if not voucher.is_ready_for_payment:
        raise ValidationError("This voucher has not been fully approved.")
    if not payment_reference:
        raise ValidationError("Enter the cheque / RTGS / transaction reference.")
    if bank_account.currency != voucher.currency:
        raise ValidationError("Bank account currency does not match the voucher currency.")
    if bank_account.balance() < voucher.amount:
        raise ValidationError(f"Insufficient funds in {bank_account.name}: balance {bank_account.balance():,.2f}.")
    voucher.status = PaymentVoucher.Status.PAID
    voucher.bank_account = bank_account
    voucher.payment_reference = payment_reference
    voucher.paid_at = timezone.now()
    voucher.save()
    _record(voucher, "Payment", "PAID", user, payment_reference)
    audit.log(AuditLog.Action.PAYMENT, voucher, user=user, message=f"Paid {voucher.currency} {voucher.amount} to {voucher.payee_name} ref {payment_reference}")
    if voucher.purchase_order_id:
        po = voucher.purchase_order
        po.status = PurchaseOrder.Status.PAID
        po.save()
    _funds_follow(voucher, user)
    return voucher


# ------------------------------------------------------------ online payments
def start_online_payment(user, *, account, amount, revenue_head=None, bill=None, method="ECOCASH", phone="", channel=Receipt.Channel.PORTAL):
    from .gateway import get_gateway

    if not user.client_accounts.filter(pk=account.pk).exists() and not user.is_staff_member:
        raise PermissionDenied("This account is not linked to your profile.")
    if bill is not None and bill.account_id != account.pk:
        raise PermissionDenied("This bill does not belong to the selected account.")
    revenue_head = revenue_head or (bill.revenue_head if bill else RevenueHead.objects.get(code="RATES"))
    if not revenue_head.payable_online:
        raise ValidationError("This charge cannot be paid online.")
    payment = OnlinePayment.objects.create(account=account, user=user, bill=bill, revenue_head=revenue_head, amount=q2(amount),
                                           method=method, phone=phone, channel=channel, provider=settings.PAYMENT_GATEWAY, created_by=user)
    get_gateway().initiate(payment)
    return payment


@transaction.atomic
def confirm_online_payment(payment, provider_reference=""):
    """Called by the gateway callback / poll when the provider confirms payment.

    The receipt is issued immediately (charter: payment confirmation - immediate).
    """
    payment = OnlinePayment.objects.select_for_update().get(pk=payment.pk)
    if payment.status == OnlinePayment.Status.PAID:
        return payment.receipt
    receipt = _confirm_bulk(payment, provider_reference) if payment.bills.exists() else issue_receipt(
        payment.user, revenue_head=payment.revenue_head, amount=payment.amount, account=payment.account, bill=payment.bill,
        currency=payment.currency, method=Receipt.Method.ONLINE, reference=provider_reference or payment.reference,
        channel=payment.channel, payer_name=payment.account.name, description=f"Online payment {payment.reference}",
    )
    payment.status = OnlinePayment.Status.PAID
    payment.provider_reference = provider_reference
    payment.receipt = receipt
    payment.paid_at = timezone.now()
    payment.save()
    if payment.user_id and not payment.account.portal_users.filter(pk=payment.user_id).exists():
        notify([payment.user], f"Payment received – receipt {receipt.number}", f"{payment.currency} {payment.amount:,.2f}, account {payment.account.account_number}.")
    # Revenue staff see online money arrive straight away (it is already in the cashbook and on the area board).
    notify(users_with_cap("cashup.verify", "FINANCE"), f"Online payment {payment.currency} {payment.amount:,.2f} – {payment.account.name}",
           f"Receipt {receipt.number}, account {payment.account.account_number}", f"/staff/finance/receipts/{receipt.pk}/")
    return receipt


# ------------------------------------------------------- levies & leases
def run_levy_billing(user, revenue_head, year: int, *, area=None, land_use=None, amount=None):
    """Raise an annual levy on every matching property. Idempotent per year.

    Stands, households and shops pay a flat levy (development levy, unit tax ...); farms pay the farm levy,
    which is charged per hectare (e.g. $5 x 40 ha = $200), and are left out of the flat levies."""
    _require(user, "billing.run")
    amount = q2(amount or revenue_head.default_amount)
    if amount <= 0:
        raise ValidationError("Set an amount for the levy.")
    period = f"{year:04d}"
    props = Property.objects.alive().filter(is_active=True, account__status=ClientAccount.Status.ACTIVE).select_related("account")
    if revenue_head.per_hectare:
        props = props.filter(hectares__gt=0)
    else:
        props = props.filter(models.Q(hectares__isnull=True) | models.Q(hectares=0))
    if area is not None:
        props = props.filter(area=area)
    if land_use:
        props = props.filter(land_use=land_use)
    created = skipped = 0
    for prop in props:
        if Bill.objects.alive().filter(account=prop.account, property=prop, revenue_head=revenue_head, period=period).exclude(status=Bill.Status.CANCELLED).exists():
            skipped += 1
            continue
        forward = q2(sum((b.outstanding for b in Bill.objects.alive().filter(property=prop, account=prop.account,
                                                                              status__in=[Bill.Status.UNPAID, Bill.Status.PART_PAID])), Decimal(0)))
        charge, what = amount, f"{revenue_head.name} {year} – {prop}"
        if revenue_head.per_hectare:
            charge = q2(amount * prop.hectares)
            what = f"{revenue_head.name} {year} – {prop} ({prop.hectares.normalize():f} ha × USD {amount:,.2f})"
        Bill.objects.create(account=prop.account, property=prop, revenue_head=revenue_head, period=period, amount=charge, brought_forward=forward,
                            description=what, due_date=date(year, 3, 31) if date(year, 3, 31) > timezone.localdate() else timezone.localdate() + timezone.timedelta(days=30),
                            created_by=user)
        prop.account.recalculate()
        created += 1
    audit.log(AuditLog.Action.OTHER, user=user, model_label="finance.Bill",
              message=f"{revenue_head.name} {year} levy run{f' for {area}' if area else ''}: {created} raised, {skipped} already billed")
    return created, skipped


def run_lease_billing(user, year: int, month: int):
    """Raise the monthly rent bill for every current lease. Idempotent per month."""
    from .models import Lease

    _require(user, "billing.run")
    period = f"{year:04d}-{month:02d}"
    first, last = date(year, month, 1), date(year, month, monthrange(year, month)[1])
    created = skipped = 0
    for lease in Lease.objects.alive().filter(status=Lease.Status.ACTIVE, start_date__lte=last, end_date__gte=first).select_related("lessee", "premises"):
        head = RevenueHead.objects.get(code="RENT")
        if Bill.objects.alive().filter(account=lease.lessee, property=lease.premises, revenue_head=head, period=period).exclude(status=Bill.Status.CANCELLED).exists():
            skipped += 1
            continue
        Bill.objects.create(account=lease.lessee, property=lease.premises, revenue_head=head, period=period, amount=lease.monthly_rent,
                            description=f"Rent {period} – {lease.premises} ({lease.number})", due_date=first + timezone.timedelta(days=6), created_by=user)
        lease.lessee.recalculate()
        created += 1
    audit.log(AuditLog.Action.OTHER, user=user, model_label="finance.Lease", message=f"Lease billing {period}: {created} raised, {skipped} already billed")
    return created, skipped


@transaction.atomic
def create_lease(user, **data):
    from .models import Lease

    _require(user, "leases.manage")
    premises = data["premises"]
    if Lease.objects.alive().filter(premises=premises, status=Lease.Status.ACTIVE, end_date__gte=data.get("start_date") or timezone.localdate()).exists():
        raise ValidationError("These premises already have an active lease.")
    lease = Lease(created_by=user, **data)
    lease.full_clean(exclude=["number"])
    lease.save()
    if not premises.is_council_owned:
        premises.is_council_owned = True
        premises.save(update_fields=["is_council_owned", "updated_at"])
    if lease.deposit and lease.deposit > 0:
        Bill.objects.create(account=lease.lessee, property=premises, revenue_head=RevenueHead.objects.get(code="RENT"), amount=lease.deposit,
                            description=f"Lease deposit {lease.number}", due_date=lease.start_date, created_by=user)
        lease.lessee.recalculate()
    return lease


# ------------------------------------------------- shop / stand compliance
def property_compliance(prop, year=None):
    """Paid / unpaid position of one stand or shop for the dashboard and reminders."""
    from .models import Lease

    year = year or timezone.localdate().year
    today = timezone.localdate()
    bills = Bill.objects.alive().filter(property=prop).exclude(status__in=[Bill.Status.CANCELLED, Bill.Status.PAID])
    owing = {"rates": ZERO_D, "levies": ZERO_D, "rent": ZERO_D, "other": ZERO_D}
    for b in bills.select_related("revenue_head"):
        cat = b.revenue_head.category
        key = "rates" if cat == RevenueHead.Category.RATES else "levies" if cat == RevenueHead.Category.LEVY else "rent" if cat == RevenueHead.Category.RENT else "other"
        owing[key] += b.outstanding
    total = sum(owing.values(), ZERO_D)
    lic = prop.licences.alive().order_by("-created_at").first() if hasattr(prop, "licences") else None
    needs_licence = prop.land_use in (Property.LandUse.COMMERCIAL, Property.LandUse.INDUSTRIAL) or bool(prop.business_name)
    if lic is None:
        licence = "NONE" if needs_licence else "N/A"
    elif lic.status == Licence.Status.ISSUED and lic.expiry_date and lic.expiry_date >= today:
        licence = "VALID"
    elif lic.status == Licence.Status.APPROVED:
        licence = "UNPAID"
    elif lic.status in (Licence.Status.APPLIED, Licence.Status.INSPECTION, Licence.Status.INSPECTED):
        licence = "PROCESSING"
    else:
        licence = "EXPIRED" if lic.status in (Licence.Status.EXPIRED, Licence.Status.ISSUED) else "NONE"
    lease = Lease.objects.alive().filter(premises=prop, status=Lease.Status.ACTIVE).first()
    ok = total <= 0 and licence in ("VALID", "N/A")
    return {
        "property": prop, "account": prop.account, "owing": owing, "total": total, "licence": licence, "licence_obj": lic,
        "lease": lease, "registered": prop.account.portal_users.exists(), "ok": ok,
    }


LICENCE_TEXT = {"NONE": "no shop licence on record", "UNPAID": "licence approved but fee not paid", "EXPIRED": "licence expired",
                "PROCESSING": "licence application in progress", "VALID": "licence valid", "N/A": ""}


def send_compliance_reminders(user, properties, *, campaign="", extra=""):
    """Send each owner / shop owner their position by app notification and SMS,
    and invite those not yet registered to create an online account."""
    from django.conf import settings as dj

    from core.messaging import notify_client

    _require(user, "reminders.send")
    site = dj.PUBLIC_SITE_URL or "the Chipinge RDC app"
    sent = 0
    for prop in properties:
        c = property_compliance(prop)
        acc = prop.account
        if c["ok"]:
            continue
        parts = []
        if c["total"] > 0:
            parts.append(f"you owe USD {c['total']:.2f}")
        if c["licence"] in ("NONE", "UNPAID", "EXPIRED"):
            parts.append(LICENCE_TEXT[c["licence"]])
        body = (f"Dear {acc.name}, account {acc.account_number}, {prop.business_name or 'stand ' + prop.stand_number} "
                f"({prop.area.name if prop.area else prop.location}): " + "; ".join(parts) +
                ". Pay with EcoCash/OneMoney in the Chipinge RDC app or at council offices.")
        if not c["registered"]:
            body += f" Register free on {site} with account number {acc.account_number} to receive bills and pay online."
        if extra:
            body += " " + extra
        sent += notify_client(users=list(acc.portal_users.all()), phone=acc.phone, email=acc.email, subject="Chipinge RDC payment reminder",
                              body=body, account_number=acc.account_number, sent_by=user, campaign=campaign or "Compliance reminder")
    audit.log(AuditLog.Action.OTHER, user=user, model_label="core.MessageLog", message=f"Reminders sent ({campaign}): {sent} message(s)")
    return sent


def broadcast(user, accounts, subject, body, campaign=""):
    from core.messaging import notify_client

    _require(user, "reminders.send")
    sent = 0
    for acc in accounts:
        sent += notify_client(users=list(acc.portal_users.all()), phone=acc.phone, subject=subject, body=body,
                              account_number=acc.account_number, sent_by=user, campaign=campaign or subject)
    audit.log(AuditLog.Action.OTHER, user=user, model_label="core.MessageLog", message=f"Broadcast '{subject}': {sent} message(s)")
    return sent


# --------------------------------------------------------- register import
IMPORT_COLUMNS = ["area", "ward", "stand_number", "owner_name", "account_type", "phone", "id_number", "email", "land_use",
                  "business_name", "monthly_rates", "valuation", "council_owned", "hectares"]


@transaction.atomic
def import_register(user, rows):
    """Bulk-load stands / shops and their owners (e.g. every stand in the district).

    ``rows`` are dicts with IMPORT_COLUMNS. Existing stands are updated, new
    ones created; owners are matched by ID number, then phone + name."""
    from .models import TradingArea

    _require(user, "accounts.manage")
    stats = {"areas": 0, "accounts": 0, "properties_new": 0, "properties_updated": 0, "errors": []}
    for i, row in enumerate(rows, start=2):
        row = {k: (str(v).strip() if v is not None else "") for k, v in row.items()}
        try:
            if not row.get("stand_number") or not row.get("area") or not row.get("owner_name"):
                raise ValidationError("area, stand_number and owner_name are required")
            ward = int(row["ward"]) if row.get("ward") else None
            area, created = TradingArea.objects.get_or_create(name=row["area"], defaults={"ward": ward, "created_by": user})
            stats["areas"] += int(created)
            acc = None
            if row.get("id_number"):
                acc = ClientAccount.objects.alive().filter(id_number__iexact=row["id_number"]).first()
            if acc is None and row.get("phone"):
                acc = ClientAccount.objects.alive().filter(phone=row["phone"], name__iexact=row["owner_name"]).first()
            if acc is None:
                acc = ClientAccount.objects.create(name=row["owner_name"], account_type=(row.get("account_type") or "IND").upper()[:5],
                                                   phone=row.get("phone", ""), id_number=row.get("id_number", ""), email=row.get("email", ""),
                                                   ward=ward or area.ward, created_by=user)
                stats["accounts"] += 1
            land_use = (row.get("land_use") or "COM").upper()[:4]
            if land_use not in Property.LandUse.values:
                raise ValidationError(f"land_use must be one of {', '.join(Property.LandUse.values)}")
            defaults = dict(account=acc, area=area, ward=ward or area.ward, land_use=land_use, business_name=row.get("business_name", ""),
                            monthly_rates=q2(row.get("monthly_rates") or 0), valuation=q2(row.get("valuation") or 0),
                            is_council_owned=row.get("council_owned", "").lower() in ("1", "yes", "y", "true"),
                            hectares=q2(row["hectares"]) if row.get("hectares") else None)
            if defaults["hectares"]:
                defaults["land_use"] = Property.LandUse.AGRICULTURAL
            prop = Property.objects.filter(location=area.name, stand_number=row["stand_number"], is_deleted=False).first()
            if prop is None:
                Property.objects.create(location=area.name, stand_number=row["stand_number"], created_by=user, **defaults)
                stats["properties_new"] += 1
            else:
                for k, v in defaults.items():
                    setattr(prop, k, v)
                prop.save()
                stats["properties_updated"] += 1
        except (ValidationError, ValueError, ArithmeticError) as exc:
            msg = " ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            stats["errors"].append(f"Row {i}: {msg}")
    if stats["errors"] and not (stats["properties_new"] or stats["properties_updated"]):
        transaction.set_rollback(True)
    audit.log(AuditLog.Action.OTHER, user=user, model_label="finance.Property",
              message=f"Register import: {stats['properties_new']} new stands, {stats['properties_updated']} updated, {stats['accounts']} new accounts, {len(stats['errors'])} errors")
    return stats


# ------------------------------------------------------- account claims
def _digits(s):
    import re

    return re.sub(r"\D", "", s or "")[-9:]


@transaction.atomic
def submit_claim(user, *, stand_number, area=None, location="", business_name="", id_number="", phone="", claim_type="OWNER", notes="", claim_id=None):
    from .models import AccountClaim

    if not user.is_client:
        raise PermissionDenied("Only client accounts can claim a stand.")
    stand_number = stand_number.strip()
    if not stand_number:
        raise ValidationError("Enter the stand number.")
    qs = Property.objects.alive().filter(stand_number__iexact=stand_number).select_related("account")
    if area is not None:
        qs = qs.filter(area=area)
    elif location:
        qs = qs.filter(location__icontains=location.strip())
    prop = qs.first() if qs.count() == 1 else None
    if claim_type not in AccountClaim.ClaimType.values:
        raise ValidationError("Choose how you are connected to this stand.")
    kwargs = {"id": claim_id} if claim_id else {}
    claim = AccountClaim.objects.create(user=user, stand_number=stand_number, area=area, location=location, business_name=business_name,
                                        id_number=id_number or user.national_id, phone=phone or user.phone, claim_type=claim_type, notes=notes,
                                        matched_property=prop, created_by=user, **kwargs)
    if prop is not None and claim_type != AccountClaim.ClaimType.RENT:   # renting is always checked by the council
        acc = prop.account
        phone_ok = acc.phone and len(_digits(claim.phone)) >= 9 and _digits(acc.phone) == _digits(claim.phone)
        id_ok = acc.id_number and claim.id_number and acc.id_number.replace("-", "").replace(" ", "").upper() == claim.id_number.replace("-", "").replace(" ", "").upper()
        if phone_ok or id_ok:
            acc.portal_users.add(user)
            claim.status, claim.account, claim.decided_at = AccountClaim.Status.APPROVED, acc, timezone.now()
            claim.decision_note = "Verified automatically (details match the council register)."
            claim.save()
            notify([user], f"Stand {prop.stand_number} linked", f"Account {acc.account_number}.")
            audit.log(AuditLog.Action.APPROVE, claim, user=user, message="Claim auto-approved: details matched register")
            return claim
    notify(users_with_cap("claims.review", "FINANCE"), f"Stand claim to verify: {claim.reference}",
           f"{user.get_full_name()} – stand {stand_number} {area or location}")
    return claim


LINK_CODE_TRIES = 5          # wrong codes allowed per hour before the resident must wait


def clean_link_code(code):
    return "".join(ch for ch in str(code or "") if ch.isdigit())


@transaction.atomic
def link_property_by_code(user, code, claim_id=None):
    """The resident types the council code printed on their stand / farm code letter (like a ZESA meter number):
    the stand is added to their account at once and its bills, licences and letters appear in the app and website."""
    from django.core.cache import cache

    from .models import AccountClaim, link_code_ok

    if not user.is_client:
        raise PermissionDenied("Only residents can link a property.")
    key = f"link-code-fails:{user.pk}"
    if (cache.get(key) or 0) >= LINK_CODE_TRIES:
        raise ValidationError("Too many incorrect codes. Try again in one hour.")
    digits = clean_link_code(code)
    prop = None
    if link_code_ok(digits):
        prop = Property.objects.alive().filter(link_code=digits, is_active=True).select_related("account", "area").first()
    if prop is None:
        cache.set(key, (cache.get(key) or 0) + 1, 3600)
        if len(digits) != 12:
            raise ValidationError("A property code has 12 digits.")
        raise ValidationError("Property code not recognised.")
    acc = prop.account
    if acc.portal_users.filter(pk=user.pk).exists():
        raise ValidationError(f"{prop} is already linked to your profile.")
    acc.portal_users.add(user)
    kwargs = {"id": claim_id} if claim_id else {}
    claim = AccountClaim.objects.create(
        user=user, claim_type=AccountClaim.ClaimType.SHOP if prop.business_name else AccountClaim.ClaimType.OWNER, stand_number=prop.stand_number,
        area=prop.area, location=prop.location, business_name=prop.business_name, id_number=user.national_id, phone=user.phone,
        notes="Linked with the property code", status=AccountClaim.Status.APPROVED, matched_property=prop, account=acc,
        decided_at=timezone.now(), decision_note="Linked with the property code.", created_by=user, **kwargs)
    audit.log(AuditLog.Action.APPROVE, claim, user=user, message=f"{prop} added to {user.get_full_name() or user.username} with the property code")
    notify([user], f"{prop} linked", f"Account {acc.account_number}.")
    if acc.phone and _digits(acc.phone) != _digits(user.phone or ""):
        # tell the registered owner, in case the code letter fell into the wrong hands
        from core.messaging import notify_client

        notify_client(phone=acc.phone, subject=f"{prop}: account access",
                      body=f"{user.get_full_name() or user.username} ({user.phone or '-'}) has been linked to account {acc.account_number}. "
                           f"Report any unauthorised access to the council.", account_number=acc.account_number)
    return claim


def reissue_link_code(user, prop):
    """A new council code for a stand (e.g. the old letter was lost). The old code stops working; people already linked stay linked."""
    _require(user, *STAND_STAFF_CAPS)
    from .models import new_link_code

    prop.link_code = new_link_code()
    prop.save(update_fields=["link_code", "updated_at"])
    audit.log(AuditLog.Action.UPDATE, prop, user=user, message="New property code issued")
    return prop


@transaction.atomic
def decide_claim(user, claim, approve: bool, *, account=None, note="", create_account=False, monthly_rates=None, land_use="COM"):
    """Approve by linking to an existing account (or the matched stand's owner),
    or by registering a new account and stand from the claim's details."""
    from .models import AccountClaim

    _require(user, "claims.review")
    if claim.status != AccountClaim.Status.PENDING:
        raise ValidationError("This claim has already been decided.")
    claim.decided_by, claim.decided_at, claim.decision_note = user, timezone.now(), note
    if not approve:
        claim.status = AccountClaim.Status.REJECTED
        claim.save()
        _record(claim, "Stand claim", "REJECTED", user, note)
        notify([claim.user], f"Request {claim.reference} not approved", note or "Proof of ownership is required at the council offices.")
        return claim
    if claim.claim_type == AccountClaim.ClaimType.RENT:
        return _approve_tenancy(user, claim, note)
    if account is None and claim.matched_property is not None:
        account = claim.matched_property.account
    if account is None:
        if not create_account:
            raise ValidationError("Choose the account to link, or register a new account for this stand.")
        u = claim.user
        account = ClientAccount.objects.create(name=claim.business_name if claim.claim_type == "SHOP" and claim.business_name else u.get_full_name(),
                                               account_type="BUS" if claim.claim_type == "SHOP" else "IND", phone=claim.phone, id_number=claim.id_number,
                                               email=u.email, ward=(claim.area.ward if claim.area else u.ward), created_by=user)
        Property.objects.create(account=account, area=claim.area, location=claim.area.name if claim.area else claim.location, stand_number=claim.stand_number,
                                business_name=claim.business_name, ward=account.ward, land_use=land_use, monthly_rates=q2(monthly_rates or 0), created_by=user)
    account.portal_users.add(claim.user)
    claim.account = account
    claim.status = AccountClaim.Status.APPROVED
    claim.save()
    _record(claim, "Stand claim", "APPROVED", user, note)
    notify([claim.user], f"Stand {claim.stand_number} linked", f"Account {account.account_number}.")
    return claim


def client_own_account(user, *, created_by=None):
    """The resident's own council account (opened from their profile if they have none)."""
    acc = user.client_accounts.alive().filter(Q(id_number__iexact=user.national_id) if user.national_id else Q(pk__isnull=False)).first() \
        or user.client_accounts.alive().first()
    if acc is None and user.national_id:
        acc = ClientAccount.objects.alive().filter(id_number__iexact=user.national_id).first()
    if acc is None:
        acc = ClientAccount.objects.create(name=user.get_full_name() or user.username, phone=user.phone, id_number=user.national_id or "",
                                           email=user.email, ward=user.ward, created_by=created_by or user)
    acc.portal_users.add(user)
    return acc


def _approve_tenancy(user, claim, note):
    """A renter: linked to the stand as a tenant with their OWN account – never to the owner's account."""
    from .models import AccountClaim, Tenancy

    prop = claim.matched_property
    if prop is None:
        raise ValidationError("The stand is not in the council register yet – register it under its owner first, then approve the tenancy.")
    tenant = client_own_account(claim.user, created_by=user)
    Tenancy.objects.filter(property=prop, tenant=tenant, is_active=True).update(is_active=False, end_date=timezone.localdate())
    Tenancy.objects.create(property=prop, tenant=tenant, user=claim.user, business_name=claim.business_name, claim=claim, created_by=user)
    claim.account, claim.status = tenant, AccountClaim.Status.APPROVED
    claim.save()
    _record(claim, "Tenancy", "APPROVED", user, note)
    notify([claim.user], f"Tenancy registered: stand {prop.stand_number}", f"Account {tenant.account_number}.")
    return claim


def end_tenancy(user, tenancy):
    if not (user.has_cap("claims.review") or tenancy.user_id == user.pk):
        raise PermissionDenied("Only the tenant or the council can end a tenancy.")
    tenancy.is_active, tenancy.end_date = False, timezone.localdate()
    tenancy.save()
    return tenancy


def area_overview(year=None):
    """One row per trading area (growth point, business centre, market …): how many
    shops / stands are paid up, how many still owe, how much, licences and app take-up.
    Uses the same rule as the shop board: paid up = nothing owing and a valid licence."""
    from django.db.models import F, Sum

    from .models import TradingArea

    year = year or timezone.localdate().year
    today = timezone.localdate()
    props = list(Property.objects.alive().filter(is_active=True, area__isnull=False).exclude(area__kind=TradingArea.Kind.FARMING).values(
        "id", "area_id", "area__parent_id", "account_id", "land_use", "business_name"))
    owed = dict(Bill.objects.alive().filter(property__isnull=False).exclude(status__in=[Bill.Status.CANCELLED, Bill.Status.PAID])
                .values("property").annotate(t=Sum(F("amount") - F("amount_paid"))).values_list("property", "t"))
    paid_year = dict(Bill.objects.alive().filter(property__isnull=False, created_at__year=year).exclude(status=Bill.Status.CANCELLED)
                     .values("property").annotate(t=Sum("amount_paid")).values_list("property", "t"))
    latest = {}
    for lic in Licence.objects.alive().filter(property__isnull=False).order_by("created_at").values("property", "status", "expiry_date"):
        latest[lic["property"]] = lic
    on_app = set(ClientAccount.portal_users.through.objects.values_list("clientaccount_id", flat=True))
    centres = TradingArea.objects.alive().filter(is_active=True, parent__isnull=True).exclude(kind=TradingArea.Kind.FARMING) \
        .prefetch_related("sections")
    rows = {a.pk: {"area": a, "shops": 0, "paid": 0, "owing": 0, "owed": ZERO_D, "no_licence": 0, "not_on_app": 0, "collected": ZERO_D,
                   "sections": [s for s in a.sections.all() if s.is_active and not s.is_deleted]} for a in centres}
    for p in props:
        r = rows.get(p["area__parent_id"] or p["area_id"])
        if r is None:
            continue
        debt = owed.get(p["id"]) or ZERO_D
        needs = p["land_use"] in (Property.LandUse.COMMERCIAL, Property.LandUse.INDUSTRIAL) or bool(p["business_name"])
        lic = latest.get(p["id"])
        valid = bool(lic and lic["status"] == Licence.Status.ISSUED and lic["expiry_date"] and lic["expiry_date"] >= today)
        licence_ok = valid or not needs
        r["shops"] += 1
        r["owed"] += debt
        r["collected"] += paid_year.get(p["id"]) or ZERO_D
        if debt <= 0 and licence_ok:
            r["paid"] += 1
        else:
            r["owing"] += 1
        if needs and not valid:
            r["no_licence"] += 1
        if p["account_id"] not in on_app:
            r["not_on_app"] += 1
    out = list(rows.values())
    for r in out:
        r["pct"] = round(r["paid"] * 100 / r["shops"]) if r["shops"] else 0
    keys = ("shops", "paid", "owing", "owed", "no_licence", "not_on_app", "collected")
    total = {k: sum((r[k] for r in out), ZERO_D if k in ("owed", "collected") else 0) for k in keys}
    total["pct"] = round(total["paid"] * 100 / total["shops"]) if total["shops"] else 0
    return out, total



def _withdraw_unpaid_licences(account, user, receipt):
    """A licence issued because its fee was paid goes back to "approved – awaiting payment"
    if the payment is voided, so a voided receipt can never leave a valid licence behind."""
    for lic in account.licences.alive().filter(status=Licence.Status.ISSUED, bill__isnull=False).select_related("bill"):
        lic.bill.refresh_from_db()
        if lic.bill.status != Bill.Status.PAID:
            lic.status = Licence.Status.APPROVED
            lic.issue_date = None
            lic.expiry_date = None
            lic.save()
            audit.log(AuditLog.Action.VOID, lic, user=user, message=f"Licence withdrawn: fee receipt {receipt.number} was voided")
            notify(client_people(account, lic.applicant) + users_with_cap("licence.approve", "FINANCE"),
                   f"Licence {lic.number} suspended", f"Receipt {receipt.number} was cancelled. The licence fee is outstanding.")


# ------------------------------------------------------------ fines & penalties
def _offender_account(user, *, name, national_id="", phone="", ward=None):
    """Find the offender's council account (ID number, then phone + name) or open one, so the fine is a bill like any other."""
    acc = None
    if national_id:
        acc = ClientAccount.objects.alive().filter(id_number__iexact=national_id).first()
    if acc is None and phone:
        acc = ClientAccount.objects.alive().filter(phone=phone, name__iexact=name).first()
    if acc is None:
        acc = ClientAccount.objects.create(name=name, account_type=ClientAccount.AccountType.INDIVIDUAL, id_number=national_id, phone=phone,
                                           ward=ward, created_by=user)
    return acc


@transaction.atomic
def issue_fine(user, *, offence, offender_name, location, amount=None, account=None, national_id="", phone="", vehicle_reg="", ward=None,
               date=None, notes="", fine_id=None):
    from .models import Fine

    _require(user, "fines.issue")
    amount = q2(amount or offence.default_fine)
    if amount <= 0:
        raise ValidationError("The fine must be more than zero.")
    account = account or _offender_account(user, name=offender_name, national_id=national_id, phone=phone, ward=ward)
    head = RevenueHead.objects.filter(code="FINES").first() or RevenueHead.objects.filter(category=RevenueHead.Category.FINES).first()
    kwargs = {"id": fine_id} if fine_id else {}
    fine = Fine(offence=offence, account=account, offender_name=offender_name, national_id=national_id, phone=phone, vehicle_reg=vehicle_reg,
                ward=ward, location=location, date=date or timezone.localdate(), amount=amount, notes=notes, issued_by=user, created_by=user, **kwargs)
    fine.save()
    fine.bill = Bill.objects.create(account=account, revenue_head=head, amount=amount, created_by=user,
                                    description=f"Fine {fine.reference}: {offence.name} ({location})",
                                    due_date=fine.date + timezone.timedelta(days=14))
    fine.save(update_fields=["bill", "updated_at"])
    account.recalculate()
    from core.messaging import notify_client

    notify_client(users=client_people(account), phone=phone or account.phone, subject=f"Fine {fine.reference}",
                  body=f"{offence.name} at {location} on {fine.date:%d %b %Y}: USD {amount:,.2f}, due {fine.bill.due_date:%d %b %Y}.",
                  account_number=account.account_number, sent_by=user, campaign="Fines")
    return fine


@transaction.atomic
def decide_fine(user, fine, action, reason=""):
    """Waive a fine (Treasurer / CEO, never the officer who issued it) or refer an unpaid fine to court."""
    from .models import Fine

    if action == "waive":
        _require(user, "fines.waive")
        if fine.issued_by_id == user.pk:
            raise PermissionDenied("Segregation of duties: you cannot waive a fine you issued.")
        if not reason:
            raise ValidationError("Give the reason for waiving the fine.")
        if fine.status != Fine.Status.ISSUED:
            raise ValidationError("Only unpaid fines can be waived.")
        if fine.bill_id:
            bill = fine.bill
            if bill.amount_paid > 0:
                raise ValidationError("Part of this fine has been paid – void the receipt first.")
            bill.status, bill.cancel_reason = Bill.Status.CANCELLED, f"Fine {fine.reference} waived: {reason}"
            bill.save()
            bill.account.recalculate()
        fine.status = Fine.Status.WAIVED
    elif action == "court":
        _require(user, "fines.issue", "fines.waive")
        if fine.status != Fine.Status.ISSUED:
            raise ValidationError("Only unpaid fines can be referred to court.")
        fine.status = Fine.Status.COURT
    else:
        raise ValidationError("Unknown action.")
    fine.decided_by = user
    fine.decision_reason = reason
    fine.save()
    _record(fine, "Fine decision", action.upper(), user, reason)
    return fine


@transaction.atomic
def run_late_penalties(user, *, rate_pct, days_overdue=30, today=None):
    """Charge a late-payment penalty (% of what is still owed) on every bill overdue by more than
    ``days_overdue`` days. Once per bill per month, so running it twice in a month changes nothing.
    Fines and penalties themselves are not penalised again."""
    _require(user, "billing.run")
    rate = Decimal(str(rate_pct))
    if rate <= 0 or rate > 50:
        raise ValidationError("The penalty rate must be between 0 and 50 %.")
    today = today or timezone.localdate()
    period = f"{today.year:04d}-{today.month:02d}"
    head = RevenueHead.objects.get(code="PENALTY")
    cutoff = today - timezone.timedelta(days=int(days_overdue))
    overdue = Bill.objects.alive().filter(status__in=[Bill.Status.UNPAID, Bill.Status.PART_PAID], due_date__lt=cutoff).exclude(
        revenue_head__category=RevenueHead.Category.FINES).select_related("account")
    created = skipped = 0
    for bill in overdue:
        tag = f"Late payment penalty on {bill.number}"
        if Bill.objects.alive().filter(revenue_head=head, period=period, description__startswith=tag).exists():
            skipped += 1
            continue
        amount = q2(bill.outstanding * rate / 100)
        if amount <= 0:
            continue
        Bill.objects.create(account=bill.account, property=bill.property, revenue_head=head, period=period, amount=amount, created_by=user,
                            description=f"{tag} ({rate:g}% of USD {bill.outstanding:,.2f})", due_date=today + timezone.timedelta(days=30))
        bill.account.recalculate()
        created += 1
    audit.log(AuditLog.Action.OTHER, user=user, model_label="finance.Bill",
              message=f"Late payment penalties {period} at {rate:g}%: {created} raised, {skipped} already charged")
    return created, skipped


def settle_paid_items(account):
    """Keep fines, trophy hunts and resource permits in step with their bills (after a receipt or a void)."""
    from .models import Fine

    for fine in Fine.objects.alive().filter(account=account, status__in=[Fine.Status.ISSUED, Fine.Status.PAID, Fine.Status.COURT]).select_related("bill"):
        paid = fine.bill_id and fine.bill.status == Bill.Status.PAID
        if paid and fine.status != Fine.Status.PAID:
            fine.status = Fine.Status.PAID
            fine.save(update_fields=["status", "updated_at"])
        elif not paid and fine.status == Fine.Status.PAID:
            fine.status = Fine.Status.ISSUED
            fine.save(update_fields=["status", "updated_at"])
    from departments.services import settle_stand_fees
    from social.services import settle_paid_items as social_settle

    social_settle(account)
    settle_stand_fees(account)
    settle_certificate_fees(account)


# ------------------------------------------------------------ pay everything
def start_bulk_payment(user, *, bills, amount=None, method="ECOCASH", phone="", channel=Receipt.Channel.PORTAL):
    """One mobile-money prompt for one or several unpaid bills – on one or more of the resident's accounts (stands, shops,
    farms, rented places, fines …). The resident may pay less than the total (what they have today): the money goes to the
    oldest bills first. When it is confirmed a receipt is issued for every bill paid (fully or in part)."""
    from .gateway import get_gateway

    bills = [b for b in bills if b.status in (Bill.Status.UNPAID, Bill.Status.PART_PAID) and b.outstanding > 0]
    if not bills:
        raise ValidationError("There is nothing to pay.")
    mine = set(user.client_accounts.values_list("pk", flat=True))
    if any(b.account_id not in mine for b in bills) and not user.is_staff_member:
        raise PermissionDenied("One of these bills is not on an account linked to your profile.")
    if any(not b.revenue_head.payable_online for b in bills):
        raise ValidationError("One of these charges cannot be paid online.")
    bills.sort(key=lambda b: (b.due_date or date.max, b.created_at))
    total = q2(sum(b.outstanding for b in bills))
    amount = total if amount in (None, "") else q2(amount)
    if amount < 1:
        raise ValidationError("Enter at least USD 1.00.")
    if amount > total:
        raise ValidationError(f"That is more than the USD {total:,.2f} owing on these bills.")
    first = bills[0]
    payment = OnlinePayment.objects.create(account=first.account, user=user, revenue_head=first.revenue_head,
                                           amount=amount, method=method, phone=phone, channel=channel,
                                           provider=settings.PAYMENT_GATEWAY, created_by=user)
    payment.bills.set(bills)
    get_gateway().initiate(payment)
    return payment


def _confirm_bulk(payment, provider_reference):
    remaining = payment.amount
    receipts = []
    for bill in payment.bills.select_related("account", "revenue_head").order_by("due_date", "created_at"):
        bill.refresh_from_db()
        part = min(remaining, bill.outstanding)
        if part <= 0:
            continue
        receipts.append(issue_receipt(payment.user, revenue_head=bill.revenue_head, amount=part, account=bill.account, bill=bill, currency=payment.currency,
                                      method=Receipt.Method.ONLINE, reference=provider_reference or payment.reference, channel=payment.channel,
                                      payer_name=bill.account.name, description=f"Online payment {payment.reference}"))
        remaining -= part
    if remaining > 0:   # a bill was paid at the office meanwhile: the rest stays as credit on the first account
        receipts.append(issue_receipt(payment.user, revenue_head=payment.revenue_head, amount=remaining, account=payment.account,
                                      currency=payment.currency, method=Receipt.Method.ONLINE, reference=provider_reference or payment.reference,
                                      channel=payment.channel, payer_name=payment.account.name, description=f"Online payment {payment.reference} (credit)"))
    payment.receipts.set(receipts)
    return receipts[0]


# ------------------------------------------------------ letters & certificates
# kind: (revenue head, offices that issue it, needs one of the resident's stands, days valid, letter number prefix)
CERTIFICATES = {
    "RESIDENCE": ("CERT-RES", ("ADMIN",), False, 90, "POR"),
    "CLEARANCE": ("CERT-CLR", ("FINANCE",), True, 90, "RCC"),
    "OWNERSHIP": ("CERT-OWN", ("ADMIN", "GROWTH"), True, 180, "SOL"),
    "CESSION": ("CESSION", ("ADMIN", "GROWTH"), True, None, "CES"),
    "BURIAL": ("BURIAL", ("SOCIAL",), False, 30, "BUR"),
}


# Burial orders are no longer requested here (old ones still open and print).
REQUESTABLE_CERTIFICATES = ("RESIDENCE", "CLEARANCE", "OWNERSHIP", "CESSION")
# Issued straight away once requested (and paid, if a fee is set) – no officer approval.
AUTO_ISSUED_CERTIFICATES = ("RESIDENCE",)


def certificate_offices(kind):
    return CERTIFICATES[kind][1]


def can_issue_certificate(user, cert):
    return user.has_cap("certificates.issue") and (user.department in CERTIFICATES[cert.kind][1] or user.department == "EXEC")


def request_certificate(user, *, kind, property=None, purpose="", address="", ward=None, other_party_name="", other_party_id="", event_date=None,
                        place="", req_id=None, beneficiary=None, subject_name="", subject_id="", subject_phone="", subject_relationship="",
                        for_self=False):
    from .models import CertificateRequest, RevenueHead, Tenancy

    if not user.is_client:
        raise PermissionDenied("Only residents can request letters and certificates here.")
    if kind not in REQUESTABLE_CERTIFICATES:
        raise ValidationError("Choose the letter or certificate you need.")
    head_code, _offices, needs_property, _days, _prefix = CERTIFICATES[kind]
    owned = Property.objects.alive().filter(account__portal_users=user)
    if property is not None and not owned.filter(pk=property.pk).exists():
        rented = Tenancy.objects.filter(user=user, property=property, is_active=True, is_deleted=False).exists()
        if not (kind == "RESIDENCE" and rented):
            raise PermissionDenied("That stand is not linked to your profile.")
    if needs_property and property is None:
        raise ValidationError("Enter your stand number.")
    if kind == "CLEARANCE" and property.account.balance > 0:
        raise ValidationError(f"Account {property.account.account_number} owes USD {property.account.balance:,.2f}. Pay it first, then ask for the clearance.")
    if kind == "CESSION" and not (other_party_name and other_party_id):
        raise ValidationError("Enter the new owner's name and National ID.")
    if kind == "BURIAL" and not (other_party_name and event_date and place):
        raise ValidationError("Enter the name of the deceased, the date of death and the cemetery.")
    if kind == "RESIDENCE" and not (address or property):
        raise ValidationError("Enter where you live.")
    # Proof of residence for someone on the stand: a saved beneficiary, or a new person (saved to the stand for next time).
    if kind == "RESIDENCE" and for_self:
        subject_name = (subject_name or user.get_full_name()).strip()
        subject_id = (subject_id or user.national_id or "").strip().upper()
        subject_phone, subject_relationship, beneficiary = subject_phone or user.phone, "", None
        if not (subject_name and subject_id):
            raise ValidationError("Enter the name, surname and ID number.")
    elif kind == "RESIDENCE" and (beneficiary is not None or subject_name):
        if property is None:
            raise ValidationError("Enter the number of the stand the person lives at (it must be registered to you).")
        if beneficiary is not None and beneficiary.property_id != property.pk:
            raise ValidationError("That person is not listed on this stand.")
        if beneficiary is not None and subject_name and (subject_name != beneficiary.full_name or (subject_id and subject_id != beneficiary.national_id)):
            beneficiary = save_stand_beneficiary(user, property, full_name=subject_name, relationship=beneficiary.relationship,
                                                 national_id=subject_id or beneficiary.national_id, phone=subject_phone or beneficiary.phone,
                                                 date_of_birth=beneficiary.date_of_birth, lives_here=beneficiary.lives_here, ben_id=beneficiary.pk)
        if beneficiary is None:
            beneficiary = save_stand_beneficiary(user, property, full_name=subject_name, relationship=subject_relationship or "OTHER",
                                                 national_id=subject_id, phone=subject_phone)
        subject_name, subject_id = beneficiary.full_name, beneficiary.national_id
        subject_phone, subject_relationship = beneficiary.phone, beneficiary.get_relationship_display().split(" (")[0]
        if not subject_id:
            raise ValidationError("Enter the person's National ID.")
    else:
        beneficiary, subject_name, subject_id, subject_phone, subject_relationship = None, "", "", "", ""
    if kind == "RESIDENCE" and subject_id:
        pass
    account = property.account if property is not None and owned.filter(pk=property.pk).exists() else client_own_account(user)
    kwargs = {"id": req_id} if req_id else {}
    c = CertificateRequest.objects.create(kind=kind, user=user, account=account, property=property, applicant_name=user.get_full_name() or user.username,
                                          national_id=user.national_id, phone=user.phone, address=address or (str(property) if property else ""),
                                          ward=ward or user.ward, purpose=purpose, other_party_name=other_party_name, other_party_id=other_party_id,
                                          event_date=event_date or None, place=place, beneficiary=beneficiary, subject_name=subject_name,
                                          subject_id=subject_id, subject_phone=subject_phone, subject_relationship=subject_relationship,
                                          created_by=user, **kwargs)
    head = RevenueHead.objects.filter(code=head_code, is_active=True).first()
    if head and head.default_amount > 0:
        c.fee_bill = Bill.objects.create(account=account, revenue_head=head, amount=head.default_amount, created_by=user,
                                         description=f"{c.get_kind_display()} {c.reference}", due_date=timezone.localdate() + timezone.timedelta(days=30))
        c.save(update_fields=["fee_bill", "updated_at"])
        account.recalculate()
    else:
        _certificate_to_office(c)
    audit.log(AuditLog.Action.CREATE, c, user=user, message=f"Requested {c.get_kind_display()}")
    return c


def _certificate_to_office(c):
    from .models import CertificateRequest

    c.status = CertificateRequest.Status.PROCESSING
    c.save(update_fields=["status", "updated_at"])
    if c.kind in AUTO_ISSUED_CERTIFICATES:
        _issue_certificate(c, None)
        return
    officers = [u for u in User.objects.filter(is_active=True, user_type=User.UserType.STAFF, department__in=CERTIFICATES[c.kind][1])
                if u.has_cap("certificates.issue")]
    notify(officers, f"{c.get_kind_display()} to issue: {c.reference}", f"{c.applicant_name} – {c.purpose or c.address}",
           f"/staff/finance/certificates/{c.pk}/")


def settle_certificate_fees(account):
    from .models import CertificateRequest

    for c in CertificateRequest.objects.alive().filter(account=account, status=CertificateRequest.Status.FEE_DUE, fee_bill__status=Bill.Status.PAID):
        _certificate_to_office(c)


@transaction.atomic
def _issue_certificate(c, user, note=""):
    """Give the letter its number and validity and tell the resident it is ready."""
    from core.messaging import notify_client

    from .models import CertificateRequest

    _head, _offices, _needs, days, prefix = CERTIFICATES[c.kind]
    c.status, c.number = CertificateRequest.Status.ISSUED, SequenceCounter.next(prefix)
    c.valid_until = timezone.localdate() + timezone.timedelta(days=days) if days else None
    c.decided_by, c.decided_at, c.decision_note = user, timezone.now(), note
    c.save()
    notify_client(users=[c.user] if c.user_id else [], phone=c.phone, subject=f"{c.get_kind_display()} {c.number} issued",
                  body=f"Reference {c.reference}." + (f" Valid until {c.valid_until:%d %b %Y}." if c.valid_until else ""),
                  account_number=c.account.account_number, sent_by=user)
    audit.log(AuditLog.Action.APPROVE, c, user=user, message="issue" + (f": {note}" if note else " (automatic)" if user is None else ""))
    return c


def certificate_action(user, c, action, note=""):
    from core.messaging import notify_client

    from .models import CertificateRequest

    if not can_issue_certificate(user, c):
        raise PermissionDenied("Your office does not issue this letter / certificate.")
    if c.status != CertificateRequest.Status.PROCESSING:
        raise ValidationError("Only a request whose fee is paid can be issued or rejected.")
    if action == "issue":
        if c.kind == "CLEARANCE" and c.property.account.balance > 0:
            raise ValidationError(f"Account {c.property.account.account_number} owes USD {c.property.account.balance:,.2f} – no clearance until it is paid.")
        return _issue_certificate(c, user, note)
    elif action == "reject":
        if not note:
            raise ValidationError("Give the reason.")
        c.status = CertificateRequest.Status.REJECTED
        subject, body = f"{c.get_kind_display()} {c.reference} not issued", note
    else:
        raise ValidationError("Unknown action.")
    c.decided_by, c.decided_at, c.decision_note = user, timezone.now(), note
    c.save()
    notify_client(users=[c.user] if c.user_id else [], phone=c.phone, subject=subject, body=body, account_number=c.account.account_number, sent_by=user)
    audit.log(AuditLog.Action.APPROVE if action == "issue" else AuditLog.Action.REJECT, c, user=user, message=f"{action}: {note}")
    return c



# ------------------------------------------------------- stand beneficiaries
STAND_STAFF_CAPS = ("accounts.manage", "growth.manage", "land.manage")
STAND_VIEW_CAPS = STAND_STAFF_CAPS + ("finance.view_all", "land.view", "claims.review", "certificates.issue", "receipt.create")


def clean_stand_number(value):
    """"Stand 612", " 612 " and "stand no. 612" are all stand 612."""
    v = " ".join((value or "").split())
    for prefix in ("stand number", "stand no.", "stand no", "stand"):
        if v.lower().startswith(prefix + " "):
            v = v[len(prefix) + 1:]
            break
    return v.strip().upper()


def find_my_stand(user, stand_number):
    """The stand a resident typed: one they own (billed to its account) or rent (billed to their own account).
    Returns (property, account), or (None, None) when the number is not one of theirs."""
    from .models import Tenancy

    num = clean_stand_number(stand_number)
    if not num:
        return None, None
    owned = Property.objects.alive().filter(account__portal_users=user, stand_number__iexact=num).select_related("account").first()
    if owned is not None:
        return owned, owned.account
    t = Tenancy.objects.filter(user=user, is_active=True, is_deleted=False, property__stand_number__iexact=num).select_related("property", "tenant").first()
    if t is not None:
        return t.property, t.tenant
    return None, None


def not_my_stand(stand_number):
    return ValidationError(f"Stand {clean_stand_number(stand_number)} is not registered to you. Register it under My stands & shops first.")


def certificate_stand(user, kind, stand_number, address=""):
    """Typed stand number -> (property, address) for a letter request. A proof of residence can name a stand that is not
    registered to the resident (it is written as their address); the other letters need one of their own stands."""
    if not clean_stand_number(stand_number):
        return None, address
    prop, _account = find_my_stand(user, stand_number)
    if prop is not None:
        return prop, address
    if kind == "RESIDENCE":
        where = f"Stand {clean_stand_number(stand_number)}"
        return None, f"{where}, {address}" if address else where
    raise not_my_stand(stand_number)


OPEN_BILL = ("UNPAID", "PART")


def my_properties(user):
    """Every property a resident holds – owned (on a linked account), rented or leased from the council – with its
    bills, payments and outstanding balance."""
    from .models import Lease, Tenancy

    accounts = list(user.client_accounts.alive())
    rows, seen = [], set()

    def add(prop, role, account):
        if (prop.pk, account.pk) in seen:
            return
        seen.add((prop.pk, account.pk))
        bills = list(Bill.objects.alive().filter(account=account, property=prop).exclude(status=Bill.Status.CANCELLED)
                     .select_related("revenue_head").order_by("-issue_date", "-created_at"))
        receipts = list(Receipt.objects.alive().filter(bill__in=bills).exclude(status=Receipt.Status.VOIDED)
                        .select_related("revenue_head").order_by("-created_at"))
        open_bills = [b for b in bills if b.status in OPEN_BILL and b.outstanding > 0]
        rows.append({"property": prop, "role": role, "account": account, "bills": bills, "receipts": receipts, "open_bills": open_bills,
                     "outstanding": sum((b.outstanding for b in open_bills), ZERO_D),
                     "open_ids": ",".join(str(b.pk) for b in open_bills)})

    for prop in Property.objects.alive().filter(account__in=accounts).select_related("account", "area").order_by("stand_number"):
        add(prop, "Owner", prop.account)
    for t in Tenancy.objects.filter(user=user, is_active=True, is_deleted=False).select_related("property__area", "tenant"):
        add(t.property, "Tenant", t.tenant)
    for lease in Lease.objects.alive().filter(lessee__in=accounts).select_related("premises__area", "lessee"):
        add(lease.premises, f"Lease {lease.number}", lease.lessee)
    return rows


def other_open_bills(user):
    """Unpaid bills that do not belong to a property: fines, permits, certificates, plan and application fees."""
    return list(Bill.objects.alive().filter(account__in=user.client_accounts.alive(), property__isnull=True, status__in=OPEN_BILL)
                .select_related("revenue_head", "account").order_by("due_date"))


def stands_of(user):
    """Stands a resident may keep beneficiaries for: the ones they own and the ones they rent."""
    from .models import Tenancy

    rented = Tenancy.objects.filter(user=user, is_active=True, is_deleted=False).values("property")
    return Property.objects.alive().filter(Q(account__portal_users=user) | Q(pk__in=rented)).distinct()


def _check_stand(user, prop):
    if user.is_client:
        if not stands_of(user).filter(pk=prop.pk).exists():
            raise PermissionDenied("That stand is not linked to your profile.")
    elif not user.has_cap(*STAND_STAFF_CAPS):
        raise PermissionDenied("You cannot change stand records.")


def save_stand_beneficiary(user, prop, *, full_name, relationship, national_id="", phone="", date_of_birth=None, lives_here=True, notes="", ben_id=None):
    from .models import StandBeneficiary

    _check_stand(user, prop)
    full_name = (full_name or "").strip()
    if not full_name:
        raise ValidationError("Enter the person's full name.")
    if relationship not in StandBeneficiary.Relationship.values:
        raise ValidationError("Choose how the person is related to you.")
    b = StandBeneficiary.objects.alive().filter(pk=ben_id, property=prop).first() if ben_id else None
    if b is None and national_id:
        b = StandBeneficiary.objects.alive().filter(property=prop, national_id__iexact=national_id.strip(), is_active=True).first()
    fields = dict(full_name=full_name, relationship=relationship, national_id=(national_id or "").strip().upper(), phone=phone or "",
                  date_of_birth=date_of_birth or None, lives_here=bool(lives_here), notes=notes or "", is_active=True)
    if b is None:
        kwargs = {"id": ben_id} if ben_id else {}
        b = StandBeneficiary.objects.create(property=prop, added_by=user, created_by=user, **fields, **kwargs)
        audit.log(AuditLog.Action.CREATE, b, user=user, message=f"Beneficiary added to {prop}")
    else:
        for k, v in fields.items():
            setattr(b, k, v)
        b.save()
        audit.log(AuditLog.Action.UPDATE, b, user=user, message=f"Beneficiary updated on {prop}")
    return b


def remove_stand_beneficiary(user, b):
    _check_stand(user, b.property)
    b.is_active = False
    b.save(update_fields=["is_active", "updated_at"])
    audit.log(AuditLog.Action.DELETE, b, user=user, message=f"Beneficiary removed from {b.property}")
    return b



LETTER_TITLES = {"RESIDENCE": ("Proof of residence", "letter"), "CLEARANCE": ("Rates clearance certificate", "certificate"),
                 "OWNERSHIP": ("Confirmation of stand ownership", "letter"), "CESSION": ("Approval of cession (transfer) of stand", "letter"),
                 "BURIAL": ("Burial order", "order")}


def licence_context(lic, request):
    """Everything the printable A4 licence shows (staff site, residents' portal and the client app)."""
    from django.templatetags.static import static
    from django.urls import reverse

    today = timezone.localdate()
    valid = lic.status == Licence.Status.ISSUED and lic.expiry_date and lic.expiry_date >= today
    word = "VALID" if valid else ("EXPIRED" if lic.status in (Licence.Status.ISSUED, Licence.Status.EXPIRED) else lic.get_status_display().upper())
    receipts = list(Receipt.objects.alive().filter(bill=lic.bill, status__in=Receipt.COUNTABLE).values_list("number", flat=True)) if lic.bill_id else []
    area = lic.property.area if lic.property_id and lic.property.area_id else None
    centre = (f"{area.parent.name} – {area.name}" if area.parent_id else area.name) if area else ""
    ward = lic.ward or (lic.property.ward if lic.property_id else None)
    law = {"SHOP": "the Shop Licences Act [Chapter 14:17] and the Council's by-laws",
           "LIQUOR": "the Liquor Act [Chapter 14:12] (Council recommendation to the Liquor Licensing Board) and the Council's by-laws",
           "HEALTH": "the Public Health Act [Chapter 15:17] and the Council's public health by-laws"}.get(
        lic.licence_type, "the Rural District Councils Act [Chapter 29:13] and the Council's trading by-laws")
    prop = lic.property if lic.property_id else None
    nature = (prop.business_type.name if prop and prop.business_type_id else "") or lic.business_activity or lic.get_licence_type_display().replace(" licence", "").replace(" Licence", "")
    from social.services import _post_holder
    signer = (lic.approved_by.get_full_name() or lic.approved_by.username) if lic.approved_by_id else _post_holder("TREASURER")
    return {"lic": lic, "valid": valid, "status_word": word, "receipts": receipts, "centre": centre, "ward": ward, "law": law, "nature": nature,
            "signer": signer,
            "logo": request.build_absolute_uri(static("img/logo.png")), "COUNCIL": settings.COUNCIL,
            "verify_url": request.build_absolute_uri(reverse("licence_verify")) + f"?number={lic.number}"}


def letter_context(c, request):
    from django.templatetags.static import static

    from django.urls import reverse

    title, noun = LETTER_TITLES[c.kind]
    number = c.number or c.reference
    return {"c": c, "title": title, "noun": noun, "logo": request.build_absolute_uri(static("img/logo.png")), "COUNCIL": settings.COUNCIL,
            "verify_url": request.build_absolute_uri(reverse("letter_verify")) + f"?number={number}",
            "holder": c.property.account.name if c.property_id else c.account.name}


def verify_letter(number):
    """(letter, valid) for the public check of a letter or certificate number – no personal details beyond the name."""
    from .models import CertificateRequest

    number = (number or "").strip()[:40]
    if not number:
        return None, False
    c = CertificateRequest.objects.alive().filter(number__iexact=number, status=CertificateRequest.Status.ISSUED).first()
    valid = bool(c and (c.valid_until is None or c.valid_until >= timezone.localdate()))
    return c, valid


# ------------------------------------------------------- requisition tracker
def _names(people):
    return ", ".join(sorted({p.get_full_name() or p.username for p in people}))


def requisition_holders(req):
    """(where the requisition is now, [officers holding it])."""
    from accounts.models import User

    staff = User.objects.filter(user_type=User.UserType.STAFF, is_active=True)
    S = Requisition.Status
    if req.status == S.DRAFT:
        return "Requester", [req.requested_by]
    if req.status == S.SUBMITTED:
        return "Head of Department's Office", [u for u in staff.filter(department=req.department) if u.is_head]
    if req.status in STAGES:
        cap, _n, label = STAGES[req.status]
        return label, [u for u in staff if u.has_cap(cap) and u.pk != req.requested_by_id]
    po = getattr(req, "purchase_order", None)
    if req.is_ready_for_order and po is None:
        return "Procurement Office", [u for u in staff if u.has_cap("procurement.order")]
    if po is not None:
        if po.status == PurchaseOrder.Status.ISSUED:
            return "Procurement Office", [u for u in staff if u.has_cap("procurement.order")]
        v = po.vouchers.exclude(status__in=[PaymentVoucher.Status.REJECTED, PaymentVoucher.Status.CANCELLED]).first()
        if po.status == PurchaseOrder.Status.DELIVERED and v is None:
            return "Accounts Office", [u for u in staff if u.has_cap("voucher.prepare")]
        if v is not None and v.status != PaymentVoucher.Status.PAID:
            from workflow.funds import _voucher_holders

            return _voucher_holders(v)
    return req.get_status_display(), []


def requisition_where(req):
    label, _people = requisition_holders(req)
    return label


def requisition_route(req):
    """Rows for the "track requisition" view: label, state (done | current | waiting | rejected), who, when, note."""
    S = Requisition.Status
    recs = list(ApprovalRecord.for_object(req))
    rows = []
    sub = next((r for r in recs if r.decision == "SUBMITTED"), None)
    rows.append({"label": "Submitted", "state": "done" if sub or req.status != S.DRAFT else "current",
                 "who": req.requested_by, "when": sub.timestamp if sub else req.created_at, "note": ""})
    here, people = requisition_holders(req)
    for st in REQUISITION_ORDER:
        cap, _n, label = STAGES[st]
        if st == S.ADMIN_APPROVED and not req.needs_ceo:
            continue
        r = next((x for x in reversed(recs) if x.stage == label), None)
        if req.status == st:
            rows.append({"label": label, "state": "current", "who": _names(people), "when": req.updated_at, "note": ""})
        elif r:
            state = {"REJECTED": "rejected", "SKIPPED": "skipped"}.get(r.decision, "done")
            rows.append({"label": label, "state": state, "who": r.user if state != "skipped" else "—", "when": r.timestamp,
                         "note": r.comment})
        else:
            rows.append({"label": label, "state": "waiting", "who": "", "when": None, "note": ""})
    if req.status in (S.REJECTED, S.CANCELLED):
        return rows
    po = getattr(req, "purchase_order", None)
    ready = req.is_ready_for_order or req.status == S.ORDERED
    rows.append({"label": "Procurement Office – purchase order", "state": "done" if po else ("current" if ready else "waiting"),
                 "who": (po.supplier.name if po else (_names(people) if ready else "")), "when": po.created_at if po else None,
                 "note": po.number if po else ""})
    delivered = po is not None and po.status in (PurchaseOrder.Status.DELIVERED, PurchaseOrder.Status.PAID)
    rows.append({"label": "Procurement Office – goods received", "state": "done" if delivered else ("current" if po else "waiting"),
                 "who": (po.received_by if delivered else (_names(people) if po else "")), "when": po.delivered_at if delivered else None, "note": ""})
    v = po.vouchers.exclude(status__in=[PaymentVoucher.Status.REJECTED, PaymentVoucher.Status.CANCELLED]).first() if po else None
    vrecs = {r.stage: r for r in ApprovalRecord.for_object(v)} if v else {}
    found_current = False
    for label, stage in (("Accounts Office – payment voucher", "Preparation"), ("CEO's Office – voucher approval", "Authorisation (CEO)"),
                         ("Treasurer's Office – voucher approval", "Approval (Treasurer)"), ("Cash Office – supplier paid", "Payment")):
        r = vrecs.get(stage)
        if r:
            rows.append({"label": label, "state": "done", "who": r.user, "when": r.timestamp, "note": v.number if stage == "Preparation" else r.comment})
        elif delivered and not found_current:
            found_current = True
            rows.append({"label": label, "state": "current", "who": _names(people), "when": None, "note": ""})
        else:
            rows.append({"label": label, "state": "waiting", "who": "", "when": None, "note": ""})
    return rows



# ------------------------------------------------------------ registering a business (office or field)
@transaction.atomic
def register_business(user, *, owner_name, phone="", id_number="", account_type="BUS", area, stand_number, business_name="", business_type=None,
                      land_use="COM", gps="", size_sqm=None):
    """A shop or business found at a business centre is put on the council's books in one step: the owner's account (found by
    National ID / registration number, or opened), the stand with its business type (which sets the licence fee and rates),
    and an SMS to the owner with the account number and property code to link it in the residents' app."""
    from core.messaging import notify_client

    from .models import BusinessType, TradingArea

    _require(user, "accounts.manage")
    owner_name, stand_number = (owner_name or "").strip(), (stand_number or "").strip().upper()
    if not owner_name or not stand_number:
        raise ValidationError("Enter the owner's name and the stand number.")
    if not isinstance(area, TradingArea):
        area = TradingArea.objects.alive().filter(pk=area).first()
    if area is None:
        raise ValidationError("Choose the business centre.")
    bt = None
    if business_type:
        bt = business_type if isinstance(business_type, BusinessType) else BusinessType.objects.alive().filter(pk=business_type, is_active=True).first()
        if bt is None:
            raise ValidationError("Choose a valid type of business.")
    taken = Property.objects.alive().filter(location=area.name, stand_number__iexact=stand_number).select_related("account").first()
    if taken:
        raise ValidationError(f"Stand {stand_number} at {area.name} is already registered to {taken.account.name} ({taken.account.account_number}).")
    id_number = (id_number or "").strip().upper()
    acc = ClientAccount.objects.alive().filter(id_number__iexact=id_number).first() if id_number else None
    opened = acc is None
    if acc is None:
        acc = ClientAccount.objects.create(name=owner_name, account_type=account_type or "BUS", phone=(phone or "").strip(), id_number=id_number,
                                           ward=area.ward, created_by=user)
    prop = Property(account=acc, area=area, stand_number=stand_number, location=area.name, ward=area.ward, land_use=land_use or "COM",
                    business_name=(business_name or "").strip(), business_type=bt, gps=(gps or "").strip(), size_sqm=size_sqm or None,
                    created_by=user)
    prop.full_clean(exclude=["account", "link_code"])
    prop.save()
    audit.log(AuditLog.Action.CREATE, prop, user=user, message=f"Business registered: {prop} on {acc.account_number}"
              + (" (new account)" if opened else ""))
    if bt and not user.has_cap("licence.approve", "billing.run"):
        notify(users_with_cap("licence.approve", "FINANCE"), f"Business type set: {prop}",
               f"{user.get_full_name()} registered stand {stand_number} ({prop.business_name or 'no trading name'}) as '{bt.name}' – "
               f"licence fee USD {bt.licence_fee}. Check it is correct.", f"/staff/finance/accounts/{acc.pk}/")
    if acc.phone:
        notify_client(users=list(acc.portal_users.all()), phone=acc.phone, sent_by=user, campaign="Business registration",
                      subject=f"Registered with Chipinge RDC – {prop.business_name or 'stand ' + stand_number}",
                      body=f"Stand {stand_number}, {area.name} is registered on council account {acc.account_number}. "
                           f"Property code {prop.link_code_display} – use it to see your bills and pay in the Chipinge RDC app.")
    return prop
