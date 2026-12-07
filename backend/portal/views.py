from functools import wraps

from django.contrib import messages
from django.contrib.auth import login
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.http import Http404
from django.utils import timezone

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
                messages.info(request, f"Welcome! Stand {claim.stand_number} submitted for verification (reference {claim.reference}).")
            return redirect("portal:dashboard")
        return redirect("portal:properties")
    return render(request, "portal/register.html", {"form": form, "title": "Create client account"})


def my_accounts(user):
    return user.client_accounts.alive()


@client_required
def dashboard(request):
    """Same content as the app's home: outstanding amount, summary tiles, latest notices."""
    from api.sync import _public_notices
    from departments.models import StandApplication as SA
    from finance.models import CertificateRequest
    from social.models import ResourcePermit

    accounts = my_accounts(request.user)
    places = fin.my_properties(request.user)
    total_due = sum((p["outstanding"] for p in places), 0) + sum((b.outstanding for b in fin.other_open_bills(request.user)), 0)
    waiting = (SA.objects.alive().filter(applicant=request.user, status__in=["FEE_DUE", "RECEIVED", "SHORTLISTED", "APPROVED"])
               .order_by("-created_at").first())
    if waiting is None:
        stand_value = "–"
    elif waiting.status == "FEE_DUE":
        stand_value = "Fee due"
    elif waiting.status == "APPROVED":
        stand_value = "Approved"
    else:
        stand_value = f"No. {waiting.waiting_position}" if waiting.waiting_position else waiting.get_status_display()
    today = timezone.localdate()
    tiles = [
        ("Properties", len(places), "linked", reverse("portal:properties")),
        ("Licences", Licence.objects.alive().filter(Q(account__in=accounts) | Q(applicant=request.user), status="ISSUED").distinct().count(),
         "issued", reverse("portal:licences")),
        ("Permits", ResourcePermit.objects.alive().filter(holder__in=accounts, status="ACTIVE").count(), "active", reverse("portal:permits")),
        ("Letters", CertificateRequest.objects.alive().filter(user=request.user, status="ISSUED").count(), "issued", reverse("portal:certificates")),
        ("Stand application", stand_value, waiting.reference if waiting else "none", reverse("portal:stands")),
    ]
    notices = _public_notices(request.user).filter(Q(expires_on__isnull=True) | Q(expires_on__gte=today)).order_by("-publish_from", "-created_at")[:3]
    return render(request, "portal/dashboard.html", {"title": "Home", "places": places, "total_due": total_due, "code": "",
                                                     "tiles": tiles, "notices": notices})


@client_required
def bills(request):
    places = fin.my_properties(request.user)
    others = [b for b in fin.other_open_bills(request.user) if b.outstanding > 0]
    open_ids = [i for p in places for i in p["open_ids"].split(",") if i] + [str(b.pk) for b in others]
    total = sum((p["outstanding"] for p in places), 0) + sum((b.outstanding for b in others), 0)
    return render(request, "portal/bills.html", {"title": "My bills", "places": places, "others": others, "total": total,
                                                 "all_ids": ",".join(dict.fromkeys(open_ids)), "other_ids": ",".join(str(b.pk) for b in others), "pay_groups": sum(1 for p in places if p["open_ids"]) + (1 if others else 0), "others_total": sum((b.outstanding for b in others), 0)})


@client_required
def properties(request):
    return render(request, "portal/properties.html", {"title": "My properties", "places": fin.my_properties(request.user)})


@client_required
def property_detail(request, pk):
    rows = [p for p in fin.my_properties(request.user) if p["property"].pk == pk]
    if not rows:
        raise Http404
    p = rows[0]
    licences = Licence.objects.alive().filter(property=p["property"], account=p["account"])
    return render(request, "portal/property.html", {"title": str(p["property"]), "p": p, "licences": licences})


@client_required
def accounts(request):
    return render(request, "portal/accounts.html", {"title": "Statements", "accounts": my_accounts(request.user)})


@client_required
def account_detail(request, pk):
    account = get_object_or_404(my_accounts(request.user), pk=pk)
    rows = [(b.issue_date, 0, b.number, b.description or b.revenue_head.name, b.amount, None, None)
            for b in account.bills.alive().exclude(status=Bill.Status.CANCELLED).select_related("revenue_head")]
    rows += [(timezone.localtime(r.created_at).date(), 1, r.number, f"Payment – {r.revenue_head.name}", None, r.base_amount or r.amount, r)
             for r in account.receipts.alive().exclude(status=Receipt.Status.VOIDED).select_related("revenue_head")]
    rows.sort(key=lambda x: (x[0], x[1]))
    entries, bal = [], 0
    for date, _o, ref, text, debit, credit, receipt in rows:
        bal += (debit or 0) - (credit or 0)
        entries.append({"date": date, "ref": ref, "text": text, "debit": debit, "credit": credit, "balance": bal, "receipt": receipt})
    return render(request, "portal/account_detail.html", {"title": f"Statement {account.account_number}", "account": account, "entries": entries})


@client_required
def pay(request):
    accounts = list(my_accounts(request.user))
    if not accounts:
        return redirect("portal:link_code")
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




@client_required
def licences(request):
    accounts = my_accounts(request.user)
    items = Licence.objects.alive().filter(Q(account__in=accounts) | Q(applicant=request.user)).distinct().select_related("property")
    return render(request, "portal/licences.html", {"title": "Licences", "licences": items})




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
        messages.info(request, "No outstanding bills selected.")
        return redirect("portal:bills")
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
def licence_certificate(request, pk):
    accounts = my_accounts(request.user)
    lic = get_object_or_404(Licence.objects.alive().filter(Q(account__in=accounts) | Q(applicant=request.user)).distinct(), pk=pk,
                            status=Licence.Status.ISSUED)
    from finance.services import licence_context

    return render(request, "finance/licence_a4.html", licence_context(lic, request))


@client_required
def complaints(request):
    return render(request, "portal/list.html", {"title": "Feedback", "items": Complaint.objects.alive().filter(client=request.user),
                                                "new_url": "portal:complaint_new", "kind": "complaint"})


@client_required
@idempotent
def complaint_new(request):
    form = forms.ClientComplaintForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        msg = form.cleaned_data["details"].strip()
        c = wf.log_complaint(request.user, channel=Complaint.Channel.PORTAL, details=msg, kind=Complaint.Kind.ENQUIRY, department="ADMIN",
                             subject=(msg[:57] + "…") if len(msg) > 60 else msg)
        messages.success(request, f"Thank you. Reference {c.reference}.")
        return redirect("portal:complaints")
    return render(request, "generic/form.html", {"form": form, "title": "Send feedback", "offline_capable": True, "submit_label": "Send"})


@client_required
def requests_list(request):
    return render(request, "portal/list.html", {"title": "Reported problems", "items": ServiceRequest.objects.alive().filter(reporter=request.user),
                                                "new_url": "portal:request_new", "kind": "request"})


@client_required
@idempotent
def request_new(request):
    form = forms.ClientRequestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        sr = wf.report_service_request(request.user, **form.cleaned_data)
        messages.success(request, f"Reported. Reference {sr.reference}.")
        return redirect("portal:requests")
    return render(request, "generic/form.html", {"form": form, "title": "Report a problem", "offline_capable": True, "submit_label": "Submit"})


@client_required
def stands(request):
    from departments import services as dept

    items = list(StandApplication.objects.alive().filter(applicant=request.user).select_related("fee_bill", "deposit_bill", "area"))
    for st in items:
        st.still_to_issue = dept.stand_amount_to_issue(st) if st.status == StandApplication.Status.APPROVED else 0
    return render(request, "portal/stands.html", {"title": "Stand applications", "items": items})


@client_required
def stand_letter(request, pk):
    from departments import services as dept

    st = get_object_or_404(StandApplication.objects.alive().exclude(letter_number=""), pk=pk, applicant=request.user)
    return render(request, "departments/stand_letter_a4.html", dept.stand_letter_context(st, request))


def _stand_fee():
    from finance.models import RevenueHead

    h = RevenueHead.objects.filter(code="STAND-APP").first()
    return getattr(h, "default_amount", None)


@client_required
def stand_new(request):
    form = forms.ClientStandForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        from departments.services import apply_for_stand

        d = form.cleaned_data
        try:
            st = apply_for_stand(request.user, stand_type=d["stand_type"], preferred_location="", ward=None,
                                 area=d.get("area"))
        except (ValidationError, PermissionDenied) as exc:
            form.add_error(None, _err(exc))
            return render(request, "generic/form.html", {"form": form, "title": "Apply for a stand", "submit_label": "Submit", "stand_fee": _stand_fee()})
        if st.fee_bill_id:
            messages.info(request, f"Application {st.reference}: fee USD {st.fee_bill.amount:,.2f}.")
            return redirect(f"{reverse('portal:pay_bills')}?ids={st.fee_bill_id}")
        messages.success(request, f"Application {st.reference} submitted.")
        return redirect("portal:stands")
    return render(request, "generic/form.html", {"form": form, "title": "Apply for a stand", "submit_label": "Submit", "stand_fee": _stand_fee()})


@client_required
def notifications(request):
    qs = request.user.notifications.alive().order_by("-created_at")[:100]
    request.user.notifications.filter(is_read=False).update(is_read=True)
    return render(request, "portal/notifications.html", {"title": "Notifications", "items": qs})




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
            messages.success(request, f"{claim.matched_property} linked.")
            return redirect("portal:property", pk=claim.matched_property_id)
    return render(request, "portal/link_code.html", {"title": "Link a property", "error": error, "code": code})




@client_required
def plans(request):
    from departments.models import BuildingPlan

    return render(request, "portal/list.html", {"title": "Building plans", "items": BuildingPlan.objects.alive().filter(applicant=request.user),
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
    return render(request, "generic/form.html", {"form": form, "title": "Submit a building plan", "submit_label": "Submit"})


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
                    messages.success(request, f"{c.get_kind_display()} {c.number} issued.")
                    return redirect("portal:certificates")
                if c.fee_bill_id:
                    messages.success(request, f"Request {c.reference} submitted. Fee USD {c.fee_bill.amount:,.2f}.")
                    return redirect(f"{reverse('portal:pay_bills')}?ids={c.fee_bill_id}")
                messages.success(request, f"Request {c.reference} submitted.")
                return redirect("portal:certificates")
    heads = {h.code: h.default_amount for h in RevenueHead.objects.filter(code__in=[v[0] for v in fin.CERTIFICATES.values()], is_active=True)}
    fees = {kind: f"{heads[v[0]]:,.2f}" for kind, v in fin.CERTIFICATES.items() if heads.get(v[0])}
    return render(request, "portal/certificate_new.html", {"form": form, "title": "Request a letter or certificate", "fees": fees, "submit_label": "Submit",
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
    return render(request, "portal/stand_people.html", {"title": "People on my properties", "groups": groups})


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
    return render(request, "portal/fines.html", {"title": "Fines", "items": items})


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
    return render(request, "generic/form.html", {"form": form, "title": "Find a fine", "submit_label": "Add fine"})


# ----------------------------------------------------------------- natural-resource permits
@client_required
def permits(request):
    from social.models import ResourcePermit

    items = ResourcePermit.objects.alive().filter(holder__in=my_accounts(request.user)).select_related("bill")
    return render(request, "portal/permits.html", {"title": "Permits", "items": items})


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
                                       quantity=d["quantity"], days=d["days"], purpose=d["purpose"], collection_date=d["collection_date"],
                                       **{k: d.get(k) or "" for k in sv.VEHICLE_FIELDS})
        except (ValidationError, PermissionDenied) as exc:
            form.add_error(None, _err(exc))
        else:
            messages.success(request, f"Permit application {p.reference} submitted. Fee USD {p.fee:,.2f}.")
            return redirect(f"{reverse('portal:pay_bills')}?ids={p.bill_id}")
    tariff = {k: {"unit": dict(ResourcePermit.Unit.choices)[u], "rate": rate} for k, (u, rate) in sv.PERMIT_TARIFF.items()}
    return render(request, "portal/permit_apply.html", {"form": form, "title": "Apply for a permit", "tariff": tariff, "submit_label": "Submit"})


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
