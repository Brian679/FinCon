import json

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.contrib.auth import logout, update_session_auth_hash
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from core import audit
from core.crud import GenericListView
from core.models import AuditLog, Department

from .decorators import cap_required, staff_required
from .forms import LoginForm, StaffUserForm, StyledPasswordChangeForm
from . import roles
from .models import User


class LoginView(auth_views.LoginView):
    """Staff website login. Residents / businesses are sent to the client site."""

    template_name = "accounts/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def form_valid(self, form):
        if form.get_user().is_client:
            audit.log(AuditLog.Action.ACCESS_DENIED, form.get_user(), user=form.get_user(), message="Client tried to use the staff website")
            form.add_error(None, "This website is for council staff only. Residents and businesses: please use the council's online services site.")
            return self.form_invalid(form)
        return super().form_valid(form)


@require_POST
def logout_view(request):
    was_client = request.user.is_authenticated and request.user.is_client
    if request.user.is_authenticated:
        audit.log(AuditLog.Action.LOGOUT, request.user, request=request)
    logout(request)
    return redirect("portal:login" if was_client or getattr(request, "site_kind", "") == "client" else "accounts:login")


@login_required
def home(request):
    if request.user.is_client:
        return redirect("portal:dashboard")
    if request.user.is_ceo:
        return redirect("core:executive")
    return redirect("core:dashboard")


@login_required
def password_change(request):
    form = StyledPasswordChangeForm(request.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        user.must_change_password = False
        user.save(update_fields=["must_change_password"])
        update_session_auth_hash(request, user)
        audit.log(AuditLog.Action.UPDATE, user, message="Password changed")
        messages.success(request, "Your password has been changed.")
        return redirect("accounts:home")
    return render(request, "accounts/password_change.html", {"form": form, "title": "Change password"})


class UserListView(GenericListView):
    model = User
    required_caps = ("users.manage", "users.view")
    title = "Council staff accounts"
    columns = [("Username", "username"), ("Name", lambda u: u.get_full_name()), ("Employee no.", "employee_number"),
               ("Department", "department"), ("Role", lambda u: u.role_label), ("Active", "is_active"), ("Last login", "last_login")]
    search_fields = ["username", "first_name", "last_name", "employee_number", "email"]
    filter_field = "department"
    detail_url_name = "accounts:user_edit"

    def base_queryset(self):
        return User.objects.filter(user_type=User.UserType.STAFF)

    def filter_choices(self):
        return Department.choices

    def row_url(self, obj):
        from django.urls import reverse

        return reverse("accounts:user_edit", args=[obj.pk]) if self.request.user.has_cap("users.manage") else None

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if self.request.user.has_cap("users.manage"):
            from django.urls import reverse

            ctx["create_url"] = reverse("accounts:user_new")
        return ctx


@cap_required("users.manage")
def user_form(request, pk=None):
    instance = get_object_or_404(User, pk=pk, user_type=User.UserType.STAFF) if pk else None
    if instance is not None and instance.role == "CONTRACTOR":
        messages.info(request, "Contracted personnel are managed by the head of department under Contracted Personnel.")
        return redirect("accounts:users")
    form = StaffUserForm(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        messages.success(request, f"Staff account {user.username} saved. Give the user their temporary password; they must change it at first login.")
        return redirect("accounts:users")
    return render(request, "generic/form.html", {"form": form, "title": f"Edit {instance}" if instance else "Register council employee"})


@cap_required("users.manage", "users.view")
def role_list(request):
    from django.db.models import Count

    from .models import CustomRole

    counts = dict(User.objects.filter(user_type=User.UserType.STAFF, is_active=True).values_list("role").annotate(n=Count("pk")))
    made = list(CustomRole.objects.all())
    for r in made:
        r.holders = counts.get(r.code, 0)
    built_in = [(code, label, Department(dept).label if dept else "Any department", dict(CustomRole.Level.choices).get(lvl, "Executive"),
                 counts.get(code, 0)) for code, (label, dept, lvl) in roles.ROLES.items()]
    return render(request, "accounts/roles.html", {"made": made, "built_in": built_in, "can_manage": request.user.has_cap("users.manage")})


@cap_required("users.manage")
def role_form(request, pk=None):
    import json

    from . import capability_labels
    from .forms import CustomRoleForm
    from .models import CustomRole

    instance = get_object_or_404(CustomRole, pk=pk) if pk else None
    form = CustomRoleForm(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        new = form.instance.pk is None
        role = form.save(commit=False)
        if new:
            role.created_by = request.user
        role.save()
        audit.log(AuditLog.Action.CREATE if new else AuditLog.Action.UPDATE, role,
                  message=f"Role '{role.name}' {'created' if new else 'changed'}: {len(role.capabilities)} capabilities")
        messages.success(request, f"Role '{role.name}' saved.")
        return redirect("accounts:roles")
    chosen = set(form["capabilities"].value() or [])
    groups = [(area, [(cap, label, cap in chosen) for cap, label in caps]) for area, caps in capability_labels.grouped(roles.all_capabilities())]
    presets = {code: sorted(roles.capabilities_for(code) & set(roles.all_capabilities())) for code in list(roles.ROLES) + list(roles.custom_roles())}
    presets_meta = {code: [roles.role_department(code) or "", roles.role_level(code) or ""] for code in presets}
    return render(request, "accounts/role_form.html", {
        "form": form, "groups": groups, "presets": _js(presets), "presets_meta": _js(presets_meta),
        "title": f"Edit role: {instance.name}" if instance else "New role", "object": instance,
        "holders": User.objects.filter(role=instance.code, user_type=User.UserType.STAFF).order_by("last_name") if instance else [],
    })


@cap_required("users.manage")
@require_POST
def user_unlock(request, pk):
    user = get_object_or_404(User, pk=pk)
    User.objects.filter(pk=pk).update(locked_until=None, failed_login_attempts=0)
    audit.log(AuditLog.Action.UPDATE, user, message="Account unlocked by administrator")
    messages.success(request, f"{user.username} unlocked.")
    return redirect("accounts:user_edit", pk=pk)


# ------------------------------------------------------------ contracted personnel
@staff_required
def contracts(request):
    from . import contracts as ct

    qs = ct.visible(request.user)
    if not request.user.has_cap("contracts.issue") and not qs.exists():
        raise PermissionDenied
    return render(request, "accounts/contracts.html", {"title": "Contracted Personnel", "contracts": qs,
                                                       "can_issue": request.user.has_cap("contracts.issue")})


def _form_data(form):
    d = dict(form.cleaned_data)
    d["features"] = list(d.get("features") or [])
    d["rate_basis"] = d.get("rate_basis") or ""
    return d


def _form_errors(form, e):
    for k, v in (e.message_dict.items() if hasattr(e, "message_dict") else [(None, e.messages)]):
        form.add_error(k if k in form.fields else None, v)


def _contract_form(request, form, title):
    import json

    return render(request, "accounts/contract_form.html", {"form": form, "title": title,
                                                           "engagements_json": _js(form.engagement_options)})


@cap_required("contracts.issue")
def contract_new(request):
    from django.core.exceptions import ValidationError as VE

    from . import contracts as ct
    from .forms import ContractForm

    dept = request.GET.get("department") if request.user.is_ceo else None
    form = ContractForm(request.POST or None, issuer=request.user, department=dept if request.method != "POST" else None,
                        initial={"engagement": request.GET.get("engagement", "")})
    if request.method == "POST" and form.is_valid():
        try:
            c, code = ct.issue(request.user, **_form_data(form))
        except (VE, PermissionDenied) as e:
            _form_errors(form, e if isinstance(e, VE) else VE(str(e)))
        else:
            request.session["contract_code"] = {"id": c.pk, "code": code}
            return redirect("accounts:contract", pk=c.pk)
    return _contract_form(request, form, "Engage contracted personnel")


@cap_required("contracts.issue")
def contract_edit(request, pk):
    from django.core.exceptions import ValidationError as VE

    from . import contracts as ct
    from .forms import ContractForm

    c = get_object_or_404(ct.scope(request.user), pk=pk)
    u = c.user
    initial = {"first_name": u.first_name, "last_name": u.last_name, "national_id": u.national_id, "phone": u.phone, "email": u.email,
               "position": c.position, "firm": c.firm, "scope_of_work": c.scope_of_work, "start_date": c.start_date, "end_date": c.end_date,
               "features": c.features, "department": c.department, "engagement": c.engagement or "other", "supervisor": c.supervisor_id,
               "rate": c.rate, "rate_basis": c.rate_basis, "currency": c.currency, "contract_value": c.contract_value,
               "deliverables": c.deliverables}
    form = ContractForm(request.POST or None, issuer=request.user, editing=True, initial=initial, department=c.department)
    if request.method == "POST" and form.is_valid():
        d = _form_data(form)
        try:
            ct.update(request.user, c, position=d["position"] or c.position, firm=d["firm"], scope_of_work=d["scope_of_work"],
                      end_date=d["end_date"], features=d["features"], phone=d["phone"], email=d["email"], engagement=d["engagement"],
                      supervisor=d["supervisor"], rate=d["rate"], rate_basis=d["rate_basis"], currency=d["currency"],
                      contract_value=d["contract_value"], deliverables=d["deliverables"])
        except VE as e:
            _form_errors(form, e)
        else:
            messages.success(request, f"{c.reference} updated.")
            return redirect("accounts:contract", pk=c.pk)
    return _contract_form(request, form, f"Edit {c.reference} – {u.get_full_name()}")


@staff_required
def contract_detail(request, pk):
    from django.core.exceptions import ValidationError as VE

    from . import contracts as ct

    c = get_object_or_404(ct.visible(request.user), pk=pk)
    manage = ct.can_manage(request.user, c)
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action in ("confirm", "return"):
                r = get_object_or_404(c.reports.all(), pk=request.POST.get("report"))
                ct.review_report(request.user, r, confirm=action == "confirm", note=request.POST.get("note", ""))
                messages.success(request, "Work report confirmed." if action == "confirm" else "Work report returned.")
            elif not manage:
                raise PermissionDenied("Only the head of the department can manage contracted personnel.")
            elif action == "new_code":
                request.session["contract_code"] = {"id": c.pk, "code": ct.reissue_code(request.user, c)}
            elif request.POST.get("action") == "cashup":
                from decimal import Decimal, InvalidOperation

                from finance.services import submit_cashup

                try:
                    declared = Decimal(request.POST.get("declared_cash") or "x")
                except InvalidOperation:
                    raise VE("Enter the cash handed over.")
                cu = submit_cashup(request.user, currency=request.POST.get("currency", "USD"), declared_cash=declared,
                                   notes=request.POST.get("notes", ""), cashier=c.user)
                messages.success(request, f"Cash-up recorded: expected {cu.currency} {cu.expected_cash}, declared {cu.declared_cash}.")
            elif request.POST.get("action") == "revoke":
                ct.revoke(request.user, c, request.POST.get("reason", ""))
                messages.success(request, f"Access for {c.reference} revoked.")
        except (VE, PermissionDenied) as e:
            messages.error(request, " ".join(getattr(e, "messages", [str(e)])))
        return redirect("accounts:contract", pk=c.pk)
    if request.GET.get("return"):
        r = get_object_or_404(c.reports.filter(status="SUBMITTED"), pk=request.GET["return"])
        if not ct.can_review(request.user, c):
            raise PermissionDenied
        return render(request, "accounts/report_return.html", {"title": "Return work report", "c": c, "r": r})
    shown = request.session.pop("contract_code", None)
    code = shown["code"] if shown and shown.get("id") == c.pk else None
    can_assign = manage and c.is_current and request.user.has_cap("tasks.assign_any", "tasks.assign_department")
    return render(request, "accounts/contract_detail.html", {
        "title": f"{c.reference} – {c.user.get_full_name()}", "c": c, "code": code, "activity": ct.activity(c), "collections": ct.collections(c),
        "can_cashup": request.user.has_cap("cashup.verify") and not c.is_current and any(r["outstanding"] for r in ct.collections(c)),
        "feature_labels": [ct.FEATURE_LABELS.get(f, f) for f in c.features], "manage": manage, "can_review": ct.can_review(request.user, c),
        "reports": c.reports.select_related("reviewed_by")[:100], "earnings": ct.earnings(c), "tasks": ct.tasks(c)[:50],
        "assign_url": (reverse("workflow:task_new") + f"?assigned_to={c.user_id}&department={c.department}") if can_assign else ""})


@staff_required
def my_contract(request):
    """Contracted personnel: their contract, tasks and work reports."""
    import datetime as dt

    from django.core.exceptions import ValidationError as VE

    from . import contracts as ct

    c = getattr(request.user, "contract", None)
    if c is None:
        raise Http404
    errors = {}
    if request.method == "POST":
        try:
            date = dt.date.fromisoformat(request.POST.get("date", "")) if request.POST.get("date") else None
        except ValueError:
            date = None
        try:
            ct.submit_report(request.user, date=date, work_done=request.POST.get("work_done", ""), quantity=request.POST.get("quantity"),
                             location=request.POST.get("location", ""))
        except VE as e:
            errors = e.message_dict if hasattr(e, "message_dict") else {"general": e.messages}
        except PermissionDenied as e:
            errors = {"general": [str(e)]}
        else:
            messages.success(request, "Work report submitted.")
            return redirect("accounts:my_contract")
    return render(request, "accounts/my_contract.html", {
        "title": "My contract", "c": c, "reports": c.reports.select_related("reviewed_by")[:100], "earnings": ct.earnings(c),
        "tasks": ct.tasks(c)[:50], "errors": errors, "post": request.POST, "today": timezone.localdate(),
        "feature_labels": [ct.FEATURE_LABELS.get(f, f) for f in c.features]})


def _js(data):
    """JSON for a <script> block: <, > and & are written as \\u escapes so the data can never close the script."""
    return json.dumps(data).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
