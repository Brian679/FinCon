from functools import wraps

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from django.contrib.auth import views as auth_views
from django.urls import reverse

from accounts.forms import ClientRegistrationForm, LoginForm
from core import audit
from core.crud import idempotent
from core.models import AuditLog
from departments.models import StandApplication
from finance import services as fin
from finance.models import Bill, ClientAccount, Licence, OnlinePayment, Receipt
from workflow import services as wf
from workflow.models import Complaint, ServiceRequest

from . import forms


def client_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            from django.contrib.auth.views import redirect_to_login

            return redirect_to_login(request.get_full_path(), "portal:login")
        if not request.user.is_client:
            messages.info(request, "The client portal is for residents and businesses. Staff use the council system.")
            return redirect("accounts:home")
        return view(request, *args, **kwargs)

    return wrapper


class ClientLoginView(auth_views.LoginView):
    """Login for the public client website. Staff are sent to the staff website."""

    template_name = "portal/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def form_valid(self, form):
        if form.get_user().is_staff_member:
            form.add_error(None, "Council staff must log in on the staff website.")
            return self.form_invalid(form)
        return super().form_valid(form)

    def get_default_redirect_url(self):
        return reverse("portal:dashboard")


def register(request):
    if request.user.is_authenticated:
        return redirect("accounts:home")
    form = ClientRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        audit.log(AuditLog.Action.CREATE, user, user=user, message="Client self-registration")
        login(request, user, backend="accounts.backends.LockoutModelBackend")
        d = form.cleaned_data
        if d.get("stand_number") and d.get("relationship", "NONE") != "NONE":
            claim = fin.submit_claim(user, stand_number=d["stand_number"], area=d.get("area"), location=d.get("location", ""),
                                     business_name=d.get("business_name", ""),
                                     claim_type=d["relationship"])
            if claim.status == claim.Status.APPROVED:
                messages.success(request, f"Welcome! Stand {claim.stand_number} matched our register and is now linked to your account.")
            else:
                messages.info(request, f"Welcome! Your stand {claim.stand_number} has been sent to the council for verification "
                                       f"(reference {claim.reference}). You will be notified once it is approved.")
            return redirect("portal:dashboard")
        messages.success(request, "Welcome! Link your council account or register your stand / shop.")
        return redirect("portal:claims")
    return render(request, "portal/register.html", {"form": form, "title": "Create client account"})


def my_accounts(user):
    return user.client_accounts.alive()


@client_required
def dashboard(request):
    accounts = my_accounts(request.user)
    return render(request, "portal/dashboard.html", {
        "title": "My council", "accounts": accounts,
        "unpaid": Bill.objects.alive().filter(account__in=accounts, status__in=[Bill.Status.UNPAID, Bill.Status.PART_PAID])[:10],
        "unpaid_ids": ",".join(str(pk) for pk in Bill.objects.alive().filter(account__in=accounts, status__in=[Bill.Status.UNPAID, Bill.Status.PART_PAID])
                               .values_list("pk", flat=True)[:30]),
        "receipts": Receipt.objects.alive().filter(account__in=accounts).exclude(status=Receipt.Status.VOIDED)[:5],
        "licences": Licence.objects.alive().filter(Q(account__in=accounts) | Q(applicant=request.user)).distinct()[:5],
        "licences_to_pay": [lic for lic in _licence_rows(request.user) if lic.to_pay],
        "complaints": Complaint.objects.alive().filter(client=request.user)[:5],
        "requests": ServiceRequest.objects.alive().filter(reporter=request.user)[:5],
    })


@client_required
def accounts(request):
    return render(request, "portal/accounts.html", {"title": "My accounts", "accounts": my_accounts(request.user)})


@client_required
def account_detail(request, pk):
    account = get_object_or_404(my_accounts(request.user), pk=pk)
    return render(request, "portal/account_detail.html", {
        "title": str(account), "account": account, "bills": account.bills.alive().exclude(status=Bill.Status.CANCELLED),
        "receipts": account.receipts.alive().exclude(status=Receipt.Status.VOIDED), "properties": account.properties.alive(),
    })


@client_required
def pay(request):
    accounts = list(my_accounts(request.user))
    if not accounts:
        messages.info(request, "Register your stand or shop first.")
        return redirect("portal:claim_new")
    initial = {"phone": request.user.phone}
    bill = None
    if request.GET.get("bill"):
        bill = Bill.objects.alive().filter(pk=request.GET["bill"], account__in=accounts).first()
        if bill:
            initial.update(account=str(bill.account_id), revenue_head=bill.revenue_head_id, amount=bill.outstanding)
    elif accounts:
        initial.update(account=str(accounts[0].pk), amount=max(accounts[0].balance, 1))
    form = forms.PayForm(request.POST or None, initial=initial, accounts=accounts)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        account = next(a for a in accounts if str(a.pk) == d["account"])
        bill_id = request.POST.get("bill")
        bill = Bill.objects.alive().filter(pk=bill_id, account=account).first() if bill_id else None
        try:
            payment = fin.start_online_payment(request.user, account=account, amount=d["amount"], revenue_head=d["revenue_head"], bill=bill,
                                               method=d["method"], phone=d["phone"])
            return redirect("portal:payment", ref=payment.reference)
        except (ValidationError, PermissionDenied, RuntimeError) as exc:
            form.add_error(None, " ".join(getattr(exc, "messages", [str(exc)])))
    return render(request, "portal/pay.html", {"form": form, "title": "Pay online", "bill": bill})


@client_required
def payment(request, ref):
    p = get_object_or_404(OnlinePayment, reference=ref, user=request.user)
    if request.method == "POST" and p.status == OnlinePayment.Status.PENDING:
        if p.provider == "simulated" and request.POST.get("confirm"):
            fin.confirm_online_payment(p, provider_reference=f"SIM{p.reference[-6:]}")
            messages.success(request, "Payment confirmed – your receipt has been issued.")
        elif request.POST.get("cancel"):
            p.status = OnlinePayment.Status.CANCELLED
            p.save()
        else:
            from finance.gateway import get_gateway

            status = get_gateway().check(p)
            if status in ("paid", "awaiting delivery", "delivered"):
                fin.confirm_online_payment(p, provider_reference=p.provider_reference)
            elif status in ("cancelled", "failed"):
                p.status = OnlinePayment.Status.FAILED
                p.save()
        return redirect("portal:payment", ref=ref)
    p.refresh_from_db()
    return render(request, "portal/payment.html", {"p": p, "title": f"Payment {p.reference}"})


@client_required
def receipts(request):
    qs = Receipt.objects.alive().filter(account__in=my_accounts(request.user)).exclude(status=Receipt.Status.VOIDED)
    return render(request, "portal/receipts.html", {"title": "Payment history", "receipts": qs})


@client_required
def receipt(request, pk):
    r = get_object_or_404(Receipt.objects.alive(), pk=pk, account__in=my_accounts(request.user))
    return render(request, "portal/receipt.html", {"r": r, "title": r.number})


def _licence_rows(user):
    accounts = my_accounts(user)
    rows = []
    for lic in Licence.objects.alive().filter(Q(account__in=accounts) | Q(applicant=user)).distinct().select_related("bill", "property"):
        bills = fin.licence_bills(lic) if lic.status == Licence.Status.APPROVED else []
        lic.to_pay = bills
        lic.to_pay_total = sum((b.outstanding for b in bills), 0)
        lic.to_pay_ids = ",".join(str(b.pk) for b in bills)
        lic.owing = fin.licence_outstanding(lic) if bills else []
        lic.renewable = fin.licence_can_renew(lic)
        rows.append(lic)
    return rows


@client_required
def licences(request):
    return render(request, "portal/licences.html", {"title": "My licences", "licences": _licence_rows(request.user)})


@client_required
@require_POST
def licence_renew(request, pk):
    lic = get_object_or_404(Licence.objects.alive(), pk=pk, account__in=my_accounts(request.user))
    try:
        new = fin.renew_licence(request.user, lic)
    except (ValidationError, PermissionDenied) as exc:
        messages.error(request, _err(exc))
        return redirect("portal:licences")
    bills = fin.licence_bills(new)
    if bills:
        messages.success(request, f"Renewal {new.number} started. Pay below and the new licence is issued straight away.")
        return redirect(reverse("portal:pay_bills") + "?ids=" + ",".join(str(b.pk) for b in bills))
    messages.success(request, f"Renewal {new.number} started.")
    return redirect("portal:licences")


@client_required
def pay_bills(request):
    """Pay several bills with one mobile-money prompt (e.g. everything that holds a shop licence up)."""
    ids = [i for i in (request.POST.get("ids") or request.GET.get("ids", "")).split(",") if i.strip()]
    try:
        bills = list(Bill.objects.alive().filter(pk__in=ids, account__in=my_accounts(request.user),
                                                 status__in=[Bill.Status.UNPAID, Bill.Status.PART_PAID]).select_related("revenue_head", "account"))
    except ValidationError:
        bills = []
    bills = [b for b in bills if b.outstanding > 0]
    if not bills:
        messages.info(request, "There is nothing left to pay on those bills.")
        return redirect("portal:dashboard")
    total = sum((b.outstanding for b in bills), 0)
    error = ""
    if request.method == "POST":
        try:
            payment = fin.start_bulk_payment(request.user, bills=bills, amount=request.POST.get("amount") or None,
                                             method=request.POST.get("method", "ECOCASH"), phone=request.POST.get("phone", "").strip())
            return redirect("portal:payment", ref=payment.reference)
        except (ValidationError, PermissionDenied, RuntimeError) as exc:
            error = _err(exc)
    return render(request, "portal/pay_bills.html", {"title": "Pay", "bills": bills, "total": total, "ids": ",".join(str(b.pk) for b in bills),
                                                     "phone": request.POST.get("phone") or request.user.phone, "error": error,
                                                     "amount": request.POST.get("amount") or total})


@client_required
def licence_apply(request):
    form = forms.ClientLicenceForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        prop, account = fin.find_my_stand(request.user, d["stand_number"])
        if prop is None and d["stand_number"]:
            form.add_error("stand_number", fin.not_my_stand(d["stand_number"]).messages[0])
        else:
            try:
                lic = fin.apply_licence(request.user, account=account or fin.client_own_account(request.user), licence_type=d["licence_type"],
                                        business_name=d["business_name"], premises=d["premises"], business_activity=d["business_activity"],
                                        ward=d["ward"], property=prop)
            except (ValidationError, PermissionDenied) as exc:
                form.add_error(None, _err(exc))
            else:
                messages.success(request, f"Application {lic.number} submitted. We will process it within 30 working days.")
                return redirect("portal:licences")
    return render(request, "portal/licence_apply.html", {"form": form, "title": "Apply for a licence"})


@client_required
def licence_certificate(request, pk):
    accounts = my_accounts(request.user)
    lic = get_object_or_404(Licence.objects.alive().filter(Q(account__in=accounts) | Q(applicant=request.user)).distinct(), pk=pk,
                            status=Licence.Status.ISSUED)
    from finance.services import licence_context

    return render(request, "finance/licence_a4.html", licence_context(lic, request))


@client_required
def complaints(request):
    return render(request, "portal/list.html", {"title": "My complaints & feedback", "items": Complaint.objects.alive().filter(client=request.user),
                                                "new_url": "portal:complaint_new", "kind": "complaint"})


@client_required
@idempotent
def complaint_new(request):
    form = forms.ClientComplaintForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        c = wf.log_complaint(request.user, channel=Complaint.Channel.PORTAL, **form.cleaned_data)
        messages.success(request, f"Thank you. Reference {c.reference}. We will acknowledge within 48 hours.")
        return redirect("portal:complaints")
    return render(request, "generic/form.html", {"form": form, "title": "Complaint, compliment or suggestion", "offline_capable": True})


@client_required
def requests_list(request):
    return render(request, "portal/list.html", {"title": "My reported problems", "items": ServiceRequest.objects.alive().filter(reporter=request.user),
                                                "new_url": "portal:request_new", "kind": "request"})


@client_required
@idempotent
def request_new(request):
    form = forms.ClientRequestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        sr = wf.report_service_request(request.user, **form.cleaned_data)
        messages.success(request, f"Reported. Reference {sr.reference}.")
        return redirect("portal:requests")
    return render(request, "generic/form.html", {"form": form, "title": "Report a problem (water, roads, refuse …)", "offline_capable": True})


@client_required
def stands(request):
    from departments import services as dept
    from departments.models import StandMeeting

    items = list(StandApplication.objects.alive().filter(applicant=request.user).select_related("fee_bill", "deposit_bill", "area"))
    for st in items:
        st.still_to_issue = dept.stand_amount_to_issue(st) if st.status == StandApplication.Status.APPROVED else 0
    return render(request, "portal/stands.html", {"title": "My stand applications", "items": items,
                                                  "meetings": StandMeeting.objects.alive().filter(requested_by=request.user)[:20],
                                                  "share_pct": int(dept.stand_issue_share() * 100)})


@client_required
def stand_offer(request, pk):
    from departments import services as dept

    st = get_object_or_404(StandApplication.objects.alive(), pk=pk, applicant=request.user,
                           status__in=[StandApplication.Status.APPROVED, StandApplication.Status.ALLOCATED])
    return render(request, "departments/stand_offer_a4.html", dept.stand_offer_context(st, request))


@client_required
def stand_meeting_new(request):
    from departments import services as dept

    st = StandApplication.objects.alive().filter(pk=request.GET.get("application") or request.POST.get("application") or None,
                                                 applicant=request.user).first() if (request.GET.get("application") or request.POST.get("application")) else None
    form = forms.StandMeetingForm(request.POST or None, initial={"phone": request.user.phone,
                                                                 "purpose": f"My stand application {st.reference}" if st else ""})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            m = dept.book_stand_meeting(request.user, purpose=d["purpose"], preferred_date=d["preferred_date"], preferred_time=d["preferred_time"],
                                        application=st, phone=d["phone"])
        except (ValidationError, PermissionDenied) as exc:
            form.add_error(None, _err(exc))
        else:
            messages.success(request, f"Meeting request {m.reference} sent. The Growth Points office will confirm the time.")
            return redirect("portal:stands")
    return render(request, "generic/form.html", {"form": form, "title": "Book a meeting with the Growth Points office",
                                                 "extra_hidden": {"application": st.pk} if st else {}})


@client_required
@require_POST
def stand_meeting_cancel(request, pk):
    from departments import services as dept
    from departments.models import StandMeeting

    m = get_object_or_404(StandMeeting.objects.alive(), pk=pk, requested_by=request.user)
    try:
        dept.answer_stand_meeting(request.user, m, "cancel")
        messages.success(request, "Meeting cancelled.")
    except ValidationError as exc:
        messages.error(request, _err(exc))
    return redirect("portal:stands")


@client_required
def stand_new(request):
    form = forms.ClientStandForm(request.POST or None, initial={"national_id": request.user.national_id, "phone": request.user.phone})
    if request.method == "POST" and form.is_valid():
        from departments.services import apply_for_stand

        d = form.cleaned_data
        try:
            st = apply_for_stand(request.user, stand_type=d["stand_type"], preferred_location=d["preferred_location"], ward=d.get("ward"),
                                 area=d.get("area"))
        except (ValidationError, PermissionDenied) as exc:
            form.add_error(None, _err(exc))
            return render(request, "generic/form.html", {"form": form, "title": "Apply for a stand"})
        if st.fee_bill_id:
            messages.info(request, f"Pay the waiting-list fee of USD {st.fee_bill.amount:,.2f} to submit application {st.reference}. "
                                   "It is submitted and you join the waiting list as soon as the fee is paid.")
            return redirect(f"{reverse('portal:pay')}?bill={st.fee_bill_id}")
        messages.success(request, f"Application {st.reference} submitted – you are on the waiting list.")
        return redirect("portal:stands")
    return render(request, "generic/form.html", {"form": form, "title": "Apply for a stand"})


@client_required
def notifications(request):
    qs = request.user.notifications.alive().order_by("-created_at")[:100]
    request.user.notifications.filter(is_read=False).update(is_read=True)
    return render(request, "portal/notifications.html", {"title": "Notifications", "items": qs})


@client_required
@idempotent
def claim_new(request):
    form = forms.ClaimForm(request.POST or None, initial={"phone": request.user.phone, "id_number": request.user.national_id})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        claim = fin.submit_claim(request.user, stand_number=d["stand_number"], area=d["area"], location=d["location"],
                                 business_name=d["business_name"], id_number=d["id_number"], phone=d["phone"], claim_type=d["claim_type"],
                                 notes=d["notes"])
        if claim.status == claim.Status.APPROVED:
            messages.success(request, f"Stand {claim.stand_number} matched the council register and is now linked to your account.")
        else:
            messages.info(request, f"Sent for verification (reference {claim.reference}). The council will check and approve it.")
        return redirect("portal:claims")
    return render(request, "generic/form.html", {"form": form, "title": "Register my stand / shop", "offline_capable": True})


@client_required
def link_code(request):
    """Add a stand / farm with the 12-digit council code from the code letter (like a ZESA meter number)."""
    error, code = "", request.POST.get("code", request.GET.get("code", ""))
    if request.method == "POST":
        try:
            claim = fin.link_property_by_code(request.user, code)
        except (ValidationError, PermissionDenied) as exc:
            error = _err(exc)
        else:
            messages.success(request, f"{claim.matched_property} has been added to your account. Its bills are below.")
            return redirect("portal:account", pk=claim.account_id)
    return render(request, "portal/link_code.html", {"title": "Add my stand / farm with the council code", "error": error, "code": code})


@client_required
def claims(request):
    from finance.models import AccountClaim

    items = AccountClaim.objects.alive().filter(user=request.user)
    return render(request, "portal/claims.html", {"title": "My stands & shops", "items": items, "accounts": my_accounts(request.user)})


@client_required
def plans(request):
    from departments.models import BuildingPlan

    return render(request, "portal/list.html", {"title": "My building plans", "items": BuildingPlan.objects.alive().filter(applicant=request.user),
                                                "new_url": "portal:plan_new", "kind": "plan"})


@client_required
@idempotent
def plan_new(request):
    from departments import services as dept

    form = forms.ClientPlanForm(request.POST or None, request.FILES or None, initial={"phone": request.user.phone})
    if request.method == "POST" and form.is_valid():
        data = dict(form.cleaned_data)
        files = data.pop("files", None) or []
        try:
            with transaction.atomic():
                plan = dept.submit_building_plan(request.user, **data)
                if files:
                    dept.attach_plan_files(request.user, plan, files)
        except (ValidationError, PermissionDenied) as exc:
            form.add_error("files", _err(exc))
        else:
            messages.success(request, f"Plan {plan.reference} submitted with {len(files)} file(s). "
                                      "Pay the plan fee to start the review (decision within 30 working days).")
            return redirect("portal:plans")
    return render(request, "generic/form.html", {"form": form, "title": "Submit a building plan for approval"})


@client_required
def plan_files(request, pk):
    from departments import services as dept
    from departments.models import BuildingPlan

    plan = get_object_or_404(BuildingPlan.objects.alive(), pk=pk, applicant=request.user)
    form = forms.PlanFilesForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            saved = dept.attach_plan_files(request.user, plan, form.cleaned_data["files"])
        except (ValidationError, PermissionDenied) as exc:
            form.add_error("files", _err(exc))
        else:
            messages.success(request, f"{len(saved)} file(s) added to plan {plan.reference}.")
            return redirect("portal:plans")
    return render(request, "generic/form.html", {"form": form, "title": f"Add files to plan {plan.reference}", "submit_label": "Upload"})


# ----------------------------------------------------------------- letters & certificates (as in the client app)
def _err(exc):
    return " ".join(getattr(exc, "messages", [str(exc)]))


def _stand_label(p, rented=False):
    where = p.business_name or (p.area.name if getattr(p, "area_id", None) else "") or p.location
    return f"Stand {p.stand_number}" + (f" · {where}" if where else "") + (" (rented)" if rented else "")


@client_required
def certificates(request):
    from finance.models import CertificateRequest

    items = CertificateRequest.objects.alive().filter(user=request.user).select_related("fee_bill", "property")
    return render(request, "portal/certificates.html", {"title": "Letters & certificates", "items": items})


@client_required
@idempotent
def certificate_new(request):
    from finance.models import Property, RevenueHead, StandBeneficiary, Tenancy

    user = request.user
    owned = list(Property.objects.alive().filter(account__portal_users=user).distinct())
    rented = [t.property for t in Tenancy.objects.filter(user=user, is_active=True, is_deleted=False).select_related("property") if t.property not in owned]
    places = [(p, _stand_label(p)) for p in owned] + [(p, _stand_label(p, True)) for p in rented]
    people = StandBeneficiary.objects.alive().filter(property__in=[p for p, _ in places], is_active=True).select_related("property")
    initial = {"kind": request.GET.get("kind", "RESIDENCE"), "letter_for": "ME", "first_name": user.first_name, "last_name": user.last_name,
               "id_number": user.national_id, "phone": user.phone}
    form = forms.CertificateRequestForm(request.POST or None, initial=initial, people=people, user=user)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        kind = d["kind"]
        try:
            prop, d["address"] = fin.certificate_stand(user, kind, d["stand_number"], d["address"])
        except ValidationError as exc:
            prop = None
            form.add_error("stand_number", _err(exc))
        who = d.get("letter_for") or "ME"
        subject = " ".join(x for x in (d["first_name"].strip(), d["last_name"].strip()) if x)
        kw = dict(kind=kind, property=prop, purpose=d["purpose"], address=d["address"],
                  other_party_name=d["other_party_name"] if kind == "CESSION" else "", other_party_id=d["other_party_id"] if kind == "CESSION" else "",
                  event_date=d["event_date"] if kind == "CESSION" else None)
        if kind == "RESIDENCE" and not form.errors:
            kw.update(subject_name=subject, subject_id=d["id_number"].strip().upper(), subject_phone=d["phone"])
            if who == "ME":
                kw["for_self"] = True
            elif who == "NEW":
                kw["subject_relationship"] = d.get("relationship") or "OTHER"
            else:
                kw["beneficiary"] = people.filter(pk=who).first()
                if kw["beneficiary"] is None:
                    form.add_error("letter_for", "Choose who the letter is for.")
        if not form.errors:
            try:
                c = fin.request_certificate(user, **kw)
            except (ValidationError, PermissionDenied) as exc:
                form.add_error(None, _err(exc))
            else:
                if c.status == c.Status.ISSUED:
                    messages.success(request, f"Your {c.get_kind_display().lower()} {c.number} is ready.")
                    return redirect("portal:certificates")
                if c.fee_bill_id:
                    messages.success(request, f"Request {c.reference} received. Pay the fee of USD {c.fee_bill.amount:,.2f} so the council can process it.")
                    return redirect(f"{reverse('portal:pay')}?bill={c.fee_bill_id}")
                messages.success(request, f"Request {c.reference} received. You will be notified when it is ready.")
                return redirect("portal:certificates")
    heads = {h.code: h.default_amount for h in RevenueHead.objects.filter(code__in=[v[0] for v in fin.CERTIFICATES.values()], is_active=True)}
    fees = {kind: f"{heads[v[0]]:,.2f}" for kind, v in fin.CERTIFICATES.items() if heads.get(v[0])}
    return render(request, "portal/certificate_new.html", {"form": form, "title": "Request a letter or certificate", "fees": fees, "submit_label": "Send request",
                                                           "no_stand": not places})


@client_required
def certificate_view(request, pk):
    from finance.models import CertificateRequest

    c = get_object_or_404(CertificateRequest.objects.alive(), pk=pk, user=request.user, status=CertificateRequest.Status.ISSUED)
    return render(request, "finance/letter_a4.html", fin.letter_context(c, request))


# ----------------------------------------------------------------- people on my stand
@client_required
def stand_people(request):
    from finance.models import StandBeneficiary

    stands = list(fin.stands_of(request.user))
    people = StandBeneficiary.objects.alive().filter(property__in=stands, is_active=True).select_related("property")
    groups = [(p, _stand_label(p), [b for b in people if b.property_id == p.pk]) for p in stands]
    return render(request, "portal/stand_people.html", {"title": "People on my stands", "groups": groups})


@client_required
@idempotent
def stand_person(request, prop, pk=None):
    from finance.models import StandBeneficiary

    stand = get_object_or_404(fin.stands_of(request.user), pk=prop)
    person = get_object_or_404(StandBeneficiary.objects.alive(), pk=pk, property=stand, is_active=True) if pk else None
    if request.method == "POST" and person and request.POST.get("remove"):
        fin.remove_stand_beneficiary(request.user, person)
        messages.success(request, f"{person.full_name} removed from stand {stand.stand_number}.")
        return redirect("portal:stand_people")
    form = forms.StandPersonForm(request.POST or None, instance=person)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            b = fin.save_stand_beneficiary(request.user, stand, full_name=d["full_name"], relationship=d["relationship"], national_id=d["national_id"],
                                           phone=d["phone"], date_of_birth=d["date_of_birth"], lives_here=d["lives_here"], notes=d["notes"],
                                           ben_id=person.pk if person else None)
        except (ValidationError, PermissionDenied) as exc:
            form.add_error(None, _err(exc))
        else:
            messages.success(request, f"{b.full_name} saved on stand {stand.stand_number}.")
            return redirect("portal:stand_people")
    return render(request, "portal/stand_person.html", {"form": form, "person": person, "stand": stand,
                                                        "title": f"{'Edit' if person else 'Add'} a person – {_stand_label(stand)}"})


# ----------------------------------------------------------------- fines
@client_required
def fines(request):
    from finance.models import Fine

    items = Fine.objects.alive().filter(account__in=my_accounts(request.user)).select_related("offence", "bill").order_by("-date")
    return render(request, "portal/fines.html", {"title": "My fines", "items": items})


@client_required
@idempotent
def fine_find(request):
    from social.services import claim_fine

    form = forms.FindFineForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            fine = claim_fine(request.user, form.cleaned_data["reference"], form.cleaned_data["id_or_phone"])
        except (ValidationError, PermissionDenied) as exc:
            form.add_error(None, _err(exc))
        else:
            messages.success(request, f"Fine {fine.reference} added to your account.")
            return redirect("portal:fines")
    return render(request, "generic/form.html", {"form": form, "title": "Add a fine by its number", "submit_label": "Add fine"})


# ----------------------------------------------------------------- natural-resource permits
@client_required
def permits(request):
    from social.models import ResourcePermit

    items = ResourcePermit.objects.alive().filter(holder__in=my_accounts(request.user)).select_related("bill")
    return render(request, "portal/permits.html", {"title": "Sand & natural resource permits", "items": items})


@client_required
@idempotent
def permit_apply(request):
    from social import services as sv
    from social.models import ResourcePermit

    user = request.user
    form = forms.PermitApplyForm(request.POST or None, initial={"ward": user.ward, "days": 7, "collection_date": timezone.localdate()})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        holder = my_accounts(user).first()
        if holder is None:
            holder = ClientAccount.objects.create(name=user.get_full_name() or user.username, phone=user.phone, id_number=user.national_id or "",
                                                  email=user.email, ward=user.ward, created_by=user)
            holder.portal_users.add(user)
        try:
            p = sv.client_apply_permit(user, holder=holder, permit_type=d["permit_type"], location=d["location"], ward=d["ward"],
                                       quantity=d["quantity"], days=d["days"], purpose=d["purpose"], collection_date=d["collection_date"])
        except (ValidationError, PermissionDenied) as exc:
            form.add_error(None, _err(exc))
        else:
            messages.success(request, f"Permit {p.reference}: pay USD {p.fee:,.2f} with EcoCash or InnBucks and the permit is issued at once.")
            return redirect(f"{reverse('portal:pay')}?bill={p.bill_id}")
    tariff = {k: {"unit": dict(ResourcePermit.Unit.choices)[u], "rate": rate} for k, (u, rate) in sv.PERMIT_TARIFF.items()}
    return render(request, "portal/permit_apply.html", {"form": form, "title": "Apply for a permit", "tariff": tariff, "submit_label": "Send application"})


# ----------------------------------------------------------------- notices and profile
@client_required
def permit_print(request, pk):
    from social import services as sv
    from social.models import ResourcePermit
    from social.views import PRINTABLE

    permit = get_object_or_404(ResourcePermit.objects.alive(), pk=pk, holder__in=my_accounts(request.user), status__in=PRINTABLE)
    return render(request, "social/permit_a4.html", sv.permit_context(permit, request))


@client_required
def notices(request):
    from api.sync import _public_notices

    today = timezone.localdate()
    items = _public_notices(request.user).filter(Q(expires_on__isnull=True) | Q(expires_on__gte=today)).order_by("-publish_from", "-created_at")
    return render(request, "portal/notices.html", {"title": "Council notices", "items": items})


@client_required
def profile(request):
    u = request.user
    form = forms.ProfileForm(request.POST or None, initial={"first_name": u.first_name, "last_name": u.last_name, "phone": u.phone, "email": u.email,
                                                           "national_id": u.national_id, "ward": u.ward})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        for f in ("first_name", "last_name", "phone", "email", "national_id"):
            setattr(u, f, (d[f] or "").strip())
        u.national_id = u.national_id.upper()
        u.ward = d["ward"]
        u.save()
        audit.log(AuditLog.Action.UPDATE, u, user=u, message="Updated own profile")
        messages.success(request, "Your details have been saved.")
        return redirect("portal:profile")
    return render(request, "portal/profile.html", {"form": form, "title": "My profile"})
