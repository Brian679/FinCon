from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404
from rest_framework import permissions, status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView

from accounts.forms import ClientRegistrationForm
from core import audit
from core.models import AuditLog, Department
from finance import services as fin
from finance.models import Bill, ClientAccount, OnlinePayment, RevenueHead
from portal.services import link_account

from . import serializers as s
from . import sync


class AuditActorMixin:
    """Attribute audit-trail entries to the JWT-authenticated user."""

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.user and request.user.is_authenticated:
            self._audit_token = audit.set_actor(request.user)
            if request.user.role == "CONTRACTOR" and not request.path.endswith("/sync/pull/"):
                audit.log(AuditLog.Action.OTHER, user=request.user, request=request, message=f"App: {request.method} {request.path}")

    def finalize_response(self, request, response, *args, **kwargs):
        token = getattr(self, "_audit_token", None)
        if token is not None:
            audit._actor.reset(token)
            self._audit_token = None
        return super().finalize_response(request, response, *args, **kwargs)


class LoginView(TokenObtainPairView):
    serializer_class = s.AppTokenSerializer
    throttle_classes = [AnonRateThrottle]


class MeView(AuditActorMixin, APIView):
    def get(self, request):
        return Response(s.MeSerializer(request.user).data)

    def post(self, request):
        """Settings: a resident edits their own details (name, phone, email, National ID, ward)."""
        from django.core.validators import validate_email

        u = request.user
        d = request.data
        fields = ["first_name", "last_name", "phone", "email", "ward"] + (["national_id"] if u.is_client else [])
        try:
            for f in fields:
                if f not in d:
                    continue
                v = d.get(f)
                if f == "ward":
                    v = int(v) if str(v or "").strip() else None
                else:
                    v = (v or "").strip()
                if f in ("first_name", "last_name", "phone") and not v:
                    raise ValidationError(f"{f.replace('_', ' ').capitalize()} cannot be empty.")
                if f == "email" and v:
                    validate_email(v)
                setattr(u, f, v)
            u.save()
        except (ValidationError, ValueError) as exc:
            return Response({"detail": " ".join(exc.messages) if hasattr(exc, "messages") else "Check the ward number."}, status=400)
        audit.log(AuditLog.Action.UPDATE, u, user=u, message="Updated own profile")
        return Response(s.MeSerializer(u).data)


class PasswordView(AuditActorMixin, APIView):
    """Change password from the phone (same rules as the website)."""

    def post(self, request):
        from django.contrib.auth.password_validation import validate_password

        user = request.user
        old, new = request.data.get("old_password", ""), request.data.get("new_password", "")
        if not user.check_password(old):
            return Response({"detail": "Your current password is wrong."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            validate_password(new, user)
        except ValidationError as exc:
            return Response({"detail": " ".join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
        user.set_password(new)
        user.must_change_password = False
        user.save(update_fields=["password", "must_change_password"])
        audit.log(AuditLog.Action.UPDATE, user, user=user, message="Password changed (mobile app)")
        # Every other phone / computer is signed out; this device gets fresh tokens.
        from rest_framework_simplejwt.tokens import RefreshToken

        refresh = RefreshToken.for_user(user)
        return Response({"detail": "Password changed. Other devices have been signed out.", "access": str(refresh.access_token), "refresh": str(refresh)})


class PullView(AuditActorMixin, APIView):
    def post(self, request):
        cursors = request.data.get("cursors") or {}
        limit = min(int(request.data.get("limit") or sync.PAGE), 1000)
        return Response(sync.pull(request.user, cursors, limit))


class PushView(AuditActorMixin, APIView):
    def post(self, request):
        ops = request.data.get("operations") or []
        if not isinstance(ops, list) or len(ops) > 200:
            return Response({"detail": "Send between 1 and 200 operations per batch."}, status=400)
        results = sync.push(request.user, ops, device_id=str(request.data.get("device_id", ""))[:64])
        applied = sum(1 for r in results if r["status"] == "applied")
        if ops:
            audit.log(AuditLog.Action.SYNC, user=request.user, message=f"Mobile sync: {len(ops)} operation(s), {applied} applied")
        return Response({"server_time": sync.timezone.now().isoformat(), "results": results})


@api_view(["POST"])
@permission_classes([permissions.AllowAny])
@throttle_classes([AnonRateThrottle])
def register_client(request):
    form = ClientRegistrationForm(request.data)
    if not form.is_valid():
        return Response({"errors": form.errors}, status=400)
    user = form.save()
    audit.log(AuditLog.Action.CREATE, user, user=user, message="Client self-registration (mobile app)")
    d = form.cleaned_data
    if d.get("stand_number") and d.get("relationship", "NONE") != "NONE":
        fin.submit_claim(user, stand_number=d["stand_number"], area=d.get("area"), location=d.get("location", ""), business_name=d.get("business_name", ""), claim_type=d["relationship"])
    return Response(s.MeSerializer(user).data, status=201)


class LinkAccountView(AuditActorMixin, APIView):
    def post(self, request):
        if not request.user.is_client:
            return Response({"detail": "Clients only."}, status=403)
        try:
            account = link_account(request.user, request.data.get("account_number", ""), request.data.get("verifier", ""))
        except ValidationError as exc:
            return Response({"detail": exc.messages[0]}, status=400)
        return Response(s.ClientAccountSerializer(account).data)


class PaymentView(AuditActorMixin, APIView):
    """Online payments need a live connection (the mobile-money prompt is
    real-time), so they are a direct API call rather than a queued operation."""

    def post(self, request):
        user = request.user
        if request.data.get("bills"):          # "pay everything": several bills, one prompt
            try:
                p = fin.start_bulk_payment(user, bills=list(Bill.objects.filter(pk__in=request.data["bills"]).select_related("revenue_head")),
                                           amount=request.data.get("amount"),
                                           method=request.data.get("method", "ECOCASH"), phone=request.data.get("phone", ""), channel="CLIENT_APP")
            except (ValidationError, PermissionDenied, RuntimeError) as exc:
                return Response({"detail": " ".join(exc.messages) if hasattr(exc, "messages") else str(exc)}, status=400)
            return Response(s.OnlinePaymentSerializer(p).data, status=201)
        account = get_object_or_404(ClientAccount.objects.alive(), pk=request.data.get("account"))
        bill = Bill.objects.filter(pk=request.data.get("bill"), account=account).first() if request.data.get("bill") else None
        head = RevenueHead.objects.filter(pk=request.data.get("revenue_head")).first() if request.data.get("revenue_head") else None
        try:
            p = fin.start_online_payment(user, account=account, amount=request.data.get("amount"), revenue_head=head, bill=bill,
                                         method=request.data.get("method", "ECOCASH"), phone=request.data.get("phone", ""),
                                         channel="CLIENT_APP")
        except (ValidationError, PermissionDenied, RuntimeError) as exc:
            msg = " ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            return Response({"detail": msg}, status=400)
        return Response(s.OnlinePaymentSerializer(p).data, status=201)


class PaymentStatusView(AuditActorMixin, APIView):
    def get(self, request, ref):
        p = get_object_or_404(OnlinePayment, reference=ref, user=request.user)
        return Response(s.OnlinePaymentSerializer(p).data)

    def post(self, request, ref):
        """``{"action": "confirm"}`` (simulated gateway only), ``"check"`` or ``"cancel"``."""
        p = get_object_or_404(OnlinePayment, reference=ref, user=request.user)
        action = request.data.get("action", "check")
        if p.status == OnlinePayment.Status.PENDING:
            if action == "confirm" and p.provider == "simulated":
                fin.confirm_online_payment(p, provider_reference=f"SIM{p.reference[-6:]}")
            elif action == "cancel":
                p.status = OnlinePayment.Status.CANCELLED
                p.save()
            elif action == "check":
                from finance.gateway import get_gateway

                st = get_gateway().check(p)
                if st in ("paid", "awaiting delivery", "delivered"):
                    fin.confirm_online_payment(p, provider_reference=p.provider_reference)
        p.refresh_from_db()
        return Response(s.OnlinePaymentSerializer(p).data)


@api_view(["POST"])
@permission_classes([permissions.AllowAny])
def paynow_result(request):
    """Paynow server-to-server status callback."""
    ref = request.data.get("reference")
    p = OnlinePayment.objects.filter(reference=ref).first()
    if p and p.status == OnlinePayment.Status.PENDING:
        from finance.gateway import get_gateway

        st = get_gateway().check(p)  # never trust the callback body: re-poll Paynow
        if st in ("paid", "awaiting delivery", "delivered"):
            fin.confirm_online_payment(p, provider_reference=p.provider_reference)
    return Response(status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def health(request):
    return Response({"status": "ok", "time": sync.timezone.now().isoformat()})



class FinanceReportView(AuditActorMixin, APIView):
    """Financial summary for the apps (online): income by revenue head, payments by category,
    debtors ageing and bank balances for a period."""

    def get(self, request):
        from datetime import date

        from django.db.models import Count, Sum
        from django.utils import timezone

        from finance.models import BankAccount, PaymentVoucher, Receipt

        if not request.user.has_cap("finance.reports", "reports.executive"):
            return Response({"detail": "Financial reports are for the Treasurer, Accountant, CEO and auditors."}, status=403)
        today = timezone.localdate()
        try:
            start = date.fromisoformat(request.GET.get("from") or today.replace(day=1).isoformat())
            end = date.fromisoformat(request.GET.get("to") or today.isoformat())
        except ValueError:
            return Response({"detail": "Dates must be YYYY-MM-DD."}, status=400)
        rec = Receipt.objects.alive().filter(status__in=Receipt.COUNTABLE, created_at__date__gte=start, created_at__date__lte=end)
        pv = PaymentVoucher.objects.alive().filter(status=PaymentVoucher.Status.PAID, paid_at__date__gte=start, paid_at__date__lte=end)
        income = rec.aggregate(t=Sum("base_amount"))["t"] or 0
        spent = pv.aggregate(t=Sum("base_amount"))["t"] or 0
        ageing = {"0-30": 0, "31-60": 0, "61-90": 0, "90+": 0}
        for b in Bill.objects.alive().filter(status__in=[Bill.Status.UNPAID, Bill.Status.PART_PAID]).only("due_date", "amount", "amount_paid", "status"):
            age = (today - b.due_date).days
            key = "0-30" if age <= 30 else "31-60" if age <= 60 else "61-90" if age <= 90 else "90+"
            ageing[key] += float(b.outstanding)
        audit.log(AuditLog.Action.EXPORT, message=f"Finance report {start} to {end} (mobile)", user=request.user)
        return Response({
            "from": start.isoformat(), "to": end.isoformat(), "income": str(income), "expenditure": str(spent), "net": str(income - spent),
            "receipts": rec.count(), "payments": pv.count(),
            "by_head": [{"label": r["revenue_head__name"], "amount": str(r["t"]), "count": r["n"]}
                        for r in rec.values("revenue_head__name").annotate(t=Sum("base_amount"), n=Count("id")).order_by("-t")],
            "by_channel": [{"label": {"COUNTER": "Council offices (counter)", "FIELD": "Revenue collectors (field)", "PORTAL": "Online – residents' portal",
                                      "CLIENT_APP": "Online – client app"}.get(r["channel"], r["channel"].title()), "amount": str(r["t"]), "count": r["n"]}
                           for r in rec.values("channel").annotate(t=Sum("base_amount"), n=Count("id")).order_by("-t")],
            "by_category": [{"label": dict(PaymentVoucher.Category.choices).get(r["category"], r["category"]), "amount": str(r["t"]), "count": r["n"]}
                            for r in pv.values("category").annotate(t=Sum("base_amount"), n=Count("id")).order_by("-t")],
            "ageing": [{"label": k, "amount": f"{v:.2f}", "count": 0} for k, v in ageing.items()],
            "banks": [{"label": f"{b.name} ({b.currency})", "amount": str(b.balance()), "count": 0} for b in BankAccount.objects.alive().filter(is_active=True)]
            if request.user.has_cap("bank.manage", "finance.view_all") else [],
        })


class ExecutiveView(AuditActorMixin, APIView):
    """CEO's whole-council view for the apps: Client Charter compliance and every department."""

    def get(self, request):
        from datetime import timedelta

        from django.utils import timezone

        from core.models import Department
        from core.views import finance_kpis
        from departments.models import AuditFinding
        from workflow.models import Complaint, ServiceRequest, Task
        from workflow.models import FundsRequest

        if not request.user.has_cap("reports.executive"):
            return Response({"detail": "The executive overview is for the CEO."}, status=403)
        now = timezone.now()
        since = now - timedelta(days=90)
        comp = Complaint.objects.alive().filter(created_at__gte=since)
        acked = [c for c in comp.filter(acknowledged_at__isnull=False) if c.acknowledge_due and c.acknowledged_at <= c.acknowledge_due]
        reqs = ServiceRequest.objects.alive().filter(created_at__gte=since, resolved_at__isnull=False)
        in_time = [r for r in reqs if r.due_at and r.resolved_at <= r.due_at]

        def pct(a, b):
            return round(a * 100 / b) if b else None

        fin_k = finance_kpis()
        rows = []
        for code, label in Department.choices:
            open_tasks = Task.objects.alive().filter(department=code, status__in=["OPEN", "IN_PROGRESS"])
            rows.append({"code": code, "label": label, "tasks_open": open_tasks.count(),
                         "tasks_overdue": open_tasks.filter(due_date__lt=timezone.localdate()).count(),
                         "complaints_open": Complaint.objects.alive().filter(department=code).exclude(status__in=["RESOLVED", "CLOSED"]).count(),
                         "requests_open": ServiceRequest.objects.alive().filter(department=code).exclude(status__in=["RESOLVED", "CLOSED", "REJECTED"]).count(),
                         "findings_open": AuditFinding.objects.alive().filter(department=code).exclude(status="CLOSED").count(),
                         "funds_waiting": FundsRequest.objects.alive().filter(department=code, status__in=FundsRequest.OPEN).count()})
        return Response({
            "collected_today": str(fin_k["today"]["t"] or 0), "collected_month": str(fin_k["month"]["t"] or 0),
            "paid_out_month": str(fin_k["paid_out_month"]), "debtors": str(fin_k["debtors"]["t"] or 0), "overdue_bills": fin_k["overdue_bills"],
            "charter": [{"label": "Complaints acknowledged within 48 hours", "pct": pct(len(acked), comp.count()), "count": comp.count()},
                        {"label": "Service requests resolved on time", "pct": pct(len(in_time), reqs.count()), "count": reqs.count()}],
            "departments": rows,
        })


class AuditTrailView(AuditActorMixin, APIView):
    """Read-only audit trail for the apps (same scope as the website)."""

    def get(self, request):
        from django.db.models import Q

        from core.models import Department

        user = request.user
        if not user.has_cap("audit.view_trail"):
            return Response({"detail": "The audit trail is for auditors, the CEO, the Treasurer and ICT."}, status=403)
        qs = AuditLog.objects.all()
        if not user.has_cap("audit.view_all"):
            cond = Q(department=user.department)
            if user.department == Department.FINANCE:
                cond |= Q(model__startswith="finance.")
            qs = qs.filter(cond)
        q = request.GET.get("q", "").strip()
        if q:
            qs = qs.filter(Q(object_repr__icontains=q) | Q(message__icontains=q) | Q(username__icontains=q))
        if request.GET.get("action"):
            qs = qs.filter(action=request.GET["action"])
        page = max(1, int(request.GET.get("page") or 1))
        rows = qs.order_by("-timestamp", "-id")[(page - 1) * 50: page * 50]
        return Response({"page": page, "items": [
            {"when": r.timestamp.isoformat(), "user": r.username or "system", "action": r.get_action_display(), "object": r.object_repr,
             "model": r.model, "message": r.message, "channel": r.channel} for r in rows]})


class FineClaimView(AuditActorMixin, APIView):
    """Client app: find my fine by its number + my ID or phone number; my account is then linked so I can pay it."""
    throttle_classes = [AnonRateThrottle]

    def post(self, request):
        from social.services import claim_fine

        if not request.user.is_client:
            return Response({"detail": "For residents' accounts."}, status=403)
        try:
            fine = claim_fine(request.user, request.data.get("reference", ""), request.data.get("id_or_phone", ""))
        except (ValidationError, PermissionDenied) as exc:
            return Response({"detail": " ".join(getattr(exc, "messages", [str(exc)]))}, status=400)
        return Response({"fine": s.FineSerializer(fine).data, "account": s.ClientAccountSerializer(fine.account).data})


class LinkCodeView(AuditActorMixin, APIView):
    """Client app: add a stand / farm with its 12-digit council code (like a ZESA meter number)."""

    def post(self, request):
        from finance import services as fin

        if not request.user.is_client:
            return Response({"detail": "For residents' accounts."}, status=403)
        try:
            claim = fin.link_property_by_code(request.user, request.data.get("code", ""), claim_id=request.data.get("id") or None)
        except (ValidationError, PermissionDenied) as exc:
            return Response({"detail": " ".join(getattr(exc, "messages", [str(exc)]))}, status=400)
        prop = claim.matched_property
        return Response({"message": f"{prop} has been added to your account {claim.account.account_number}.", "stand": str(prop),
                         "claim": s.ClaimSerializer(claim).data, "account": s.ClientAccountSerializer(claim.account).data})


class DataReportView(AuditActorMixin, APIView):
    """Data & information management (online): figures for every register and data-quality checks."""

    def get(self, request):
        from departments.data import overview

        if not request.user.has_cap("data.view", "data.manage"):
            return Response({"detail": "For the Data Officer, heads of department, CEO and auditors."}, status=403)
        d = overview()
        return Response({"registers": [{"department": dept, "rows": [{"label": l, "count": n} for l, n in items]} for dept, items in d["registers"]],
                         "checks": [{"key": k, "title": t, "department": dept, "count": n} for k, t, dept, n in d["checks"]]})



class PlanDrawingView(AuditActorMixin, APIView):
    """POST multipart ``file`` (one or several, same field name): the building plan files (PDF / photos / DWG) for a plan
    the resident submitted."""
    from rest_framework.parsers import MultiPartParser

    parser_classes = [MultiPartParser]

    def post(self, request, pk):
        from departments.models import BuildingPlan
        from departments.services import attach_plan_files

        plan = get_object_or_404(BuildingPlan.objects.alive(), pk=pk)
        uploads = request.FILES.getlist("file") + request.FILES.getlist("files")
        if not uploads:
            return Response({"detail": "Choose the plan files."}, status=400)
        try:
            attach_plan_files(request.user, plan, uploads)
        except (ValidationError, PermissionDenied) as exc:
            return Response({"detail": " ".join(exc.messages) if hasattr(exc, "messages") else str(exc)}, status=400)
        return Response(s.BuildingPlanSerializer(plan).data, status=201)



class LetterLinkView(AuditActorMixin, APIView):
    """POST: a one-hour link to the printable A4 copy of the resident's issued letter (opened in the phone's browser)."""

    def post(self, request, pk):
        from django.core import signing
        from django.urls import reverse

        from finance.models import CertificateRequest
        from finance.views import LETTER_LINK_SALT

        c = get_object_or_404(CertificateRequest.objects.alive(), pk=pk, status=CertificateRequest.Status.ISSUED)
        if c.user_id != request.user.pk and not request.user.has_cap("certificates.issue"):
            return Response({"detail": "Not your letter."}, status=403)
        token = signing.dumps(str(c.pk), salt=LETTER_LINK_SALT)
        return Response({"url": request.build_absolute_uri(reverse("letter_public", args=[token]))})



class PermitLinkView(AuditActorMixin, APIView):
    """POST: a one-hour link to the printable A4 permit (opened in the phone's browser)."""

    def post(self, request, pk):
        from django.core import signing
        from django.urls import reverse

        from finance.models import ClientAccount
        from social.models import ResourcePermit
        from social.services import PERMIT_LINK_SALT
        from social.views import PRINTABLE

        permit = get_object_or_404(ResourcePermit.objects.alive(), pk=pk, status__in=PRINTABLE)
        mine = ClientAccount.objects.filter(pk=permit.holder_id, portal_users=request.user).exists()
        if not mine and not request.user.has_cap("permits.view", "permits.manage", "permits.monitor"):
            return Response({"detail": "Not your permit."}, status=403)
        token = signing.dumps(str(permit.pk), salt=PERMIT_LINK_SALT)
        return Response({"url": request.build_absolute_uri(reverse("permit_public", args=[token]))})


class StandLetterLinkView(AuditActorMixin, APIView):
    """POST: a one-hour link to the printable stand approval letter (opened in the phone's browser)."""

    def post(self, request, pk):
        from django.core import signing
        from django.urls import reverse

        from departments.models import StandApplication
        from departments.services import STAND_LETTER_SALT

        st = get_object_or_404(StandApplication.objects.alive().exclude(letter_number=""), pk=pk)
        mine = st.applicant_id == request.user.pk or (st.account_id and st.account.portal_users.filter(pk=request.user.pk).exists())
        if not mine and not request.user.has_cap("stands.view", "stands.manage"):
            return Response({"detail": "Not your letter."}, status=403)
        token = signing.dumps(str(st.pk), salt=STAND_LETTER_SALT)
        return Response({"url": request.build_absolute_uri(reverse("stand_letter_public", args=[token]))})


class MapView(AuditActorMixin, APIView):
    """Located business centres, stands and field records the officer may see (the app's Map)."""

    def get(self, request):
        from core import geo

        if not geo.available_layers(request.user):
            return Response({"detail": "Not permitted."}, status=403)
        layers = [{"key": k, "label": label} for k, label in geo.available_layers(request.user)]
        return Response({"layers": layers, "points": geo.map_points(request)})


class GisView(AuditActorMixin, APIView):
    """GIS layers and their features with size and centre (the app's GIS screen); drawing is on the staff website."""

    def get(self, request):
        from gis import geometry
        from gis.models import GisFeature, GisLayer

        if not request.user.has_cap("gis.view", "gis.manage"):
            return Response({"detail": "Not permitted."}, status=403)
        layers = list(GisLayer.objects.alive())
        feats = []
        for f in GisFeature.objects.alive().filter(layer__in=layers).select_related("layer").order_by("layer__name", "name"):
            lat, lng = geometry.centre(f.geometry)
            feats.append({"id": str(f.pk), "layer": str(f.layer_id), "name": f.name, "ward": f.ward, "type": f.geometry["type"],
                          "area_ha": float(f.area_ha) if f.area_ha is not None else None,
                          "length_km": float(f.length_km) if f.length_km is not None else None,
                          "lat": round(lat, 6), "lng": round(lng, 6), "properties": f.properties or {}})
        return Response({"layers": [{"id": str(l.pk), "name": l.name, "kind": l.kind, "colour": l.colour} for l in layers], "features": feats})


class CeoAwaitingView(AuditActorMixin, APIView):
    def get(self, request):
        if not request.user.has_cap("ceo.followup"):
            return Response({"detail": "Not permitted."}, status=403)
        from core.views import ceo_awaiting_items

        return Response({"items": ceo_awaiting_items()})


class LicenceLinkView(AuditActorMixin, APIView):
    """POST: a one-hour link to the printable A4 licence (opened in the phone's browser)."""

    def post(self, request, pk):
        from django.core import signing
        from django.db.models import Q
        from django.urls import reverse

        from finance.models import Licence
        from finance.views import LICENCE_LINK_SALT

        lic = get_object_or_404(Licence.objects.alive(), pk=pk, status__in=[Licence.Status.ISSUED, Licence.Status.EXPIRED])
        if request.user.is_client:
            if not Licence.objects.filter(Q(account__in=request.user.client_accounts.all()) | Q(applicant=request.user), pk=lic.pk).exists():
                return Response({"detail": "Not your licence."}, status=403)
        elif not request.user.has_cap("licence.view"):
            return Response({"detail": "Not permitted."}, status=403)
        token = signing.dumps(str(lic.pk), salt=LICENCE_LINK_SALT)
        return Response({"url": request.build_absolute_uri(reverse("licence_public", args=[token]))})


class AttachmentUploadView(AuditActorMixin, APIView):
    """POST multipart: target_type (funds | correspondence), target_id, kind, file – a scan, quotation, invoice or photo."""
    from rest_framework.parsers import MultiPartParser

    parser_classes = [MultiPartParser]

    def post(self, request):
        from workflow import attachments as att

        try:
            obj = att.target(request.data.get("target_type", ""), request.data.get("target_id", ""))
            upload = request.FILES.get("file")
            if upload is None:
                raise ValidationError("Choose the file.")
            a = att.add(request.user, request.data["target_type"], obj, upload, request.data.get("kind", ""), request.data.get("name", ""))
        except (ValidationError, PermissionDenied) as exc:
            return Response({"detail": " ".join(exc.messages) if hasattr(exc, "messages") else str(exc)}, status=400)
        return Response({"id": str(a.pk), "name": a.name, "kind": a.kind, "kind_label": a.get_kind_display(), "size": a.size,
                         "uploaded_by_name": request.user.get_full_name(), "created_at": a.created_at.isoformat()}, status=201)


ATTACHMENT_SALT = "crdc-attachment"


class AttachmentLinkView(AuditActorMixin, APIView):
    """POST: a one-hour link to open the file in the phone's browser / viewer."""

    def post(self, request, pk):
        from django.core import signing
        from django.urls import reverse

        from workflow import attachments as att
        from workflow.models import Attachment

        a = get_object_or_404(Attachment.objects.alive(), pk=pk)
        if not att.can_view(request.user, a.target_type, att.target(a.target_type, a.target_id)):
            return Response({"detail": "You cannot open this file."}, status=403)
        token = signing.dumps(str(a.pk), salt=ATTACHMENT_SALT)
        return Response({"url": request.build_absolute_uri(reverse("attachment_public", args=[token]))})


def attachment_public(request, token):
    from django.core import signing
    from django.http import FileResponse, Http404

    from workflow.models import Attachment

    try:
        pk = signing.loads(token, salt=ATTACHMENT_SALT, max_age=60 * 60)
    except signing.BadSignature:
        raise Http404("This link has expired.")
    a = get_object_or_404(Attachment.objects.alive(), pk=pk)
    return FileResponse(a.file.open("rb"), filename=a.name if "." in a.name else a.file.name.rsplit("/", 1)[-1])


# ------------------------------------------------------------ contracted personnel (head of department)
def _contract_error(e):
    if isinstance(e, PermissionDenied):
        return Response({"detail": str(e)}, status=status.HTTP_403_FORBIDDEN)
    msgs = e.message_dict if hasattr(e, "message_dict") else {"detail": e.messages}
    flat = "; ".join(f"{'' if k in ('__all__', 'detail') else k.replace('_', ' ') + ': '}{' '.join(v)}" for k, v in msgs.items())
    return Response({"detail": flat}, status=status.HTTP_400_BAD_REQUEST)


def _date(v):
    from datetime import date

    try:
        return date.fromisoformat(str(v)) if v else None
    except ValueError:
        raise ValidationError({"detail": [f"'{v}' is not a date (use YYYY-MM-DD)."]})


class ContractsView(AuditActorMixin, APIView):
    def get(self, request):
        from accounts import contracts as ct

        qs = ct.visible(request.user)
        manage = ct.can_manage(request.user)
        if not manage and not qs.exists():
            return Response({"detail": "Only the head of the department can manage contracted personnel."}, status=403)
        dept = ct.issue_department(request.user, request.query_params.get("department")) if manage else request.user.department
        return Response({"contracts": [ct.as_dict(c) for c in qs], "can_issue": manage, "department": dept,
                         "features": [{"key": k, "label": label} for k, label in ct.feature_choices(department=dept)],
                         "engagements": ct.engagement_options(dept),
                         "rate_bases": [{"key": k, "label": label} for k, label in ct.RateBasis.CHOICES],
                         "supervisors": [{"id": u.pk, "name": f"{u.get_full_name()} – {u.role_label}"} for u in ct.supervisor_choices(dept)],
                         "departments": [{"key": k, "label": label} for k, label in Department.choices] if request.user.is_ceo else []})

    def post(self, request):
        from accounts import contracts as ct

        d = request.data
        try:
            c, code = ct.issue(request.user, first_name=d.get("first_name", ""), last_name=d.get("last_name", ""),
                               national_id=d.get("national_id", ""), phone=d.get("phone", ""), email=d.get("email", ""),
                               position=d.get("position", ""), firm=d.get("firm", ""), scope_of_work=d.get("scope_of_work", ""),
                               start_date=_date(d.get("start_date")), end_date=_date(d.get("end_date")), features=list(d.get("features") or []),
                               **_contract_terms(d, request.user))
        except (ValidationError, PermissionDenied) as e:
            return _contract_error(e)
        return Response({**ct.as_dict(c), "code": code}, status=201)


def _money(v, field):
    from decimal import Decimal, InvalidOperation

    if v in (None, ""):
        return None
    try:
        return Decimal(str(v))
    except InvalidOperation:
        raise ValidationError({field: ["Enter a number."]})


def _contract_terms(d, user, department=None):
    from accounts import contracts as ct

    dept = department or ct.issue_department(user, d.get("department") or None)
    sup = None
    if d.get("supervisor"):
        sup = ct.supervisor_choices(dept).filter(pk=d.get("supervisor")).first()
        if sup is None:
            raise ValidationError({"supervisor": ["The supervisor must be a member of staff in this department."]})
    terms = {"engagement": d.get("engagement", ""), "supervisor": sup, "rate": _money(d.get("rate"), "rate"),
             "rate_basis": d.get("rate_basis", ""), "currency": d.get("currency") or "USD",
             "contract_value": _money(d.get("contract_value"), "contract_value"), "deliverables": d.get("deliverables", "")}
    if department is None:
        terms["department"] = dept
    return terms


class ContractView(AuditActorMixin, APIView):
    def _get(self, request, pk):
        from accounts import contracts as ct

        return get_object_or_404(ct.visible(request.user), pk=pk)

    def get(self, request, pk):
        from accounts import contracts as ct

        return Response(ct.as_dict(self._get(request, pk), with_activity=True, viewer=request.user))

    def post(self, request, pk):
        """action: update | new_code | revoke | confirm_report | return_report"""
        from accounts import contracts as ct

        c = self._get(request, pk)
        d = request.data
        action = d.get("action")
        try:
            if action in ("confirm_report", "return_report"):
                r = get_object_or_404(c.reports.all(), pk=d.get("report"))
                ct.review_report(request.user, r, confirm=action == "confirm_report", note=d.get("note", ""))
                return Response(ct.as_dict(c, with_activity=True, viewer=request.user))
            if action == "new_code":
                code = ct.reissue_code(request.user, c)
                return Response({**ct.as_dict(c), "code": code})
            if action == "revoke":
                ct.revoke(request.user, c, d.get("reason", ""))
            elif action == "update":
                terms = _contract_terms(d, request.user, department=c.department) if "engagement" in d else {}
                ct.update(request.user, c, position=d.get("position"), firm=d.get("firm"), scope_of_work=d.get("scope_of_work"),
                          end_date=_date(d.get("end_date")), features=d.get("features"), phone=d.get("phone"), email=d.get("email"), **terms)
            else:
                return Response({"detail": "Unknown action."}, status=400)
        except (ValidationError, PermissionDenied) as e:
            return _contract_error(e)
        c.refresh_from_db()
        return Response(ct.as_dict(c, with_activity=True, viewer=request.user))


class MyContractView(AuditActorMixin, APIView):
    """Contracted personnel: their contract, tasks and work reports; POST submits a work report."""

    def get(self, request):
        from accounts import contracts as ct

        c = getattr(request.user, "contract", None)
        if c is None:
            return Response({"detail": "Not found."}, status=404)
        return Response(ct.as_dict(c, viewer=request.user))

    def post(self, request):
        from accounts import contracts as ct

        d = request.data
        try:
            ct.submit_report(request.user, date=_date(d.get("date")), work_done=d.get("work_done", ""), quantity=d.get("quantity"),
                             location=d.get("location", ""))
        except (ValidationError, PermissionDenied) as e:
            return _contract_error(e)
        return Response(ct.as_dict(request.user.contract, viewer=request.user), status=201)
