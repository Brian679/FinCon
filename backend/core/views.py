from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone

from accounts.decorators import cap_required, staff_required

from .models import AuditLog, Department, Notification, ServiceStandard


def landing(request):
    if request.user.is_authenticated:
        return redirect("accounts:home")
    from core import landing_content as lc
    from departments.models import PublicNotice

    today = timezone.localdate()
    notices = PublicNotice.objects.alive().filter(is_published=True, publish_from__lte=today) \
        .filter(Q(expires_on__isnull=True) | Q(expires_on__gte=today))[:3]
    return render(request, "core/landing.html", {"standards": ServiceStandard.objects.all(), "notices": notices,
                                                 "title": "Home", **lc.context()})


def charter(request):
    return render(request, "core/charter.html", {"standards": ServiceStandard.objects.all()})


def offline(request):
    return render(request, "core/offline.html")


def service_worker(request):
    from .context_processors import ASSET_VERSION

    resp = HttpResponse(render_to_string("core/sw.js", {"ASSET_VERSION": ASSET_VERSION}), content_type="application/javascript")
    resp["Cache-Control"] = "no-cache"   # browsers re-check the service worker on every visit, so updates reach them at once
    return resp


def manifest(request):
    return JsonResponse({
        "name": "Chipinge RDC Council System",
        "short_name": "Chipinge RDC",
        "start_url": "/staff/" if getattr(request, "site_kind", "") == "staff" else "/portal/",
        "display": "standalone",
        "background_color": "#ffffff",
        "theme_color": "#1f7a3a",
        "icons": [
            {"src": "/static/img/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/static/img/icon-512.png", "sizes": "512x512", "type": "image/png"},
        ],
    })


def pending_approvals(user):
    """Documents waiting for this user's decision."""
    from finance import services
    from finance.models import Licence, PaymentVoucher, Receipt, Requisition

    items = []
    open_reqs = Requisition.objects.alive().exclude(status__in=[Requisition.Status.DRAFT, Requisition.Status.ORDERED,
                                                                 Requisition.Status.REJECTED, Requisition.Status.CANCELLED])
    for r in open_reqs.select_related("requested_by")[:200]:
        stage = services.requisition_next_action(user, r)
        if stage and r.requested_by_id != user.pk:
            items.append({"kind": "Requisition", "ref": r.number, "text": f"{r.get_department_display()} – USD {r.total}", "stage": stage, "url": f"/staff/finance/requisitions/{r.pk}/"})
    for v in PaymentVoucher.objects.alive().filter(status__in=[PaymentVoucher.Status.PREPARED, PaymentVoucher.Status.CHECKED, PaymentVoucher.Status.APPROVED])[:200]:
        stage = services.voucher_next_action(user, v)
        if stage and v.prepared_by_id != user.pk:
            items.append({"kind": "Payment voucher", "ref": v.number, "text": f"{v.payee_name} – {v.currency} {v.amount}", "stage": stage, "url": f"/staff/finance/vouchers/{v.pk}/"})
    from workflow import funds as fr

    for r in fr.awaiting(user):
        items.append({"kind": "Request for funds", "ref": r.reference, "text": f"{r.get_department_display()} – {r.title} – {r.currency} {r.total:,.2f}",
                      "stage": fr.STAGE_LABEL.get(r.status, ""), "url": f"/staff/funds/{r.pk}/"})
    if user.has_cap("voucher.prepare"):
        from workflow.models import FundsRequest

        for r in FundsRequest.objects.alive().filter(status=FundsRequest.Status.PENDING_PAYMENT)[:50]:
            items.append({"kind": "Request for funds", "ref": r.reference, "text": f"{r.title} – {r.currency} {r.total:,.2f}",
                          "stage": "Prepare payment voucher", "url": f"/staff/funds/{r.pk}/"})
    if user.has_cap("receipt.void_approve"):
        for r in Receipt.objects.alive().filter(status=Receipt.Status.VOID_REQUESTED).exclude(void_requested_by=user)[:50]:
            items.append({"kind": "Receipt void", "ref": r.number, "text": r.void_reason, "stage": "Approve void", "url": f"/staff/finance/receipts/{r.pk}/"})
    if user.has_cap("licence.inspect"):
        for lic in Licence.objects.alive().filter(status=Licence.Status.INSPECTION)[:50]:
            items.append({"kind": "Licence", "ref": lic.number, "text": lic.business_name, "stage": "Inspection", "url": f"/staff/finance/licences/{lic.pk}/"})
    if user.has_cap("licence.approve"):
        for lic in Licence.objects.alive().filter(status__in=[Licence.Status.APPLIED, Licence.Status.INSPECTED])[:50]:
            items.append({"kind": "Licence", "ref": lic.number, "text": lic.business_name, "stage": "Approval", "url": f"/staff/finance/licences/{lic.pk}/"})
    if user.has_cap("stands.allocate"):
        from departments.models import StandApplication

        for st in StandApplication.objects.alive().filter(status__in=["RECEIVED", "SHORTLISTED"]).order_by("created_at")[:50]:
            items.append({"kind": "Stand application", "ref": st.reference, "text": f"{st.applicant_name} – {st.get_stand_type_display()}",
                          "stage": st.get_status_display(), "url": f"/staff/growth-points/stands/{st.pk}/"})
    if user.has_cap("leave.approve", "leave.hr_approve", "leave.ceo_approve"):
        from departments import leave

        for lv in leave.awaiting(user)[:50]:
            items.append({"kind": "Leave", "ref": str(lv.employee), "text": f"{lv.get_leave_type_display()} {lv.days} day(s)",
                          "stage": leave.LABELS.get(lv.stage, "Approval"), "url": f"/staff/leave/{lv.pk}/"})
    return items


def finance_kpis():
    from finance.models import Bill, ClientAccount, PaymentVoucher, Receipt

    today = timezone.localdate()
    month_start = today.replace(day=1)
    receipts = Receipt.objects.alive().filter(status__in=Receipt.COUNTABLE)
    return {
        "today": receipts.filter(created_at__date=today).aggregate(t=Sum("base_amount"), n=Count("id")),
        "month": receipts.filter(created_at__date__gte=month_start).aggregate(t=Sum("base_amount"), n=Count("id")),
        "paid_out_month": PaymentVoucher.objects.alive().filter(status=PaymentVoucher.Status.PAID, paid_at__date__gte=month_start).aggregate(t=Sum("base_amount"))["t"] or 0,
        "debtors": ClientAccount.objects.alive().filter(balance__gt=0).aggregate(t=Sum("balance"), n=Count("id")),
        "overdue_bills": Bill.objects.alive().filter(status__in=[Bill.Status.UNPAID, Bill.Status.PART_PAID], due_date__lt=today).count(),
    }


@staff_required
def dashboard(request):
    from departments.models import AuditFinding, Project
    from workflow.models import Complaint, ServiceRequest, Task

    user = request.user
    ctx = {"title": "Dashboard", "approvals": pending_approvals(user)}
    ctx["my_tasks"] = Task.objects.alive().filter(assigned_to=user, status__in=[Task.Status.OPEN, Task.Status.IN_PROGRESS])[:10]
    from workflow import services as _wf
    from workflow.models import PhoneMessage

    ctx["in_tray"] = list(_wf.in_tray(user).select_related("created_by")[:8])
    mine = Q(for_user=user) | (Q(for_user__isnull=True, for_department=user.department) if user.is_head else Q(pk__in=[]))
    ctx["calls"] = list(PhoneMessage.objects.alive().filter(mine, status=PhoneMessage.Status.NEW)[:6]) if not user.has_cap("calls.log") else []
    dept_filter = Q() if user.sees_all_departments() else Q(department=user.department)
    from workflow.services import complaint_scope

    ctx["complaints_open"] = complaint_scope(user, Complaint.objects.alive()).exclude(status__in=[Complaint.Status.RESOLVED, Complaint.Status.CLOSED])
    ctx["complaints_unacked"] = ctx["complaints_open"].filter(acknowledged_at__isnull=True).count()
    ctx["requests_open"] = ServiceRequest.objects.alive().filter(dept_filter).exclude(
        status__in=[ServiceRequest.Status.RESOLVED, ServiceRequest.Status.CLOSED, ServiceRequest.Status.REJECTED])
    ctx["requests_overdue"] = ctx["requests_open"].filter(due_at__lt=timezone.now()).count()
    ctx["complaints_open_count"] = ctx["complaints_open"].count()
    ctx["requests_open_count"] = ctx["requests_open"].count()
    from workflow import funds as fr
    from workflow.models import FundsRequest

    ctx["my_funds"] = [{"obj": r, "where": fr.where_now(r)} for r in FundsRequest.objects.alive().filter(
        requested_by=user, status__in=FundsRequest.OPEN + ("RETURNED",))[:8]]
    if user.has_cap("finance.view_all", "finance.view"):
        from finance.views import finance_dashboard_context

        ctx.update(finance_dashboard_context(user))
    if user.has_cap("projects.view"):
        ctx["projects"] = Project.objects.alive().exclude(status=Project.Status.COMPLETED)[:6]
    if user.has_cap("audit.findings_view", "audit.respond"):
        qs = AuditFinding.objects.alive().exclude(status=AuditFinding.Status.CLOSED)
        if not user.sees_all_departments():
            qs = qs.filter(department=user.department)
        ctx["open_findings"] = qs.count()
    return render(request, "core/dashboard.html", ctx)


def ceo_awaiting_items():
    """Everything waiting for the CEO's decision (for the CEO and the Personal Assistant's follow-up)."""
    from accounts.models import User

    ceo = User.objects.filter(role="CEO", is_active=True).first()
    if ceo is None:
        return []
    items = pending_approvals(ceo)
    from workflow.models import Correspondence

    from django.db.models import Q

    letters = Correspondence.objects.alive().filter(status__in=[Correspondence.Status.RECEIVED, Correspondence.Status.ASSIGNED]).filter(
        Q(addressed_to=ceo) | Q(addressed_to__isnull=True, assigned_to=ceo))
    for c in letters[:50]:
        items.append({"kind": "Incoming letter", "ref": c.reference, "text": f"{c.sender} – {c.subject}", "stage": "In the CEO's in-tray",
                      "url": f"/staff/correspondence/{c.pk}/view/"})
    return items


@cap_required("ceo.followup")
def ceo_awaiting(request):
    items = ceo_awaiting_items()
    return render(request, "core/ceo_awaiting.html", {"title": "Awaiting the CEO", "items": items})


@cap_required("reports.executive")
def executive(request):
    """CEO's whole-council view, including Client Charter compliance."""
    from departments.models import AuditFinding, LeaveRequest, Project, StandApplication
    from finance.models import Licence, PaymentVoucher, Requisition
    from workflow.models import Complaint, Correspondence, ServiceRequest, Task

    now = timezone.now()
    since = now - timedelta(days=90)
    complaints = Complaint.objects.alive().filter(created_at__gte=since)
    acked = complaints.filter(acknowledged_at__isnull=False)
    acked_in_time = sum(1 for c in acked if c.acknowledged_at <= c.acknowledge_due)
    requests = ServiceRequest.objects.alive().filter(created_at__gte=since)
    resolved = requests.filter(resolved_at__isnull=False)
    resolved_in_time = sum(1 for r in resolved if r.due_at and r.resolved_at <= r.due_at)
    corr = Correspondence.objects.alive().filter(created_at__gte=since, responded_at__isnull=False)
    corr_in_time = sum(1 for c in corr if c.response_due and c.responded_at <= c.response_due)

    def pct(a, b):
        return round(a * 100 / b) if b else None

    departments = []
    for code, label in Department.choices:
        departments.append({
            "label": label,
            "tasks_open": Task.objects.alive().filter(department=code, status__in=[Task.Status.OPEN, Task.Status.IN_PROGRESS]).count(),
            "tasks_overdue": Task.objects.alive().filter(department=code, status__in=[Task.Status.OPEN, Task.Status.IN_PROGRESS], due_date__lt=timezone.localdate()).count(),
            "complaints_open": Complaint.objects.alive().filter(department=code).exclude(status__in=[Complaint.Status.RESOLVED, Complaint.Status.CLOSED]).count(),
            "requests_open": ServiceRequest.objects.alive().filter(department=code).exclude(status__in=[ServiceRequest.Status.RESOLVED, ServiceRequest.Status.CLOSED, ServiceRequest.Status.REJECTED]).count(),
            "findings_open": AuditFinding.objects.alive().filter(department=code).exclude(status=AuditFinding.Status.CLOSED).count(),
        })
    ctx = {
        "title": "Executive overview",
        "fin": finance_kpis(),
        "approvals": pending_approvals(request.user),
        "charter": [
            ("Complaints acknowledged within 48 hours", pct(acked_in_time, complaints.count()), complaints.count()),
            ("Service requests resolved on time", pct(resolved_in_time, resolved.count()), resolved.count()),
            ("Correspondence answered within 7 working days", pct(corr_in_time, corr.count()), corr.count()),
        ],
        "departments": departments,
        "projects": Project.objects.alive().exclude(status=Project.Status.COMPLETED)[:10],
        "big_vouchers": PaymentVoucher.objects.alive().filter(status=PaymentVoucher.Status.APPROVED)[:10],
        "big_reqs": Requisition.objects.alive().filter(status=Requisition.Status.APPROVED)[:10],
        "licences_pending": Licence.objects.alive().filter(status__in=[Licence.Status.APPLIED, Licence.Status.INSPECTION, Licence.Status.INSPECTED]).count(),
        "stands_waiting": StandApplication.objects.alive().filter(status=StandApplication.Status.RECEIVED).count(),
        "staff_on_leave": LeaveRequest.objects.alive().filter(status=LeaveRequest.Status.APPROVED, start_date__lte=timezone.localdate(), end_date__gte=timezone.localdate()).count(),
    }
    return render(request, "core/executive.html", ctx)


@login_required
def notifications(request):
    qs = request.user.notifications.alive().order_by("-created_at")
    if request.method == "POST":
        qs.filter(is_read=False).update(is_read=True, updated_at=timezone.now())
        return redirect(request.path)
    page = Paginator(qs, 30).get_page(request.GET.get("page"))
    return render(request, "core/notifications.html", {"title": "Notifications", "page": page})


@login_required
def notification_open(request, pk):
    n = get_object_or_404(Notification, pk=pk, recipient=request.user)
    n.is_read = True
    n.save(update_fields=["is_read", "updated_at"])
    return redirect(n.link or "core:notifications")


@cap_required("audit.view_trail")
def audit_trail(request):
    user = request.user
    qs = AuditLog.objects.select_related("user")
    if not user.has_cap("audit.view_all"):
        # Heads such as the Treasurer see their own department's trail.
        cond = Q(department=user.department)
        if user.department == Department.FINANCE:
            cond |= Q(model__startswith="finance.")
        qs = qs.filter(cond)
    f = request.GET
    if f.get("q"):
        qs = qs.filter(Q(object_repr__icontains=f["q"]) | Q(message__icontains=f["q"]) | Q(username__icontains=f["q"]) | Q(object_id=f["q"]))
    if f.get("action"):
        qs = qs.filter(action=f["action"])
    if f.get("model"):
        qs = qs.filter(model=f["model"])
    if f.get("user"):
        qs = qs.filter(username=f["user"])
    if f.get("from"):
        qs = qs.filter(timestamp__date__gte=f["from"])
    if f.get("to"):
        qs = qs.filter(timestamp__date__lte=f["to"])
    chain = None
    if f.get("verify"):
        ok, broken = AuditLog.verify_chain()
        chain = {"ok": ok, "broken": broken}
    page = Paginator(qs, 50).get_page(f.get("page"))
    models = AuditLog.objects.order_by().values_list("model", flat=True).distinct()
    return render(request, "core/audit_trail.html", {
        "title": "Audit trail", "page": page, "actions": AuditLog.Action.choices, "models": sorted(m for m in models if m),
        "chain": chain, "params": f.urlencode(),
        "page_qs": "".join(f"&{k}={f.get(k)}" for k in ("q", "action", "model", "from", "to") if f.get(k)),
    })


def permission_denied(request, exception=None):
    return render(request, "403.html", {"title": "Access denied", "reason": str(exception or "")}, status=403)


MAP_COLOURS = ["#264b5d", "#c0392b", "#2e7d32", "#1565c0", "#8e24aa", "#ef6c00", "#00838f", "#6d4c41", "#ad1457", "#558b2f", "#3949ab",
               "#f9a825", "#00695c", "#5d4037", "#455a64", "#d84315"]


def council_map(request):
    """Every located business centre, stand and field record the officer may see, on Google Maps."""
    from django.contrib.auth.views import redirect_to_login
    from django.core.exceptions import PermissionDenied

    from core import geo

    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    layers = geo.available_layers(request.user)
    if not layers:
        raise PermissionDenied
    points = geo.map_points(request)
    colour = {layer[0]: MAP_COLOURS[i % len(MAP_COLOURS)] for i, layer in enumerate(geo._layers())}
    counts = {}
    for p in points:
        counts[p["layer"]] = counts.get(p["layer"], 0) + 1
        p["colour"] = colour[p["layer"]]
        p.setdefault("embed", geo.embed_url(p["lat"], p["lng"], 16))
    wanted = request.GET.get("layer", "")
    shown = [(k, label, counts.get(k, 0), colour[k], not wanted or k == wanted) for k, label in layers if counts.get(k)]
    focus = next((p for p in points if p["id"] == request.GET.get("focus")), None)
    first = focus or next((p for p in points if not wanted or p["layer"] == wanted), None)
    return render(request, "core/map.html", {"title": "Map", "layers": shown, "points": points, "api_key": geo.api_key(), "first": first,
                                             "overview_embed": geo.embed_url(-20.19, 32.62, 9)})


@login_required
def delete_record(request, label, pk):
    """Confirm (GET) and delete (POST) any record the signed-in user may delete – rules in core/deletion.py."""
    from django.contrib import messages
    from django.core.exceptions import PermissionDenied, ValidationError
    from django.http import Http404
    from django.utils.http import url_has_allowed_host_and_scheme

    from . import deletion

    model = deletion.model_for(label)
    if model is None:
        raise Http404
    obj = model.objects.filter(pk=pk, is_deleted=False).first()
    if obj is None:
        raise Http404
    nxt = request.POST.get("next") or request.GET.get("next") or ""
    if not url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        nxt = ""
    home = "/portal/" if getattr(request.user, "is_client", False) else "/staff/"
    reason = deletion.why_not(request.user, obj)
    if reason == "You cannot delete this.":
        raise Http404              # do not reveal records the user has no business with
    if request.method == "POST":
        try:
            deletion.delete(request.user, obj, reason=request.POST.get("reason", ""))
        except ValidationError as exc:
            if deletion.needs_reason(obj) and not request.POST.get("reason", "").strip():
                return render(request, "generic/confirm_delete.html", {"title": f"Delete {obj._meta.verbose_name}", "obj": obj, "next": nxt,
                                                                       "obj_name": obj._meta.verbose_name, "ask_reason": True,
                                                                       "back": request.POST.get("back") or nxt or home, "error": exc.messages[0]})
            messages.error(request, " ".join(exc.messages))
            return redirect(nxt or home)
        except PermissionDenied as exc:
            messages.error(request, str(exc))
            return redirect(nxt or home)
        messages.success(request, f"The {obj._meta.verbose_name} “{obj}” was deleted.")
        # never go back to the page of the record that no longer exists
        if nxt and str(obj.pk) in nxt:
            nxt = nxt.split(str(obj.pk))[0]
        return redirect(nxt or home)
    referer = request.META.get("HTTP_REFERER") or ""
    if not url_has_allowed_host_and_scheme(referer, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        referer = ""
    return render(request, "generic/confirm_delete.html", {"title": f"Delete {obj._meta.verbose_name}", "obj": obj, "reason": reason,
                                                           "obj_name": obj._meta.verbose_name,
                                                           "next": nxt, "back": referer or nxt or home,
                                                           "ask_reason": deletion.needs_reason(obj)})


@staff_required
def deleted_records(request):
    """Deleted records: nothing is erased, so a record deleted in error can be seen and put back."""
    from django.contrib import messages
    from django.core.exceptions import PermissionDenied, ValidationError

    from . import deletion

    if request.method == "POST":
        model = deletion.model_for(request.POST.get("label", ""))
        obj = model.objects.filter(pk=request.POST.get("pk"), is_deleted=True).first() if model else None
        if obj is None:
            messages.error(request, "That record is not in the deleted list.")
        else:
            try:
                deletion.restore(request.user, obj)
                messages.success(request, f"Restored: {obj}.")
            except (PermissionDenied, ValidationError) as exc:
                messages.error(request, " ".join(getattr(exc, "messages", [str(exc)])))
        return redirect(request.get_full_path())
    f = request.GET
    rows = deletion.deleted_records(request.user, q=f.get("q", "").strip(), model=f.get("model", ""))
    kinds = sorted({(r.model, r.kind) for r in rows}, key=lambda k: k[1])
    page = Paginator(rows, 50).get_page(f.get("page"))
    return render(request, "core/deleted_records.html", {"title": "Bin", "page": page, "kinds": kinds,
                                                          "restore_days": deletion.RESTORE_DAYS})
