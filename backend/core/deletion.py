"""Deleting records – one set of rules for the staff site, the residents' website and both apps.

* Records are never erased: a delete marks the record deleted (``soft_delete``), the phones drop it at the next sync and the
  audit trail keeps who deleted what and when.
* Residents delete their own items until the council acts on them (or they are paid).
* Staff delete records in the registers they manage.
* Money and legal records (receipts, bills, vouchers, payslips, fines, issued licences and letters …) are never deleted –
  they are voided, cancelled or waived instead, so the books always balance.
* Deleting an application cancels its unpaid bill; anything already paid cannot be deleted.
* A record that other records still point to (an account with bills, a road with work orders …) cannot be deleted until
  those are dealt with – the message says what is linked.
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models, transaction
from django.utils import timezone

from . import audit
from .models import AuditLog, SyncModel

# ------------------------------------------------------------------ never deleted, and what to do instead
NEVER = {
    "finance.Receipt": "Receipts cannot be deleted. Ask for the receipt to be voided – a second officer confirms it.",
    "finance.Bill": "Bills cannot be deleted. Cancel the bill instead (or raise a credit if it has payments).",
    "finance.CashUp": "Cash-ups cannot be deleted. Ask the supervisor to query it instead.",
    "finance.PurchaseOrder": "Purchase orders cannot be deleted. Cancel the order instead.",
    "finance.PaymentVoucher": "Payment vouchers cannot be deleted. Reject or cancel the voucher instead.",
    "finance.OnlinePayment": "Payments cannot be deleted.",
    "finance.Fine": "Fines cannot be deleted. A supervisor can waive the fine instead.",
    "payroll.SalaryPayment": "Salary payments cannot be deleted.",
    "departments.StoreMovement": "Stores entries cannot be deleted. Record a stock-take adjustment instead.",
    "social.Extraction": "The collection register cannot be changed once recorded.",
    "finance.RevenueHead": "Revenue heads are part of the books. Switch the head off (not active) instead.",
    "finance.BankAccount": "Bank accounts are part of the books. Switch the account off (not active) instead.",
    "finance.BudgetLine": "Budget lines are part of the approved budget and cannot be deleted.",
    "payroll.TaxTable": "Tax tables are kept for past payroll. Add a new table instead.",
}

# ------------------------------------------------------------------ staff registers: the cap that manages them
MANAGE = {
    "departments.AvailableStand": ("stands.manage",), "departments.StandLayout": ("stands.manage",),
    "departments.DevelopmentInspection": ("stands.manage",), "departments.Road": ("roads.manage",), "departments.PublicLight": ("lighting.manage",),
    "departments.WorkOrder": ("works.manage",), "departments.RecordFile": ("records.manage",), "social.HealthInspection": ("health.manage",),
    "social.SanitationFacility": ("sanitation.manage",), "social.SocialFacility": ("facilities.manage",), "departments.LandParcel": ("land.manage",),
    "departments.Engagement": ("engagements.manage",), "departments.PublicNotice": ("notices.manage",),
    "departments.AuditEngagement": ("auditplan.manage",), "departments.StaffRecord": ("hr.manage",), "departments.Vehicle": ("fleet.manage",),
    "departments.VehicleTrip": ("fleet.manage",), "departments.FuelIssue": ("fleet.manage",), "departments.SupplierQuotation": ("quotations.manage",),
    "departments.Vacancy": ("recruitment.manage",), "departments.Applicant": ("recruitment.manage",), "departments.StaffTraining": ("training.manage",),
    "departments.DisciplinaryCase": ("discipline.manage",), "departments.Councillor": ("councillors.manage",),
    "departments.Burial": ("burials.manage",), "departments.ImpoundedAnimal": ("pound.manage",), "departments.DipTank": ("diptanks.manage",),
    "departments.StoreItem": ("stores.manage",), "departments.Appointment": ("diary.manage",),
    "departments.Asset": ("assets.manage",), "departments.AssetMaintenance": ("assets.manage",), "departments.Risk": ("risks.manage",),
    "departments.CouncilMeeting": ("meetings.manage",), "social.WildlifeRecord": ("wildlife.manage",), "social.HuntingQuota": ("hunts.manage",),
    "social.Farm": ("farms.manage",), "social.WaterPoint": ("water.manage",), "finance.Supplier": ("supplier.manage",),
    "finance.TradingArea": ("areas.manage",), "finance.BusinessType": ("licence.manage",), "finance.Offence": ("offences.manage",),
    "finance.ClientAccount": ("accounts.manage",), "finance.Property": ("accounts.manage",), "finance.Lease": ("leases.manage",),
    "finance.Tenancy": ("leases.manage", "accounts.manage"), "payroll.SalaryProfile": ("payroll.manage",),
}

# children that belong to their parent and go with it (other linked records block the delete)
OWNED_CHILDREN = {"departments.PlanFile", "workflow.TaskComment", "workflow.MemoReply", "departments.AssetMaintenance",
                  "finance.StandBeneficiary", "core.Notification"}

PAID = ("PART", "PAID")


def _label(obj):
    return obj._meta.label


def _bills(obj):
    """Bills this record raised (fee bill, deposit bill …)."""
    from finance.models import Bill

    out = []
    for f in obj._meta.fields:
        if isinstance(f, models.ForeignKey) and f.related_model is Bill:
            b = getattr(obj, f.name)
            if b is not None and not b.is_deleted:
                out.append(b)
    return out


def _paid(obj):
    return any(b.status in PAID or b.amount_paid > 0 for b in _bills(obj))


def _holder_users(account):
    return account.portal_users.all() if account is not None else []


def _mine_by_account(user, account):
    return account is not None and account.portal_users.filter(pk=user.pk).exists()


# ------------------------------------------------------------------ per-record rules: "" = may delete, else the reason
def _status_rule(owner_attr, owner_states, staff_caps=(), staff_states=None, *, waiting_word="the council has started on it"):
    def rule(user, obj):
        st = getattr(obj, "status", "")
        owner = getattr(obj, owner_attr, None) if owner_attr else None
        if owner is not None and owner.pk == user.pk:
            return "" if st in owner_states else f"It can no longer be deleted – {waiting_word}."
        if staff_caps and user.has_cap(*staff_caps):
            if staff_states is None or st in staff_states:
                return ""
            return f"It can no longer be deleted at this stage ({obj.get_status_display()})."
        return "You cannot delete this."
    return rule


def _notification(user, obj):
    return "" if obj.recipient_id == user.pk else "You cannot delete this."


def _complaint(user, obj):
    if obj.client_id == user.pk:
        return "" if obj.status == "RECEIVED" and not obj.assigned_to_id else "It can no longer be deleted – the council is already dealing with it."
    if user.has_cap("complaints.manage"):
        return "" if obj.status not in ("RESOLVED", "CLOSED") else "Resolved complaints are kept on record."
    return "You cannot delete this."


def _service_request(user, obj):
    if obj.reporter_id == user.pk:
        return "" if obj.status == "REPORTED" and not obj.assigned_to_id else "It can no longer be deleted – the council is already dealing with it."
    if user.has_cap("complaints.manage"):
        return "" if obj.status in ("REPORTED", "ASSIGNED", "REJECTED") else "It can no longer be deleted at this stage."
    return "You cannot delete this."


def _permit(user, obj):
    early = ("APPLIED", "APPROVED")
    if _mine_by_account(user, obj.holder):
        return "" if obj.status in early else "An issued permit is kept on record and cannot be deleted."
    if user.has_cap("permits.manage"):
        return "" if obj.status in early + ("REJECTED",) else "An issued permit is kept on record. Suspend it instead."
    return "You cannot delete this."


def _certificate(user, obj):
    if obj.status == "ISSUED":
        return "An issued letter is kept on record and cannot be deleted."
    if obj.user_id == user.pk:
        return "" if obj.status in ("FEE_DUE", "PROCESSING") else "It can no longer be deleted."
    return "" if user.has_cap("certificates.issue") else "You cannot delete this."


def _plan_file(user, obj):
    plan = obj.plan
    if plan.status not in ("SUBMITTED", "REVIEW") and not user.has_cap("plans.review"):
        return "Files cannot be removed once the plan has been decided."
    if obj.uploaded_by_id == user.pk or plan.applicant_id == user.pk or user.has_cap("plans.review"):
        return ""
    return "You cannot delete this."


def _beneficiary(user, obj):
    acc = obj.property.account if obj.property_id else None
    if _mine_by_account(user, acc) or user.has_cap("accounts.manage"):
        return ""
    return "You cannot delete this."


def _own(attr):
    def rule(user, obj):
        return "" if getattr(obj, f"{attr}_id") == user.pk else "Only the person who added it can delete it."
    return rule


def _phone_message(user, obj):
    return "" if user.pk in (obj.taken_by_id, obj.for_user_id) else "You cannot delete this."


def _task(user, obj):
    if obj.assigned_by_id == user.pk and obj.status in ("OPEN", "CANCELLED"):
        return ""
    if obj.assigned_by_id == user.pk:
        return "The task has been started – cancel it instead."
    return "Only the person who gave the task can delete it."


def _attachment(user, obj):
    return "" if obj.uploaded_by_id == user.pk or user.has_cap("correspondence.manage") else "Only the person who attached it can delete it."


def _meeting(user, obj):
    if not user.has_cap("meetings.manage"):
        return "You cannot delete this."
    return "" if obj.status in ("SCHEDULED", "CANCELLED") else "A meeting that was held is kept on record."


def _payslip(user, obj):
    if not user.has_cap("payroll.manage"):
        return "You cannot delete this."
    return "" if obj.status in ("DRAFT", "CANCELLED") else "Approved or paid payslips cannot be deleted."


def _trophy_hunt(user, obj):
    if not user.has_cap("hunts.manage"):
        return "You cannot delete this."
    return "" if obj.status in ("BOOKED", "CANCELLED") else "A hunt that took place is kept on record."


RULES = {
    "core.Notification": _notification,
    "workflow.Complaint": _complaint,
    "workflow.ServiceRequest": _service_request,
    "social.ResourcePermit": _permit,
    "finance.CertificateRequest": _certificate,
    "departments.PlanFile": _plan_file,
    "finance.StandBeneficiary": _beneficiary,
    "departments.StandApplication": _status_rule("applicant", ("FEE_DUE",), ("stands.manage",), ("FEE_DUE", "RECEIVED", "SHORTLISTED", "REJECTED", "WITHDRAWN"),
                                                 waiting_word="the application fee has been paid"),
    "departments.BuildingPlan": _status_rule("applicant", ("SUBMITTED",), ("plans.review",), ("SUBMITTED", "REJECTED"),
                                             waiting_word="the council is already reviewing it"),
    "finance.Licence": _status_rule("applicant", ("APPLIED",), ("licence.manage",), ("APPLIED", "INSPECTION", "INSPECTED", "FAILED", "REJECTED"),
                                    waiting_word="the council has started on it"),
    "finance.AccountClaim": _status_rule("user", ("PENDING",), ("claims.review", "accounts.manage"), ("PENDING", "REJECTED"),
                                         waiting_word="it has been decided"),
    "departments.LeaveRequest": _status_rule("employee", ("PENDING", "CANCELLED"), waiting_word="it has been decided – cancel it instead"),
    "finance.Requisition": _status_rule("requested_by", ("DRAFT", "SUBMITTED", "REJECTED", "CANCELLED"),
                                        waiting_word="it has been approved – cancel it instead"),
    "workflow.FundsRequest": _status_rule("requested_by", ("DRAFT", "RETURNED", "REJECTED", "CANCELLED"),
                                          waiting_word="it is going through approval – cancel it instead"),
    "departments.ICTTicket": _status_rule("raised_by", ("OPEN",), ("ict.manage",), waiting_word="ICT is already working on it"),
    "departments.Incident": _status_rule("reported_by", ("REPORTED",), ("incidents.manage",), waiting_word="the council is already responding"),
    "departments.CommunityActivity": _status_rule("officer", ("PLANNED", "CANCELLED"), ("activities.manage",), ("PLANNED", "CANCELLED"),
                                                  waiting_word="it has been done"),
    "departments.Project": _status_rule(None, (), ("projects.manage",), ("PLANNED", "SUSPENDED")),
    "departments.AuditFinding": _status_rule("auditor", ("OPEN",), ("audit.findings_manage",), ("OPEN",), waiting_word="it has been responded to"),
    "departments.Resolution": _status_rule(None, (), ("meetings.manage",), ("PENDING", "RESCINDED")),
    "departments.Policy": _status_rule(None, (), ("policies.manage",), ("DRAFT", "CONSULT", "RETIRED")),
    "departments.CouncilMeeting": _meeting,
    "workflow.Correspondence": _status_rule(None, (), ("correspondence.manage",), ("RECEIVED", "ASSIGNED")),
    "workflow.Memo": _status_rule("sender", ("SENT",), waiting_word="it has been read"),
    "workflow.MemoReply": _own("author"),
    "workflow.TaskComment": _own("author"),
    "workflow.Task": _task,
    "workflow.Attachment": _attachment,
    "workflow.PhoneMessage": _phone_message,
    "payroll.Payslip": _payslip,
    "social.TrophyHunt": _trophy_hunt,
}


def _linked(obj):
    """Other live records that point at this one (and would be left dangling). Owned children are not counted."""
    found = []
    for rel in obj._meta.related_objects:
        model = rel.related_model
        if not issubclass(model, SyncModel) or model._meta.label in OWNED_CHILDREN:
            continue
        if rel.one_to_one or rel.many_to_many:
            continue
        qs = model.objects.filter(**{rel.field.name: obj}, is_deleted=False)
        if model._meta.label == "finance.Bill":
            qs = qs.exclude(status="CANCELLED")
        n = qs.count()
        if n:
            found.append(f"{n} {model._meta.verbose_name if n == 1 else model._meta.verbose_name_plural}")
    return found


def _available_stand_rule(user, obj):
    if not user.has_cap("stands.manage"):
        return "You cannot delete this."
    if obj.status != "AVAILABLE":
        return "This stand has been allocated or promised to an applicant, so it stays in the register."
    return ""


RULES["departments.AvailableStand"] = _available_stand_rule


def _billed_rule(cap):
    def rule(user, obj):
        if not user.has_cap(cap):
            return "You cannot delete this."
        if obj.bill_id and obj.bill.status != "CANCELLED":
            return f"A fee has been billed ({obj.bill.number}). Cancel the bill in Finance first."
        return ""
    return rule


RULES["departments.Burial"] = _billed_rule("burials.manage")
RULES["departments.ImpoundedAnimal"] = _billed_rule("pound.manage")


def _store_item_rule(user, obj):
    if not user.has_cap("stores.manage"):
        return "You cannot delete this."
    if obj.movements.filter(is_deleted=False).exists():
        return "This item has stores entries. Mark it as no longer active instead."
    return ""


RULES["departments.StoreItem"] = _store_item_rule


def _draft_rule(cap, open_statuses, why):
    def rule(user, obj):
        if not user.has_cap(cap):
            return "You cannot delete this."
        if obj.status not in open_statuses:
            return why
        if getattr(obj, "bill_id", None) and obj.bill.status != "CANCELLED":
            return f"A levy has been billed ({obj.bill.number}). Cancel the permit instead."
        return ""
    return rule


RULES["departments.BankReconciliation"] = _draft_rule("bankrec.prepare", ("DRAFT", "RETURNED"),
                                                      "A submitted or approved reconciliation is kept for the auditors.")
RULES["departments.ValuationEntry"] = _draft_rule("valuation.manage", ("PROPOSED",), "This valuation is approved or under objection, so it stays on the roll.")
RULES["departments.LivestockPermit"] = _draft_rule("livestock.manage", ("ISSUED",), "A completed or cancelled permit is kept on record.")


def why_not(user, obj):
    """Why ``user`` may not delete ``obj`` – "" when they may."""
    if not getattr(user, "is_authenticated", False):
        return "Sign in first."
    if not isinstance(obj, SyncModel):
        return "This cannot be deleted."
    if obj.is_deleted:
        return "It has already been deleted."
    label = _label(obj)
    if label in NEVER:
        return NEVER[label]
    if label in RULES:
        reason = RULES[label](user, obj)
    elif label in MANAGE:
        reason = "" if user.has_cap(*MANAGE[label]) else "You cannot delete this."
    else:
        reason = "This cannot be deleted."
    if reason:
        return reason
    if _paid(obj):
        return "It has been paid, so it cannot be deleted. Ask the council about a refund or cancellation."
    linked = _linked(obj)
    if linked:
        return f"It cannot be deleted while {', '.join(linked)} {'is' if len(linked) == 1 and linked[0].startswith('1 ') else 'are'} linked to it."
    return ""


def can_delete(user, obj):
    return not why_not(user, obj)


def may_offer(user, obj):
    """Quick check for the apps' Delete button (the rule and payment, not the linked-records count – the server still
    checks everything when the delete arrives and answers with a plain message)."""
    if obj.is_deleted or _label(obj) in NEVER:
        return False
    label = _label(obj)
    if label in RULES:
        ok = not RULES[label](user, obj)
    elif label in MANAGE:
        ok = user.has_cap(*MANAGE[label])
    else:
        return False
    return ok and not _paid(obj)


NO_REASON_NEEDED = {"core.Notification"}      # clearing a notification needs no explanation


def needs_reason(obj):
    return _label(obj) not in NO_REASON_NEEDED


@transaction.atomic
def delete(user, obj, reason=None):
    """Delete ``obj`` for ``user`` (raises PermissionDenied / ValidationError with a plain message).
    ``reason`` is why it is being deleted; screens must ask for one (``None`` is only for internal callers)."""
    obj = type(obj).objects.select_for_update().get(pk=obj.pk)
    why = why_not(user, obj)
    if why:
        if why.startswith(("You cannot", "Only the", "Sign in")):
            raise PermissionDenied(why)
        raise ValidationError(why)
    reason = (reason or "").strip() if reason is not None else None
    if reason == "" and needs_reason(obj):
        raise ValidationError("Give the reason for deleting this.")
    # its unpaid bills are cancelled so the resident no longer owes them
    for bill in _bills(obj):
        if bill.status == "UNPAID":
            bill.status = "CANCELLED"
            bill.cancel_reason = f"{obj._meta.verbose_name.capitalize()} deleted by {user.get_full_name() or user.username}"
            bill.save()
            audit.log(AuditLog.Action.VOID, bill, user=user, message=f"Bill cancelled: {bill.cancel_reason}")
            if bill.account_id:
                bill.account.recalculate()
    # owned children go with it
    for rel in obj._meta.related_objects:
        model = rel.related_model
        if issubclass(model, SyncModel) and model._meta.label in OWNED_CHILDREN and not (rel.one_to_one or rel.many_to_many):
            for child in model.objects.filter(**{rel.field.name: obj}, is_deleted=False):
                child.soft_delete()
    if any(f.name == "is_active" and isinstance(f, models.BooleanField) for f in obj._meta.fields) and obj.is_active:
        type(obj).objects.filter(pk=obj.pk).update(is_active=False)     # e.g. a tenancy no longer counts as current
        obj.is_active = False
    obj.soft_delete()
    if label_of_parent := {"departments.PlanFile": "plan"}.get(_label(obj)):
        parent = getattr(obj, label_of_parent)
        type(parent).objects.filter(pk=parent.pk).update(updated_at=timezone.now())     # the apps re-sync the parent's file list
    msg = f"Deleted {obj._meta.verbose_name}: {obj}"
    audit.log(AuditLog.Action.DELETE, obj, user=user, message=f"{msg}{REASON_MARK}{reason}" if reason else msg)
    return obj


REASON_MARK = " – reason: "


def reason_of(entry):
    """The reason given when the record was deleted (from its audit entry)."""
    return entry.message.split(REASON_MARK, 1)[1] if REASON_MARK in (entry.message or "") else ""


# ------------------------------------------------------------------ the record behind a delete link
def model_for(label):
    from django.apps import apps

    try:
        model = apps.get_model(label)
    except (LookupError, ValueError):
        return None
    return model if issubclass(model, SyncModel) else None


# ------------------------------------------------------------------ deleted records: seen and, when deleted by mistake, restored
RESTORE_DAYS = 90


def why_not_restore(user, obj, deleted_entry=None):
    """Why ``user`` may not restore the deleted ``obj`` – "" when they may. The officer who deleted it may restore it within
    RESTORE_DAYS days; the ICT / system administrator and the CEO may restore any deleted record."""
    if not getattr(user, "is_authenticated", False) or getattr(user, "user_type", "") != "STAFF":
        return "Only council staff can restore records."
    if not obj.is_deleted:
        return "This record is not deleted."
    if user.has_cap("users.manage") or user.is_ceo:
        return ""
    if deleted_entry is None:
        deleted_entry = last_delete(obj)
    if deleted_entry is None or deleted_entry.user_id != user.pk:
        return "Only the officer who deleted it, the CEO or the system administrator can restore it."
    if (timezone.now() - deleted_entry.timestamp).days > RESTORE_DAYS:
        return f"It was deleted more than {RESTORE_DAYS} days ago. Ask the system administrator."
    return ""


def last_delete(obj):
    return AuditLog.objects.filter(action=AuditLog.Action.DELETE, model=_label(obj), object_id=str(obj.pk)).order_by("-timestamp").first()


@transaction.atomic
def restore(user, obj):
    """Undo a delete made in error: the record comes back, with the unpaid bills and owned items the delete cancelled."""
    from datetime import timedelta

    obj = type(obj).objects.select_for_update().get(pk=obj.pk)
    entry = last_delete(obj)
    reason = why_not_restore(user, obj, entry)
    if reason:
        raise PermissionDenied(reason) if reason.startswith("Only") else ValidationError(reason)
    since = (entry.timestamp - timedelta(seconds=5)) if entry else None
    type(obj).objects.filter(pk=obj.pk).update(is_deleted=False, updated_at=timezone.now())
    obj.is_deleted = False
    # bills the delete cancelled (nothing paid on them) are owed again
    for bill in _bills(obj):
        if bill.status == "CANCELLED" and bill.amount_paid == 0 and " deleted by " in (bill.cancel_reason or ""):
            bill.status, bill.cancel_reason = "UNPAID", ""
            bill.save()
            audit.log(AuditLog.Action.RESTORE, bill, user=user, message=f"Bill reinstated with {obj}")
            if bill.account_id:
                bill.account.recalculate()
    for rel in obj._meta.related_objects:
        model = rel.related_model
        if issubclass(model, SyncModel) and model._meta.label in OWNED_CHILDREN and not (rel.one_to_one or rel.many_to_many) and since:
            model.objects.filter(**{rel.field.name: obj}, is_deleted=True, updated_at__gte=since).update(is_deleted=False, updated_at=timezone.now())
    audit.log(AuditLog.Action.RESTORE, obj, user=user, message=f"Restored {obj._meta.verbose_name}: {obj}")
    return obj


def deleted_records(user, q="", model=""):
    """Deleted records this officer may see: every one for the auditors, CEO and system administrator; their department's
    for a head of department; and always the ones they deleted themselves. Newest first; a restored record drops off."""
    from django.db.models import Q

    from .models import Department

    qs = AuditLog.objects.filter(action=AuditLog.Action.DELETE).select_related("user")
    if not (user.has_cap("audit.view_all", "users.manage") or user.is_ceo):
        cond = Q(user=user)
        if user.has_cap("audit.view_trail"):
            cond |= Q(department=user.department)
            if user.department == Department.FINANCE:
                cond |= Q(model__startswith="finance.")
        qs = qs.filter(cond)
    if q:
        qs = qs.filter(Q(object_repr__icontains=q) | Q(message__icontains=q) | Q(username__icontains=q))
    if model:
        qs = qs.filter(model=model)
    out, seen = [], set()
    for e in qs.order_by("-timestamp")[:600]:
        key = (e.model, e.object_id)
        if key in seen:
            continue
        seen.add(key)
        m = model_for(e.model)
        obj = m.objects.filter(pk=e.object_id).first() if m else None
        if obj is None or not obj.is_deleted:
            continue                                   # restored since (or not a council record)
        e.record, e.restore_why = obj, why_not_restore(user, obj, e)
        e.kind = obj._meta.verbose_name.capitalize()
        e.reason = reason_of(e)
        out.append(e)
    return out
