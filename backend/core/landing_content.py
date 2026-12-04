"""Public information shown on the residents' website landing page (mirrors the council's own website)."""
from django.conf import settings
from django.utils.safestring import mark_safe

IMAGE_DIR = "img/landing"
IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".webp")


def landing_images():
    """Photos in static/img/landing: hero-*.jpg rotate behind the banner, band.jpg sits behind Online services."""
    folder = settings.BASE_DIR / "static" / IMAGE_DIR
    files = sorted(f.name for f in folder.iterdir() if f.suffix.lower() in IMAGE_TYPES) if folder.is_dir() else []
    hero = [f"{IMAGE_DIR}/{f}" for f in files if f.lower().startswith("hero")]
    band = next((f"{IMAGE_DIR}/{f}" for f in files if f.lower().startswith("band")), None)
    return {"hero_images": hero, "band_image": band or (hero[1] if len(hero) > 1 else (hero[0] if hero else None))}

# Line icons (24×24, stroke) – crisp on every phone, unlike emoji
ICONS = {
    "pay": '<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M2 10h20M6 15h4"/>',
    "home": '<path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
    "doc": '<path d="M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8z"/><path d="M14 3v5h5M9 13h6M9 17h6"/>',
    "plan": '<path d="M3 21h18M5 21V8l7-5 7 5v13"/><path d="M9 21v-6h6v6"/>',
    "permit": '<path d="M3 17h2l2-6h10l2 6h2"/><circle cx="7.5" cy="17.5" r="2"/><circle cx="16.5" cy="17.5" r="2"/><path d="M8 11l1-4h6l1 4"/>',
    "check": '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M8.5 12l2.5 2.5 4.5-5"/>',
    "fault": '<path d="M12 3l10 18H2z"/><path d="M12 10v5M12 18v.5"/>',
    "talk": '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 21l1.9-5.4A8 8 0 1 1 21 12z"/>',
    "stand": '<path d="M12 21s-7-6.2-7-11.5A7 7 0 0 1 19 9.5C19 14.8 12 21 12 21z"/><circle cx="12" cy="9.5" r="2.5"/>',
}

QUICK_LINKS = [
    ("pay", "Pay bills", "Rates, levies, leases and licences", "portal:bills"),
    ("permit", "Apply for a permit", "Sand, gravel, firewood and more", "portal:permits"),
    ("check", "Verify a document", "Permits, licences, letters, receipts", "verify"),
    ("fault", "Report a problem", "Water, roads, refuse, lights", "portal:requests"),
]

SERVICES = [
    ("home", "My properties", "Balances and statements for every stand or farm you hold."),
    ("doc", "Statements and receipts", "Every bill and payment, with printable receipts."),
    ("stand", "Stand applications", "Apply for a residential, commercial or institutional stand."),
    ("plan", "Building plans", "Submit plans for appraisal and follow their progress."),
    ("doc", "Proof of residence", "Request a letter that can be verified online."),
    ("talk", "Feedback", "Complaints, compliments and suggestions to the council."),
]

DEPARTMENTS = [
    ("Administration and Human Resources", "Council and committee secretariat, records, human resources, ward coordination and public relations."),
    ("Finance", "Billing of rates, levies and licences, revenue collection, budgets, procurement and financial reporting."),
    ("Social Services", "Health centres, schools, community halls, cemeteries, natural resources and environmental management."),
    ("Technical Services", ("Plan appraisal, building inspections, stand creation, boundary disputes, roads, bridges, stormwater drainage "
                           "and refuse collection.")),
    ("Audit", "Internal audit, risk management and compliance with council policies and the law."),
    ("Legal Services", "By-laws, contracts, leases, enforcement and the council's legal matters."),
]

FAQS = [
    ("What are the council's office hours?", "Monday to Friday, 08:00 to 17:00. The offices are closed on weekends and public holidays."),
    ("How can I pay my rates, levies or licence fees?", "Online through your account by EcoCash, OneMoney, InnBucks or card, "
                                                        "or at any council office by cash, swipe, ZIPIT or bank transfer."),
    ("Where do I find my property code?", "The 12-digit property code is printed on your bill and statement. The council office can also provide it."),
    ("How do I apply for a building permit?", "Submit your building plans online under Building plans or at the council offices. "
                                              "Technical Services appraises the plans and inspects the building at each stage."),
    ("How do I obtain a business licence?", "Apply at the council offices with your ID or company documents, premises details and, for food "
                                            "premises, a health certificate. Licence bills then appear in your account."),
    ("How do I check that a document is genuine?", "Open Verify a document, choose the document type and enter the number printed on it."),
]


def icon(name):
    return mark_safe(f'<svg viewBox="0 0 24 24" width="26" height="26" fill="none" stroke="currentColor" stroke-width="1.8" '
                     f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{ICONS[name]}</svg>')


def context():
    return {"quick_links": [(icon(i), t, d, u) for i, t, d, u in QUICK_LINKS], "services": [(icon(i), t, d) for i, t, d in SERVICES],
            "departments": DEPARTMENTS, "faqs": FAQS, **landing_images()}
