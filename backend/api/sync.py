"""Offline-first synchronisation for the mobile apps.

PULL  - the phone keeps one cursor (last ``updated_at`` seen) per entity and
        asks for everything changed since. Only records the user is allowed to
        see are returned, so the local database on the phone is a role-scoped
        replica of the server.
PUSH  - work done offline is queued on the phone as *operations* (each with a
        UUID). The server applies them through the same service layer as the
        website - permissions, segregation of duties, charter deadlines and
        the audit trail all apply - and records the outcome per operation, so
        re-sending is always safe.
"""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from core import deletion
from core.models import Notification, ServiceStandard, SyncModel
from departments.models import AuditFinding, LeaveRequest, Project, StandApplication
from finance import services as fin
from finance.models import (
    Bill, BudgetLine, ClientAccount, Licence, OnlinePayment, PaymentVoucher, Property, Receipt, Requisition, RevenueHead,
)
from payroll import services as pr
from workflow import services as wf
from workflow.models import Complaint, FundsRequest, Memo, ServiceRequest, Task, TaskComment

from . import serializers as s
from .models import SyncOperation

PAGE = 500


def _accounts_for(user):
    return user.client_accounts.alive()


def _receipt_scope(user):
    qs = Receipt.objects.select_related("revenue_head", "account", "received_by")
    if user.is_client:
        return qs.filter(account__in=_accounts_for(user))
    if user.has_cap("finance.view_all"):
        return qs.filter(created_at__gte=timezone.now() - timedelta(days=120))
    if user.has_cap("receipt.create"):
        return qs.filter(Q(received_by=user) | Q(account__isnull=False, created_at__gte=timezone.now() - timedelta(days=365)))
    return None


def _requisition_scope(user):
    qs = Requisition.objects.prefetch_related("items").select_related("requested_by")
    if user.has_cap("finance.view_all", "procurement.order") or user.is_ceo:
        return qs
    if user.is_head:
        return qs.filter(department=user.department)
    return qs.filter(requested_by=user)


def _task_scope(user):
    qs = Task.objects.select_related("assigned_by", "assigned_to")
    if user.has_cap("tasks.assign_any"):
        return qs
    cond = Q(assigned_to=user) | Q(assigned_by=user)
    if user.is_head:
        cond |= Q(department=user.department)
    return qs.filter(cond)


def _leave_scope(user):
    if user.has_cap("hr.manage", "leave.hr_approve") or user.is_ceo:
        return LeaveRequest.objects.all()
    if user.has_cap("leave.approve"):
        return LeaveRequest.objects.filter(employee__department=user.department)
    return LeaveRequest.objects.filter(employee=user)


def _finding_scope(user):
    if user.has_cap("audit.findings_view"):
        return AuditFinding.objects.all()
    if user.has_cap("audit.respond"):
        return AuditFinding.objects.filter(department=user.department)
    return None


def staff_entities(user):
    c = user.has_cap
    fin_accounts = c("accounts.manage", "finance.view_all", "receipt.create", "growth.manage", "valuation.manage", "valuation.approve", "livestock.manage")   # Growth Point Manager: shops / houses / stands
    return {
        "service_standards": (ServiceStandard.objects.all(), s.ServiceStandardSerializer),
        "revenue_heads": (RevenueHead.objects.all(), s.RevenueHeadSerializer),
        "accounts": (ClientAccount.objects.all(), s.ClientAccountSerializer) if fin_accounts else None,
        "properties": (Property.objects.all(), s.PropertySerializer) if fin_accounts else None,
        "business_types": (s.BusinessType.objects.all(), s.BusinessTypeSerializer) if fin_accounts else None,
        "bills": (Bill.objects.filter(Q(status__in=["UNPAID", "PART"]) | Q(updated_at__gte=timezone.now() - timedelta(days=120))), s.BillSerializer) if fin_accounts else None,
        "receipts": (_receipt_scope(user), s.ReceiptSerializer) if _receipt_scope(user) is not None else None,
        "licences": (Licence.objects.select_related("account"), s.LicenceSerializer) if c("licence.view", "growth.manage")
        else (Licence.objects.filter(Q(status="INSPECTION") | Q(inspected_by=user)).select_related("account"), s.LicenceSerializer)
        if c("licence.inspect") else None,
        "requisitions": (_requisition_scope(user), s.RequisitionSerializer),
        "vouchers": (PaymentVoucher.objects.select_related("prepared_by", "budget_line"), s.VoucherSerializer)
        if c("voucher.prepare", "voucher.check", "voucher.approve", "voucher.authorise", "finance.view_all") else None,
        "budget_lines": (BudgetLine.objects.filter(financial_year=timezone.localdate().year) if c("budget.view")
                         else BudgetLine.objects.filter(financial_year=timezone.localdate().year, department=user.department), s.BudgetLineSerializer),
        "tasks": (_task_scope(user), s.TaskSerializer),
        "task_comments": (TaskComment.objects.filter(task__in=_task_scope(user)).select_related("author"), s.TaskCommentSerializer),
        "complaints": (wf.complaint_scope(user, Complaint.objects.all()), s.ComplaintSerializer),
        "service_requests": (wf.request_scope(user, ServiceRequest.objects.all()), s.ServiceRequestSerializer),
        "stands": (StandApplication.objects.exclude(status="FEE_DUE"), s.StandApplicationSerializer) if c("stands.view") else None,
        "available_stands": (s.AvailableStand.objects.select_related("area", "application"), s.AvailableStandSerializer) if c("stands.view") else None,
        "stand_layouts": (s.StandLayout.objects.select_related("area"), s.StandLayoutSerializer) if c("stands.view", "stands.manage") else None,
        "development_inspections": (s.DevelopmentInspection.objects.select_related("area", "inspector"), s.DevelopmentInspectionSerializer)
        if c("stands.view", "stands.manage") else None,
        "certificates": (_certificates_for_office(user), s.CertificateSerializer) if c("certificates.issue") else None,
        "stand_beneficiaries": (s.StandBeneficiary.objects.select_related("property__account", "added_by"), s.StandBeneficiarySerializer)
        if c(*fin.STAND_VIEW_CAPS) else None,
        "projects": (Project.objects.all(), s.ProjectSerializer) if c("projects.view") else None,
        "audit_findings": (_finding_scope(user), s.AuditFindingSerializer) if _finding_scope(user) is not None else None,
        "leave": (_leave_scope(user).select_related("employee"), s.LeaveRequestSerializer),
        "notifications": (Notification.objects.filter(recipient=user), s.NotificationSerializer),
        # registers added for every department
        "staff": (_staff_scope(user), s.StaffSerializer),
        "trading_areas": (s.TradingArea.objects.all(), s.TradingAreaSerializer) if c("areas.view", "accounts.manage", "farms.view", "farms.manage") else None,
        "leases": (s.Lease.objects.select_related("lessee", "premises"), s.LeaseSerializer) if c("leases.view", "leases.manage") else None,
        "claims": (s.AccountClaim.objects.select_related("user", "area", "matched_property__account", "account"), s.ClaimSerializer)
        if c("claims.review") else None,
        "assets": (_dept(user, s.Asset.objects.prefetch_related("maintenance"), all_caps=("assets.manage", "finance.view_all")), s.AssetSerializer)
        if c("assets.view") else None,
        "incidents": (s.Incident.objects.select_related("lead_officer"), s.IncidentSerializer) if c("incidents.view") else None,
        "activities": (_dept(user, s.CommunityActivity.objects.select_related("officer")), s.ActivitySerializer)
        if c("activities.manage", "activities.verify", "dept.overview") else None,
        "building_plans": (s.BuildingPlan.objects.select_related("bill", "reviewed_by"), s.BuildingPlanSerializer) if c("plans.view") else None,
        "risks": (s.Risk.objects.select_related("owner") if c("risks.manage") else _dept(user, s.Risk.objects.select_related("owner")), s.RiskSerializer)
        if c("risks.view", "risks.manage") else None,
        "meetings": (s.CouncilMeeting.objects.all(), s.MeetingSerializer) if c("meetings.view") else None,
        "resolutions": (s.Resolution.objects.select_related("responsible", "meeting") if (user.sees_all_departments() or c("meetings.manage"))
                        else s.Resolution.objects.filter(Q(department=user.department) | Q(responsible=user)).select_related("responsible", "meeting"),
                        s.ResolutionSerializer) if c("meetings.view", "resolutions.update") else None,
        "ict_tickets": (s.ICTTicket.objects.select_related("raised_by") if c("ict.manage") else s.ICTTicket.objects.filter(raised_by=user).select_related("raised_by"),
                        s.TicketSerializer),
        "policies": (s.Policy.objects.all(), s.PolicySerializer) if c("policies.view") else None,
        "funds_requests": (wf.funds_scope(user, FundsRequest.objects.select_related("requested_by", "voucher").prefetch_related("lines")),
                           s.FundsRequestSerializer),
        "memos": (wf.memo_scope(user, Memo.objects.select_related("sender", "to_user").prefetch_related("replies__author")), s.MemoSerializer),
        "tax_tables": (s.TaxTable.objects.prefetch_related("bands"), s.TaxTableSerializer) if c("payroll.view", "payroll.manage") else None,
        "salary_profiles": (pr.salary_scope(user, s.SalaryProfile.objects.select_related("employee")), s.SalaryProfileSerializer),
        "payslips": (pr.payslip_scope(user, s.Payslip.objects.exclude(status="DRAFT") if not pr.can_view_payroll(user) else s.Payslip.objects.all())
                     .select_related("employee").prefetch_related("payments"), s.PayslipSerializer),
        "cashups": ((s.CashUp.objects.select_related("cashier", "verified_by") if c("cashup.verify")
                     else s.CashUp.objects.filter(cashier=user).select_related("cashier", "verified_by")), s.CashUpSerializer)
        if c("cashup.submit", "cashup.verify") else None,
        "suppliers": (s.Supplier.objects.all(), s.SupplierSerializer) if c("supplier.manage", "procurement.order", "voucher.prepare") else None,
        "purchase_orders": (s.PurchaseOrder.objects.select_related("supplier", "requisition"), s.PurchaseOrderSerializer)
        if c("procurement.order", "finance.view_all", "voucher.prepare") else None,
        "bank_accounts": (s.BankAccount.objects.filter(is_active=True), s.BankAccountSerializer) if c("voucher.pay", "bank.manage", "finance.view_all", "bankrec.prepare", "bankrec.view", "bankrec.approve") else None,
        "correspondence": (wf.letter_scope(user, s.Correspondence.objects.select_related("assigned_to", "addressed_to", "task", "created_by")),
                           s.CorrespondenceSerializer),
        "phone_messages": (wf.phone_message_scope(user, s.PhoneMessage.objects.select_related("for_user", "taken_by")), s.PhoneMessageSerializer),
        # fines & Social Services registers (CAMPFIRE, natural resources, farms, water)
        "offences": (s.Offence.objects.all(), s.OffenceSerializer) if c("fines.issue", "fines.view") else None,
        "fines": (_fine_scope(user), s.FineSerializer) if c("fines.issue", "fines.view") else None,
        "wildlife": (s.sm.WildlifeRecord.objects.select_related("recorded_by"), s.WildlifeSerializer) if c("wildlife.view", "wildlife.manage") else None,
        "hunting_quotas": (s.sm.HuntingQuota.objects.all(), s.QuotaSerializer) if c("hunts.view", "hunts.manage") else None,
        "trophy_hunts": (s.sm.TrophyHunt.objects.select_related("quota", "operator", "recorded_by"), s.HuntSerializer)
        if c("hunts.view", "hunts.manage") else None,
        "resource_permits": (s.sm.ResourcePermit.objects.select_related("holder", "applied_by", "decided_by").prefetch_related("extractions"),
                             s.PermitSerializer) if c("permits.view", "permits.manage") else None,
        "farms": (s.sm.Farm.objects.select_related("owner"), s.FarmSerializer) if c("farms.view", "farms.manage") else None,
        "water_points": (s.sm.WaterPoint.objects.all(), s.WaterPointSerializer) if c("water.view", "water.manage") else None,
        # charter registers per department
        "roads": (s.dm.Road.objects.all(), s.RoadSerializer) if c("roads.view", "roads.manage") else None,
        "public_lights": (s.dm.PublicLight.objects.all(), s.LightSerializer) if c("lighting.view", "lighting.manage") else None,
        "work_orders": (_regs.works_scope(user, s.dm.WorkOrder.objects.select_related("assigned_to", "road", "light", "signed_off_by")),
                        s.WorkOrderSerializer) if c("works.view", "works.manage") or s.dm.WorkOrder.objects.filter(assigned_to=user).exists() else None,
        "record_files": (_regs.records_scope(user, s.dm.RecordFile.objects.select_related("borrowed_by")), s.RecordFileSerializer)
        if c("records.view", "records.manage") else None,
        "health_inspections": (s.sm.HealthInspection.objects.select_related("inspector"), s.InspectionSerializer) if c("health.view", "health.manage") else None,
        "sanitation": (s.sm.SanitationFacility.objects.all(), s.SanitationSerializer) if c("sanitation.view", "sanitation.manage") else None,
        "social_facilities": (s.sm.SocialFacility.objects.all(), s.FacilitySerializer) if c("facilities.view", "facilities.manage") else None,
        "land_parcels": (s.dm.LandParcel.objects.all(), s.LandParcelSerializer) if c("land.view", "land.manage") else None,
        "staff_records": (s.dm.StaffRecord.objects.select_related("employee"), s.StaffRecordSerializer) if c("hr.view", "hr.manage") else None,
        "vehicles": (s.dm.Vehicle.objects.select_related("driver"), s.VehicleSerializer) if c("fleet.view", "fleet.manage") else None,
        "appointments": (s.dm.Appointment.objects.all(), s.AppointmentSerializer) if c("diary.view", "diary.manage") else None,
        "vehicle_trips": (s.dm.VehicleTrip.objects.select_related("vehicle", "driver"), s.TripSerializer) if c("fleet.view", "fleet.manage") else None,
        "fuel_issues": (s.dm.FuelIssue.objects.select_related("vehicle", "issued_to"), s.FuelSerializer) if c("fleet.view", "fleet.manage") else None,
        "councillors": (s.dm.Councillor.objects.all(), s.CouncillorSerializer) if c("councillors.view", "councillors.manage", "meetings.view") else None,
        "burials": (s.dm.Burial.objects.select_related("account", "bill"), s.BurialSerializer) if c("burials.view", "burials.manage") else None,
        "procurement_plan": (s.dm.ProcurementPlanItem.objects.select_related("requisition"), s.ProcurementPlanSerializer)
        if c("procplan.view", "procplan.manage") else None,
        "welfare": (s.dm.WelfareAssistance.objects.all(), s.WelfareSerializer) if c("welfare.view", "welfare.manage") else None,
        "development_levy": (s.dm.DevelopmentLevy.objects.all(), s.DevelopmentLevySerializer) if c("devlevy.view", "devlevy.manage") else None,
        "impounded_animals": (s.dm.ImpoundedAnimal.objects.select_related("account", "bill"), s.PoundSerializer) if c("pound.view", "pound.manage") else None,
        "dip_tanks": (s.dm.DipTank.objects.all(), s.DipTankSerializer) if c("diptanks.view", "diptanks.manage", "farms.view") else None,
        "store_items": (s.dm.StoreItem.objects.all(), s.StoreItemSerializer) if c("stores.view", "stores.manage") else None,
        "store_movements": (s.dm.StoreMovement.objects.select_related("item", "issued_to"), s.StoreMovementSerializer)
        if c("stores.view", "stores.manage") else None,
        "bank_reconciliations": (s.dm.BankReconciliation.objects.select_related("bank_account", "reviewed_by", "created_by"), s.BankReconciliationSerializer)
        if c("bankrec.view", "bankrec.prepare", "bankrec.approve") else None,
        "valuations": (s.dm.ValuationEntry.objects.select_related("property", "approved_by", "created_by"), s.ValuationSerializer)
        if c("valuation.view", "valuation.manage", "valuation.approve") else None,
        "livestock_permits": (s.dm.LivestockPermit.objects.select_related("account", "dip_tank", "bill"), s.LivestockPermitSerializer)
        if c("livestock.view", "livestock.manage", "permits.monitor") else None,
        "quotations": (s.dm.SupplierQuotation.objects.select_related("supplier", "requisition", "funds_request"), s.QuotationSerializer)
        if c("quotations.view", "quotations.manage", "procurement.order") else None,
        "vacancies": (s.dm.Vacancy.objects.all(), s.VacancySerializer) if c("recruitment.manage", "hr.view") else None,
        "applicants": (s.dm.Applicant.objects.select_related("vacancy"), s.ApplicantSerializer) if c("recruitment.manage") else None,
        "trainings": (_regs.trainings_scope(user, s.dm.StaffTraining.objects.select_related("employee")), s.TrainingSerializer),
        "disciplinary_cases": (s.dm.DisciplinaryCase.objects.select_related("employee"), s.DisciplineSerializer)
        if c("discipline.manage", "discipline.view") else None,
        "engagements": (s.dm.Engagement.objects.select_related("officer"), s.EngagementSerializer) if c("engagements.view", "engagements.manage") else None,
        "public_notices": (s.dm.PublicNotice.objects.select_related("posted_by"), s.NoticeSerializer),   # every staff member reads the notices
        "audit_engagements": (s.dm.AuditEngagement.objects.select_related("auditor"), s.AuditEngagementSerializer)
        if c("auditplan.view", "auditplan.manage") else None,
    }


from departments import registers as _regs  # noqa: E402


def _fine_scope(user):
    qs = s.Fine.objects.select_related("offence", "account", "issued_by", "decided_by")
    if user.has_cap("fines.view") and (user.has_cap("finance.view") or user.sees_all_departments() or user.is_head):
        return qs
    return qs.filter(issued_by=user)


def _staff_scope(user):
    from accounts.models import User

    qs = User.objects.filter(user_type=User.UserType.STAFF)
    if user.sees_all_departments() or user.has_cap("hr.view", "tasks.assign_any", "payroll.view", "payroll.manage", "correspondence.manage",
                                                   "calls.log"):
        return qs
    return qs.filter(department=user.department)


def _dept(user, qs, all_caps=()):
    if user.sees_all_departments() or (all_caps and user.has_cap(*all_caps)):
        return qs
    return qs.filter(department=user.department)


def client_entities(user):
    accounts = _accounts_for(user)
    return {
        "service_standards": (ServiceStandard.objects.all(), s.ServiceStandardSerializer),
        "revenue_heads": (RevenueHead.objects.filter(payable_online=True), s.RevenueHeadSerializer),
        "accounts": (ClientAccount.objects.filter(pk__in=accounts.values("pk")), s.ClientAccountSerializer),
        "properties": (Property.objects.filter(account__in=accounts), s.PropertySerializer),
        "bills": (Bill.objects.filter(account__in=accounts), s.BillSerializer),
        "receipts": (_receipt_scope(user), s.ReceiptSerializer),
        "licences": (Licence.objects.filter(Q(account__in=accounts) | Q(applicant=user)).distinct().select_related("account"), s.LicenceSerializer),
        "complaints": (Complaint.objects.filter(client=user), s.ComplaintSerializer),
        "service_requests": (ServiceRequest.objects.filter(reporter=user), s.ServiceRequestSerializer),
        "stands": (StandApplication.objects.filter(applicant=user).select_related("area", "deposit_bill", "fee_bill"), s.StandApplicationSerializer),
        "available_stands": (s.AvailableStand.objects.filter(Q(status="AVAILABLE") | Q(application__applicant=user))
                             .select_related("area", "application"), s.ResidentAvailableStandSerializer),
        "notifications": (Notification.objects.filter(recipient=user), s.NotificationSerializer),
        "online_payments": (OnlinePayment.objects.filter(user=user).select_related("receipt"), s.OnlinePaymentSerializer),
        "claims": (s.AccountClaim.objects.filter(user=user).select_related("area", "account"), s.ClaimSerializer),
        "building_plans": (s.BuildingPlan.objects.filter(applicant=user).select_related("bill"), s.BuildingPlanSerializer),
        "leases": (s.Lease.objects.filter(lessee__in=accounts).select_related("lessee", "premises"), s.LeaseSerializer),
        "trading_areas": (s.TradingArea.objects.filter(is_active=True), s.TradingAreaSerializer),
        "fines": (s.Fine.objects.filter(account__in=accounts).select_related("offence", "issued_by"), s.FineSerializer),
        "resource_permits": (s.sm.ResourcePermit.objects.filter(holder__in=accounts).prefetch_related("extractions"), s.PermitSerializer),
        "public_notices": (_public_notices(user), s.NoticeSerializer),
        "tenancies": (s.Tenancy.objects.filter(tenant__in=accounts).select_related("property__area", "tenant"), s.TenancySerializer),
        "certificates": (s.CertificateRequest.objects.filter(user=user).select_related("property", "fee_bill", "account"), s.CertificateSerializer),
        "stand_beneficiaries": (s.StandBeneficiary.objects.filter(property__in=fin.stands_of(user)).select_related("property__account", "added_by"),
                                s.StandBeneficiarySerializer),
    }


def _certificates_for_office(user):
    """Requests this officer's office issues (the CEO sees them all)."""
    qs = s.CertificateRequest.objects.select_related("property", "fee_bill", "account")
    if user.department == "EXEC":
        return qs
    kinds = [k for k, v in fin.CERTIFICATES.items() if user.department in v[1]]
    return qs.filter(kind__in=kinds)


def _public_notices(user):
    today = timezone.localdate()
    return s.dm.PublicNotice.objects.filter(is_published=True, publish_from__lte=today).filter(
        Q(expires_on__isnull=True) | Q(expires_on__gte=today) | Q(updated_at__gte=timezone.now() - timedelta(days=1)))


def entities_for(user):
    ents = client_entities(user) if user.is_client else staff_entities(user)
    return {k: v for k, v in ents.items() if v is not None}


def pull(user, cursors: dict, limit=PAGE):
    ents = entities_for(user)
    out = {}
    for name, (qs, serializer) in ents.items():
        if cursors and name not in cursors and "*" not in cursors:
            continue
        cur = parse_datetime(cursors.get(name) or "") if cursors else None
        q = qs
        if cur:
            q = q.filter(updated_at__gte=cur)
        has_updated = any(f.name == "updated_at" for f in qs.model._meta.get_fields())
        if not has_updated:
            q = qs  # small reference lists (e.g. staff) are always sent in full
        rows = list(q.order_by("updated_at", "pk")[: limit + 1]) if has_updated else list(q[: limit + 1])
        has_more = len(rows) > limit
        rows = rows[:limit]
        items = serializer(rows, many=True, context={"user": user}).data
        if rows and issubclass(qs.model, SyncModel):
            # the apps show Delete only where the council's rules allow it (core/deletion.py)
            label = qs.model._meta.label
            if label not in deletion.NEVER and (label in deletion.RULES or label in deletion.MANAGE):
                for obj, item in zip(rows, items):
                    item["can_delete"] = deletion.may_offer(user, obj)
        new_cursor = (rows[-1].updated_at.isoformat() if has_updated else None) if rows else (cursors or {}).get(name)
        out[name] = {"items": items, "cursor": new_cursor, "has_more": has_more}
    return {"server_time": timezone.now().isoformat(), "entities": out}


# --------------------------------------------------------------- operations
def _get(model, pk, qs=None):
    try:
        return (qs if qs is not None else model.objects).get(pk=pk)
    except (ObjectDoesNotExist, ValidationError, ValueError):
        raise ValidationError(f"{model.__name__} {pk} not found or not accessible.")


def _dt(v):
    return parse_datetime(v) if isinstance(v, str) and v else None


def _clean(payload, allowed):
    return {k: v for k, v in payload.items() if k in allowed and v not in (None, "")}


def op_receipt_create(user, p):
    head = _get(RevenueHead, p["revenue_head"])
    account = _get(ClientAccount, p["account"]) if p.get("account") else None
    bill = _get(Bill, p["bill"]) if p.get("bill") else None
    r = fin.issue_receipt(user, revenue_head=head, amount=Decimal(str(p["amount"])), payer_name=p.get("payer_name", ""), account=account,
                          bill=bill, currency=p.get("currency", "USD"), method=p.get("method", "CASH"), reference=p.get("reference", ""),
                          description=p.get("description", ""), channel=Receipt.Channel.FIELD, offline_created_at=_dt(p.get("captured_at")),
                          device_id=p.get("device_id", ""), receipt_id=p.get("id"))
    return "receipts", s.ReceiptSerializer(r).data


def op_receipt_void_request(user, p):
    r = fin.request_void(user, _get(Receipt, p["receipt"]), p.get("reason", ""))
    return "receipts", s.ReceiptSerializer(r).data


COMPLAINT_FIELDS = {"id", "kind", "channel", "name", "phone", "email", "ward", "department", "subject", "details"}


def op_receipt_void_decide(user, p):
    r = fin.decide_void(user, _get(Receipt, p["receipt"]), bool(p.get("approve")), p.get("comment", ""))
    return "receipts", s.ReceiptSerializer(r).data


def op_leave_decide(user, p):
    from departments import leave

    lv = _get(LeaveRequest, p["leave"])
    if p.get("cancel"):
        lv = leave.cancel(user, lv)
    else:
        lv = leave.decide(user, lv, bool(p.get("approve")), p.get("comment", ""))
    return "leave", s.LeaveRequestSerializer(lv).data


def op_complaint_create(user, p):
    data = _clean(p, COMPLAINT_FIELDS)
    if user.is_client:
        data["channel"] = Complaint.Channel.APP
        # residents just write a message; customer care classifies and routes it
        msg = (data.get("details") or data.get("subject") or "").strip()
        if not msg:
            raise ValidationError("Write your message.")
        data["details"] = msg
        data.setdefault("subject", (msg[:57] + "…") if len(msg) > 60 else msg)
        data.setdefault("kind", Complaint.Kind.ENQUIRY)
        data.setdefault("department", "ADMIN")
    created = _dt(p.get("captured_at"))
    if created and created < timezone.now():
        data["created_at"] = created  # charter clock starts when the client actually complained
    c = wf.log_complaint(user, **data)
    return "complaints", s.ComplaintSerializer(c).data


def op_complaint_action(user, p):
    assignee = None
    if p.get("assignee"):
        from django.contrib.auth import get_user_model

        assignee = get_user_model().objects.filter(pk=p["assignee"]).first()
    c = wf.act_on_complaint(user, _get(Complaint, p["complaint"]), p["action"], note=p.get("note", ""), assignee=assignee,
                            department=p.get("department"))
    return "complaints", s.ComplaintSerializer(c).data


SR_FIELDS = {"id", "category", "description", "location", "ward", "latitude", "longitude", "reporter_name", "reporter_phone"}


def op_service_request_create(user, p):
    data = _clean(p, SR_FIELDS)
    created = _dt(p.get("captured_at"))
    if created and created < timezone.now():
        data["created_at"] = created
    sr = wf.report_service_request(user, **data)
    return "service_requests", s.ServiceRequestSerializer(sr).data


def op_service_request_action(user, p):
    assignee = None
    if p.get("assignee"):
        from django.contrib.auth import get_user_model

        assignee = get_user_model().objects.filter(pk=p["assignee"]).first()
    sr = wf.act_on_request(user, _get(ServiceRequest, p["service_request"]), p["action"], note=p.get("note", ""), assignee=assignee)
    return "service_requests", s.ServiceRequestSerializer(sr).data


def op_task_update(user, p):
    t = wf.update_task(user, _get(Task, p["task"]), status=p.get("status") or None, progress=p.get("progress"), comment=p.get("comment", ""))
    return "tasks", s.TaskSerializer(t).data


def op_requisition_decide(user, p):
    r = fin.decide_requisition(user, _get(Requisition, p["requisition"]), bool(p.get("approve")), p.get("comment", ""))
    return "requisitions", s.RequisitionSerializer(r).data


def op_voucher_decide(user, p):
    v = fin.decide_voucher(user, _get(PaymentVoucher, p["voucher"]), bool(p.get("approve")), p.get("comment", ""))
    return "vouchers", s.VoucherSerializer(v).data


def op_licence_inspect(user, p):
    lic = fin.inspect_licence(user, _get(Licence, p["licence"]), bool(p.get("passed")), p.get("notes", ""))
    return "licences", s.LicenceSerializer(lic).data


def op_licence_decide(user, p):
    fee = Decimal(str(p["fee"])) if p.get("fee") not in (None, "") else None
    lic = fin.decide_licence(user, _get(Licence, p["licence"]), bool(p.get("approve")), p.get("comment", ""), fee=fee)
    return "licences", s.LicenceSerializer(lic).data


def op_licence_renew(user, p):
    lic = _get(Licence, p["licence"], Licence.objects.alive().filter(account__in=user.client_accounts.all()) if user.is_client else None)
    new = fin.renew_licence(user, lic, licence_id=p.get("id"))
    return "licences", s.LicenceSerializer(new).data


def op_licence_apply(user, p):
    if user.is_client and not p.get("account"):
        # the client app sends the stand number the resident typed
        prop, account = fin.find_my_stand(user, p.get("stand_number", ""))
        if prop is None and p.get("stand_number"):
            raise fin.not_my_stand(p["stand_number"])
        account = account or fin.client_own_account(user)
        lic = fin.apply_licence(user, account=account, licence_type=p["licence_type"], business_name=p["business_name"], premises=p["premises"],
                                business_activity=p.get("business_activity", ""), ward=p.get("ward"), licence_id=p.get("id"), property=prop)
        return "licences", s.LicenceSerializer(lic).data
    account = _get(ClientAccount, p["account"])
    prop = None
    if p.get("property"):
        from finance.models import Property

        from finance.models import Tenancy

        rented = Tenancy.objects.filter(tenant=account, is_active=True).values("property")
        prop = _get(Property, p["property"], Property.objects.filter(Q(account=account) | Q(pk__in=rented)))
    lic = fin.apply_licence(user, account=account, licence_type=p["licence_type"], business_name=p["business_name"], premises=p["premises"],
                            business_activity=p.get("business_activity", ""), ward=p.get("ward"), licence_id=p.get("id"), property=prop)
    return "licences", s.LicenceSerializer(lic).data


def op_leave_apply(user, p):
    if not user.is_staff_member:
        raise PermissionDenied("Staff only.")
    start, end = parse_date(p["start_date"]), parse_date(p["end_date"])
    if not start or not end or end < start:
        raise ValidationError("Invalid leave dates.")
    lv = LeaveRequest.objects.create(id=p.get("id"), employee=user, leave_type=p.get("leave_type", "ANNUAL"), start_date=start, end_date=end,
                                     reason=p.get("reason", ""), created_by=user)
    from departments import leave

    leave.submit(lv)   # Head of Department → HR / Administration Officer → CEO
    lv.refresh_from_db()
    return "leave", s.LeaveRequestSerializer(lv).data


def op_stand_create(user, p):
    from finance.models import TradingArea

    area = _get(TradingArea, p["area"]) if p.get("area") else None
    st = dept.apply_for_stand(user, stand_type=p.get("stand_type", "RES"), preferred_location=p.get("preferred_location", ""), ward=p.get("ward") or None,
                              area=area,
                              notes=p.get("notes", ""), applicant_name=p.get("applicant_name", ""), national_id=p.get("national_id", ""),
                              phone=p.get("phone", ""), app_id=p.get("id"))
    return "stands", s.StandApplicationSerializer(st).data


def _time(v):
    from django.utils.dateparse import parse_time

    return parse_time(v) if isinstance(v, str) and v else None


def op_device_register(user, p):
    """The phone's Firebase token, so notifications reach it instantly. A token moves to whoever last signed in on that phone."""
    from core.models import DeviceToken

    token = str(p.get("token") or "").strip()
    if not token or len(token) > 512:
        raise ValidationError("Missing device token.")
    app = DeviceToken.App.COUNCIL if str(p.get("app", "")).upper() == "COUNCIL" else DeviceToken.App.CLIENT
    DeviceToken.objects.update_or_create(token=token, defaults={"user": user, "app": app, "platform": str(p.get("platform") or "android")[:20]})
    return None, None


def op_device_unregister(user, p):
    from core.models import DeviceToken

    DeviceToken.objects.filter(token=str(p.get("token") or ""), user=user).delete()
    return None, None


def op_notification_read(user, p):
    n = _get(Notification, p["notification"], Notification.objects.filter(recipient=user))
    n.is_read = True
    n.save(update_fields=["is_read", "updated_at"])
    return "notifications", s.NotificationSerializer(n).data


# ------------------------------------------------- department operations
from departments import services as dept  # noqa: E402


def op_requisition_create(user, p):
    from finance.models import RequisitionItem

    if not user.is_staff_member:
        raise PermissionDenied("Staff only.")
    items = p.get("items") or []
    if not items:
        raise ValidationError("Add at least one item.")
    line = _get(BudgetLine, p["budget_line"]) if p.get("budget_line") else None
    req = Requisition.objects.create(id=p.get("id"), department=user.department, requested_by=user, purpose=p.get("purpose", ""),
                                     budget_line=line, created_by=user)
    for it in items:
        RequisitionItem.objects.create(requisition=req, description=it["description"], quantity=Decimal(str(it.get("quantity") or 1)),
                                       unit_cost=Decimal(str(it["unit_cost"])))
    req.recalc_total()
    if p.get("submit", True):
        fin.submit_requisition(user, req)
    return "requisitions", s.RequisitionSerializer(req).data


def op_task_create(user, p):
    from accounts.models import User

    assignee = User.objects.filter(pk=p["assigned_to"]).first() if p.get("assigned_to") else None
    data = {"kind": p.get("kind", "TASK"), "title": p["title"], "description": p.get("description", ""), "priority": p.get("priority", "NORMAL"),
            "department": p.get("department") or (assignee.department if assignee else user.department), "assigned_to": assignee,
            "due_date": parse_date(p["due_date"]) if p.get("due_date") else None}
    t = wf.create_task(user, **data)
    return "tasks", s.TaskSerializer(t).data


def op_business_register(user, p):
    prop = fin.register_business(user, owner_name=p.get("owner_name", ""), phone=p.get("phone", ""), id_number=p.get("id_number", ""),
                                 account_type=p.get("account_type") or "BUS", area=p.get("area"), stand_number=p.get("stand_number", ""),
                                 business_name=p.get("business_name", ""), business_type=p.get("business_type") or None,
                                 land_use=p.get("land_use") or "COM", gps=p.get("gps", ""), size_sqm=p.get("size_sqm") or None)
    return "properties", s.PropertySerializer(prop).data


def op_bankrec_action(user, p):
    r = dept.reconciliation_action(user, _get(s.dm.BankReconciliation, p["reconciliation"]), p.get("action"), note=p.get("note", ""))
    return "bank_reconciliations", s.BankReconciliationSerializer(r).data


def op_valuation_action(user, p):
    v = dept.valuation_action(user, _get(s.dm.ValuationEntry, p["valuation"]), p.get("action"), objection=p.get("objection", ""), note=p.get("note", ""))
    return "valuations", s.ValuationSerializer(v).data


def op_livestock_action(user, p):
    lp = dept.livestock_permit_action(user, _get(s.dm.LivestockPermit, p["permit"]), p.get("action"), note=p.get("note", ""))
    return "livestock_permits", s.LivestockPermitSerializer(lp).data


def op_stand_action(user, p):
    st = dept.stand_action(user, _get(StandApplication, p["stand"]), p["action"], stand=p.get("allocated_stand", ""), note=p.get("note", ""),
                           deposit=p.get("deposit") or None, price=p.get("price") or None, percent=p.get("percent") or None,
                           pay_days=p.get("pay_days") or None, area=p.get("area") or None)
    return "stands", s.StandApplicationSerializer(st).data


def op_project_update(user, p):
    pr = dept.project_update(user, _get(Project, p["project"]), progress=p.get("progress"), status=p.get("status") or None, note=p.get("note", ""))
    return "projects", s.ProjectSerializer(pr).data


def op_finding_respond(user, p):
    f = dept.respond_finding(user, _get(AuditFinding, p["finding"]), response=p["response"], date=parse_date(p["date"]) if p.get("date") else None)
    return "audit_findings", s.AuditFindingSerializer(f).data


INCIDENT_FIELDS = {"id", "incident_type", "title", "description", "ward", "location", "households_affected", "people_injured", "deaths",
                   "livestock_lost", "crops_hectares", "gps"}


def op_incident_create(user, p):
    from core.geo import validate_gps

    data = _clean(p, INCIDENT_FIELDS)
    validate_gps(data.get("gps"))
    if p.get("captured_at"):
        data["occurred_at"] = _dt(p["captured_at"])
    inc = dept.report_incident(user, **data)
    return "incidents", s.IncidentSerializer(inc).data


def op_incident_update(user, p):
    inc = dept.update_incident(user, _get(s.Incident, p["incident"]), status=p.get("status") or None, response=p.get("response", ""),
                               households_affected=p.get("households_affected"))
    return "incidents", s.IncidentSerializer(inc).data


def op_activity_create(user, p):
    data = _clean(p, {"id", "activity_type", "title", "ward", "venue", "department"})
    if p.get("date"):
        data["date"] = parse_date(p["date"])
    act = dept.plan_activity(user, **data)
    if p.get("report"):
        act = dept.report_activity(user, act, report=p["report"], participants=p.get("participants") or 0)
    return "activities", s.ActivitySerializer(act).data


def op_activity_report(user, p):
    act = dept.report_activity(user, _get(s.CommunityActivity, p["activity"]), report=p["report"], participants=p.get("participants") or 0)
    return "activities", s.ActivitySerializer(act).data


def op_activity_verify(user, p):
    act = dept.verify_activity(user, _get(s.CommunityActivity, p["activity"]), bool(p.get("approve")), p.get("note", ""))
    return "activities", s.ActivitySerializer(act).data


def op_plan_action(user, p):
    plan = dept.plan_action(user, _get(s.BuildingPlan, p["plan"]), p["action"], p.get("note", ""))
    return "building_plans", s.BuildingPlanSerializer(plan).data


def op_plan_create(user, p):
    data = _clean(p, {"id", "applicant_name", "phone", "stand_number", "location", "ward", "development_type", "description", "floor_area"})
    plan = dept.submit_building_plan(user, **data)
    return "building_plans", s.BuildingPlanSerializer(plan).data


def op_asset_condition(user, p):
    a = _get(s.Asset, p["asset"])
    dept.report_asset_condition(user, a, condition=p["condition"], note=p.get("note", ""), work_done=p.get("note", ""),
                                cost=Decimal(str(p.get("cost") or 0)))
    a.refresh_from_db()
    return "assets", s.AssetSerializer(a).data


def op_ict_create(user, p):
    t = dept.raise_ticket(user, **_clean(p, {"id", "category", "subject", "description", "priority"}))
    return "ict_tickets", s.TicketSerializer(t).data


def op_ict_action(user, p):
    t = dept.ticket_action(user, _get(s.ICTTicket, p["ticket"]), p["action"], p.get("note", ""))
    return "ict_tickets", s.TicketSerializer(t).data


def op_resolution_update(user, p):
    r = dept.update_resolution(user, _get(s.Resolution, p["resolution"]), status=p["status"], note=p.get("note", ""))
    return "resolutions", s.ResolutionSerializer(r).data


def op_claim_decide(user, p):
    claim = _get(s.AccountClaim, p["claim"])
    c = fin.decide_claim(user, claim, bool(p.get("approve")), note=p.get("note", ""), create_account=bool(p.get("create_account")),
                         monthly_rates=p.get("monthly_rates") or None)
    return "claims", s.ClaimSerializer(c).data


def op_claim_create(user, p):
    area = _get(s.TradingArea, p["area"]) if p.get("area") else None
    c = fin.submit_claim(user, stand_number=p["stand_number"], area=area, location=p.get("location", ""), business_name=p.get("business_name", ""),
                         id_number=p.get("id_number", ""), phone=p.get("phone", ""), claim_type=p.get("claim_type", "OWNER"), notes=p.get("notes", ""),
                         claim_id=p.get("id"))
    return "claims", s.ClaimSerializer(c).data


def op_reminders_send(user, p):
    from finance.models import Property

    props = Property.objects.alive().filter(is_active=True)
    if p.get("properties"):
        props = props.filter(pk__in=p["properties"])
    elif p.get("area"):
        props = props.filter(area_id=p["area"])
    else:
        raise ValidationError("Choose a business centre or stands.")
    n = fin.send_compliance_reminders(user, list(props), campaign=p.get("campaign", "Reminder from mobile app"), extra=p.get("extra", ""))
    return "", {"sent": n}


# --------------------------------------------- requests for funds & memos
def op_funds_create(user, p):
    from workflow import funds as fr
    from workflow.models import FundsRequestLine

    if not user.has_cap("funds.request"):
        raise PermissionDenied("Staff only.")
    lines = p.get("lines") or []
    if not lines:
        raise ValidationError("Add at least one line.")
    line = _get(BudgetLine, p["budget_line"]) if p.get("budget_line") else None
    req = FundsRequest.objects.create(
        id=p.get("id"), requested_by=user, created_by=user, department=user.department, request_type=p.get("request_type", "OTHER"),
        title=p["title"], purpose=p.get("purpose", ""), destination=p.get("destination", ""),
        depart_date=parse_date(p["depart_date"]) if p.get("depart_date") else None,
        return_date=parse_date(p["return_date"]) if p.get("return_date") else None, travellers=p.get("travellers", ""),
        currency=p.get("currency", "USD"), needed_by=parse_date(p["needed_by"]) if p.get("needed_by") else None,
        requires_payment=bool(p.get("requires_payment", True)), payee_name=p.get("payee_name", ""), payment_method=p.get("payment_method", "EFT"),
        payment_details=p.get("payment_details", ""), budget_line=line)
    for ln in lines:
        FundsRequestLine.objects.create(request=req, description=ln["description"], quantity=Decimal(str(ln.get("quantity") or 1)),
                                        unit_cost=Decimal(str(ln["unit_cost"])))
    req.recalc_total()
    if p.get("submit", True):
        fr.submit(user, req)
    return "funds_requests", s.FundsRequestSerializer(req).data


def op_funds_action(user, p):
    from workflow import funds as fr

    req = _get(FundsRequest, p["id"])
    if not fr.can_view(user, req):
        raise PermissionDenied("You cannot see this request.")
    a, note = p["action"], p.get("comment", "")
    if a == "submit":
        fr.submit(user, req)
    elif a in ("approve", "reject", "return"):
        fr.decide(user, req, a, note)
    elif a == "remind":
        fr.remind(user, req, note)
    elif a == "cancel":
        fr.cancel(user, req, note)
    elif a == "pay":
        fr.prepare_payment(user, req, method=p.get("method") or None)
    elif a == "confirm":
        fr.confirm_purchase(user, req, note)
    else:
        raise ValidationError("Unknown action.")
    req.refresh_from_db()
    return "funds_requests", s.FundsRequestSerializer(req).data


def op_memo_create(user, p):
    from accounts.models import User
    from workflow import memos as mm

    to_user = User.objects.filter(pk=p["to_user"]).first() if p.get("to_user") else None
    memo = mm.send(user, kind=p.get("kind", "MESSAGE"), to_department=p["to_department"], to_user=to_user, subject=p.get("subject", ""),
                   body=p.get("body", ""), priority=p.get("priority", "NORMAL"), memo_id=p.get("id"))
    return "memos", s.MemoSerializer(memo).data


def op_memo_reply(user, p):
    from accounts.models import User
    from workflow import memos as mm

    memo = _get(Memo, p["id"])
    if p.get("assigned_to"):
        mm.to_task(user, memo, assigned_to=User.objects.get(pk=p["assigned_to"]),
                   due_date=parse_date(p["due_date"]) if p.get("due_date") else None)
    else:
        mm.reply(user, memo, p.get("body", ""), close=bool(p.get("close")))
    memo.refresh_from_db()
    return "memos", s.MemoSerializer(memo).data


# --------------------------------------------- vouchers, cash-ups, orders, correspondence
def op_voucher_prepare(user, p):
    data = {"category": p.get("category", "SUPPLIER"), "description": p["description"], "purpose": p.get("purpose", ""),
            "currency": p.get("currency", "USD"), "method": p.get("method", "EFT"), "lines": p.get("lines") or [],
            "invoice_number": p.get("invoice_number", ""), "department": p.get("department") or user.department}
    if not data["lines"] and p.get("amount"):
        data["amount"] = Decimal(str(p["amount"]))
    if p.get("payee_name"):
        data["payee_name"] = p["payee_name"]
    if p.get("supplier"):
        data["supplier"] = _get(s.Supplier, p["supplier"])
    if p.get("budget_line"):
        data["budget_line"] = _get(BudgetLine, p["budget_line"])
    if p.get("purchase_order"):
        data["purchase_order"] = _get(s.PurchaseOrder, p["purchase_order"])
    if p.get("id"):
        data["id"] = p["id"]
    v = fin.prepare_voucher(user, **data)
    return "vouchers", s.VoucherSerializer(v).data


def op_voucher_pay(user, p):
    v = fin.pay_voucher(user, _get(PaymentVoucher, p["voucher"]), bank_account=_get(s.BankAccount, p["bank_account"]),
                        payment_reference=p.get("payment_reference", ""))
    return "vouchers", s.VoucherSerializer(v).data


def op_cashup_submit(user, p):
    cu = fin.submit_cashup(user, currency=p.get("currency", "USD"), declared_cash=Decimal(str(p["declared_cash"])), notes=p.get("notes", ""))
    return "cashups", s.CashUpSerializer(cu).data


def op_cashup_verify(user, p):
    cu = fin.verify_cashup(user, _get(s.CashUp, p["cashup"]), bool(p.get("ok")), p.get("notes", ""))
    return "cashups", s.CashUpSerializer(cu).data


def op_po_create(user, p):
    po = fin.raise_purchase_order(user, _get(Requisition, p["requisition"]), _get(s.Supplier, p["supplier"]),
                                  Decimal(str(p["amount"])) if p.get("amount") else None,
                                  parse_date(p["expected_delivery"]) if p.get("expected_delivery") else None, p.get("notes", ""))
    return "purchase_orders", s.PurchaseOrderSerializer(po).data


def op_po_receive(user, p):
    po = fin.receive_goods(user, _get(s.PurchaseOrder, p["po"]), p.get("notes", ""))
    return "purchase_orders", s.PurchaseOrderSerializer(po).data


def op_correspondence_create(user, p):
    from accounts.models import User

    to = User.objects.filter(pk=p.get("addressed_to") or 0, user_type=User.UserType.STAFF).first()
    c = wf.log_correspondence(user, sender=p["sender"], sender_contact=p.get("sender_contact", ""), subject=p["subject"],
                              department=p.get("department") or (to.department if to else "") or "EXEC",
                              assigned_to=User.objects.filter(pk=p.get("assigned_to") or 0).first(),
                              file_reference=p.get("file_reference", ""), corr_id=p.get("id"), addressed_to=to, routing_note=p.get("note", ""))
    return "correspondence", s.CorrespondenceSerializer(c).data


def op_letter_route(user, p):
    from accounts.models import User

    to = User.objects.filter(pk=p.get("to_user") or 0, user_type=User.UserType.STAFF).first()
    c = wf.route_letter(user, _get(s.Correspondence, p["id"]), p.get("action", ""), to_user=to, department=p.get("department", ""),
                        title=p.get("title", ""), due_date=parse_date(p["due_date"]) if p.get("due_date") else None, note=p.get("note", ""))
    return "correspondence", s.CorrespondenceSerializer(c).data


def op_phone_message_create(user, p):
    from accounts.models import User

    m = wf.take_phone_message(user, caller_name=p.get("caller_name", ""), caller_phone=p.get("caller_phone", ""), message=p.get("message", ""),
                              for_user=User.objects.filter(pk=p.get("for_user") or 0, user_type=User.UserType.STAFF).first(),
                              for_department=p.get("for_department", ""), call_back=p.get("call_back", True) not in (False, "false"),
                              msg_id=p.get("id"))
    return "phone_messages", s.PhoneMessageSerializer(m).data


def op_phone_message_done(user, p):
    m = wf.phone_message_done(user, _get(s.PhoneMessage, p["id"]), p.get("note", ""))
    return "phone_messages", s.PhoneMessageSerializer(m).data


def op_correspondence_update(user, p):
    c = wf.update_correspondence(user, _get(s.Correspondence, p["id"]), status=p.get("status", ""), response_summary=p.get("response_summary", ""))
    return "correspondence", s.CorrespondenceSerializer(c).data


# ------------------------------------------------------------------ payroll
def op_salary_update(user, p):
    from accounts.models import User

    emp = User.objects.filter(pk=p["employee"]).first()
    if emp is None:
        raise ValidationError("Employee not found.")
    data = {k: v for k, v in p.items() if k in pr.FIELDS}
    prof = pr.update_salary(user, emp, **data)
    return "salary_profiles", s.SalaryProfileSerializer(prof).data


def op_payroll_run(user, p):
    n = pr.run_payroll(user, int(p["year"]), int(p["month"]))
    return "", {"created": n}


def op_payroll_approve(user, p):
    n = pr.approve_payroll(user, int(p["year"]), int(p["month"]))
    return "", {"approved": n}


def op_payslip_pay(user, p):
    slip = _get(s.Payslip, p["payslip"])
    bank = _get(s.BankAccount, p["bank_account"]) if p.get("bank_account") else None
    pr.pay_payslip(user, slip, amount=p["amount"], method=p.get("method", "EFT"), reference=p.get("reference", ""), bank_account=bank)
    slip.refresh_from_db()
    return "payslips", s.PayslipSerializer(slip).data


# ------------------------------------------------- fines & Social Services
def _form_save(user, p, form_cls, model, cap, entity, serializer, prepare=None):
    """Create or edit a register record from the app with the same form (and rules) as the website."""
    caps = cap if isinstance(cap, tuple) else (cap,)
    if not user.has_cap(*caps):
        raise PermissionDenied(f"You need: {', '.join(caps)}")
    instance = model.objects.alive().filter(pk=p.get("id")).first() if p.get("id") else None
    data = {k: v for k, v in p.items() if k not in ("id",)}
    if instance is not None:   # an edit only sends what changed – keep the rest
        initial = {f: getattr(instance, f + "_id", None) if hasattr(instance, f + "_id") else getattr(instance, f) for f in form_cls._meta.fields}
        data = {**{k: v for k, v in initial.items() if v is not None}, **data}
    else:   # a new record: anything the phone left out takes the register's default (e.g. 0 goats, status Active)
        for name in form_cls._meta.fields:
            f = model._meta.get_field(name)
            if name not in data and f.has_default():
                data[name] = f.get_default()
    form = form_cls(data=data, instance=instance)
    if not form.is_valid():
        raise ValidationError("; ".join(f"{k}: {' '.join(v)}" for k, v in form.errors.items()))
    obj = form.save(commit=False)
    if instance is None:
        if p.get("id"):
            obj.id = p["id"]
        obj.created_by = user
        if prepare:
            prepare(obj)
    obj.save()
    return entity, serializer(obj).data


def op_register_save(user, p):
    from social import forms as sf

    reg = p.get("register")
    kinds = {
        "wildlife": (sf.WildlifeForm, s.sm.WildlifeRecord, "wildlife.manage", s.WildlifeSerializer, lambda o: setattr(o, "recorded_by", user)),
        "hunting_quotas": (sf.QuotaForm, s.sm.HuntingQuota, "hunts.manage", s.QuotaSerializer, None),
        "resource_permits": (sf.PermitForm, s.sm.ResourcePermit, "permits.manage", s.PermitSerializer, lambda o: setattr(o, "applied_by", user)),
        "farms": (sf.FarmForm, s.sm.Farm, "farms.manage", s.FarmSerializer, None),
        "water_points": (sf.WaterPointForm, s.sm.WaterPoint, "water.manage", s.WaterPointSerializer, None),
        "roads": (_regs.form_for("roads"), s.dm.Road, "roads.manage", s.RoadSerializer, None),
        "public_lights": (_regs.form_for("lights"), s.dm.PublicLight, "lighting.manage", s.LightSerializer, None),
        "work_orders": (_regs.form_for("works"), s.dm.WorkOrder, "works.manage", s.WorkOrderSerializer, None),
        "record_files": (_regs.form_for("records"), s.dm.RecordFile, "records.manage", s.RecordFileSerializer, None),
        "health_inspections": (_regs.form_for("inspections"), s.sm.HealthInspection, "health.manage", s.InspectionSerializer,
                               lambda o: setattr(o, "inspector", user)),
        "sanitation": (_regs.form_for("sanitation"), s.sm.SanitationFacility, "sanitation.manage", s.SanitationSerializer, None),
        "social_facilities": (_regs.form_for("facilities"), s.sm.SocialFacility, "facilities.manage", s.FacilitySerializer, None),
        "land_parcels": (_regs.form_for("land"), s.dm.LandParcel, "land.manage", s.LandParcelSerializer, None),
        "available_stands": (_regs.form_for("available"), s.AvailableStand, "stands.manage", s.AvailableStandSerializer, None),
        "stand_layouts": (_regs.form_for("layouts"), s.StandLayout, "stands.manage", s.StandLayoutSerializer, None),
        "development_inspections": (_regs.form_for("devinspections"), s.DevelopmentInspection, "stands.manage", s.DevelopmentInspectionSerializer,
                                    lambda o: setattr(o, "inspector", user)),
        "engagements": (_regs.form_for("engagements"), s.dm.Engagement, "engagements.manage", s.EngagementSerializer,
                        lambda o: setattr(o, "officer", user)),
        "public_notices": (_regs.form_for("notices"), s.dm.PublicNotice, "notices.manage", s.NoticeSerializer, lambda o: setattr(o, "posted_by", user)),
        "audit_engagements": (_regs.form_for("audits"), s.dm.AuditEngagement, "auditplan.manage", s.AuditEngagementSerializer, None),
        "staff_records": (_regs.form_for("staff_records"), s.dm.StaffRecord, "hr.manage", s.StaffRecordSerializer, None),
        "vehicles": (_regs.form_for("vehicles"), s.dm.Vehicle, "fleet.manage", s.VehicleSerializer, None),
        "appointments": (_regs.form_for("diary"), s.dm.Appointment, "diary.manage", s.AppointmentSerializer, None),
        "vehicle_trips": (_regs.form_for("trips"), s.dm.VehicleTrip, "fleet.manage", s.TripSerializer, None),
        "fuel_issues": (_regs.form_for("fuel"), s.dm.FuelIssue, "fleet.manage", s.FuelSerializer, None),
        "quotations": (_regs.form_for("quotations"), s.dm.SupplierQuotation, "quotations.manage", s.QuotationSerializer, None),
        "vacancies": (_regs.form_for("vacancies"), s.dm.Vacancy, "recruitment.manage", s.VacancySerializer, None),
        "applicants": (_regs.form_for("applicants"), s.dm.Applicant, "recruitment.manage", s.ApplicantSerializer, None),
        "trainings": (_regs.form_for("trainings"), s.dm.StaffTraining, "training.manage", s.TrainingSerializer, None),
        "disciplinary_cases": (_regs.form_for("discipline"), s.dm.DisciplinaryCase, "discipline.manage", s.DisciplineSerializer, None),
        "councillors": (_regs.form_for("councillors"), s.dm.Councillor, "councillors.manage", s.CouncillorSerializer, None),
        "burials": (_regs.form_for("burials"), s.dm.Burial, "burials.manage", s.BurialSerializer, None),
        "procurement_plan": (_regs.form_for("procplan"), s.dm.ProcurementPlanItem, "procplan.manage", s.ProcurementPlanSerializer, None),
        "welfare": (_regs.form_for("welfare"), s.dm.WelfareAssistance, "welfare.manage", s.WelfareSerializer, None),
        "development_levy": (_regs.form_for("devlevy"), s.dm.DevelopmentLevy, "devlevy.manage", s.DevelopmentLevySerializer, None),
        "impounded_animals": (_regs.form_for("pound"), s.dm.ImpoundedAnimal, "pound.manage", s.PoundSerializer, None),
        "dip_tanks": (_regs.form_for("diptanks"), s.dm.DipTank, "diptanks.manage", s.DipTankSerializer, None),
        "store_items": (_regs.form_for("stores_items"), s.dm.StoreItem, "stores.manage", s.StoreItemSerializer, None),
        "store_movements": (_regs.form_for("stores_moves"), s.dm.StoreMovement, "stores.manage", s.StoreMovementSerializer, None),
        "bank_reconciliations": (_regs.form_for("bankrec"), s.dm.BankReconciliation, "bankrec.prepare", s.BankReconciliationSerializer, None),
        "valuations": (_regs.form_for("valuations"), s.dm.ValuationEntry, ("valuation.manage", "valuation.approve"), s.ValuationSerializer, None),
        "livestock_permits": (_regs.form_for("livestock"), s.dm.LivestockPermit, "livestock.manage", s.LivestockPermitSerializer, None),
    }
    if reg not in kinds:
        raise ValidationError("Unknown register.")
    form_cls, model, cap, ser, prepare = kinds[reg]
    fields = p.get("fields") or {}
    if reg == "resource_permits" and p.get("id") and model.objects.filter(pk=p["id"]).exclude(status="APPLIED").exists():
        raise ValidationError("A decided permit cannot be changed.")
    return _form_save(user, {"id": p.get("id"), **fields}, form_cls, model, cap, reg, ser, prepare)


def op_fine_issue(user, p):
    from finance.models import ClientAccount

    fine = fin.issue_fine(user, offence=_get(s.Offence, p["offence"]), offender_name=p["offender_name"], location=p["location"],
                          amount=p.get("amount") or None, account=_get(ClientAccount, p["account"]) if p.get("account") else None,
                          national_id=p.get("national_id", ""), phone=p.get("phone", ""), vehicle_reg=p.get("vehicle_reg", ""),
                          ward=p.get("ward") or None, notes=p.get("notes", ""), fine_id=p.get("id"))
    return "fines", s.FineSerializer(fine).data


def op_fine_decide(user, p):
    fine = fin.decide_fine(user, _get(s.Fine, p["fine"]), p.get("action"), p.get("reason", ""))
    return "fines", s.FineSerializer(fine).data


def op_hunt_book(user, p):
    from finance.models import ClientAccount
    from social import services as sv

    hunt = sv.book_hunt(user, quota=_get(s.sm.HuntingQuota, p["quota"]), operator=_get(ClientAccount, p["operator"]), client_name=p["client_name"],
                        trophy_fee=p.get("trophy_fee") or None, hunt_id=p.get("id"), professional_hunter=p.get("professional_hunter", ""),
                        client_nationality=p.get("client_nationality", ""), hunt_date=p.get("hunt_date") or None)
    return "trophy_hunts", s.HuntSerializer(hunt).data


def op_hunt_action(user, p):
    from social import services as sv

    hunt = sv.hunt_action(user, _get(s.sm.TrophyHunt, p["hunt"]), p.get("action"), hunt_date=p.get("hunt_date") or None,
                          trophy_details=p.get("trophy_details", ""))
    return "trophy_hunts", s.HuntSerializer(hunt).data


def op_permit_decide(user, p):
    from social import services as sv

    permit = sv.decide_permit(user, _get(s.sm.ResourcePermit, p["permit"]), p.get("action"), p.get("note", ""), unit_fee=p.get("unit_fee"))
    return "resource_permits", s.PermitSerializer(permit).data


def op_extraction_record(user, p):
    from social import services as sv

    permit = _get(s.sm.ResourcePermit, p["permit"])
    sv.record_extraction(user, permit, quantity=p["quantity"], date=p.get("date") or None, vehicle_reg=p.get("vehicle_reg", ""),
                         destination=p.get("destination", ""), notes=p.get("notes", ""), extraction_id=p.get("id"))
    permit.refresh_from_db()
    return "resource_permits", s.PermitSerializer(permit).data


def op_permit_check_in(user, p):
    """Monitor at the site: verify the permit number and check the vehicle in."""
    from social import services as sv

    permit = sv.find_permit(p.get("number", "")) if p.get("number") else _get(s.sm.ResourcePermit, p["permit"])
    sv.check_in(user, permit, vehicle_reg=p.get("vehicle_reg", ""), notes=p.get("notes", ""), visit_id=p.get("id"))
    permit.refresh_from_db()
    return "resource_permits", s.PermitSerializer(permit).data


def op_permit_check_out(user, p):
    """Monitor: the vehicle leaves – quantity loaded, ticked collected (or not)."""
    from social import services as sv
    from social.models import Extraction

    visit = _get(Extraction, p["visit"])
    sv.check_out(user, visit, quantity=p.get("quantity") or None, collected=p.get("collected", True) not in (False, "false", "0"),
                 destination=p.get("destination", ""), notes=p.get("notes", ""))
    return "resource_permits", s.PermitSerializer(visit.permit).data


def op_work_action(user, p):
    wo = _regs.work_action(user, _get(s.dm.WorkOrder, p["work_order"]), p.get("action"), assigned_to=p.get("assigned_to"), notes=p.get("notes", ""),
                           materials=p.get("materials", ""), labour_days=p.get("labour_days") or None, cost=p.get("cost") or None)
    return "work_orders", s.WorkOrderSerializer(wo).data


def op_record_action(user, p):
    rf = _regs.record_action(user, _get(s.dm.RecordFile, p["record_file"]), p.get("action"), borrower=p.get("borrower"),
                             due_back=p.get("due_back") or None, notes=p.get("notes", ""))
    return "record_files", s.RecordFileSerializer(rf).data


STAFF_OPS = {
    "record.delete": lambda user, p: op_record_delete(user, p),
    "stand_beneficiary.save": lambda user, p: op_stand_beneficiary_save(user, p),
    "stand_beneficiary.remove": lambda user, p: op_stand_beneficiary_remove(user, p),
    "certificate.action": lambda user, p: op_certificate_action(user, p),
    "work.action": op_work_action,
    "record.action": op_record_action,
    "register.save": op_register_save,
    "fine.issue": op_fine_issue,
    "fine.decide": op_fine_decide,
    "hunt.book": op_hunt_book,
    "hunt.action": op_hunt_action,
    "permit.decide": op_permit_decide,
    "extraction.record": op_extraction_record,
    "permit.check_in": op_permit_check_in,
    "permit.check_out": op_permit_check_out,
    "licence.apply": op_licence_apply,      # Finance captures applications at the counter / in the field
    "salary.update": op_salary_update,
    "payroll.run": op_payroll_run,
    "payroll.approve": op_payroll_approve,
    "payslip.pay": op_payslip_pay,
    "voucher.prepare": op_voucher_prepare,
    "voucher.pay": op_voucher_pay,
    "cashup.submit": op_cashup_submit,
    "cashup.verify": op_cashup_verify,
    "po.create": op_po_create,
    "po.receive": op_po_receive,
    "correspondence.create": op_correspondence_create,
    "correspondence.update": op_correspondence_update,
    "letter.route": op_letter_route,
    "phone_message.create": op_phone_message_create,
    "phone_message.done": op_phone_message_done,
    "funds.create": op_funds_create,
    "funds.action": op_funds_action,
    "memo.create": op_memo_create,
    "memo.reply": op_memo_reply,
    "requisition.create": op_requisition_create,
    "task.create": op_task_create,
    "stand.action": op_stand_action,
    "business.register": op_business_register,
    "bankrec.action": op_bankrec_action,
    "valuation.action": op_valuation_action,
    "livestock.action": op_livestock_action,
    "project.update": op_project_update,
    "finding.respond": op_finding_respond,
    "incident.create": op_incident_create,
    "incident.update": op_incident_update,
    "activity.create": op_activity_create,
    "activity.report": op_activity_report,
    "activity.verify": op_activity_verify,
    "plan.action": op_plan_action,
    "plan.create": op_plan_create,
    "asset.condition": op_asset_condition,
    "ict.create": op_ict_create,
    "ict.action": op_ict_action,
    "resolution.update": op_resolution_update,
    "claim.decide": op_claim_decide,
    "reminders.send": op_reminders_send,
    "receipt.create": op_receipt_create,
    "receipt.void_request": op_receipt_void_request,
    "receipt.void_decide": op_receipt_void_decide,
    "leave.decide": op_leave_decide,
    "device.register": op_device_register,
    "device.unregister": op_device_unregister,
    "complaint.create": op_complaint_create,
    "complaint.action": op_complaint_action,
    "service_request.create": op_service_request_create,
    "service_request.action": op_service_request_action,
    "task.update": op_task_update,
    "requisition.decide": op_requisition_decide,
    "voucher.decide": op_voucher_decide,
    "licence.inspect": op_licence_inspect,
    "licence.decide": op_licence_decide,
    "leave.apply": op_leave_apply,
    "stand.create": op_stand_create,
    "notification.read": op_notification_read,
}

def op_client_permit_apply(user, p):
    """A resident (e.g. a sand collector) applies for a natural-resources permit in the client app.
    No council account yet? One is opened from their profile so the fee can be billed and paid in the app."""
    from finance.models import ClientAccount
    from social import services as sv

    accounts = _accounts_for(user)
    if p.get("holder"):
        holder = _get(ClientAccount, p["holder"], ClientAccount.objects.filter(pk__in=accounts.values("pk")))
    else:
        holder = accounts.first()
        if holder is None:
            holder = ClientAccount.objects.create(name=user.get_full_name() or user.username, phone=user.phone, id_number=user.national_id or "",
                                                  email=user.email, ward=user.ward, created_by=user)
            holder.portal_users.add(user)
    permit = sv.client_apply_permit(user, holder=holder, permit_type=p["permit_type"], location=p["location"], ward=p.get("ward") or None,
                                    quantity=p["quantity"], days=int(p.get("days") or 30), permit_id=p.get("id"), purpose=p.get("purpose", ""),
                                    collection_date=p.get("collection_date") or None,
                                    **{k: p.get(k, "") for k in sv.VEHICLE_FIELDS})
    return "resource_permits", s.PermitSerializer(permit).data


def op_stand_beneficiary_save(user, p):
    b = fin.save_stand_beneficiary(user, _get(Property, p["property"]), full_name=p.get("full_name", ""), relationship=p.get("relationship", ""),
                                   national_id=p.get("national_id", ""), phone=p.get("phone", ""),
                                   date_of_birth=parse_date(p["date_of_birth"]) if p.get("date_of_birth") else None,
                                   lives_here=p.get("lives_here", True) not in (False, "false", "0"), notes=p.get("notes", ""), ben_id=p.get("id"))
    return "stand_beneficiaries", s.StandBeneficiarySerializer(b).data


def op_stand_beneficiary_remove(user, p):
    b = fin.remove_stand_beneficiary(user, _get(s.StandBeneficiary, p["beneficiary"]))
    return "stand_beneficiaries", s.StandBeneficiarySerializer(b).data


def op_certificate_request(user, p):
    address = p.get("address", "")
    if p.get("stand_number"):
        prop, address = fin.certificate_stand(user, p.get("kind", ""), p["stand_number"], address)
    else:
        prop = _get(Property, p["property"]) if p.get("property") else None
    c = fin.request_certificate(user, kind=p.get("kind", ""), property=prop, purpose=p.get("purpose", ""), address=address,
                                ward=p.get("ward") or None, other_party_name=p.get("other_party_name", ""), other_party_id=p.get("other_party_id", ""),
                                event_date=parse_date(p["event_date"]) if p.get("event_date") else None, place=p.get("place", ""), req_id=p.get("id"),
                                beneficiary=_get(s.StandBeneficiary, p["beneficiary"]) if p.get("beneficiary") else None,
                                subject_name=p.get("subject_name", ""), subject_id=p.get("subject_id", ""), subject_phone=p.get("subject_phone", ""),
                                subject_relationship=p.get("subject_relationship", ""), for_self=p.get("for_self") in (True, "true", "1"))
    return "certificates", s.CertificateSerializer(c).data


def op_certificate_action(user, p):
    c = fin.certificate_action(user, _get(s.CertificateRequest, p["certificate"]), p.get("action", ""), note=p.get("note", ""))
    return "certificates", s.CertificateSerializer(c).data


CLIENT_OPS = {
    "device.register": op_device_register,
    "device.unregister": op_device_unregister,
    "licence.renew": lambda user, p: op_licence_renew(user, p),
    "record.delete": lambda user, p: op_record_delete(user, p),
    "stand_beneficiary.save": op_stand_beneficiary_save,
    "stand_beneficiary.remove": op_stand_beneficiary_remove,
    "certificate.request": op_certificate_request,
    "permit.apply": op_client_permit_apply,
    "claim.create": op_claim_create,
    "plan.create": op_plan_create,
    "complaint.create": op_complaint_create,
    "service_request.create": op_service_request_create,
    "licence.apply": op_licence_apply,
    "stand.create": op_stand_create,
    "notification.read": op_notification_read,
}


def op_record_delete(user, p):
    """Delete any record the user may delete (same rules as the websites). ``entity`` is the app's list name."""
    if p.get("entity") == "plan_files":                     # one file of a building plan (the plan re-syncs without it)
        from departments.models import PlanFile

        f = PlanFile.objects.filter(pk=p.get("id")).select_related("plan").first()
        if f is None:
            raise ValidationError("It has already been deleted.")
        if not f.is_deleted:
            deletion.delete(user, f, reason=p.get("reason", ""))
        f.plan.refresh_from_db()
        return "building_plans", s.BuildingPlanSerializer(f.plan).data
    ents = entities_for(user)
    if p.get("entity") not in ents:
        raise ValidationError("This cannot be deleted.")
    model = ents[p["entity"]][0].model
    serializer = ents[p["entity"]][1]
    obj = model.objects.filter(pk=p.get("id")).first() if p.get("id") else None
    if obj is None:
        raise ValidationError("It has already been deleted.")
    if not obj.is_deleted:
        deletion.delete(user, obj, reason=p.get("reason", ""))
        obj.refresh_from_db()
    return p["entity"], serializer(obj).data


def push(user, operations, device_id=""):
    handlers = CLIENT_OPS if user.is_client else STAFF_OPS
    results = []
    for op in operations:
        op_id = op.get("op_id")
        op_type = op.get("type", "")
        existing = SyncOperation.objects.filter(op_id=op_id).first() if op_id else None
        if existing:
            if existing.user_id != user.pk:
                results.append({"op_id": op_id, "status": "rejected", "error": "Operation id belongs to another user."})
                continue
            results.append({"op_id": op_id, "status": existing.status, "duplicate": True, "error": existing.error, **existing.result})
            continue
        handler = handlers.get(op_type)
        status, error, result = "applied", "", {}
        if handler is None:
            status, error = "rejected", f"Operation '{op_type}' is not allowed for this app/user."
        else:
            try:
                with transaction.atomic():
                    entity, record = handler(user, op.get("payload") or {})
                result = {"entity": entity, "record": record} if entity else {"info": record}
            except PermissionDenied as exc:
                status, error = "rejected", str(exc) or "Permission denied."
            except ValidationError as exc:
                status, error = "rejected", " ".join(exc.messages)
            except (KeyError, TypeError, ValueError) as exc:
                status, error = "rejected", f"Invalid data: {exc}"
        if op_id:
            SyncOperation.objects.create(op_id=op_id, user=user, device_id=device_id, op_type=op_type, payload=op.get("payload") or {},
                                         status=status, error=error, result=_json(result), client_created_at=_dt(op.get("created_at")))
        results.append({"op_id": op_id, "status": status, "error": error, **_json(result)})
    return results


def _json(data):
    import json

    from rest_framework.utils.encoders import JSONEncoder

    return json.loads(json.dumps(data, cls=JSONEncoder))
