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

ABOUT = [
    "Chipinge Rural District Council is the local authority for Chipinge District in Manicaland Province. The district had a "
    "population of 326 476 at the 2012 national census and is home mainly to the Ndau people.",
    "Before independence in 1980 the district was run by two local authorities: a Rural Council for the commercial farming areas and "
    "Chief's and District Councils for the communal lands. Under the Rural District Councils Act the two were merged into one "
    "council in the mid-1990s. Chipinge town was once administered by a Town Board under the council.",
    "The council is led by elected ward councillors who sit in full council and its committees, and is run day to day by the Chief "
    "Executive Officer and the heads of department.",
]

LEADERSHIP = [
    ("Ald. Godfrey Makuyana", "Council Chairperson", "Ward 4"),
    ("Cllr. Edmore Masiya", "Vice Chairperson", "Ward 28"),
    ("Mr. Blessing Mamvosha", "Chief Executive Officer", "Secretariat"),
    ("Mr. Rekai E. Murire", "Treasurer", "Finance"),
    ("Mr. Takesure Maduveko", "Administration & HR Officer", "Administration & HR"),
    ("Eng. Henry Dhliwayo", "District Engineer", "Technical Services"),
    ("Mr. Microt Mudodo", "Social Services Officer", "Social Services"),
    ("Mr. Jimmy Kumbula", "Internal Auditor", "Internal Audit"),
]

# department, head, what it does, committee (chair, members, meets)
DEPARTMENTS = [
    ("Finance", "Treasurer – Mr. Rekai E. Murire",
     ["Debtors and creditors", "Billing and revenue collection", "Central accounting, budgets and financial reporting"],
     "Finance Committee – chaired by Cllr. Piason Sithole; 7 councillors; meets monthly"),
    ("Administration & Human Resources", "Administration & HR Officer – Mr. Takesure Maduveko",
     ["Human resources management", "Information and records management", "Procurement", "General administration"],
     "Administration & HR Committee – chaired by Ald. Phibeon Machuwaire; 8 councillors"),
    ("Technical Services", "District Engineer – Eng. Henry Dhliwayo",
     ["Roads, bridges and stormwater drainage", "Fleet and equipment", "Planning, building inspections and development control",
      "New stands, boundary disputes and leases", "Refuse collection"],
     "Technical Services Committee – chaired by Cllr. Willard Munoko; 7 councillors; meets quarterly"),
    ("Social Services", "Social Services Officer – Mr. Microt Mudodo",
     ["Health centres and outreach programmes", "Schools, pre-schools and libraries", "Housing, community halls and parks",
      "Cemeteries and rural water supply", "Coordination with development partners"],
     "Social Services Committee – chaired by Cllr. Chineni Mapungwana; 8 councillors"),
    ("Internal Audit", "Internal Auditor – Mr. Jimmy Kumbula",
     ["Risk management and internal controls", "Governance reviews", "Support to external audits"],
     "Audit Committee – chaired by Cllr. Hilda Mafaone; 7 councillors"),
]

HELP = [
    ("General inquiries", [
        ("When are the council offices open?", "Monday to Friday, 08:00 to 17:00. The offices are closed on weekends and public holidays."),
        ("Where are the council offices?", "The head office is at 858 E.D. Mnangagwa Street (Stand 858), Chipinge. There is a sub-office at Checheche Growth Point."),
        ("How can I pay council bills?", "By EcoCash, swipe, cash, ZIPIT, bank transfer or Paynow at the council offices, or online after logging in."),
    ]),
    ("Licences and permits", [
        ("How do I apply for a building permit or business licence?", "Apply at the council office with all the required documents. "
                                                                       "Plans are appraised by Technical Services."),
        ("What do I need to run a food stall?", "A food vendor permit, compliance with health and safety standards and payment of the "
                                                "applicable fees."),
        ("Can I run a business from home?", "Yes, if the premises comply with zoning rules and the business is registered."),
    ]),
    ("Residential stands", [
        ("How do I apply for a stand?", "Apply online or in person at the council office with proof of identity and residence. "
                                        "Stands are allocated after council review and may be placed on a waiting list."),
        ("How much does a stand cost?", "Prices depend on the location and size of the stand. Ask at the council office for current "
                                        "prices and payment plans."),
        ("Where are stands available?", "Residential stands are currently available at Maunganidze Growth Point."),
        ("What rules apply when building?", "Buildings must follow the zoning and setback rules. The planning section explains them "
                                            "before you build."),
    ]),
    ("Public health and public works", [
        ("How do I report a public health concern?", "Contact the public health section by phone or email, or report it at the council offices."),
        ("How do I report a broken streetlight, road or water leak?", "Call or email the council's technical services, or report it at "
                                                                      "the nearest council office."),
    ]),
]

def initials(name):
    words = [w for w in name.replace(".", " ").split() if w[:1].isupper() and w.lower() not in ("mr", "mrs", "ms", "eng", "cllr", "ald", "dr")]
    return (words[0][0] + words[-1][0]) if len(words) > 1 else name[:2].upper()


def context():
    return {"about": ABOUT, "leaders": [(n, r, w, initials(n)) for n, r, w in LEADERSHIP], "departments": DEPARTMENTS, "help": HELP,
            **landing_images()}
