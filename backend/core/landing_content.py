"""Public information shown on the residents' website landing page (mirrors the council's own website)."""
from django.conf import settings

IMAGE_DIR = "img/landing"
IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".webp")


def landing_images():
    """Photos in static/img/landing: hero-*.jpg rotate behind the banner, band.jpg sits behind Online services."""
    folder = settings.BASE_DIR / "static" / IMAGE_DIR
    files = sorted(f.name for f in folder.iterdir() if f.suffix.lower() in IMAGE_TYPES) if folder.is_dir() else []
    hero = [f"{IMAGE_DIR}/{f}" for f in files if f.lower().startswith("hero")]
    band = next((f"{IMAGE_DIR}/{f}" for f in files if f.lower().startswith("band")), None)
    return {"hero_images": hero, "band_image": band or (hero[1] if len(hero) > 1 else (hero[0] if hero else None))}

SERVICES = [
    ("💳", "Pay bills", "Rates, levies, lease rentals and licence fees by EcoCash, OneMoney, InnBucks or card."),
    ("🏠", "My properties", "Link your stand or farm with its property code and see its balance and statements."),
    ("🧾", "Statements and receipts", "Every bill and payment on your account, with printable receipts."),
    ("📐", "Building plans", "Submit building plans for appraisal and follow their progress."),
    ("📍", "Stand applications", "Apply for a residential, commercial or institutional stand."),
    ("⛏️", "Natural resources permits", "Sand, gravel, clay, firewood, thatch and timber permits, issued once paid."),
    ("🪪", "Licences and fines", "Your business licences, expiry dates and any fines."),
    ("📄", "Proof of residence", "Request a proof of residence letter that can be verified online."),
    ("🛠️", "Report a problem", "Water, roads, refuse, street lights and other service faults."),
    ("💬", "Feedback", "Complaints, compliments and suggestions to the council."),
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

REQUIREMENTS = [
    ("Building plan approval", ["Building plans drawn to scale (site plan, floor plan, elevations and sections)",
                                "Proof of ownership or lease of the stand", "National ID of the owner",
                                "Plan appraisal fee"]),
    ("Business licence", ["National ID or company registration documents", "Address and description of the premises",
                          "Health certificate for food premises", "Zoning compliance for home-based businesses",
                          "Licence fee according to the tariff"]),
    ("Food vendor permit", ["National ID", "Medical (food handler's) certificate", "Approved trading site",
                            "Compliance with health and safety standards", "Permit fee"]),
    ("Natural resources permit", ["Resource, site and quantity", "Collection date, vehicle registration and driver",
                                  "EMA / Mines / Forestry Commission approval where required", "Permit fee, paid before collection"]),
]

PAYMENT_METHODS = ["Online through your account (EcoCash, OneMoney, InnBucks, card)", "EcoCash and OneMoney", "Card / swipe at council offices",
                   "Cash at council offices", "ZIPIT and bank transfer", "Paynow"]

FAQS = [
    ("What are the council's office hours?", "Monday to Friday, 08:00 to 17:00. The offices are closed on weekends and public holidays."),
    ("Where are the council offices?", "The head office is at 858 E.D. Mnangagwa Street, Chipinge. There is a sub-office at Checheche Growth Point."),
    ("How do I create an online account?", ("Select Create an account, enter your name, mobile number and a password. "
                                           "You can then link your property using the 12-digit property code on your bill.")),
    ("Where do I find my property code?", "The property code is printed on your bill and statement. The council office can also provide it."),
    ("How can I pay my rates, levies or licence fees?", ("Online through your account, by EcoCash, OneMoney, InnBucks, card, ZIPIT, "
                                                        "bank transfer or Paynow, or at any council office.")),
    ("How do I apply for a building permit?", ("Submit your building plans online under Building plans or at the council offices. "
                                              "Technical Services appraises the plans and inspects the building at each stage.")),
    ("How do I obtain a business licence?", ("Apply at the council offices with the required documents. Once issued, the licence and its "
                                            "renewal bills appear in your account.")),
    ("How do I apply for a residential stand?", "Apply online under Stand applications. You are notified when a stand is allocated."),
    ("What do I need to set up a food stall?", ("A food vendor permit, a food handler's medical certificate, compliance with health and "
                                               "safety standards and payment of the applicable fees.")),
    ("How do I report a burst pipe, pothole or uncollected refuse?", "Log in and select Report a problem, or contact the nearest council office."),
    ("How do I get proof of residence?", "Request it online under Letters & certificates. Each letter carries a number that can be verified on this website."),
    ("How do I check that a permit, licence or letter is genuine?", "Enter its number under Verify a council document on this page."),
]
