"""Public verification of council documents: permits, licences, letters and receipts (one page, four document types)."""
from django.shortcuts import render
from django.utils import timezone

KINDS = [
    ("permit", "Permit", "Permit number"),
    ("licence", "Licence", "Licence number"),
    ("letter", "Letter / certificate", "Letter number"),
    ("receipt", "Receipt", "Receipt number"),
]


def _qty(x):
    return f"{x:,.2f}".rstrip("0").rstrip(".")


def _date(d):
    return d.strftime("%d %B %Y") if d else "—"


def _permit(number):
    from social.models import ResourcePermit
    from social.services import permit_status_word
    from social.views import PRINTABLE

    p = ResourcePermit.objects.alive().filter(reference__iexact="".join(number.split()), status__in=PRINTABLE).select_related("holder").first()
    if not p:
        return None
    word = permit_status_word(p)
    vehicle = " · ".join(x for x in (p.vehicle_reg, p.get_vehicle_type_display() if p.vehicle_type else "") if x) or "—"
    rows = [("Permit", p.get_permit_type_display()), ("Holder", p.holder.name), ("Vehicle", vehicle)]
    if p.driver_name:
        rows.append(("Driver", p.driver_name))
    rows += [("Collection site", p.location + (f", ward {p.ward}" if p.ward else "")),
             ("Quantity", f"{_qty(p.quantity_allowed)} {p.get_unit_display()} ({_qty(p.quantity_left)} left)"),
             ("Collection date", _date(p.collection_date or p.valid_from)),
             ("Valid", f"{_date(p.valid_from)} – {_date(p.valid_to)}")]
    return {"number": p.reference, "title": f"{p.get_permit_type_display()} permit", "valid": word == "VALID", "status": word, "rows": rows}


def _licence(number):
    from finance.models import Licence

    lic = Licence.objects.alive().filter(number__iexact=number, status__in=[Licence.Status.ISSUED, Licence.Status.EXPIRED]).first()
    if not lic:
        return None
    valid = lic.status == Licence.Status.ISSUED and lic.expiry_date and lic.expiry_date >= timezone.localdate()
    return {"number": lic.number, "title": lic.get_licence_type_display(), "valid": bool(valid), "status": "VALID" if valid else "EXPIRED",
            "rows": [("Licence", lic.get_licence_type_display()), ("Trading name", lic.business_name), ("Premises", lic.premises or "—"),
                     ("Valid", f"{_date(lic.issue_date)} – {_date(lic.expiry_date)}")]}


def _stand_letter(number):
    from departments.models import StandApplication

    st = StandApplication.objects.alive().filter(letter_number__iexact="".join(number.split())).select_related("area").first()
    if not st:
        return None
    valid = st.status in ("APPROVED", "ALLOCATED")
    status = {"ALLOCATED": "VALID – STAND ISSUED", "APPROVED": "VALID"}.get(st.status, "CANCELLED")
    return {"number": st.letter_number, "title": "Stand approval letter", "valid": valid, "status": "VALID" if valid else "CANCELLED",
            "rows": [("Document", "Stand approval letter"), ("Name", st.applicant_name), ("Stand", f"{st.allocated_stand}, {st.area or st.preferred_location}"),
                     ("Issued", _date(st.approved_at)), ("Status", status.title())]}


def _letter(number):
    from finance import services

    if number.strip().upper().startswith("SAL"):
        return _stand_letter(number)
    c, valid = services.verify_letter(number)
    if not c:
        return None
    kind = services.LETTER_TITLES[c.kind][0]
    rows = [("Document", kind), ("Name", c.subject_name or c.applicant_name), ("Issued", _date(c.decided_at or c.created_at))]
    if c.valid_until:
        rows.append(("Valid until", _date(c.valid_until)))
    return {"number": c.number, "title": kind, "valid": valid, "status": "VALID" if valid else "EXPIRED", "rows": rows}


def _receipt(number):
    from finance.models import Receipt

    r = Receipt.objects.alive().filter(number__iexact=number).select_related("revenue_head").first()
    if not r:
        return None
    valid = r.status == Receipt.Status.VALID
    return {"number": r.number, "title": "Official receipt", "valid": valid, "status": "VALID" if valid else "CANCELLED",
            "rows": [("Received from", r.payer_name), ("Amount", f"{r.currency} {r.amount:,.2f}"), ("For", r.revenue_head.name),
                     ("Method", r.get_method_display()), ("Date", _date(timezone.localtime(r.created_at)))]}


CHECKS = {"permit": _permit, "licence": _licence, "letter": _letter, "receipt": _receipt}


def verify(request, kind=None):
    kind = kind or request.GET.get("type", "permit")
    if kind not in CHECKS:
        kind = "permit"
    number = request.GET.get("number", "").strip()[:40]
    result = CHECKS[kind](number) if number else None
    label = dict((k, n) for k, n, _ in KINDS)[kind]
    return render(request, "core/verify.html", {"title": "Verify a document", "kinds": KINDS, "kind": kind, "kind_label": label,
                                                "placeholder": dict((k, p) for k, _, p in KINDS)[kind], "number": number, "result": result})


def permit_verify(request):
    return verify(request, "permit")


def licence_verify(request):
    return verify(request, "licence")


def letter_verify(request):
    return verify(request, "letter")


def receipt_verify(request):
    return verify(request, "receipt")
