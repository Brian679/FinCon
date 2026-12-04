from django.db.models import Count, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.decorators import cap_required
from core.crud import GenericCreateView, GenericListView, GenericUpdateView, run_action
from departments.views import ActionDetail
from finance.services import notify, users_with_cap

from . import forms, services
from .models import Farm, HuntingQuota, ResourcePermit, TrophyHunt, WaterPoint, WildlifeRecord


def _fmt_qty(v):
    return f"{v:,.2f}".rstrip("0").rstrip(".")


# ------------------------------------------------------------------ wildlife
class WildlifeList(GenericListView):
    model = WildlifeRecord
    required_caps = ("wildlife.view", "wildlife.manage")
    title = "CAMPFIRE – wildlife database"
    columns = [("Ref.", "reference"), ("Date", "date"), ("Species", "species"), ("Record", "record_type"), ("Count", "count"), ("Ward", "ward"),
               ("Location", "location"), ("Recorded by", "recorded_by")]
    search_fields = ["reference", "location", "notes"]
    filter_field = "species"
    detail_url_name = "social:wildlife"
    create_url_name = "social:wildlife_new"
    create_caps = ("wildlife.manage",)
    extra_buttons = [("Hunting quotas", "social:quotas", ("hunts.view", "hunts.manage")), ("Trophy hunts", "social:hunts", ("hunts.view", "hunts.manage"))]


class WildlifeNew(GenericCreateView):
    model = WildlifeRecord
    form_class = forms.WildlifeForm
    required_caps = ("wildlife.manage",)
    title = "Record wildlife (count, sighting, mortality, poaching)"
    detail_url_name = "social:wildlife"

    def prepare(self, obj):
        obj.recorded_by = self.request.user


class WildlifeDetail(ActionDetail):
    model = WildlifeRecord
    required_caps = ("wildlife.view", "wildlife.manage")
    edit_url_name = "social:wildlife_edit"
    edit_caps = ("wildlife.manage",)
    fields = [("Species", "species"), ("Record type", "record_type"), ("Date", "date"), ("Count", "count"), ("Ward", "ward"),
              ("Location", "location"), ("GPS", "gps"), ("Notes", "notes"), ("Recorded by", "recorded_by")]


class WildlifeEdit(GenericUpdateView):
    model = WildlifeRecord
    form_class = forms.WildlifeForm
    required_caps = ("wildlife.manage",)
    detail_url_name = "social:wildlife"


# -------------------------------------------------------------------- quotas
class QuotaList(GenericListView):
    model = HuntingQuota
    required_caps = ("hunts.view", "hunts.manage")
    title = "CAMPFIRE – hunting quotas"
    columns = [("Year", "year"), ("Species", "species"), ("Ward", "ward"), ("Concession", "concession"), ("Quota", "quota"), ("Used", "used"),
               ("Left", "remaining"), ("Trophy fee (USD)", "trophy_fee")]
    search_fields = ["concession", "notes"]
    filter_field = "species"
    detail_url_name = "social:quota_edit"
    create_url_name = "social:quota_new"
    create_caps = ("hunts.manage",)
    extra_buttons = [("Trophy hunts", "social:hunts", ("hunts.view", "hunts.manage")), ("Revenue by ward", "social:campfire", ("hunts.view", "hunts.manage"))]


class QuotaNew(GenericCreateView):
    model = HuntingQuota
    form_class = forms.QuotaForm
    required_caps = ("hunts.manage",)
    title = "New hunting quota"

    def get_success_url(self):
        return "/staff/social/quotas/"


class QuotaEdit(GenericUpdateView):
    model = HuntingQuota
    form_class = forms.QuotaForm
    required_caps = ("hunts.manage",)

    def get_success_url(self):
        return "/staff/social/quotas/"


# --------------------------------------------------------------------- hunts
class HuntList(GenericListView):
    model = TrophyHunt
    required_caps = ("hunts.view", "hunts.manage")
    title = "CAMPFIRE – trophy hunts"
    columns = [("Ref.", "reference"), ("Date", "hunt_date"), ("Species", "species_label"), ("Ward", "ward"), ("Client", "client_name"),
               ("Operator", "operator"), ("Fee (USD)", "trophy_fee"), ("Community share", "community_share"), ("Status", "status")]
    search_fields = ["reference", "client_name", "operator__name", "professional_hunter"]
    detail_url_name = "social:hunt"
    create_url_name = "social:hunt_new"
    create_caps = ("hunts.manage",)
    extra_buttons = [("Quotas", "social:quotas", ("hunts.view", "hunts.manage")), ("Revenue by ward", "social:campfire", ("hunts.view", "hunts.manage"))]


@cap_required("hunts.manage")
def hunt_new(request):
    form = forms.HuntForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = dict(form.cleaned_data)
        hunt = run_action(request, services.book_hunt, success="Hunt booked on the quota.", quota=d.pop("quota"), operator=d.pop("operator"),
                          client_name=d.pop("client_name"), trophy_fee=d.pop("trophy_fee"), **d)
        if hunt:
            return redirect("social:hunt", pk=hunt.pk)
    return render(request, "generic/form.html", {"form": form, "title": "Book a trophy hunt"})


class HuntDetail(ActionDetail):
    model = TrophyHunt
    required_caps = ("hunts.view", "hunts.manage")
    action_url_name = "social:hunt_action"
    fields = [("Species", "species_label"), ("Quota", "quota"), ("Safari operator", "operator"), ("Professional hunter", "professional_hunter"),
              ("Client", "client_name"), ("Nationality", "client_nationality"), ("Hunt date", "hunt_date"), ("Trophy", "trophy_details"),
              ("Trophy fee (USD)", "trophy_fee"), ("Community share %", "community_share_pct"), ("Community (ward) share", "community_share"),
              ("Council share", "council_share"), ("Fee bill", "bill")]

    def actions(self, obj):
        if obj.status != TrophyHunt.Status.BOOKED or not self.request.user.has_cap("hunts.manage"):
            return []
        return [{"title": "Record the hunt", "fields": [("hunt_date", "Hunt date", "date", None), ("trophy_details", "Trophy (sex, size, tusk weight…)", "text", None)],
                 "buttons": [("hunted", "Animal taken – bill the trophy fee", "success"), ("cancel", "Cancel booking", "outline-danger")]}]


@cap_required("hunts.manage")
@require_POST
def hunt_action(request, pk):
    hunt = get_object_or_404(TrophyHunt.objects.alive(), pk=pk)
    run_action(request, services.hunt_action, hunt, request.POST.get("action"), hunt_date=request.POST.get("hunt_date") or None,
               trophy_details=request.POST.get("trophy_details", ""), success="Hunt updated.")
    return redirect("social:hunt", pk=pk)


@cap_required("hunts.view", "hunts.manage")
def campfire(request):
    year = int(request.GET.get("year") or timezone.localdate().year)
    rows = services.campfire_by_ward(year)
    quotas = HuntingQuota.objects.alive().filter(year=year)
    return render(request, "social/campfire.html", {"title": f"CAMPFIRE revenue {year}", "rows": rows, "year": year, "quotas": quotas,
                                                    "totals": {k: sum(r[k] for r in rows) for k in ("hunts", "fees", "paid", "community", "council")}})


# ------------------------------------------------------------------- permits
class PermitList(GenericListView):
    model = ResourcePermit
    required_caps = ("permits.view", "permits.manage")
    title = "Natural resources – sand, mining & forestry permits"
    columns = [("Ref.", "reference"), ("Type", "permit_type"), ("Holder", "holder"), ("Ward", "ward"), ("Site", "location"),
               ("Allowed", "quantity_allowed"), ("Taken", "quantity_extracted"), ("Fee (USD)", "fee"), ("Valid to", "valid_to"), ("Status", "status")]
    search_fields = ["reference", "holder__name", "location", "ema_reference"]
    detail_url_name = "social:permit"
    create_url_name = "social:permit_new"
    create_caps = ("permits.manage",)


class PermitNew(GenericCreateView):
    model = ResourcePermit
    form_class = forms.PermitForm
    required_caps = ("permits.manage",)
    title = "New natural resources permit application"
    detail_url_name = "social:permit"

    def prepare(self, obj):
        obj.applied_by = self.request.user

    def after_save(self, obj):
        notify([u for u in users_with_cap("permits.approve") if u.pk != self.request.user.pk], f"Permit application {obj.reference}",
               f"{obj.get_permit_type_display()} – {obj.holder.name}, {obj.location}", f"/staff/social/permits/{obj.pk}/")


class PermitDetail(ActionDetail):
    model = ResourcePermit
    required_caps = ("permits.view", "permits.manage")
    action_url_name = "social:permit_action"
    fields = [("Type", "permit_type"), ("Holder", "holder"), ("Ward", "ward"), ("Site", "location"), ("GPS", "gps"),
              ("Quantity allowed", "quantity_allowed"), ("Unit", "unit"), ("Fee per unit (USD)", "unit_fee"), ("Permit fee (USD)", "fee"),
              ("Quantity taken", "quantity_extracted"), ("Quantity left", "quantity_left"), ("Collection date", "collection_date"),
              ("Valid", "valid_from"), ("Valid to", "valid_to"), ("Issued (paid)", "issued_at"),
              ("Purpose", "purpose"), ("Vehicle", "vehicle_reg"), ("Vehicle type", "vehicle_type"), ("Driver", "driver_name"),
              ("Driver ID", "driver_id"), ("Driver phone", "driver_phone"), ("Destination", "destination"),
              ("EMA / Mines / Forestry ref.", "ema_reference"), ("Conditions", "conditions"), ("Captured by", "applied_by"),
              ("Decided by", "decided_by"), ("Decision note", "decision_note"), ("Fee bill", "bill")]

    def sections(self, obj):
        from django.urls import reverse
        from django.utils.html import format_html

        rows = []
        for e in obj.extractions.alive().order_by("-checked_in_at", "-created_at"):
            when = f"{e.date:%d %b %Y}" + (f" in {timezone.localtime(e.checked_in_at):%H:%M}" if e.checked_in_at else "") + \
                (f" – out {timezone.localtime(e.checked_out_at):%H:%M}" if e.checked_out_at else " – still on site")
            what = (f"{_fmt_qty(e.quantity)} {obj.get_unit_display()} collected" if e.collected and e.quantity else
                    ("not collected" if e.checked_out_at else "checked in"))
            rows.append((when, f"{e.vehicle_reg or '—'} · {what} · {e.destination} {e.notes} · {e.recorded_by or e.checked_in_by or ''}"))
        out = [{"title": "Collection register (check-in / check-out)", "rows": rows or [("—", "No vehicles checked yet.")]}]
        if obj.status in PRINTABLE:
            out.insert(0, {"title": "Permit", "rows": [("Printable permit", format_html('<a href="{}" target="_blank">Open / print the permit (A4)</a>',
                                                                                     reverse("social:permit_print", args=[obj.pk])))]})
        return out

    def actions(self, obj):
        u = self.request.user
        acts = []
        if obj.status == ResourcePermit.Status.APPLIED and u.has_cap("permits.approve") and obj.applied_by_id != u.pk:
            acts.append({"title": "Decision", "fields": [("unit_fee", f"Fee per unit (USD) – now {obj.unit_fee}", "number", None),
                                                         ("note", "Comment / reason", "textarea", None)],
                         "buttons": [("approve", "Approve & bill the fee", "success"), ("reject", "Reject", "outline-danger")]})
        if obj.status == ResourcePermit.Status.ACTIVE and u.has_cap("permits.manage"):
            acts.append({"title": "Record a load / quantity taken", "fields": [("quantity", f"Quantity ({obj.get_unit_display()})", "number", None),
                                                                              ("vehicle_reg", "Vehicle registration", "text", None),
                                                                              ("destination", "Destination", "text", None)],
                         "buttons": [("extract", "Record", "primary")]})
        if obj.status == ResourcePermit.Status.ACTIVE and u.has_cap("permits.approve"):
            acts.append({"title": "Suspend permit", "fields": [("note", "Reason (e.g. no rehabilitation, over-extraction)", "textarea", None)],
                         "buttons": [("suspend", "Suspend", "outline-danger")]})
        if obj.status == ResourcePermit.Status.SUSPENDED and u.has_cap("permits.approve"):
            acts.append({"title": "Reinstate permit", "fields": [("note", "Comment", "textarea", None)], "buttons": [("reinstate", "Reinstate", "success")]})
        return acts


@cap_required("permits.manage", "permits.approve", "permits.monitor")
@require_POST
def permit_action(request, pk):
    permit = get_object_or_404(ResourcePermit.objects.alive(), pk=pk)
    action = request.POST.get("action")
    if action == "extract":
        run_action(request, services.record_extraction, permit, quantity=request.POST.get("quantity") or "0",
                   vehicle_reg=request.POST.get("vehicle_reg", ""), destination=request.POST.get("destination", ""), success="Load recorded.")
    else:
        run_action(request, services.decide_permit, permit, action, request.POST.get("note", ""), unit_fee=request.POST.get("unit_fee") or None,
                   success="Permit updated.")
    return redirect("social:permit", pk=pk)


# --------------------------------------------------------------------- farms
def _farm_levy(farms):
    """Farm levy position per farmer's plot: owed now and paid this year."""
    from django.db.models import F

    from finance.models import Bill

    ids = [f.property_id for f in farms if f.property_id]
    year = timezone.localdate().year
    owed = dict(Bill.objects.alive().filter(property__in=ids).exclude(status__in=[Bill.Status.CANCELLED, Bill.Status.PAID])
                .values("property").annotate(t=Sum(F("amount") - F("amount_paid"))).values_list("property", "t"))
    paid = dict(Bill.objects.alive().filter(property__in=ids, created_at__year=year).exclude(status=Bill.Status.CANCELLED)
                .values("property").annotate(t=Sum("amount_paid")).values_list("property", "t"))
    return owed, paid


@cap_required("farms.view", "farms.manage")
def farm_schemes(request):
    """Farms: one line per farm / farming scheme, with its farmers, hectares and farm levy position."""
    from decimal import Decimal

    from finance.models import TradingArea

    schemes = list(TradingArea.objects.alive().filter(kind=TradingArea.Kind.FARMING).order_by("name"))
    farms = list(Farm.objects.alive().select_related("owner"))
    owed, paid = _farm_levy(farms)
    rows = []
    for s in [*schemes, None]:
        mine = [f for f in farms if f.scheme_id == (s.pk if s else None)]
        if s is None and not mine:
            continue
        o = sum((owed.get(f.property_id) or Decimal(0) for f in mine), Decimal(0))
        rows.append({"scheme": s, "name": s.name if s else "Farms not in a farm scheme", "farmers": len({f.owner_id for f in mine}),
                     "plots": len(mine), "hectares": sum((f.hectares for f in mine), Decimal(0)), "owed": o,
                     "paid": sum((paid.get(f.property_id) or Decimal(0) for f in mine), Decimal(0)),
                     "owing": sum(1 for f in mine if (owed.get(f.property_id) or 0) > 0)})
    total = {k: sum((r[k] for r in rows), Decimal(0) if k in ("hectares", "owed", "paid") else 0) for k in ("farmers", "plots", "hectares", "owed", "paid", "owing")}
    return render(request, "social/farm_schemes.html", {"title": "Farms", "rows": rows, "total": total,
                                                         "can_manage": request.user.has_cap("farms.manage")})


@cap_required("farms.view", "farms.manage")
def farm_scheme(request, pk):
    from decimal import Decimal

    from finance.models import TradingArea

    scheme = get_object_or_404(TradingArea.objects.alive(), pk=pk, kind=TradingArea.Kind.FARMING)
    farms = list(Farm.objects.alive().filter(scheme=scheme).select_related("owner", "property").order_by("farm_number"))
    owed, paid = _farm_levy(farms)
    rows = [{"farm": f, "owed": owed.get(f.property_id) or Decimal(0), "paid": paid.get(f.property_id) or Decimal(0)} for f in farms]
    return render(request, "social/farm_scheme.html", {
        "title": scheme.name, "scheme": scheme, "rows": rows, "can_manage": request.user.has_cap("farms.manage"),
        "can_receipt": request.user.has_cap("receipt.create"),
        "total": {"plots": len(rows), "farmers": len({f.owner_id for f in farms}), "hectares": sum((f.hectares for f in farms), Decimal(0)),
                  "owed": sum((r["owed"] for r in rows), Decimal(0)), "paid": sum((r["paid"] for r in rows), Decimal(0))}})


@cap_required("farms.manage")
def farm_scheme_form(request, pk=None):
    from finance.models import TradingArea

    inst = get_object_or_404(TradingArea.objects.alive(), pk=pk, kind=TradingArea.Kind.FARMING) if pk else None
    form = forms.FarmSchemeForm(request.POST or None, instance=inst)
    if request.method == "POST" and form.is_valid():
        s = form.save(commit=False)
        s.kind = TradingArea.Kind.FARMING
        s.created_by = s.created_by or request.user
        s.save()
        return redirect("social:farm_scheme", pk=s.pk)
    return render(request, "generic/form.html", {"form": form, "title": f"Change {inst.name}" if inst else "New farm / farming scheme"})


class FarmList(GenericListView):
    model = Farm
    required_caps = ("farms.view", "farms.manage")
    title = "Farmers & plots"
    columns = [("Ref.", "reference"), ("Holding", "name"), ("Plot", "farm_number"), ("Farmer", "owner"), ("Ward", "ward"), ("Farm / scheme", "location"),
               ("Hectares", "hectares"), ("Type", "farm_type"), ("Activity", "activity"), ("Cattle", "cattle"), ("Status", "status")]
    search_fields = ["reference", "name", "farm_number", "owner__name", "location", "main_crops"]
    detail_url_name = "social:farm"
    create_url_name = "social:farm_new"
    create_caps = ("farms.manage",)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        agg = Farm.objects.alive().aggregate(n=Count("id"), ha=Sum("hectares"), cattle=Sum("cattle"))
        ctx["subtitle"] = f"{agg['n'] or 0} plots · {agg['ha'] or 0:,.1f} ha · {agg['cattle'] or 0:,} cattle"
        return ctx


class FarmNew(GenericCreateView):
    model = Farm
    form_class = forms.FarmForm
    required_caps = ("farms.manage",)
    title = "Register a farmer's plot"

    def get_initial(self):
        return {"scheme": self.request.GET.get("scheme")} if self.request.GET.get("scheme") else {}
    detail_url_name = "social:farm"


class FarmDetail(ActionDetail):
    model = Farm
    required_caps = ("farms.view", "farms.manage")
    edit_url_name = "social:farm_edit"
    edit_caps = ("farms.manage",)
    fields = [("Farm / scheme", "scheme"), ("Holding", "name"), ("Plot number", "farm_number"), ("Farmer", "owner"), ("Ward", "ward"), ("Location", "location"),
              ("Hectares", "hectares"), ("Type", "farm_type"), ("Activity", "activity"), ("Main crops", "main_crops"), ("Cattle", "cattle"),
              ("Goats / sheep", "goats_sheep"), ("Irrigated (ha)", "irrigated_hectares"), ("Water source", "water_source"), ("GPS", "gps"),
              ("Notes", "notes")]

    def sections(self, obj):
        bills = obj.property.bills.alive().order_by("-created_at")[:10] if obj.property_id else []
        out = [{"title": "Farm levy bills", "rows": [(f"{b.number} – USD {b.amount}", f"{b.description} · {b.get_status_display()}") for b in bills]}]
        if obj.property_id:
            from django.urls import reverse

            out.insert(0, {"title": "Property code", "rows": [
                (obj.property.link_code_display, "Print the code letter or issue a new code on the stand page"),
            ], "link": reverse("finance:stand", args=[obj.property_id])})
        return out


class FarmEdit(GenericUpdateView):
    model = Farm
    form_class = forms.FarmForm
    required_caps = ("farms.manage",)
    detail_url_name = "social:farm"


# --------------------------------------------------------------- water points
class WaterList(GenericListView):
    model = WaterPoint
    required_caps = ("water.view", "water.manage")
    title = "Water points – boreholes, wells & piped schemes (WASH)"
    columns = [("Ref.", "reference"), ("Name", "name"), ("Type", "point_type"), ("Ward", "ward"), ("Village", "village"),
               ("Households", "households_served"), ("Last serviced", "last_serviced"), ("Status", "status")]
    search_fields = ["reference", "name", "village", "committee_contact"]
    detail_url_name = "social:water"
    create_url_name = "social:water_new"
    create_caps = ("water.manage",)


class WaterNew(GenericCreateView):
    model = WaterPoint
    form_class = forms.WaterPointForm
    required_caps = ("water.manage",)
    title = "Add a water point"
    detail_url_name = "social:water"


class WaterDetail(ActionDetail):
    model = WaterPoint
    required_caps = ("water.view", "water.manage")
    edit_url_name = "social:water_edit"
    edit_caps = ("water.manage",)
    fields = [("Name", "name"), ("Type", "point_type"), ("Ward", "ward"), ("Village", "village"), ("Households served", "households_served"),
              ("Last serviced", "last_serviced"), ("Water test passed", "water_quality_ok"), ("Committee contact", "committee_contact"),
              ("GPS", "gps"), ("Notes / repairs", "notes")]


class WaterEdit(GenericUpdateView):
    model = WaterPoint
    form_class = forms.WaterPointForm
    required_caps = ("water.manage",)
    detail_url_name = "social:water"


# ------------------------------------------------- printable permit, public verification, monitors' register
PRINTABLE = (ResourcePermit.Status.ACTIVE, ResourcePermit.Status.COLLECTED, ResourcePermit.Status.EXPIRED, ResourcePermit.Status.SUSPENDED)


@cap_required("permits.view", "permits.manage", "permits.monitor")
def permit_print(request, pk):
    permit = get_object_or_404(ResourcePermit.objects.alive(), pk=pk)
    return render(request, "social/permit_a4.html", services.permit_context(permit, request))


def permit_public(request, token):
    """The holder's permit as a printable A4 page – opened from the client app through a short-lived signed link."""
    from django.core import signing
    from django.http import Http404

    try:
        pk = signing.loads(token, salt=services.PERMIT_LINK_SALT, max_age=60 * 60)
    except signing.BadSignature:
        raise Http404("This link has expired. Open the permit again in the app.")
    permit = get_object_or_404(ResourcePermit.objects.alive(), pk=pk, status__in=PRINTABLE)
    return render(request, "social/permit_a4.html", services.permit_context(permit, request))


def permit_verify(request):
    """Public check that a permit is genuine and current (number only; no personal details)."""
    number = "".join(request.GET.get("number", "").split())[:40]
    permit = ResourcePermit.objects.alive().filter(reference__iexact=number, status__in=PRINTABLE).first() if number else None
    return render(request, "social/permit_verify.html", {"title": "Permit verification", "number": number, "p": permit,
                                                         "status_word": services.permit_status_word(permit) if permit else ""})


@cap_required("permits.monitor", "permits.manage")
def permit_checks(request):
    """Natural resources monitors: verify a permit number, check vehicles in and out and tick loads collected."""
    from django.contrib import messages
    from django.core.exceptions import PermissionDenied, ValidationError

    from .models import Extraction

    number = (request.POST.get("number") or request.GET.get("number") or "").strip()
    permit, problem = None, ""
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "check_in":
                permit = services.find_permit(number)
                v = services.check_in(request.user, permit, vehicle_reg=request.POST.get("vehicle_reg", ""), notes=request.POST.get("notes", ""))
                messages.success(request, f"Checked in on permit {permit.reference}{' – ' + v.vehicle_reg if v.vehicle_reg else ''}.")
            elif action == "check_out":
                visit = get_object_or_404(Extraction.objects.alive(), pk=request.POST.get("visit"))
                collected = request.POST.get("collected") == "on"
                v = services.check_out(request.user, visit, quantity=request.POST.get("quantity") or None, collected=collected,
                                       destination=request.POST.get("destination", ""), notes=request.POST.get("notes", ""))
                number = v.permit.reference
                messages.success(request, f"Checked out – {'collected ' + format(v.quantity, 'g') + ' ' + v.permit.get_unit_display() if v.collected else 'nothing collected'}.")
        except (ValidationError, PermissionDenied) as exc:
            messages.error(request, " ".join(getattr(exc, "messages", [str(exc)])))
        return redirect(f"{request.path}?number={number}" if number else request.path)
    if number:
        try:
            permit = services.find_permit(number)
            problem = services.permit_problem(permit)
        except ValidationError as exc:
            problem = exc.messages[0]
    open_visits = Extraction.objects.alive().filter(checked_out_at__isnull=True).select_related("permit", "permit__holder").order_by("checked_in_at")
    return render(request, "social/permit_checks.html", {
        "title": "Permit check-in / check-out", "number": number, "permit": permit, "problem": problem,
        "open_visits": open_visits, "register": services.register_today()[:200],
    })
