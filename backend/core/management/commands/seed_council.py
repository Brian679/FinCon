"""Load the Client Charter standards and finance master data.

    python manage.py seed_council                 # reference data only
    python manage.py seed_council --admin-password <pwd>   # also create the ICT administrator
    python manage.py seed_council --demo          # demo staff for every role + sample data (NOT for production)
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts import roles
from core import audit
from core.models import ServiceStandard
from finance.models import BankAccount, BudgetLine, ClientAccount, ExchangeRate, Property, RevenueHead, Supplier

STANDARDS = [
    # code, service, text, value, unit, digital
    ("attend-visitors", "Attend to visitors", "Within 5 minutes", 5, "MIN", False),
    ("answer-calls", "Answer telephone calls", "Within 3 rings", 3, "RINGS", False),
    ("acknowledge-emails", "Acknowledge emails", "Within 24 hours", 24, "HRS", False),
    ("respond-to-emails", "Respond to emails", "Within 3 working days", 3, "WDAYS", False),
    ("respond-to-correspondence", "Respond to correspondence", "Within 7 working days", 7, "WDAYS", False),
    ("issue-receipts", "Issue receipts", "Immediately", 0, "NOW", False),
    ("acknowledge-complaints", "Acknowledge complaints", "Within 48 hours", 48, "HRS", False),
    ("attend-water-faults", "Attend major water faults", "Within 24 hours", 24, "HRS", False),
    ("process-applications", "Process applications", "Within 30 working days", 30, "WDAYS", False),
    ("feedback-on-enquiries", "Provide feedback on enquiries", "Within 14 working days", 14, "WDAYS", False),
    ("digital-email-ack", "Email acknowledgement", "24 Hours", 24, "HRS", True),
    ("digital-email-response", "Email response", "3 Working Days", 3, "WDAYS", True),
    ("digital-social-media", "Social media response", "48 Hours", 48, "HRS", True),
    ("digital-payment-confirmation", "Payment confirmation", "Immediate", 0, "NOW", True),
    ("digital-confidentiality", "Data confidentiality", "At all times", 0, "ALWAYS", True),
    ("digital-availability", "Digital service availability", "24/7 (subject to maintenance)", 0, "ALWAYS", True),
]

BUDGET = [
    # vote, description, dept, kind, amount
    ("I-100", "Property & land rates", "FINANCE", "INCOME", 450000),
    ("I-110", "Development & unit tax levies", "FINANCE", "INCOME", 180000),
    ("I-120", "Shop & business licences", "FINANCE", "INCOME", 95000),
    ("I-130", "Rentals, fees & charges", "FINANCE", "INCOME", 60000),
    ("I-140", "Water & sanitation charges", "SOCIAL", "INCOME", 40000),
    ("I-150", "Stand sales", "SOCIAL", "INCOME", 120000),
    ("E-200", "Salaries & wages", "ADMIN", "EXPENDITURE", 520000),
    ("E-210", "Administration general expenses", "ADMIN", "EXPENDITURE", 60000),
    ("E-220", "ICT services", "ADMIN", "EXPENDITURE", 25000),
    ("E-300", "Finance operations & bank charges", "FINANCE", "EXPENDITURE", 30000),
    ("E-400", "Internal audit", "AUDIT", "EXPENDITURE", 8000),
    ("E-500", "Social services & public health", "SOCIAL", "EXPENDITURE", 45000),
    ("E-510", "Water, sanitation & hygiene", "SOCIAL", "EXPENDITURE", 70000),
    ("E-520", "Natural resources & environment", "SOCIAL", "EXPENDITURE", 20000),
    ("E-530", "Public safety & disaster risk", "SOCIAL", "EXPENDITURE", 15000),
    ("E-600", "Roads maintenance", "TECH", "EXPENDITURE", 140000),
    ("E-610", "Public lighting", "TECH", "EXPENDITURE", 25000),
    ("C-700", "Capital: roads construction", "TECH", "CAPITAL", 300000),
    ("C-710", "Capital: schools & clinics", "TECH", "CAPITAL", 200000),
    ("C-720", "Capital: boreholes", "SOCIAL", "CAPITAL", 60000),
]

# Offence schedule (standard fines, USD) – council may change these on the website
OFFENCES = [
    ("TRD-01", "Trading without a valid licence", "Trading By-laws s.4", 50),
    ("TRD-02", "Illegal vending / trading outside a designated site", "Trading By-laws s.9", 20),
    ("HLT-01", "Selling food without a health certificate", "Public Health By-laws", 40),
    ("HLT-02", "Illegal dumping of refuse", "Public Health By-laws", 30),
    ("BLD-01", "Building without approved plans", "Building By-laws s.12", 150),
    ("NR-01", "Illegal sand / gravel extraction", "Natural Resources By-laws", 200),
    ("NR-02", "Illegal gold panning / mining", "Natural Resources By-laws", 300),
    ("NR-03", "Illegal tree cutting / charcoal burning", "Natural Resources By-laws", 100),
    ("NR-04", "Starting a veld fire", "Natural Resources By-laws", 150),
    ("NR-05", "Over-extraction beyond permit", "Natural Resources By-laws", 150),
    ("WL-01", "Poaching / snaring", "CAMPFIRE By-laws", 500),
    ("LV-01", "Stray livestock in township", "Pound By-laws", 15),
    ("TRF-01", "Illegal parking / rank violation", "Traffic & Ranks By-laws", 10),
]

REVENUE_HEADS = [
    # code, name, category, amount, frequency, vote
    ("RATES", "Rates – commercial stands (half-yearly)", "RATES", 0, "HALF", "I-100"),
    ("RES-LEVY", "Residential stand levy (annual)", "LEVY", 60, "ANNUAL", "I-110"),
    ("DEV-LEVY", "Development levy", "LEVY", 5, "ANNUAL", "I-110"),
    ("UNIT-TAX", "Unit tax", "LEVY", 2, "ANNUAL", "I-110"),
    ("FARM-LEVY", "Farm levy (per hectare)", "LEVY", 5, "ANNUAL", "I-110"),
    ("LIC-SHOP", "Shop licence", "LICENCE", 60, "HALF", "I-120"),
    ("LIC-HAWKER", "Hawker / vendor licence", "LICENCE", 20, "HALF", "I-120"),
    ("LIC-BUSINESS", "General business licence", "LICENCE", 80, "HALF", "I-120"),
    ("LIC-LIQUOR", "Liquor licence recommendation", "LICENCE", 100, "HALF", "I-120"),
    ("LIC-HEALTH", "Health / food handler certificate", "LICENCE", 15, "HALF", "I-120"),
    ("LIC-TRANSPORT", "Public transport rank permit", "LICENCE", 30, "HALF", "I-120"),
    ("LIC-ADVERT", "Advertising / billboard permit", "LICENCE", 50, "HALF", "I-120"),
    ("MARKET", "Market stall fees", "FEES", 1, "ONCE", "I-130"),
    ("RENT", "Council property rentals", "RENT", 0, "MONTHLY", "I-130"),
    ("BUILD-PLAN", "Building plan approval fees", "FEES", 50, "ONCE", "I-130"),
    ("WATER", "Water & sanitation charges", "WATER", 0, "MONTHLY", "I-140"),
    ("STAND", "Stand purchase instalment", "LAND", 0, "ONCE", "I-150"),
    ("STAND-APP", "Stand application / waiting-list fee", "LAND", 20, "ONCE", "I-150"),
    ("CERT-RES", "Proof of residence letter (free)", "FEES", 0, "ONCE", "I-130"),
    ("CERT-CLR", "Rates clearance certificate", "FEES", 10, "ONCE", "I-130"),
    ("CERT-OWN", "Stand ownership confirmation letter", "FEES", 10, "ONCE", "I-130"),
    ("CESSION", "Cession (transfer) fee", "LAND", 50, "ONCE", "I-150"),
    ("BURIAL", "Burial order / cemetery fee", "FEES", 10, "ONCE", "I-130"),
    ("POUND", "Pound fees (impounded livestock)", "FINES", 5, "ONCE", "I-130"),
    ("LIVESTOCK", "Livestock movement levy", "LEVY", 2, "ONCE", "I-130"),
    ("FINES", "By-law fines & penalties", "FINES", 0, "ONCE", "I-130"),
    ("PENALTY", "Late payment penalties", "FINES", 0, "ONCE", "I-130"),
    ("TROPHY", "CAMPFIRE trophy fees", "FEES", 0, "ONCE", "I-130"),
    ("NAT-RES", "Natural resources permits & royalties", "FEES", 0, "ONCE", "I-130"),
    ("SUNDRY", "Sundry income", "OTHER", 0, "ONCE", "I-130"),
]

DEMO_INTERN_DEPARTMENT = {"intern": "TECH", "social.intern": "SOCIAL", "admin.intern": "ADMIN"}   # interns are placed in a department when their account is made

DEMO_STAFF = [
    # username, first, last, role
    ("ceo", "Tendai", "Mutasa", "CEO"),
    ("ceo.pa", "Vimbai", "Chidziva", "EXEC_ASSISTANT"),
    ("ict.admin", "Farai", "Moyo", "SYSADMIN"),
    ("treasurer", "Rudo", "Sithole", "TREASURER"),
    ("accountant", "Tatenda", "Ncube", "ACCOUNTANT"),
    ("cashier", "Chipo", "Dube", "REVENUE_CLERK"),
    ("collector", "Kudzai", "Chirwa", "REVENUE_CLERK"),
    ("exp.clerk", "Simba", "Gumbo", "EXPENDITURE_CLERK"),
    ("admin.officer", "Nyasha", "Chikore", "ADMIN_OFFICER"),
    ("hr.officer", "Ruvimbo", "Mhlanga", "HR_OFFICER"),
    ("procurement", "Kuda", "Mapfumo", "PROCUREMENT_OFFICER"),
    ("registry", "Blessing", "Zhou", "RECORDS_CLERK"),
    ("reception", "Rumbidzai", "Makoni", "RECEPTIONIST"),
    ("liaison", "Chiedza", "Mutero", "LIAISON_OFFICER"),
    ("land.officer", "Tawanda", "Gwenzi", "LAND_OFFICER"),
    ("data.officer", "Panashe", "Nyoni", "DATA_OFFICER"),
    ("intern", "Tafadzwa", "Mhere", "INTERN"),
    ("social.intern", "Nokuthula", "Dube", "INTERN"),
    ("admin.intern", "Tatenda", "Chari", "INTERN"),
    ("growthpoint", "Itai", "Chimedza", "GROWTH_POINT_MANAGER"),
    ("chief.auditor", "Patience", "Mazarura", "CHIEF_AUDITOR"),
    ("auditor", "Tinashe", "Chari", "AUDITOR"),
    ("social.director", "Memory", "Sibanda", "SOCIAL_HEAD"),
    ("social.officer", "Tapiwa", "Marufu", "SOCIAL_OFFICER"),
    ("eho", "Gift", "Matanda", "HEALTH_OFFICER"),
    ("natres.officer", "Tonderai", "Mhike", "NATURAL_RESOURCES_OFFICER"),
    ("sand.monitor", "Farai", "Sithole", "NR_MONITOR"),
    ("engineer", "Takudzwa", "Nyathi", "ENGINEER"),
    ("tech.officer", "Prosper", "Mlambo", "TECHNICAL_OFFICER"),
    ("safety.officer", "Rutendo", "Mapuranga", "SAFETY_OFFICER"),
    ("building.inspector", "Lovemore", "Chigumba", "BUILDING_INSPECTOR"),
]


class Command(BaseCommand):
    help = "Seed Chipinge RDC reference data (charter standards, revenue heads, budget, banks)."

    def add_arguments(self, parser):
        parser.add_argument("--demo", action="store_true", help="Create demo users and sample data (password: Chipinge@2026)")
        parser.add_argument("--admin-username", default="ict.admin")
        parser.add_argument("--admin-password", default="")

    @transaction.atomic
    def handle(self, *args, **opts):
        User = get_user_model()
        system = User.objects.filter(is_superuser=True).first()
        token = audit.set_actor(system) if system else None
        year = timezone.localdate().year
        for code, service, text, value, unit, digital in STANDARDS:
            ServiceStandard.objects.update_or_create(code=code, defaults=dict(service=service, standard_text=text, value=value, unit=unit, is_digital=digital))
        votes = {}
        for vote, desc, dept, kind, amount in BUDGET:
            votes[vote], _ = BudgetLine.objects.get_or_create(financial_year=year, vote_code=vote,
                                                              defaults=dict(description=desc, department=dept, kind=kind, approved_amount=Decimal(amount)))
        for code, name, cat, amount, freq, vote in REVENUE_HEADS:
            RevenueHead.objects.get_or_create(code=code, defaults=dict(name=name, category=cat, default_amount=Decimal(amount), frequency=freq,
                                                                       budget_line=votes.get(vote), per_hectare=code == "FARM-LEVY"))
        from finance.models import Offence

        for code, name, by_law, fine in OFFENCES:
            Offence.objects.get_or_create(code=code, defaults=dict(name=name, by_law=by_law, default_fine=Decimal(fine)))
        if not BankAccount.objects.exists():
            BankAccount.objects.create(name="Main revenue account (USD)", bank="CBZ Bank Chipinge", account_number="0000000000001", currency="USD")
            BankAccount.objects.create(name="Main revenue account (ZWG)", bank="CBZ Bank Chipinge", account_number="0000000000002", currency="ZWG")
        if not ExchangeRate.objects.filter(currency="ZWG").exists():
            ExchangeRate.objects.create(currency="ZWG", rate=Decimal("26.80"))
        self.stdout.write(self.style.SUCCESS("Charter standards, revenue heads, budget votes and bank accounts loaded."))

        if opts["admin_password"]:
            u, created = User.objects.get_or_create(username=opts["admin_username"], defaults=dict(first_name="ICT", last_name="Administrator"))
            u.user_type, u.role, u.department = User.UserType.STAFF, "SYSADMIN", roles.role_department("SYSADMIN")
            u.is_superuser = u.is_staff = True
            u.set_password(opts["admin_password"])
            u.must_change_password = True
            u.save()
            self.stdout.write(self.style.SUCCESS(f"System administrator '{u.username}' {'created' if created else 'updated'}."))

        if opts["demo"]:
            self._demo(User)
        if token is not None:
            audit._actor.reset(token)

    def _demo(self, User):
        pwd = "Chipinge@2026"
        # demo: the main accounts carry the balance brought forward at the start of the financial year
        from datetime import date

        BankAccount.objects.filter(currency="USD").update(opening_balance=185000, opening_date=date(timezone.localdate().year, 1, 1))
        BankAccount.objects.filter(currency="ZWG").update(opening_balance=640000, opening_date=date(timezone.localdate().year, 1, 1))
        n = 1000
        for username, first, last, role in DEMO_STAFF:
            n += 1
            u, _ = User.objects.get_or_create(username=username, defaults=dict(first_name=first, last_name=last, employee_number=f"CRDC{n}",
                                                                               email=f"{username}@chipingerdc.gov.zw"))
            u.user_type, u.role, u.department = User.UserType.STAFF, role, roles.role_department(role) or DEMO_INTERN_DEPARTMENT.get(username, "")
            if role == "SYSADMIN":
                u.is_superuser = u.is_staff = True
            u.set_password(pwd)
            u.save()
        client, _ = User.objects.get_or_create(username="resident", defaults=dict(first_name="Johannes", last_name="Mhlanga", phone="0771234567",
                                                                                 national_id="63-123456A63", user_type=User.UserType.CLIENT, ward=1))
        client.set_password(pwd)
        client.save()
        if not ClientAccount.objects.exists():
            samples = [
                ("Johannes Mhlanga", "IND", "0771234567", "63-123456A63", 1, [("101", "Chipinge Township", "RES", 15)]),
                ("Checheche General Dealers (Pvt) Ltd", "BUS", "0712000111", "1234/2015", 22, [("B12", "Checheche Growth Point", "COM", 45)]),
                ("Mt Selinda Mission School", "INST", "0773000222", "", 6, [("M1", "Mount Selinda", "INST", 30)]),
                ("Tanganda Estates Farm 7", "FARM", "0774000333", "TE-77", 14, [("F7", "Tanganda", "AGR", 120)]),
                ("Grace Chiwara", "IND", "0715000444", "63-998877B63", 3, [("455", "Gaza Township", "RES", 12)]),
            ]
            for name, typ, phone, idn, ward, props in samples:
                acc = ClientAccount.objects.create(name=name, account_type=typ, phone=phone, id_number=idn, ward=ward)
                for stand, loc, use, rate in props:
                    Property.objects.create(account=acc, stand_number=stand, location=loc, ward=ward, land_use=use, monthly_rates=Decimal(rate),
                                            valuation=Decimal(rate) * 1000)
            ClientAccount.objects.filter(name="Johannes Mhlanga").first().portal_users.add(client)
        if not Supplier.objects.exists():
            Supplier.objects.create(name="Chipinge Stationers", category="Stationery", phone="0272000001", tax_number="BP200001")
            Supplier.objects.create(name="Eastern Highlands Construction", category="Construction", phone="0272000002", tax_number="BP200002")
            Supplier.objects.create(name="Manica Fuels", category="Fuel", phone="0272000003", tax_number="BP200003")
        self._demo_registers(User)
        # first month of rates
        from finance.services import run_property_billing

        today = timezone.localdate()
        run_property_billing(User.objects.get(username="treasurer"), today.year, 1 if today.month <= 6 else 2)
        self.stdout.write(self.style.SUCCESS(f"Demo data created. All demo users have password '{pwd}'. Client login: resident. "
                                             f"Contracted personnel demo access code: {self.DEMO_CONTRACT_CODE}"))


    def _demo_registers(self, User):
        """Shops by area, leases, assets and departmental registers for demonstrations."""
        from datetime import timedelta

        from departments.models import (Asset, AssetMaintenance, BuildingPlan, CommunityActivity, CouncilMeeting, ICTTicket, Incident,
                                        Policy, Resolution, Risk)
        from finance.models import Lease, TradingArea

        if TradingArea.objects.exists():
            return
        u = {x.username: x for x in User.objects.all()}
        today = timezone.localdate()
        checheche = TradingArea.objects.create(name="Checheche Growth Point", kind="GP", ward=22)
        selinda = TradingArea.objects.create(name="Mount Selinda Business Centre", kind="SC", ward=6)
        TradingArea.objects.create(name="Chipinge Township", kind="TS", ward=1)
        TradingArea.objects.create(name="Chiriga Market", kind="MKT", ward=14)
        Property.objects.filter(location="Checheche Growth Point").update(area=checheche, business_name="Checheche General Dealers")
        Property.objects.filter(location="Chipinge Township").update(area=TradingArea.objects.get(name="Chipinge Township"))
        Property.objects.filter(location="Mount Selinda").update(area=selinda, location="Mount Selinda Business Centre")
        shops = [("B13", "Tendai Bottle Store", "Tendai Sibanda", "0772111222"), ("B14", "Tafara Hardware", "Tafara Hardware (Pvt) Ltd", "0772000001"),
                 ("B15", "Mai Rufaro Butchery", "Rufaro Mutasa", "0713444555"), ("B16", "Checheche Pharmacy", "Checheche Pharmacy (Pvt) Ltd", "0774666777"),
                 ("B17", "Vacant council shop", "Chipinge RDC", "")]
        for stand, biz, owner, phone in shops:
            acc = ClientAccount.objects.create(name=owner, account_type="BUS" if "Pvt" in owner or stand == "B17" else "IND", phone=phone, ward=22)
            Property.objects.create(account=acc, area=checheche, location=checheche.name, stand_number=stand, business_name=biz if stand != "B17" else "",
                                    land_use="COM", monthly_rates=Decimal("40"), valuation=Decimal("30000"), ward=22, is_council_owned=stand in ("B15", "B17"))
        for stand, biz, owner, phone in [("S2", "Selinda Grocers", "Selinda Grocers", "0775888999"), ("S3", "Mission Tailors", "Ruth Gwenzi", "0773123123")]:
            acc = ClientAccount.objects.create(name=owner, account_type="BUS", phone=phone, ward=6)
            Property.objects.create(account=acc, area=selinda, location=selinda.name, stand_number=stand, business_name=biz, land_use="COM",
                                    monthly_rates=Decimal("30"), valuation=Decimal("20000"), ward=6)
        butchery = Property.objects.get(stand_number="B15")
        Lease.objects.create(lessee=butchery.account, premises=butchery, purpose="Butchery – council shop", monthly_rent=Decimal("120"),
                             deposit=Decimal("0"), start_date=today.replace(month=1, day=1), end_date=today.replace(month=12, day=31) + timedelta(days=730))
        # assets & infrastructure
        a1 = Asset.objects.create(name="Motor grader CAT 140K", category="PLANT", department="TECH", serial_number="CRDC-G01", location="Council yard",
                                  acquisition_date=today - timedelta(days=4 * 365), cost=Decimal("185000"), useful_life_years=15, custodian=u["engineer"])
        Asset.objects.create(name="Toyota Hilux GD6 (CEO)", category="VEHICLE", department="EXEC", serial_number="AFX 2231", acquisition_date=today - timedelta(days=700),
                             cost=Decimal("52000"), useful_life_years=8)
        b1 = Asset.objects.create(name="Borehole – Village 12", category="BOREHOLE", department="SOCIAL", location="Village 12", ward=22, cost=Decimal("6500"),
                                  acquisition_date=today - timedelta(days=3000), condition="BROKEN", status="REPAIR")
        Asset.objects.create(name="Borehole – Checheche clinic", category="BOREHOLE", department="SOCIAL", location="Checheche clinic", ward=22, cost=Decimal("7200"))
        Asset.objects.create(name="Public ablution block – Checheche bus terminus", category="ABLUTION", department="SOCIAL", location="Checheche", ward=22,
                             cost=Decimal("18000"), condition="FAIR")
        Asset.objects.create(name="High-mast light – Checheche market", category="LIGHT", department="TECH", location="Checheche market", ward=22,
                             cost=Decimal("9000"), condition="POOR")
        Asset.objects.create(name="Revenue hall computers (6)", category="ICT", department="FINANCE", location="Head office", cost=Decimal("4800"), useful_life_years=4,
                             acquisition_date=today - timedelta(days=500))
        AssetMaintenance.objects.create(asset=b1, work_done="Pump rods corroded – borehole not delivering water. Spares requested.", condition_after="BROKEN",
                                        performed_by="WASH team")
        AssetMaintenance.objects.create(asset=a1, work_done="250-hour service, blades replaced", cost=Decimal("1350"), performed_by="CAT dealer Mutare")
        # social services
        Incident.objects.create(incident_type="HWC", title="Elephants destroy maize fields", description="Herd of 6 elephants raided fields at night.",
                                ward=22, location="Village 12", households_affected=9, crops_hectares=Decimal("4.5"), status="RESPONDING",
                                reported_by=u["social.officer"], lead_officer=u["social.officer"], response="Parks (ZimParks) notified; scaring units deployed.")
        Incident.objects.create(incident_type="STORM", title="Storm damages Mt Selinda school roof", description="Strong winds blew off 2 classroom roofs.",
                                ward=6, location="Mt Selinda", households_affected=0, people_injured=1, reported_by=u["social.director"])
        CommunityActivity.objects.create(activity_type="HYGIENE", title="Handwashing campaign – Checheche market", department="SOCIAL", ward=22,
                                         venue="Checheche market", date=today - timedelta(days=3), participants=140, status="DONE", officer=u["eho"],
                                         report="Demonstrations at 3 points; 40 tippy-taps installed. Vendors asked for more water points.")
        CommunityActivity.objects.create(activity_type="CONSULT", title="Ward 22 budget consultation (WDC)", department="FINANCE", ward=22,
                                         venue="Checheche hall", date=today + timedelta(days=9), officer=u["accountant"])
        CommunityActivity.objects.create(activity_type="FIRE", title="Fireguard construction – Ward 14", department="SOCIAL", ward=14, date=today - timedelta(days=20),
                                         participants=55, status="VERIFIED", officer=u["social.officer"], verified_by=u["social.director"], report="12 km of fireguards cleared.")
        # technical: building plans
        BuildingPlan.objects.create(applicant_name="Tafara Hardware (Pvt) Ltd", phone="0772000001", stand_number="B14", location="Checheche Growth Point", ward=22,
                                    development_type="COM", description="Warehouse extension 12m x 20m", floor_area=Decimal("240"), fee=Decimal("50"),
                                    status="RECOMMEND", reviewed_by=u["tech.officer"], review_notes="Structural drawings compliant; setbacks OK.")
        BuildingPlan.objects.create(applicant_name="Grace Chiwara", phone="0715000444", stand_number="455", location="Gaza Township", ward=3,
                                    development_type="RES", description="4-roomed house", floor_area=Decimal("96"), fee=Decimal("50"))
        # audit: risks
        Risk.objects.create(department="FINANCE", title="Cash collected not banked daily", description="Cash held overnight at Checheche sub-office.",
                            category="FRAUD", likelihood=4, impact=4, existing_controls="Daily cash-up", mitigation="Weekly surprise cash counts; safe at sub-office",
                            owner=u["treasurer"], review_date=today + timedelta(days=60))
        Risk.objects.create(department="TECH", title="Plant breakdown delays road programme", description="Single grader for district.", category="OPS",
                            likelihood=3, impact=4, owner=u["engineer"], mitigation="Hire agreement with private contractor")
        Risk.objects.create(department="ADMIN", title="Server data loss", description="No off-site backups.", category="ICT", likelihood=2, impact=5,
                            owner=u["ict.admin"], mitigation="Nightly encrypted off-site backup", review_date=today - timedelta(days=2))
        # administration
        m = CouncilMeeting.objects.create(meeting_type="FULL", title="Ordinary full council meeting – November", date=timezone.now() - timedelta(days=12),
                                          agenda="1. Confirmation of minutes\n2. Finance report\n3. Roads programme\n4. Licence fees 2027", status="HELD",
                                          minutes="Council resolved as recorded below.")
        Resolution.objects.create(meeting=m, text="Treasurer to enforce shop licence renewals at all growth points by 31 January.", department="FINANCE",
                                  responsible=u["treasurer"], due_date=today + timedelta(days=60), status="IN_PROGRESS")
        Resolution.objects.create(meeting=m, text="Engineer to present a costed plan for Ward 7 road before the rainy season.", department="TECH",
                                  responsible=u["engineer"], due_date=today + timedelta(days=14))
        Resolution.objects.create(meeting=m, text="Repair Village 12 borehole within 30 days.", department="SOCIAL", responsible=u["social.director"],
                                  due_date=today + timedelta(days=30))
        CouncilMeeting.objects.create(meeting_type="FIN", title="Finance & General Purposes committee", date=timezone.now() + timedelta(days=6),
                                      agenda="Budget 2027 first draft; debtors report")
        ICTTicket.objects.create(raised_by=u["cashier"], department="FINANCE", category="PRINT", subject="Receipt printer not printing",
                                 description="Counter 2 thermal printer shows paper jam.", priority="HIGH")
        ICTTicket.objects.create(raised_by=u["engineer"], department="TECH", category="NET", subject="No internet at council yard", description="Since Monday.",
                                 status="IN_PROGRESS", assigned_to=u["ict.admin"])
        Policy.objects.create(title="Shop licensing by-law", kind="BYLAW", department="FINANCE", version="2.1", status="ADOPTED",
                              adopted_on=today - timedelta(days=400), review_date=today + timedelta(days=330),
                              summary="Licence categories, fees, inspections and penalties for trading without a licence.")
        Policy.objects.create(title="ICT acceptable use policy", department="ADMIN", version="1.0", status="CONSULT", review_date=today - timedelta(days=5))
        Policy.objects.create(title="Strategic plan 2026–2030", kind="STRATEGY", department="EXEC", version="1.0", status="ADOPTED", adopted_on=today - timedelta(days=200))
        self._demo_more_areas(u)
        self._demo_requests(u)
        self._demo_mail(u)
        self._demo_admin_hr(u)
        self._demo_contracts(u)
        self._demo_payroll(u)
        self._demo_farms_and_intern(u)
        self._demo_available_stands(u)
        self._demo_social(u)
        self._demo_charter_registers(u)
        self._demo_admin(u)
        self._demo_many_places(u)
        self._demo_sections_and_farms(u)
        self._demo_business_types()
        self._demo_ceo_diary(u)
        self._demo_vouchers(u)
        self._demo_statutory(u)
        self._demo_plan_and_welfare()
        self._demo_development_levy()
        self._demo_gps()
        self._demo_gis()

    # Approximate positions of the demo places (illustrative – replace with readings taken on site).
    DEMO_PLACES = {
        "Chipinge Township": (-20.1883, 32.6236), "Checheche Growth Point": (-20.7667, 32.2333),
        "Birchenough Bridge Growth Point": (-19.9667, 32.3500), "Chibuwe Business Centre": (-20.4500, 32.3333),
        "Chibuwe Irrigation Scheme": (-20.4700, 32.3200), "Chiriga Market": (-20.6200, 32.4000),
        "Chisumbanje Business Centre": (-20.8000, 32.2333), "Mahenye Business Centre": (-21.2333, 32.3333),
        "Middle Sabi Business Centre": (-20.2500, 32.3667), "Middle Sabi Farms": (-20.2700, 32.3800),
        "Mount Selinda Business Centre": (-20.4167, 32.7167), "Mutema Business Centre": (-20.0167, 32.4667),
        "Rimbi Business Centre": (-20.5500, 32.5500), "Rimbi A1 Farms": (-20.5600, 32.5600),
        "Tanganda Business Centre": (-20.0800, 32.5500), "Tanganda Farms": (-20.0900, 32.5600),
    }

    def _demo_gis(self):
        """Demo GIS layers: zoning in Chipinge town, growth point boundaries, water mains and council offices (illustrative)."""
        from core.models import Department
        from gis.models import GisFeature, GisLayer

        def box(lat, lng, dlat, dlng):
            return {"type": "Polygon", "coordinates": [[[lng - dlng, lat - dlat], [lng + dlng, lat - dlat], [lng + dlng, lat + dlat],
                                                         [lng - dlng, lat + dlat], [lng - dlng, lat - dlat]]]}

        lat0, lng0 = self.DEMO_PLACES["Chipinge Township"]
        layers = [
            ("Zoning – Chipinge Township", "polygon", "#8e44ad", Department.TECHNICAL_SERVICES, [
                ("Central business district", box(lat0, lng0, 0.0030, 0.0040), {"zone": "Commercial"}),
                ("Low-density residential (north)", box(lat0 + 0.0085, lng0, 0.0045, 0.0080), {"zone": "Residential – low density"}),
                ("High-density residential (Gaza)", box(lat0 - 0.0085, lng0 - 0.0030, 0.0045, 0.0060), {"zone": "Residential – high density"}),
                ("Light industrial", box(lat0 - 0.0010, lng0 + 0.0110, 0.0035, 0.0045), {"zone": "Industrial"}),
                ("Recreation & open space", box(lat0 + 0.0005, lng0 - 0.0090, 0.0025, 0.0035), {"zone": "Public open space"}),
            ]),
            ("Growth point & business centre boundaries", "polygon", "#c0392b", Department.GROWTH_POINTS, [
                (name, box(la, ln, 0.012 if "Growth Point" in name else 0.006, 0.014 if "Growth Point" in name else 0.007), {"status": "Planning area"})
                for name, (la, ln) in self.DEMO_PLACES.items() if "Growth Point" in name or "Business Centre" in name
            ]),
            ("Water mains – Chipinge", "line", "#0984e3", Department.TECHNICAL_SERVICES, [
                ("Main from reservoir", {"type": "LineString", "coordinates": [[lng0 - 0.020, lat0 + 0.015], [lng0 - 0.010, lat0 + 0.008], [lng0, lat0 + 0.002], [lng0 + 0.004, lat0]]},
                 {"diameter_mm": "250", "material": "Asbestos cement"}),
                ("Gaza feeder", {"type": "LineString", "coordinates": [[lng0, lat0 + 0.002], [lng0 - 0.002, lat0 - 0.006], [lng0 - 0.004, lat0 - 0.012]]},
                 {"diameter_mm": "150", "material": "uPVC"}),
                ("Industrial feeder", {"type": "LineString", "coordinates": [[lng0 + 0.004, lat0], [lng0 + 0.010, lat0 - 0.001], [lng0 + 0.014, lat0 - 0.002]]},
                 {"diameter_mm": "100", "material": "uPVC"}),
            ]),
            ("Council offices", "point", "#27ae60", Department.ADMINISTRATION, [
                (f"{name.replace(' Growth Point', '').replace(' Business Centre', '').replace(' Township', '')} office",
                 {"type": "Point", "coordinates": [ln + 0.0008, la + 0.0006]}, {})
                for name, (la, ln) in self.DEMO_PLACES.items() if name in ("Chipinge Township", "Checheche Growth Point", "Birchenough Bridge Growth Point")
            ]),
        ]
        for name, kind, colour, dept, feats in layers:
            layer, _ = GisLayer.objects.get_or_create(name=name, defaults={"kind": kind, "colour": colour, "department": dept})
            if layer.features.exists():
                continue
            for fname, geom, props in feats:
                GisFeature.objects.create(layer=layer, name=fname, geometry=geom, properties=props, ward=1 if "Chipinge" in name else None)

    def _demo_gps(self):
        """Demo GPS positions for business centres, stands and field registers, around the demo places."""
        import random

        from core.geo import fmt
        from departments.models import Asset, Incident, LandParcel, Project, PublicLight, Road
        from finance.models import Property, TradingArea
        from social.models import Farm, HealthInspection, ResourcePermit, SanitationFacility, SocialFacility, WaterPoint, WildlifeRecord

        def near(base, key, spread):
            r = random.Random(str(key))
            return fmt(base[0] + r.uniform(-spread, spread), base[1] + r.uniform(-spread, spread))

        centres = {}
        for a in TradingArea.objects.filter(parent__isnull=True):
            if a.name in self.DEMO_PLACES and not a.gps:
                a.gps = fmt(*self.DEMO_PLACES[a.name])
                a.save(update_fields=["gps"])
            if a.gps:
                centres[a.pk] = tuple(map(float, a.gps.split(",")))
        for a in TradingArea.objects.filter(parent__isnull=False, gps=""):
            if a.parent_id in centres:
                a.gps = near(centres[a.parent_id], a.pk, 0.006)
                a.save(update_fields=["gps"])
                centres[a.pk] = tuple(map(float, a.gps.split(",")))
        town = self.DEMO_PLACES["Chipinge Township"]
        by_ward = {}
        for a in TradingArea.objects.filter(parent__isnull=True).exclude(gps=""):
            if a.ward:
                by_ward.setdefault(a.ward, tuple(map(float, a.gps.split(","))))
        for p in Property.objects.filter(gps=""):
            base = centres.get(p.area_id) or by_ward.get(p.ward) or town
            Property.objects.filter(pk=p.pk).update(gps=near(base, p.pk, 0.004))
        for model, spread in ((Farm, 0.02), (WaterPoint, 0.05), (WildlifeRecord, 0.08), (ResourcePermit, 0.05), (SocialFacility, 0.05),
                              (SanitationFacility, 0.02), (HealthInspection, 0.02), (Project, 0.05), (PublicLight, 0.01),
                              (LandParcel, 0.03), (Incident, 0.06)):
            for obj in model.objects.filter(gps=""):
                farm_area = getattr(obj, "scheme_id", None)
                base = centres.get(farm_area) or by_ward.get(getattr(obj, "ward", None)) or town
                model.objects.filter(pk=obj.pk).update(gps=near(base, obj.pk, spread))
        # roads are lines: a start, bends along the way, and an end roughly the road's length apart
        import math

        for road in Road.objects.filter(start_gps=""):
            r = random.Random(str(road.pk))
            base = by_ward.get(road.ward) or town
            km = float(road.length_km or 8)
            heading = r.uniform(0, 2 * math.pi)
            lat, lng = base[0] + r.uniform(-0.02, 0.02), base[1] + r.uniform(-0.02, 0.02)
            pts = [(lat, lng)]
            steps = 6
            for _ in range(steps):
                heading += r.uniform(-0.45, 0.45)
                d = km / steps / 111.0
                lat, lng = lat + d * math.cos(heading), lng + d * math.sin(heading) / math.cos(math.radians(lat))
                pts.append((lat, lng))
            road.start_gps, road.end_gps = fmt(*pts[0]), fmt(*pts[-1])
            road.route = "\n".join(fmt(*p) for p in pts[1:-1])
            road.save()
        for a in Asset.objects.filter(gps="", category__in=["BUILDING", "LAND", "BOREHOLE", "WATER", "ABLUTION", "LIGHT", "ROAD", "BRIDGE"]):
            Asset.objects.filter(pk=a.pk).update(gps=near(by_ward.get(a.ward) or town, a.pk, 0.03))

    def _demo_development_levy(self):
        """Demo development levy register for two villages (illustrative names only)."""
        from datetime import timedelta

        from departments import models as dm

        if dm.DevelopmentLevy.objects.exists():
            return
        today, year = timezone.localdate(), timezone.localdate().year
        for i, (ward, village, head, hh, idn, paid, collector) in enumerate((
                (12, "Mutema", "Headman Chikore", "Elizabeth Mutasa", "63-112233F63", "EXEMPT", ""),
                (12, "Mutema", "Headman Chikore", "Peter Mlambo", "63-221144B63", "PAID", "S. Gumbo (ward 12 collector)"),
                (12, "Mutema", "Headman Chikore", "Grace Nyamadzawo", "63-331155C63", "PAID", "S. Gumbo (ward 12 collector)"),
                (12, "Mutema", "Headman Chikore", "Simon Mhlanga", "63-441166D63", "DUE", ""),
                (22, "Checheche", "Headman Mhlanga", "Joseph Sibanda", "63-445566K63", "DUE", ""),
                (22, "Checheche", "Headman Mhlanga", "Ruth Chauke", "63-551177E63", "PAID", "Headman Mhlanga"),
                (7, "Rimbi", "Headman Gwenzi", "Kudakwashe Chauke", "63-990011R63", "DUE", ""))):
            dm.DevelopmentLevy.objects.create(year=year, ward=ward, village=village, village_head=head, household_head=hh, id_number=idn, amount=5,
                                              status=paid, paid_on=today - timedelta(days=10 + i) if paid == "PAID" else None,
                                              receipt_number=f"DL-{year}-{1040 + i}" if paid == "PAID" else "", collector=collector,
                                              notes="Welfare household" if paid == "EXEMPT" else "")

    def _demo_plan_and_welfare(self):
        """Demo annual procurement plan and social welfare register (illustrative names only)."""
        from datetime import timedelta
        from decimal import Decimal

        from departments import models as dm

        if dm.ProcurementPlanItem.objects.exists():
            return
        year = timezone.localdate().year
        for dept, desc, cat, qty, cost, line, method, q, status in (
                ("TECH", "Regravelling of the Chipinge–Checheche road (12 km)", "WORKS", "12 km", 96000, "C-700", "CBID", 1, "AWARDED"),
                ("TECH", "Road signs and culvert pipes", "GOODS", "1 lot", 4800, "E-600", "RFQ", 2, "REQ"),
                ("ADMIN", "Office stationery and printing paper", "GOODS", "Annual supply", 3600, "E-200", "RFQ", 1, "DONE"),
                ("ADMIN", "Servicing of council vehicles and plant", "SERVICES", "12 services", 7200, "E-250", "RFQ", 2, "PROGRESS"),
                ("FINANCE", "Revenue management system support and licences", "SERVICES", "1 year", 5400, "E-300", "DIRECT", 1, "AWARDED"),
                ("SOCIAL", "Dipping chemicals for 48 dip tanks", "GOODS", "2,400 litres", 18500, "E-500", "CBID", 3, "PLANNED"),
                ("SOCIAL", "Borehole rehabilitation – wards 7, 12 and 22", "WORKS", "9 boreholes", 13500, "C-710", "RBID", 3, "PLANNED"),
                ("GROWTH", "Survey and pegging of 120 stands at Checheche", "CONSULT", "120 stands", 24000, "C-720", "CBID", 4, "PLANNED")):
            dm.ProcurementPlanItem.objects.create(year=year, department=dept, description=desc, category=cat, quantity=qty,
                                                  estimated_cost=Decimal(cost), budget_line=line, method=method, quarter=q, status=status)
        today = timezone.localdate()
        for head, idn, ward, village, size, cat, aid, qty, partner, given in (
                ("Elizabeth Mutasa", "63-112233F63", 12, "Mutema – Headman Chikore", 6, "ELDERLY", "FOOD", "50 kg maize", "Government grain distribution", True),
                ("Tinashe Moyo (aged 16)", "", 12, "Mutema – Headman Chikore", 4, "CHILD", "FEES", "USD 45 term fees", "BEAM", True),
                ("Joseph Sibanda", "63-445566K63", 22, "Checheche – Headman Mhlanga", 7, "FOOD", "DROUGHT", "50 kg maize, 2 l cooking oil", "WFP lean season", False),
                ("Rosemary Dube", "63-778899P63", 7, "Rimbi – Headman Gwenzi", 3, "DISABLED", "MEDICAL", "Wheelchair", "Department of Social Development", False),
                ("Kudakwashe Chauke", "63-990011R63", 7, "Rimbi – Headman Gwenzi", 5, "DISASTER", "SHELTER", "20 iron sheets", "Civil Protection Unit", True)):
            dm.WelfareAssistance.objects.create(household_head=head, id_number=idn, ward=ward, village=village, household_size=size, category=cat,
                                                assistance=aid, quantity=qty, partner=partner, assessed_on=today - timedelta(days=30),
                                                given_on=(today - timedelta(days=10)) if given else None)

    def _demo_statutory(self, u):
        """Demo councillors, burials, the pound, dip tanks and stores (illustrative names only)."""
        from datetime import timedelta
        from decimal import Decimal

        from departments import models as dm
        from finance.models import ClientAccount

        if dm.Councillor.objects.exists():
            return
        today = timezone.localdate()
        for ward, name, pos, com in ((1, "Tendai Moyo", "MEMBER", "Finance"), (2, "Ruth Sithole", "CCHAIR", "Social Services"),
                                     (3, "Peter Dube", "MEMBER", "Roads & Works"), (5, "Agnes Chauke", "CCHAIR", "Audit"),
                                     (7, "Simba Nyamande", "CCHAIR", "Roads & Works; Natural Resources"), (11, "Moses Mlambo", "MEMBER", "Finance")):
            dm.Councillor.objects.create(name=name, ward=ward, position=pos, committees=com, phone=f"07730{ward:05d}",
                                         term_start=today.replace(year=2023, month=9, day=1), term_end=today.replace(year=2028, month=8, day=31))
        # a separate family account, so the demo fees do not change the balances of the other demo accounts
        acc = ClientAccount.objects.create(name="Elias Moyo (family)", account_type="IND", phone="0773000444", id_number="63-444444-E-63", ward=1)
        dm.Burial.objects.create(cemetery="Chipinge Town Cemetery", ward=1, grave_number="B-114", deceased_name="Elias Moyo",
                                 date_of_death=today - timedelta(days=9), date_of_burial=today - timedelta(days=6), next_of_kin="Farai Moyo",
                                 next_of_kin_phone="0773000444", account=acc, fee=Decimal("10"), created_by=u["eho"])
        dm.Burial.objects.create(cemetery="Checheche Cemetery", ward=20, grave_number="A-031", deceased_name="Maria Sibanda",
                                 date_of_death=today - timedelta(days=40), date_of_burial=today - timedelta(days=36), next_of_kin="Rudo Sibanda",
                                 created_by=u["eho"])
        dm.ImpoundedAnimal.objects.create(date_impounded=today - timedelta(days=3), kind="CATTLE", number=4, marks="Brown, ear notch left",
                                          where_found="Chipinge–Mutare road, near the depot", ward=1, created_by=u["social.director"])
        dm.ImpoundedAnimal.objects.create(date_impounded=today - timedelta(days=18), kind="GOATS", number=6, where_found="Checheche market", ward=20,
                                          created_by=u["social.director"])
        dm.ImpoundedAnimal.objects.create(date_impounded=today - timedelta(days=5), released_on=today - timedelta(days=2), kind="DONKEYS", number=2,
                                          where_found="Chipinge Township", ward=1, owner_name="Farai Moyo", owner_phone="0773000444",
                                          account=acc, status="RELEASED", created_by=u["social.director"])
        for name, ward, status, cattle, dipped, last in (("Mutema", 12, "WORKING", 820, 760, 3), ("Chibuwe", 26, "NOCHEM", 1150, 0, 21),
                                                         ("Rimbi", 18, "REPAIR", 640, 310, 12), ("Mahenye", 30, "WORKING", 930, 870, 5)):
            dm.DipTank.objects.create(name=name, ward=ward, status=status, cattle_registered=cattle, cattle_last_dipped=dipped,
                                      last_dipped=today - timedelta(days=last), committee_chair=f"{name} dip committee", created_by=u["social.director"])
        items = {}
        for code, name, unit, cat, reorder in (("STA-001", "A4 copy paper (ream)", "ream", "Stationery", 20), ("CLN-004", "Floor polish 5 l", "tin", "Cleaning", 4),
                                               ("DIP-010", "Dipping chemical (amitraz) 1 l", "litre", "Dipping chemicals", 50),
                                               ("RD-002", "Cement 50 kg", "bag", "Road materials", 30)):
            items[code] = dm.StoreItem.objects.create(code=code, name=name, unit=unit, category=cat, reorder_level=reorder, created_by=u["procurement"])
        for code, qty, cost in (("STA-001", 60, "4.50"), ("CLN-004", 10, "12.00"), ("DIP-010", 120, "9.80"), ("RD-002", 80, "11.50")):
            dm.StoreMovement.objects.create(item=items[code], kind="IN", quantity=qty, unit_cost=Decimal(cost), date=today - timedelta(days=20),
                                            document_number=f"DN-{code}", created_by=u["procurement"])
        dm.StoreMovement.objects.create(item=items["STA-001"], kind="OUT", quantity=15, department="FINANCE", issued_to=u["treasurer"],
                                        date=today - timedelta(days=4), document_number="IV-0012", created_by=u["procurement"])
        dm.StoreMovement.objects.create(item=items["DIP-010"], kind="OUT", quantity=80, department="SOCIAL", issued_to=u["social.director"],
                                        date=today - timedelta(days=2), document_number="IV-0013", created_by=u["procurement"])
        # livestock movement permits (the levy is billed to the owner's account)
        mutema = dm.DipTank.objects.filter(name="Mutema").first()
        dm.LivestockPermit.objects.create(account=acc, kind="CATTLE", number=5, marks="FM brand, left ear notch", from_ward=12, dip_tank=mutema,
                                          destination="Mutare cattle sale pens", purpose="SALE", buyer="Manica Livestock Traders",
                                          vet_permit_number="DVS-MUT-2026-0412", travel_date=today, created_by=u["natres.officer"])
        dm.LivestockPermit.objects.create(account=acc, kind="GOATS", number=8, from_ward=12, destination="Ward 14 grazing (Chief's consent)",
                                          purpose="GRAZING", levy_per_head=Decimal("0"), travel_date=today - timedelta(days=10), status="USED", created_by=u["natres.officer"])
        # valuation roll: proposed values for business centre stands, waiting for the Treasurer
        from finance.models import BankAccount, Property

        for prop in Property.objects.alive().filter(land_use="COM", area__isnull=False).order_by("stand_number")[:4]:
            dm.ValuationEntry.objects.create(property=prop, land_value=Decimal("6000"), improvements_value=Decimal("18000"), rate_in_dollar=Decimal("0.0200"),
                                             valuer="District valuer (demo)", created_by=u["accountant"])
        # last month's bank reconciliation, prepared and waiting for the Treasurer's review
        bank = BankAccount.objects.filter(currency="USD", is_active=True).first()
        if bank:
            end = today.replace(day=1) - timedelta(days=1)
            rec = dm.BankReconciliation(bank_account=bank, period_end=end, statement_balance=Decimal("0"), unpresented_payments=Decimal("250"),
                                        bank_charges=Decimal("12.50"), explanation="Cheque 001245 (ZESA, 28th) not yet presented – USD 250.00.\n"
                                        "Bank charges for the month – USD 12.50 (to be posted).", created_by=u["accountant"])
            rec.save()
            rec.statement_balance = rec.cashbook_balance - Decimal("12.50") + Decimal("250")
            rec.save()
            from departments.services import reconciliation_action

            reconciliation_action(u["accountant"], rec, "submit")

    def _demo_vouchers(self, u):
        """Itemised payment vouchers at each approval stage (illustrative)."""
        from finance import services as fin
        from finance.models import BudgetLine, Supplier

        def line(d, q, unit, price):
            return {"description": d, "quantity": q, "unit": unit, "unit_price": price}

        ex = u["exp.clerk"]
        votes = {b.vote_code: b for b in BudgetLine.objects.all()}
        vote = lambda *codes: next((votes[c] for c in codes if c in votes), None)  # noqa: E731
        fuel = fin.prepare_voucher(ex, supplier=Supplier.objects.get(name="Manica Fuels"), category="SUPPLIER", method="EFT", department="TECH",
                                   description="Fuel for the grader and tipper – November", invoice_number="MF-11873",
                                   purpose="Regravelling of the Chipinge–Checheche road (Ward 22); the grader and tipper are on site for three weeks.",
                                   budget_line=vote("E-600"),
                                   lines=[line("Diesel", "400", "LITRE", "1.55"), line("Engine oil 15W-40, 5 litre can", "2", "EACH", "38"),
                                          line("Hydraulic oil", "20", "LITRE", "4.20")])
        paper = fin.prepare_voucher(ex, supplier=Supplier.objects.get(name="Chipinge Stationers"), category="SUPPLIER", method="EFT",
                                    department="FINANCE", description="Stationery – revenue section", invoice_number="CS-2291",
                                    purpose="Receipt books and paper for the counter and the field collectors for the last quarter.",
                                    budget_line=vote("E-300"),
                                    lines=[line("Receipt books (100 leaves, triplicate)", "30", "EACH", "6.50"), line("A4 paper", "15", "REAM", "6.00")])
        fin.decide_voucher(u["ceo"], paper, True, "Authorised")
        works = fin.prepare_voucher(ex, supplier=Supplier.objects.get(name="Eastern Highlands Construction"), category="SUPPLIER", method="EFT",
                                    department="TECH", description="Culvert repairs – Chipinge–Checheche road, certificate 2", invoice_number="EHC-0417",
                                    purpose="Second payment certificate, works certified by the District Engineer.",
                                    budget_line=vote("C-700"),
                                    lines=[line("Concrete culvert pipes 900 mm", "8", "EACH", "210"), line("Gravel", "40", "M3", "22"),
                                           line("Labour – culvert installation", "12", "DAY", "45")])
        fin.decide_voucher(u["ceo"], works, True, "Authorised – works certified by the District Engineer")
        fin.decide_voucher(u["treasurer"], works, True, "Approved for payment")

    def _demo_ceo_diary(self, u):
        """The CEO's diary, kept by the Personal Assistant (illustrative)."""
        from datetime import time, timedelta

        from departments.models import Appointment

        today = timezone.localdate()
        for days, t, who, org, why, venue, status in (
                (0, time(9, 0), "District Development Coordinator", "Office of the Provincial Development Coordinator", "Quarterly development review",
                 "CEO's office", "CONFIRMED"),
                (0, time(14, 30), "Heads of Department", "Chipinge RDC", "Management committee meeting", "Boardroom", "CONFIRMED"),
                (1, time(10, 0), "Chief Musikavanhu", "Traditional leadership", "Stand allocations – Checheche", "CEO's office", "SCHEDULED"),
                (2, time(11, 0), "Manica Fuels", "Supplier", "Fuel supply contract renewal", "Boardroom", "SCHEDULED"),
                (-1, time(15, 0), "ZINWA Chipinge", "Zimbabwe National Water Authority", "Checheche water supply", "CEO's office", "HELD")):
            Appointment.objects.create(date=today + timedelta(days=days), start_time=t, end_time=time(t.hour + 1, t.minute), with_whom=who,
                                       organisation=org, purpose=why, venue=venue, status=status, created_by=u["ceo.pa"])

    BUSINESS_TYPES = [  # (name, licence fee a year, standard rates a month, words in the shop name)
        ("Grocery / general dealer", 60, 40, ["general dealer", "grocer", "tuck shop", "dealers"]),
        ("Grinding mill", 80, 40, ["grinding", "milling"]), ("Restaurant / fast foods", 100, 45, ["fast food", "restaurant", "foods"]),
        ("Hardware", 90, 45, ["hardware"]), ("Pharmacy", 150, 50, ["pharmacy"]), ("Private clinic / surgery", 200, 60, ["clinic", "surgery"]),
        ("Bottle store / bar", 120, 50, ["bottle store", "bar"]), ("Butchery", 80, 40, ["butchery"]), ("Bakery", 60, 40, ["bakery"]),
        ("Hair salon / barber", 40, 30, ["salon", "barber"]), ("Tailoring", 30, 25, ["tailor"]), ("Phone shop / electronics", 40, 30, ["phone"]),
        ("Agro-dealer", 70, 40, ["agro"]), ("Engineering / workshop", 150, 60, ["engineering", "panel", "works"]),
        ("Timber yard", 120, 50, ["timber"])]

    def _demo_business_types(self):
        """Kinds of business with their own licence fee and rates; existing shops are matched by their name (illustrative)."""
        from finance.models import BusinessType, Property

        types = [(BusinessType.objects.get_or_create(name=n, defaults={"licence_fee": Decimal(f), "monthly_rates": Decimal(r)})[0], words)
                 for n, f, r, words in self.BUSINESS_TYPES]
        from finance.models import ClientAccount as Acc, TradingArea

        centre = TradingArea.objects.filter(name="Checheche Growth Point").first()
        if centre:
            for i, (owner, shop) in enumerate((("Dr T. Mlambo", "Checheche Family Clinic"), ("Sabi Restaurant (Pvt) Ltd", "Sabi Restaurant"),
                                               ("Chikore Grinding Mill", "Chikore Grinding Mill")), start=1):
                acc = Acc.objects.create(name=owner, account_type="BUS", phone=f"07738{i:05d}", ward=centre.ward)
                Property.objects.create(account=acc, area=centre, stand_number=f"B{20 + i}", location=centre.name, ward=centre.ward, land_use="COM",
                                        business_name=shop)
        for p in Property.objects.exclude(business_name=""):
            low = p.business_name.lower()
            t = next((t for t, words in types if any(w in low for w in words)), None)
            if t:
                Property.objects.filter(pk=p.pk).update(business_type=t)

    def _demo_sections_and_farms(self, u):
        """Residential, industrial and light industrial areas under business centres, and farms with their farmers (illustrative only)."""
        from datetime import timedelta

        from finance import services as fin
        from finance.models import ClientAccount as Acc, Property, RevenueHead, TradingArea
        from social.models import Farm

        today = timezone.localdate()
        sections = [("Checheche Growth Point", "RES", "Checheche Low-Density Residential"), ("Checheche Growth Point", "RES", "Checheche High-Density Residential"),
                    ("Checheche Growth Point", "LIND", "Checheche Light Industrial Area"), ("Rimbi Business Centre", "RES", "Rimbi Residential Area"),
                    ("Mount Selinda Business Centre", "RES", "Mount Selinda Residential Area"), ("Chisumbanje Business Centre", "IND", "Chisumbanje Industrial Area"),
                    ("Chisumbanje Business Centre", "RES", "Chisumbanje Residential Area"),
                    ("Birchenough Bridge Growth Point", "RES", "Birchenough Bridge Residential Area"),
                    ("Birchenough Bridge Growth Point", "LIND", "Birchenough Bridge Light Industrial Area")]
        people = ["T. Chikwanha", "M. Sithole", "F. Mlambo", "R. Moyo", "P. Dube", "S. Ncube", "L. Gumbo", "C. Mapfumo", "E. Rusere", "N. Zhou",
                  "J. Marufu", "K. Chari"]
        n = 0
        for centre_name, kind, name in sections:
            centre = TradingArea.objects.filter(name=centre_name).first()
            if centre is None:
                continue
            sec = TradingArea.objects.create(name=name, kind=kind, parent=centre, ward=centre.ward)
            for i in range(1, 4 if kind == "RES" else 3):
                n += 1
                who = people[n % len(people)]
                if kind == "RES":
                    acc = Acc.objects.create(name=f"{who} ({name.split()[0]})", account_type="IND", phone=f"07735{n:05d}", ward=centre.ward)
                    Property.objects.create(account=acc, area=sec, stand_number=f"{''.join(w[0] for w in name.split()[:3]).upper()}-R{100 + i}", location=name, ward=centre.ward,
                                            land_use="RES", monthly_rates=Decimal("10"))
                else:
                    biz = ["Engineering Works", "Timber Yard", "Grinding & Milling", "Panel Beaters"][i % 4]
                    acc = Acc.objects.create(name=f"{who.split()[-1]} {biz} (Pvt) Ltd", account_type="BUS", phone=f"07736{n:05d}", ward=centre.ward)
                    Property.objects.create(account=acc, area=sec, stand_number=f"{''.join(w[0] for w in name.split()[:3]).upper()}-I{i}", location=name, ward=centre.ward,
                                            land_use="IND", business_name=f"{who.split()[-1]} {biz}", monthly_rates=Decimal("40"))
        # Farms: each farm has many farmers' plots (5, 7, 10 ha …)
        nro = u["natres.officer"]
        schemes = {}
        for name, ward, desc in (("Chibuwe Irrigation Scheme", 25, "Smallholder irrigation plots on the Save River"),
                                 ("Middle Sabi Farms", 22, "Estates and irrigation plots, Middle Sabi"),
                                 ("Tanganda Farms", 8, "Tea and mixed farming, Tanganda"),
                                 ("Rimbi A1 Farms", 14, "A1 resettlement plots, Rimbi")):
            schemes[name] = TradingArea.objects.filter(name=name).first() or TradingArea.objects.create(name=name, kind="FARM", ward=ward, description=desc)
        old = {"Middle Sabi farms": "Middle Sabi Farms", "Tanganda farms": "Tanganda Farms", "Chibuwe farms": "Chibuwe Irrigation Scheme"}
        for f in Farm.objects.all():
            if f.location in old:
                f.scheme = schemes[old[f.location]]
                f.save()
        plots = [("Chibuwe Irrigation Scheme", "CB", [5, 7, 10, 5, 7, 10, 5, 7]), ("Middle Sabi Farms", "MS", [10, 7, 5, 10]),
                 ("Rimbi A1 Farms", "RA", [5, 5, 7, 10, 7]), ("Tanganda Farms", "TG", [10, 7, 5])]
        surnames = ["Mutasa", "Chipunza", "Makoni", "Dhliwayo", "Nyamande", "Mhlanga", "Sibanda", "Moyo", "Chiwara", "Gwenzi"]
        k = 0
        for scheme_name, code, sizes in plots:
            for j, ha in enumerate(sizes, start=1):
                k += 1
                farmer = Acc.objects.create(name=f"{'ABCDEGJKLMNPRST'[k % 15]}. {surnames[k % len(surnames)]}", account_type="FARM",
                                            phone=f"07737{k:05d}", ward=schemes[scheme_name].ward)
                Farm(name=f"Plot {code}-{j:02d}", owner=farmer, farm_number=f"{code}-P{j:02d}", scheme=schemes[scheme_name], hectares=Decimal(ha),
                     farm_type="IRRIG" if code == "CB" else "A1", activity="CROPS" if code == "CB" else "MIXED",
                     main_crops="Maize, wheat, sugar beans" if code == "CB" else "Maize, groundnuts", irrigated_hectares=Decimal(ha) if code == "CB" else Decimal(0),
                     created_by=nro).save()
        year = today.year
        fin.run_levy_billing(u["treasurer"], RevenueHead.objects.get(code="FARM-LEVY"), year)
        fin.run_property_billing(u["treasurer"], year, 1 if today.month <= 6 else 2)
        # some farmers and residents have paid (cash to a collector, mobile money online)
        paid = 0
        for prop in Property.objects.filter(area__kind__in=["FARM", "RES", "IND", "LIND"]).order_by("stand_number"):
            paid += 1
            if paid % 3 == 0:
                continue
            for bill in prop.bills.filter(status="UNPAID"):
                fin.issue_receipt(u["collector"], revenue_head=bill.revenue_head, amount=bill.amount, account=prop.account, bill=bill, channel="FIELD")
                break

    def _demo_available_stands(self, u):
        """Surveyed stands the Growth Point Manager can allocate (illustrative only)."""
        from departments.models import AvailableStand
        from finance.models import TradingArea

        plan = [("Checheche", "RES", "CH-H", 41, 8, 300, 1500), ("Checheche", "COM", "CH-C", 11, 4, 450, 6000),
                ("Chipinge", "RES", "CT-", 701, 5, 400, 2500), ("Middle Sabi", "RES", "MS-", 101, 3, 300, 1200)]
        for name, kind, prefix, start, n, size, price in plan:
            area = TradingArea.objects.filter(name__icontains=name).first()
            if area is None:
                continue
            for i in range(n):
                AvailableStand.objects.get_or_create(area=area, stand_number=f"{prefix}{start + i}",
                                                     defaults=dict(stand_type=kind, size_sqm=size, price=price, created_by=u["growthpoint"]))
        self._demo_layouts(u)

    def _demo_layouts(self, u):
        """Layout plans in preparation and site visits to allocated stands (illustrative only)."""
        from datetime import timedelta

        from departments.models import DevelopmentInspection, StandLayout
        from finance.models import TradingArea

        che = TradingArea.objects.filter(name__icontains="Checheche").first()
        ms = TradingArea.objects.filter(name__icontains="Middle Sabi").first()
        if che is None or StandLayout.objects.exists():
            return
        today = timezone.localdate()
        gp = u["growthpoint"]
        StandLayout.objects.create(name="Checheche Extension 2 – high density", area=che, plan_number="CHE/LP/2024/07", stand_type="RES",
                                   stands_planned=120, status="PEGGED", surveyor="Mutasa & Partners Land Surveyors",
                                   submitted_on=today - timedelta(days=300), approved_on=today - timedelta(days=210),
                                   surveyed_on=today - timedelta(days=60), survey_cost=18000, created_by=gp)
        StandLayout.objects.create(name="Checheche Light Industrial Park", area=che, plan_number="CHE/LP/2025/02", stand_type="IND",
                                   stands_planned=24, status="SUBMITTED", submitted_on=today - timedelta(days=40), created_by=gp)
        if ms:
            StandLayout.objects.create(name="Middle Sabi Business Centre – commercial infill", area=ms, stand_type="COM", stands_planned=16,
                                       status="PLANNED", created_by=gp)
        for stand, owner, stage, action, ago, follow in (("CH-H12", "Rudo Sithole", "VACANT", "WARNING", 30, -2),
                                                         ("CH-H14", "Peter Ndlovu", "ROOF", "COMPLIANT", 20, None),
                                                         ("CH-C03", "Mlambo Traders", "FOUNDATION", "STOP", 10, 14)):
            DevelopmentInspection.objects.create(area=che, stand_number=stand, owner_name=owner, date=today - timedelta(days=ago), stage=stage,
                                                 action=action, plan_approved=action != "STOP", inspector=gp, created_by=gp,
                                                 develop_by=today + timedelta(days=200),
                                                 follow_up_date=today + timedelta(days=follow) if follow is not None else None)

    def _demo_many_places(self, u):
        """A resident with several places on two accounts: her house, two shops (one through her company), a farm and a fine –
        all owed in one list in the app and paid at once. She also asks for a proof-of-residence letter (illustrative only)."""
        from datetime import date, timedelta

        from finance import services as fin
        from finance.models import Bill, ClientAccount as Acc, Offence, Property, RevenueHead

        User = get_user_model()
        if Property.objects.filter(stand_number="C21").exists():
            return
        tsitsi, _ = User.objects.get_or_create(username="tsitsi", defaults=dict(first_name="Tsitsi", last_name="Mapfumo", phone="0716000555",
                                                                               national_id="63-445566M63", user_type=User.UserType.CLIENT, ward=3))
        tsitsi.set_password("Chipinge@2026")
        tsitsi.save()
        own = Acc.objects.create(name="Tsitsi Mapfumo", account_type="IND", phone="0716000555", id_number="63-445566M63", ward=3)
        company = Acc.objects.create(name="Mapfumo Hardware (Pvt) Ltd", account_type="BUS", phone="0716000555", id_number="4321/2019", ward=22)
        for acc in (own, company):
            acc.portal_users.add(tsitsi)
        house = Property.objects.create(account=own, stand_number="612", location="Gaza Township", ward=3, land_use="RES",
                                        monthly_rates=Decimal("18"), valuation=Decimal("18000"))
        shop = Property.objects.create(account=own, stand_number="C21", location="Checheche Growth Point", ward=22, land_use="COM",
                                       monthly_rates=Decimal("40"), valuation=Decimal("40000"), business_name="Tsitsi's Tuck Shop")
        farm = Property.objects.create(account=own, stand_number="CB-F15", location="Chibuwe farms", ward=25, land_use="AGR", hectares=Decimal("25"))
        hardware = Property.objects.create(account=company, stand_number="B20", location="Checheche Growth Point", ward=22, land_use="COM",
                                           monthly_rates=Decimal("55"), valuation=Decimal("55000"), business_name="Mapfumo Hardware")
        today = timezone.localdate()
        period, due = f"{today.year:04d}-{today.month:02d}", today + timedelta(days=21)
        heads = {h.code: h for h in RevenueHead.objects.filter(code__in=["RATES", "DEV-LEVY", "FARM-LEVY", "LIC-SHOP"])}
        # this year's bills come from the council's billing run (house: annual levy; shops: half-yearly rates; farm: levy per hectare)
        fin.run_property_billing(u["treasurer"], today.year, 1 if today.month <= 6 else 2)
        for prop, head, amount, what in ((shop, "DEV-LEVY", 5, "Development levy"), (hardware, "DEV-LEVY", 5, "Development levy"),
                                         (hardware, "LIC-SHOP", 60, "Shop licence")):
            Bill.objects.create(account=prop.account, property=prop, revenue_head=heads[head], amount=Decimal(amount),
                                period=period if head == "RATES" else str(today.year), description=f"{what} – {prop}", due_date=due,
                                created_by=u["treasurer"])
        fin.issue_fine(u["collector"], offence=Offence.objects.get(code="TRF-01"), offender_name="Tsitsi Mapfumo", account=own, phone="0716000555",
                       location="Chipinge CBD – loading bay", vehicle_reg="AEZ 4412")
        for acc in (own, company):
            acc.recalculate()
        # the people on her stands, and a proof of residence for her son (asked from her account)
        son = fin.save_stand_beneficiary(tsitsi, house, full_name="Tafadzwa Mapfumo", relationship="CHILD", national_id="63-556677T63",
                                         phone="0779123456", date_of_birth=date(2003, 5, 14))
        fin.save_stand_beneficiary(tsitsi, house, full_name="Rutendo Mapfumo", relationship="CHILD", date_of_birth=date(2012, 9, 2))
        fin.save_stand_beneficiary(tsitsi, house, full_name="Simba Mapfumo", relationship="SPOUSE", national_id="63-334455S63", phone="0772334455")
        fin.save_stand_beneficiary(tsitsi, shop, full_name="Blessing Dube", relationship="MANAGER", national_id="63-221100B63", phone="0783221100",
                                   notes="Runs the tuck shop")
        fin.save_stand_beneficiary(tsitsi, farm, full_name="Simba Mapfumo", relationship="CO_OWNER", national_id="63-334455S63", phone="0772334455")
        fin.request_certificate(tsitsi, kind="RESIDENCE", property=house, purpose="Opening a bank account", beneficiary=son)

    DEMO_CONTRACT_CODE = "CRDC-DEMO-2026-0001"   # demo only: a real code is random and shown once

    def _demo_contracts(self, u):
        """Contracted personnel: a revenue collector engaged by Finance, and a works supervisor engaged by Technical Services."""
        from datetime import timedelta

        from accounts import contracts as ct
        from accounts.models import ContractAccess, ContractReport

        today = timezone.localdate()
        from decimal import Decimal

        c, _code = ct.issue(u["treasurer"], first_name="Tendai", last_name="Moyo", national_id="63-2214587 T 63", phone="0772410998",
                            engagement="revenue_collector", position="Revenue collector – Checheche growth point", firm="",
                            scope_of_work="Collect levies, rentals and licence fees at Checheche.", deliverables="USD 3,000 collected each month.",
                            supervisor=u["accountant"], rate=Decimal("15.00"), rate_basis="DAY", contract_value=Decimal("1350.00"),
                            start_date=today - timedelta(days=20), end_date=today + timedelta(days=70), features=["revenue", "reminders", "fines"])
        ContractAccess.objects.filter(pk=c.pk).update(code_hash=ct.code_hash(self.DEMO_CONTRACT_CODE), code_hint=ct.normalise(self.DEMO_CONTRACT_CODE)[-4:])
        c.refresh_from_db()
        for days, work, place in ((3, "Collected market fees and shop rentals; 14 receipts issued.", "Checheche market"),
                                  (2, "Followed up arrears with 9 shop owners; 4 paid.", "Checheche business centre"),
                                  (1, "Collected levies from vendors at the bus terminus.", "Checheche bus terminus")):
            r = ContractReport.objects.create(contract=c, date=today - timedelta(days=days), work_done=work, location=place, quantity=Decimal("1"))
            if days > 1:
                ct.review_report(u["treasurer"], r, confirm=True)
        w, _ = ct.issue(u["engineer"], first_name="Farai", last_name="Chikwanha", national_id="75-881204 F 75", phone="0715223344",
                        engagement="works_supervisor", position="Road works supervisor", firm="Manica Civils (Pvt) Ltd",
                        scope_of_work="Supervise the Chipinge–Checheche road regravelling.", deliverables="12 km regravelled by the end of the contract.",
                        rate=Decimal("2500.00"), rate_basis="MONTH", contract_value=Decimal("10000.00"),
                        start_date=today - timedelta(days=5), end_date=today + timedelta(days=120), features=["works", "projects", "requests"])
        ct.issue(u["social.director"], first_name="Rumbi", last_name="Masuku", national_id="08-441902 R 08", phone="0783310442",
                 engagement="nr_monitor", position="Natural resources monitor – Save River sand points", rate=Decimal("10.00"), rate_basis="DAY",
                 scope_of_work="Check permits and vehicles in and out at the Save River sand collection points.",
                 start_date=today - timedelta(days=10), end_date=today + timedelta(days=80), features=["permit_checks", "livestock", "fines"])

    def _demo_admin_hr(self, u):
        """Administration: HR files, recruitment, training, a disciplinary case, the fleet and supplier quotations."""
        from datetime import timedelta
        from decimal import Decimal

        from departments import models as dm
        from finance.models import Requisition, RequisitionItem, Supplier

        today = timezone.localdate()
        terms = {"admin.officer": ("PERM", None, "C3"), "hr.officer": ("PERM", None, "C1"), "procurement": ("CONTRACT", 45, "B3"),
                 "reception": ("CONTRACT", 150, "B1"), "data.officer": ("CONTRACT", 20, "B3"), "admin.intern": ("INTERN", 75, "A1"),
                 "engineer": ("PERM", None, "C3"), "tech.officer": ("PERM", None, "B3")}
        for i, (name, (kind, days, grade)) in enumerate(terms.items()):
            dm.StaffRecord.objects.create(employee=u[name], employment_type=kind, grade=grade, date_joined=today - timedelta(days=400 + i * 90),
                                          contract_end=today + timedelta(days=days) if days else None,
                                          probation_end=today + timedelta(days=25) if name == "data.officer" else None,
                                          next_of_kin_name="Next of kin", next_of_kin_phone="0772000%03d" % i, created_by=u["hr.officer"])
        vac = dm.Vacancy.objects.create(title="Revenue Clerk (Checheche sub-office)", department="FINANCE", grade="B1", positions=1,
                                        advertised_on=today - timedelta(days=20), closing_date=today - timedelta(days=5), status="CLOSED",
                                        requirements="5 O levels incl. Maths & English; cashiering experience.", created_by=u["hr.officer"])
        for name, st, score in (("Tafadzwa Moyo", "SHORTLIST", 78), ("Kudzai Ncube", "SHORTLIST", 71), ("Rumbidzai Dube", "APPLIED", None),
                                ("Tendai Chikowore", "UNSUCCESS", None)):
            dm.Applicant.objects.create(vacancy=vac, full_name=name, phone="0773 555 %03d" % (score or 0), status=st, score=score,
                                        interview_date=today + timedelta(days=3) if st == "SHORTLIST" else None, created_by=u["hr.officer"])
        dm.Vacancy.objects.create(title="Environmental Health Technician", department="SOCIAL", grade="B3", positions=2, closing_date=today + timedelta(days=14),
                                  created_by=u["hr.officer"])
        dm.StaffTraining.objects.create(employee=u["procurement"], course="Public procurement (PRAZ) certification", provider="PRAZ",
                                        start_date=today - timedelta(days=60), end_date=today - timedelta(days=56), cost=Decimal("180"),
                                        certificate_obtained=True, created_by=u["hr.officer"])
        dm.StaffTraining.objects.create(employee=u["cashier"], course="Customer care & cash handling", provider="LGAZ", start_date=today - timedelta(days=30),
                                        end_date=today - timedelta(days=29), cost=Decimal("60"), created_by=u["hr.officer"])
        dm.DisciplinaryCase.objects.create(employee=u["admin.intern"], kind="ABSENT", opened_on=today - timedelta(days=6),
                                           description="Absent without leave on three working days.", hearing_date=today + timedelta(days=4),
                                           status="HEARING", created_by=u["hr.officer"])
        grader = dm.Vehicle.objects.create(reg_number="CRDC-07", make_model="CAT 140K motor grader", kind="PLANT", department="TECH", driver=u["tech.officer"],
                                           odometer=48210, next_service_km=50000, licence_expiry=today + timedelta(days=12),
                                           insurance_expiry=today + timedelta(days=120), created_by=u["land.officer"])
        hilux = dm.Vehicle.objects.create(reg_number="AEZ 4471", make_model="Toyota Hilux GD6", kind="LIGHT", department="EXEC", driver=u["ceo"],
                                          odometer=91250, next_service_date=today + timedelta(days=20), licence_expiry=today + timedelta(days=200),
                                          insurance_expiry=today + timedelta(days=18), created_by=u["land.officer"])
        dm.Vehicle.objects.create(reg_number="AFB 1203", make_model="Isuzu KB250 (refuse truck)", kind="TRUCK", department="SOCIAL", status="REPAIR",
                                  odometer=150400, licence_expiry=today + timedelta(days=90), insurance_expiry=today + timedelta(days=90),
                                  created_by=u["land.officer"])
        dm.VehicleTrip.objects.create(vehicle=hilux, driver=u["ceo"], date=today - timedelta(days=2), purpose="Provincial coordination meeting",
                                      destination="Mutare", odometer_out=91250, odometer_in=91610, created_by=u["land.officer"])
        dm.VehicleTrip.objects.create(vehicle=grader, driver=u["tech.officer"], date=today - timedelta(days=1), purpose="Ward 7 feeder road grading",
                                      destination="Ward 7", odometer_out=48210, odometer_in=48262, created_by=u["land.officer"])
        dm.FuelIssue.objects.create(vehicle=hilux, date=today - timedelta(days=10), litres=Decimal("60"), cost=Decimal("93"), odometer=90800,
                                    issued_to=u["ceo"], receipt_number="ZP-4410", created_by=u["land.officer"])
        dm.FuelIssue.objects.create(vehicle=hilux, date=today - timedelta(days=1), litres=Decimal("55"), cost=Decimal("85.25"), odometer=91610,
                                    issued_to=u["ceo"], receipt_number="ZP-4471", created_by=u["land.officer"])
        # a requisition above the quotation threshold, with three quotations and the selected one
        rq = Requisition.objects.create(department="ADMIN", requested_by=u["data.officer"], purpose="Desktop computers for the registry (4)",
                                        created_by=u["data.officer"])
        RequisitionItem.objects.create(requisition=rq, description="Desktop computer with UPS", quantity=4, unit_cost=650)
        rq.recalc_total()
        rq.save()
        sups = list(Supplier.objects.all()[:3])
        for i, (sup, amount, days, sel) in enumerate(zip(sups, (Decimal("2600"), Decimal("2790"), Decimal("2450")), (7, 5, 14), (True, False, False))):
            dm.SupplierQuotation.objects.create(requisition=rq, supplier=sup, supplier_name=sup.name, quote_number=f"QT-{2041 + i}", amount=amount,
                                                delivery_days=days, selected=sel, created_by=u["procurement"],
                                                selection_reason="Lowest price that delivers within 7 days." if sel else "")

    def _demo_mail(self, u):
        """Reception: scanned letters sent to the CEO (one already given to a department), phone messages, and a purchase waiting for its invoice."""
        from datetime import timedelta

        from django.core.files.uploadedfile import SimpleUploadedFile

        from workflow import attachments as att
        from workflow import funds as fr
        from workflow import services as wf
        from workflow.models import FundsRequest, FundsRequestLine

        today = timezone.localdate()
        rec, ceo = u["reception"], u["ceo"]

        def scan(name):
            return SimpleUploadedFile(name, b"%PDF-1.4\n% scanned letter (demo)\n", content_type="application/pdf")

        letters = [
            ("Ministry of Local Government, Public Works and National Housing", "2027 budget consultation meetings – dates to confirm", "Needs a reply by Friday."),
            ("Zimbabwe National Water Authority (ZINWA)", "Borehole drilling programme for wards 12 and 18", ""),
            ("Chipinge Business Association", "Request to extend market trading hours in December", "Delivered by hand."),
            ("Provincial Development Coordinator, Manicaland", "Road rehabilitation – Chipinge to Checheche section", ""),
        ]
        made = []
        for i, (sender, subject, note) in enumerate(letters):
            c = wf.log_correspondence(rec, sender=sender, subject=subject, department="EXEC", addressed_to=ceo, routing_note=note,
                                      date_received=today - timedelta(days=i))
            att.add(rec, "correspondence", c, scan(f"{c.reference} scan.pdf"), "SCAN")
            made.append(c)
        wf.route_letter(ceo, made[3], "task", to_user=u["engineer"], title="Prepare the road section costing for the PDC",
                        due_date=today + timedelta(days=7), note="Give the PDC the costed works plan.")
        wf.take_phone_message(rec, caller_name="Mr T. Dube (ZINWA)", caller_phone="0772 410 553", message="About the borehole drilling letter – wants a meeting date.",
                              for_user=u["engineer"])
        wf.take_phone_message(rec, caller_name="Mrs R. Sibanda", caller_phone="0715 880 214", message="Asking when the rates statement for stand 612 will be ready.",
                              for_department="FINANCE", call_back=True)
        wf.take_phone_message(rec, caller_name="Office of the PDC", caller_phone="020 2 2601", message="Please call back about Thursday's meeting.", for_user=ceo)
        # a requisition with the CEO (every requisition needs the CEO, whatever the amount)
        from finance import services as fin_s
        from finance.models import BudgetLine, Requisition, RequisitionItem

        rq = Requisition.objects.create(department="TECH", requested_by=u["tech.officer"], purpose="Road signs for the Ward 7 feeder road",
                                        budget_line=BudgetLine.objects.filter(department="TECH").exclude(kind="INCOME").first(), created_by=u["tech.officer"])
        RequisitionItem.objects.create(requisition=rq, description="Road sign (reflective, with post)", quantity=6, unit_cost=45)
        fin_s.submit_requisition(u["tech.officer"], rq)
        for who in ("engineer", "procurement", "admin.officer"):
            fin_s.decide_requisition(u[who], rq, True)                # now with the CEO
        # a purchase fully approved and paid out – waiting for the invoice / delivery note
        req = FundsRequest.objects.create(requested_by=u["tech.officer"], created_by=u["tech.officer"], request_type="REPAIRS",
                                          title="Grader tyres (2)", purpose="Grader CRDC-07 is off the road – both front tyres worn out.",
                                          payment_method="CASH", payee_name="Chipinge Motors")
        FundsRequestLine.objects.create(request=req, description="Grader tyre 14.00-24", quantity=2, unit_cost=650)
        att.add(u["tech.officer"], "funds", req, SimpleUploadedFile("Tyre quotation – Chipinge Motors.pdf", b"%PDF-1.4\n% quotation (demo)\n",
                                                                     content_type="application/pdf"), "QUOTE")
        fr.submit(u["tech.officer"], req)
        for who in ("engineer", "procurement", "admin.officer", "ceo", "accountant", "treasurer"):
            fr.decide(u[who], req, "approve")
        # paid out – now the requester confirms the purchase with the invoice
        from finance import services as fin
        from finance.models import BankAccount

        v = fr.prepare_payment(u["accountant"], req)
        for who in ("ceo", "treasurer"):
            fin.decide_voucher(u[who], v, True)
        bank = BankAccount.objects.filter(currency="USD").order_by("-pk").first()
        try:
            fin.pay_voucher(u["exp.clerk"], v, bank_account=bank, payment_reference="EFT-88213")
        except Exception:  # noqa: BLE001 - demo data only (e.g. bank balance)
            pass

    def _demo_requests(self, u):
        """Requests for funds / purchases at different stages, and memos."""
        from datetime import timedelta

        from workflow import funds as fr
        from workflow import memos as mm
        from workflow.models import FundsRequest, FundsRequestLine

        today = timezone.localdate()

        def make(who, rtype, title, purpose, lines, **kw):
            req = FundsRequest.objects.create(requested_by=u[who], created_by=u[who], request_type=rtype, title=title, purpose=purpose, **kw)
            for desc, qty, cost in lines:
                FundsRequestLine.objects.create(request=req, description=desc, quantity=Decimal(str(qty)), unit_cost=Decimal(str(cost)))
            req.recalc_total()
            if rtype in ("PURCHASE", "FUEL", "REPAIRS", "TRAINING"):        # the quotation goes with the request
                from django.core.files.uploadedfile import SimpleUploadedFile

                from workflow import attachments as att

                att.add(u[who], "funds", req, SimpleUploadedFile(f"Quotation – {title[:40]}.pdf", b"%PDF-1.4\n% demo quotation\n",
                                                                  content_type="application/pdf"), "QUOTE")
            return req

        # 1. Technical officer's T&S – approved by HOD, now with the Administration Officer (reminder sent)
        r1 = make("tech.officer", "TRAVEL", "T&S – Musirizwi bridge inspection, Ward 3", "Inspect flood damage on the Musirizwi bridge before the rains.",
                  [("Subsistence allowance – 3 days", 3, 30), ("Accommodation – 2 nights", 2, 60), ("Fuel – council vehicle ADR 4471 (litres)", 80, 1.6)],
                  destination="Ward 3, Musirizwi", depart_date=today + timedelta(days=5), return_date=today + timedelta(days=7),
                  travellers="Prosper Mlambo, Takudzwa Nyathi", needed_by=today + timedelta(days=4), payment_method="MOBILE",
                  payment_details="EcoCash 0773 555 101")
        fr.submit(u["tech.officer"], r1)
        fr.decide(u["engineer"], r1, "approve", "Inspection is urgent – rains are coming.")
        FundsRequest.objects.filter(pk=r1.pk).update(stage_since=timezone.now() - timedelta(days=3))
        r1.refresh_from_db()
        fr.remind(u["tech.officer"], r1, "We travel on Monday – please assist.")
        # 2. Health officer's purchase – waiting for the Social Services head
        r2 = make("eho", "PURCHASE", "Water testing kits for borehole programme", "Quarterly testing of 40 community boreholes (WASH).",
                  [("Water testing kit (50 tests)", 4, 85), ("Chlorine tablets – box", 10, 12)], needed_by=today + timedelta(days=14))
        fr.submit(u["eho"], r2)
        # 3. HR officer's workshop fees – with the Accountant
        r3 = make("hr.officer", "TRAINING", "LGAZ HR practitioners workshop – Mutare", "Annual HR workshop; new labour law amendments.",
                  [("Registration fee", 1, 150), ("Subsistence – 2 days", 2, 30), ("Bus fare return", 1, 20)],
                  destination="Mutare", depart_date=today + timedelta(days=12), return_date=today + timedelta(days=13), travellers="Ruvimbo Mhlanga")
        fr.submit(u["hr.officer"], r3)
        fr.decide(u["admin.officer"], r3, "approve", "Approved – within training budget.")
        fr.decide(u["ceo"], r3, "approve", "Approved.")
        # 4. Social officer's advance – fully approved, paid
        r4 = make("social.officer", "ADVANCE", "Cash advance – drought relief food distribution, Ward 21",
                  "Transport and casual labour for food distribution to 300 households.",
                  [("Truck hire – 1 day", 1, 250), ("Casual labourers – 6 × 2 days", 12, 10)], payment_method="CASH", needed_by=today - timedelta(days=2))
        fr.submit(u["social.officer"], r4)
        for who in ("social.director", "admin.officer", "ceo", "accountant", "treasurer"):
            fr.decide(u[who], r4, "approve")
        try:
            from finance import services as fin
            from finance.models import BankAccount

            v = fr.prepare_payment(u["accountant"], r4)
            fin.decide_voucher(u["ceo"], v, True)
            fin.decide_voucher(u["treasurer"], v, True)
            v.refresh_from_db()
            bank = BankAccount.objects.filter(currency="USD").first()
            if v.is_ready_for_payment and bank:
                fin.pay_voucher(u["exp.clerk"], v, bank_account=bank, payment_reference="CASH-0412")
        except Exception:  # noqa: BLE001 - demo data only
            pass
        # 5. Engineer's fuel – approved, with Finance to prepare payment
        r5 = make("engineer", "FUEL", "Diesel for grader – Ward 7 road programme", "Grading of 12 km of the Ward 7 feeder road.",
                  [("Diesel (litres)", 400, 1.55)], payee_name="Zuva Petroleum Chipinge", payment_method="EFT")
        fr.submit(u["engineer"], r5)
        for who in ("procurement", "admin.officer", "ceo", "accountant", "treasurer"):
            fr.decide(u[who], r5, "approve")
        # 6. Cashier's request returned for changes
        r6 = make("cashier", "PURCHASE", "Receipt book printing", "Manual receipt books for offline collection at Checheche.",
                  [("Receipt books (100 leaves)", 20, 6.5)])
        fr.submit(u["cashier"], r6)
        fr.decide(u["treasurer"], r6, "return", "Attach two quotations from printers.")
        # memos between departments
        m1 = mm.send(u["engineer"], kind="ACTION", to_department="SOCIAL", subject="Borehole at Chako school – water quality",
                     body="The new borehole drilled under the roads programme is ready. Please test the water before it is opened to the community.")
        mm.to_task(u["social.director"], m1, assigned_to=u["eho"], due_date=today + timedelta(days=7))
        mm.reply(u["eho"], m1, "Sampling booked for Thursday; results in 48 hours.")
        mm.send(u["hr.officer"], kind="MESSAGE", to_department="FINANCE", subject="Overtime rates for December payroll",
                body="Please confirm the approved overtime rates so that the December payroll can be prepared.")
        mm.send(u["cashier"], kind="ACTION", to_department="ADMIN", to_user=u["ict.admin"], subject="Second receipt printer for Checheche",
                body="Collections at Checheche have doubled – please arrange a second printer.", priority="HIGH")
        mm.send(u["treasurer"], kind="INFO", to_department="TECH", subject="Roads budget vote at 82% utilisation",
                body="For information: vote 0410 (roads maintenance) is 82% spent with four months remaining.")

    def _demo_more_areas(self, u):
        """More growth points / business centres with shops at every stage of payment,
        so the areas overview shows a realistic picture (demo only)."""
        import random
        from datetime import date, timedelta

        from finance import services as fin
        from finance.models import Bill, Licence, Property, RevenueHead, TradingArea

        rnd = random.Random(2026)
        today = timezone.localdate()
        levy = RevenueHead.objects.get(code="DEV-LEVY")
        shop_lic = RevenueHead.objects.get(code="LIC-SHOP")
        places = [("Chisumbanje Business Centre", "SC", 9), ("Chibuwe Business Centre", "SC", 7), ("Birchenough Bridge Growth Point", "GP", 8),
                  ("Mutema Business Centre", "SC", 6), ("Middle Sabi Business Centre", "SC", 5), ("Tanganda Business Centre", "SC", 4),
                  ("Rimbi Business Centre", "SC", 5), ("Mahenye Business Centre", "SC", 4)]
        trades = ["General Dealer", "Butchery", "Bottle Store", "Hardware", "Grinding Mill", "Bakery", "Pharmacy", "Tailoring", "Hair Salon",
                  "Fast Foods", "Agro-dealer", "Phone Shop"]
        surnames = ["Moyo", "Sithole", "Dube", "Ncube", "Mlambo", "Chikore", "Gumbo", "Mapfumo", "Zhou", "Sibanda", "Mutasa", "Chari",
                    "Nyathi", "Marufu", "Matanda", "Mhlanga", "Mukwena", "Chipunza", "Rusere", "Dhliwayo"]
        cashier = u["collector"]
        for n, (name, kind, count) in enumerate(places):
            area = TradingArea.objects.create(name=name, kind=kind)
            for i in range(count):
                owner = f"{rnd.choice(['T.', 'R.', 'S.', 'M.', 'P.', 'K.', 'G.'])} {rnd.choice(surnames)}"
                biz = f"{owner.split()[1]} {rnd.choice(trades)}"
                acc = ClientAccount.objects.create(name=owner, account_type="IND", phone=f"07{rnd.randint(71, 78)}{rnd.randint(100000, 999999)}")
                prop = Property.objects.create(account=acc, area=area, location=name, stand_number=f"{name[:2].upper()}{i + 1}", business_name=biz,
                                               land_use="COM", monthly_rates=Decimal("0"), valuation=Decimal("15000"))
                bill = Bill.objects.create(account=acc, property=prop, revenue_head=levy, amount=Decimal("45"),
                                           description=f"Shop levy {today.year} – {biz}", due_date=date(today.year, 3, 31), period=str(today.year))
                roll = rnd.random()
                if roll < 0.5:  # fully paid with a valid licence
                    fin.issue_receipt(cashier, revenue_head=levy, amount=Decimal("45"), account=acc, bill=bill, channel="FIELD")
                    Licence.objects.create(account=acc, property=prop, business_name=biz, premises=f"Stand {prop.stand_number}, {name}",
                                           status=Licence.Status.ISSUED, fee=Decimal("60"), revenue_head=shop_lic,
                                           issue_date=fin.licence_period(today)[0] + timedelta(days=14), expiry_date=fin.licence_period(today)[1])
                elif roll < 0.7:  # part paid
                    fin.issue_receipt(cashier, revenue_head=levy, amount=Decimal(rnd.choice(["15", "20", "30"])), account=acc, bill=bill, channel="FIELD")
                    Licence.objects.create(account=acc, property=prop, business_name=biz, premises=f"Stand {prop.stand_number}, {name}",
                                           status=Licence.Status.ISSUED, fee=Decimal("60"), revenue_head=shop_lic,
                                           issue_date=fin.licence_period(today)[0] + timedelta(days=31), expiry_date=fin.licence_period(today)[1])
                elif roll < 0.85:  # levy paid but licence expired last year
                    fin.issue_receipt(cashier, revenue_head=levy, amount=Decimal("45"), account=acc, bill=bill, channel="FIELD")
                    Licence.objects.create(account=acc, property=prop, business_name=biz, premises=f"Stand {prop.stand_number}, {name}",
                                           status=Licence.Status.EXPIRED, fee=Decimal("60"), revenue_head=shop_lic,
                                           issue_date=fin.licence_period(fin.licence_period(today)[0] - timedelta(days=1))[0] + timedelta(days=9),
                                           expiry_date=fin.licence_period(today)[0] - timedelta(days=1))
                # else: nothing paid, no licence

    def _demo_farms_and_intern(self, u):
        """Demo farms (farm levy $5 a hectare) and work given to the Technical Services intern."""
        from finance import services as fin
        from finance.models import ClientAccount as Acc, Property, RevenueHead
        from workflow import services as wf

        farms = [("Chako Estates (Pvt) Ltd", "CORP", "Middle Sabi", "MS-F12", 120), ("S. Mlambo", "IND", "Middle Sabi", "MS-F31", 8),
                 ("Tanganda Farmers Co-operative", "CORP", "Tanganda", "TG-F4", 45), ("R. Dhliwayo", "IND", "Chibuwe", "CB-F9", 12.5)]
        for name, kind, place, number, ha in farms:
            acc = Acc.objects.create(name=name, account_type="FARM" if kind == "CORP" else "IND", phone=f"07724{ha * 10:05.0f}")
            Property.objects.create(account=acc, location=f"{place} farms", stand_number=number, land_use="AGR", hectares=Decimal(str(ha)))
        year = timezone.localdate().year
        fin.run_levy_billing(u["treasurer"], RevenueHead.objects.get(code="FARM-LEVY"), year)
        first = Property.objects.get(stand_number="MS-F31")
        bill = first.bills.first()
        fin.issue_receipt(u["collector"], revenue_head=bill.revenue_head, amount=bill.amount, account=first.account, bill=bill, channel="FIELD")
        for title, desc, due in (("Survey culvert sites – Ward 7", "Measure and photograph the 4 culverts on the Chipinge–Checheche road.", 5),
                                 ("Update the road condition register", "Enter last week's inspection notes into the register.", 9)):
            wf.create_task(u["engineer"], title=title, description=desc, assigned_to=u["intern"], department="TECH",
                           due_date=timezone.localdate() + timezone.timedelta(days=due))

    def _demo_social(self, u):
        """Demo CAMPFIRE, natural resources, farms, water points and fines (illustrative only)."""
        from datetime import timedelta

        from finance import services as fin
        from finance.models import ClientAccount as Acc, Offence
        from social import services as sv
        from social.models import Farm, HuntingQuota, ResourcePermit, WaterPoint, WildlifeRecord

        today = timezone.localdate()
        nro = u["natres.officer"]
        for sp, rt, ward, place, n, days in (("ELEPHANT", "AERIAL", 29, "Save Valley boundary, Mahenye", 46, 60), ("BUFFALO", "AERIAL", 29, "Mahenye", 120, 60),
                                             ("HIPPO", "GROUND", 25, "Save River, Chisumbanje", 18, 30), ("CROC", "GROUND", 25, "Save River pools", 35, 30),
                                             ("LION", "SIGHTING", 29, "Mahenye ward 29 – cattle kraal", 3, 8), ("ELEPHANT", "PAC", 25, "Chinyamukwakwa fields", 5, 4),
                                             ("KUDU", "POACHING", 26, "Tamandai – 6 snares removed", 1, 2), ("IMPALA", "CAMERA", 29, "Mahenye camp", 22, 12)):
            WildlifeRecord.objects.create(species=sp, record_type=rt, ward=ward, location=place, count=n, date=today - timedelta(days=days),
                                          recorded_by=nro, created_by=nro)
        quotas = {}
        for sp, ward, conc, q, fee in (("ELEPHANT", 29, "Mahenye CAMPFIRE area", 3, 25000), ("BUFFALO", 29, "Mahenye CAMPFIRE area", 8, 3500),
                                       ("LEOPARD", 29, "Mahenye CAMPFIRE area", 2, 5500), ("CROC", 25, "Save River", 4, 2500),
                                       ("HIPPO", 25, "Save River", 2, 3000)):
            quotas[sp] = HuntingQuota.objects.create(year=today.year, species=sp, ward=ward, concession=conc, quota=q, trophy_fee=Decimal(fee),
                                                     created_by=nro)
        operator = Acc.objects.create(name="Save Valley Safaris (Pvt) Ltd", account_type="BUS", phone="0772551100", email="bookings@example.com")
        h1 = sv.book_hunt(nro, quota=quotas["BUFFALO"], operator=operator, client_name="J. Miller", client_nationality="USA",
                          professional_hunter="T. Hove", hunt_date=today - timedelta(days=20))
        sv.hunt_action(nro, h1, "hunted", trophy_details="Bull, 42 inch spread")
        fin.issue_receipt(u["collector"], revenue_head=h1.bill.revenue_head, amount=h1.trophy_fee, account=operator, bill=h1.bill,
                          method="BANK", reference="RTGS-SVS-118")
        h2 = sv.book_hunt(nro, quota=quotas["ELEPHANT"], operator=operator, client_name="H. Schmidt", client_nationality="Germany",
                          professional_hunter="T. Hove", hunt_date=today - timedelta(days=6))
        sv.hunt_action(nro, h2, "hunted", trophy_details="Bull, tusks 28 kg / 26 kg")
        sv.book_hunt(nro, quota=quotas["CROC"], operator=operator, client_name="P. Novak", client_nationality="Czech Republic",
                     hunt_date=today + timedelta(days=12))
        sand_co = Acc.objects.create(name="Mutema Builders & Sand Supply", account_type="BUS", phone="0773441200")
        p1 = ResourcePermit.objects.create(permit_type="SAND", holder=sand_co, ward=12, location="Musikavanhu river bed, Mutema", unit="M3",
                                           quantity_allowed=Decimal("200"), unit_fee=Decimal("3"), valid_from=today - timedelta(days=30),
                                           valid_to=today + timedelta(days=150), ema_reference="EMA/MAN/SND/2026/044", applied_by=nro, created_by=nro,
                                           purpose="Building sand for sale", vehicle_reg="ACX4471", vehicle_type="TRUCK", driver_name="Farai Sithole",
                                           driver_id="14-221345 F 14", driver_phone="0773118842", destination="Chipinge town",
                                           conditions="Max depth 1.5 m; no extraction within 50 m of the bridge; rehabilitate pits monthly.")
        sv.decide_permit(u["social.director"], p1, "approve", "EMA approval seen")
        p1.refresh_from_db()
        fin.issue_receipt(u["collector"], revenue_head=p1.bill.revenue_head, amount=p1.fee, account=sand_co, bill=p1.bill)
        for d, q, reg in ((20, "12", "ACX 4471"), (12, "12", "ACX 4471"), (3, "18", "AEF 2290")):
            sv.record_extraction(nro, p1, quantity=q, date=today - timedelta(days=d), vehicle_reg=reg, destination="Chipinge town")
        miner = Acc.objects.create(name="Tanganda Gold Syndicate", account_type="BUS", phone="0779120033")
        ResourcePermit.objects.create(permit_type="MINING", holder=miner, ward=8, location="Tanganda – claim TG/14", unit="MONTH",
                                      quantity_allowed=Decimal("6"), unit_fee=Decimal("75"), valid_from=today, valid_to=today + timedelta(days=180),
                                      ema_reference="MMCZ/PRO/2026/310", applied_by=nro, created_by=nro)
        timber = Acc.objects.create(name="Chipinge Timbers", account_type="BUS", phone="0772339900")
        p3 = ResourcePermit.objects.create(permit_type="TIMBER", holder=timber, ward=3, location="Chirinda forest buffer block C", unit="M3",
                                           quantity_allowed=Decimal("40"), unit_fee=Decimal("12"), valid_from=today, valid_to=today + timedelta(days=90),
                                           ema_reference="FC/HAR/2026/017", applied_by=nro, created_by=nro,
                                           purpose="Sawmill logs", vehicle_reg="AFB2317", vehicle_type="TRUCK", driver_name="Joseph Mutasa",
                                           destination="Chipinge Timbers sawmill")
        sv.decide_permit(u["social.director"], p3, "approve", "Forestry Commission harvesting plan attached")
        farms = [("Chako Estates", "Chako Estates (Pvt) Ltd", "MS-F12", 22, "Middle Sabi farms", 120, "ESTATE", "PLANT", "Macadamia, coffee", 0, 0, 80),
                 ("Mlambo Plot 31", "S. Mlambo", "MS-F31", 22, "Middle Sabi farms", 8, "IRRIG", "CROPS", "Wheat, maize, sugar beans", 6, 10, 8),
                 ("Tanganda Co-op Farm 4", "Tanganda Farmers Co-operative", "TG-F4", 8, "Tanganda farms", 45, "A2", "MIXED", "Tea, maize", 60, 40, 10),
                 ("Dhliwayo A1 plot", "R. Dhliwayo", "CB-F9", 25, "Chibuwe farms", 12.5, "A1", "MIXED", "Cotton, sorghum", 14, 22, 0)]
        for name, owner, number, ward, place, ha, ftype, act, crops, cattle, goats, irr in farms:
            acc = Acc.objects.filter(name=owner).first()
            prop = acc.properties.filter(stand_number=number).first() if acc else None
            f = Farm(name=name, owner=acc, farm_number=number, ward=ward, location=place, hectares=Decimal(str(ha)), farm_type=ftype, activity=act,
                     main_crops=crops, cattle=cattle, goats_sheep=goats, irrigated_hectares=Decimal(irr), created_by=nro)
            f.property = prop
            f.save()
        eho = u["eho"]
        for name, kind, ward, village, hh, status, days in (("Chibuwe Primary School borehole", "BOREHOLE", 25, "Chibuwe", 140, "WORKING", 40),
                                                             ("Mahenye clinic solar borehole", "SOLAR", 29, "Mahenye", 220, "WORKING", 15),
                                                             ("Chinyamukwakwa village well", "WELL", 25, "Chinyamukwakwa", 60, "BROKEN", 210),
                                                             ("Checheche piped scheme", "PIPED", 22, "Checheche", 900, "REPAIR", 3),
                                                             ("Tamandai bush pump", "BOREHOLE", 26, "Tamandai", 85, "DRY", 95)):
            WaterPoint.objects.create(name=name, point_type=kind, ward=ward, village=village, households_served=hh, status=status,
                                      last_serviced=today - timedelta(days=days), committee_contact="Chair – 077x xxx xxx", created_by=eho,
                                      notes="Pump rods rusted – parts requested" if status == "BROKEN" else "")
        fines = [(u["natres.officer"], "NR-01", "B. Ncube", "63-555123B13", "0774112233", "Save River bridge – 2 loads", "ADG 1180"),
                 (u["eho"], "HLT-01", "Mai Rudo fast foods", "", "0771009988", "Checheche rank", ""),
                 (u["collector"], "TRD-02", "K. Dube", "", "0778667700", "Chipinge CBD pavement", "")]
        issued = []
        for officer, code, name, nid, phone, place, reg in fines:
            issued.append(fin.issue_fine(officer, offence=Offence.objects.get(code=code), offender_name=name, national_id=nid, phone=phone,
                                         location=place, vehicle_reg=reg))
        fin.issue_receipt(u["collector"], revenue_head=issued[2].bill.revenue_head, amount=issued[2].amount, account=issued[2].account,
                          bill=issued[2].bill)

    def _demo_charter_registers(self, u):
        """Demo roads, lights, work orders, registry files, health inspections, ablutions / waste, schools & clinics, and leave
        at different approval steps (illustrative only)."""
        from datetime import timedelta

        from departments import leave as lv
        from departments import registers as rg
        from departments.models import LeaveRequest, PublicLight, RecordFile, Road, WorkOrder
        from social.models import HealthInspection, SanitationFacility, SocialFacility

        today = timezone.localdate()
        eng, tech = u["engineer"], u["tech.officer"]
        roads = {}
        for name, no, ward, a, b, km, surf, cond, days in (("Chipinge – Checheche road (district section)", "D-101", 22, "Chipinge", "Checheche", 58, "TAR", "FAIR", 200),
                                                            ("Checheche – Chibuwe road", "D-114", 25, "Checheche", "Chibuwe", 24, "GRAVEL", "POOR", 400),
                                                            ("Mutema – Rimbi road", "D-131", 12, "Mutema", "Rimbi", 18, "GRAVEL", "GOOD", 60),
                                                            ("Mahenye access road", "D-140", 29, "Chilonga turn-off", "Mahenye", 31, "EARTH", "IMPASSABLE", 700)):
            roads[no] = Road.objects.create(name=name, road_number=no, ward=ward, start_point=a, end_point=b, length_km=km, surface=surf, condition=cond,
                                            last_graded=today - timedelta(days=days), bridges_culverts=3, created_by=eng)
        lights = []
        for kind, place, ward, pole, status in (("HIGHMAST", "Checheche growth point – bus terminus", 22, "HM-01", "WORKING"),
                                               ("HIGHMAST", "Chisumbanje business centre", 25, "HM-04", "FAULTY"),
                                               ("STREET", "Chipinge – Checheche road, Checheche turn-off", 22, "SL-118", "VANDAL"),
                                               ("SOLAR", "Birchenough Bridge market", 30, "SS-07", "WORKING")):
            lights.append(PublicLight.objects.create(light_type=kind, location=place, ward=ward, pole_number=pole, status=status,
                                                     last_checked=today - timedelta(days=12), created_by=tech))
        w1 = WorkOrder.objects.create(kind="ROAD", title="Grade and reshape Checheche – Chibuwe road (km 0–8)", location="Checheche – Chibuwe road", ward=25,
                                      road=roads["D-114"], assigned_to=tech, due_date=today + timedelta(days=10), created_by=eng)
        rg.work_action(tech, w1, "start", notes="Grader and water bowser on site")
        w2 = WorkOrder.objects.create(kind="LIGHT", title="Replace lamp and ballast – high-mast HM-04", location="Chisumbanje business centre", ward=25,
                                      light=lights[1], assigned_to=tech, due_date=today + timedelta(days=3), created_by=eng)
        rg.work_action(tech, w2, "done", notes="New 400 W lamp and ballast fitted, tested at dusk", materials="400 W lamp, ballast", labour_days="1",
                       cost="320")
        WorkOrder.objects.create(kind="DRAIN", title="Clear blocked culvert at Mutema clinic", location="Mutema clinic", ward=12, road=roads["D-131"],
                                 assigned_to=u["intern"], due_date=today + timedelta(days=5), created_by=eng)
        reg = u["registry"]
        for no, title, dept, cat, loc, conf in (("ADM/HR/014", "Personnel files A – M", "ADMIN", "Personnel", "Cabinet 3, drawer 1", True),
                                                ("FIN/STD/221", "Checheche stand allocations 2019–2026", "FINANCE", "Stands", "Shelf B4", False),
                                                ("ADM/CNL/2026", "Full council minutes 2026", "ADMIN", "Council minutes", "Strong room", False),
                                                ("TECH/RD/101", "D-101 road rehabilitation contract", "TECH", "Contracts", "Shelf C1", False)):
            RecordFile.objects.create(file_number=no, title=title, department=dept, category=cat, location=loc, confidential=conf,
                                      retain_until=today.replace(year=today.year + 7), created_by=reg)
        rg.record_action(reg, RecordFile.objects.get(file_number="TECH/RD/101"), "lend", borrower=eng.pk, due_back=today + timedelta(days=5))
        eho = u["eho"]
        for prem, kind, owner, ward, place, score, result, findings, fu in (
                ("Checheche Fast Foods", "FOOD", "Mai Rudo", 22, "Checheche rank", 58, "FOLLOWUP", "No running water at the wash basin; food handlers' certificates expired.", 14),
                ("Chisumbanje butchery", "BUTCHERY", "T. Matanda", 25, "Chisumbanje BC", 82, "PASS", "Cold room 3 °C, clean. Keep the fly screens closed.", None),
                ("Chibuwe slaughter slab", "ABATTOIR", "Council", 25, "Chibuwe", 34, "FAIL", "Effluent running into the stream – slab closed until drainage is fixed.", 7),
                ("Mahenye Primary School", "SCHOOL", "Ministry of Education", 29, "Mahenye", 75, "PASS", "Toilets adequate; hand-washing station needs soap.", None)):
            HealthInspection.objects.create(premises=prem, premises_type=kind, owner=owner, ward=ward, location=place, score=score, result=result,
                                            findings=findings, date=today - timedelta(days=3), inspector=eho, created_by=eho,
                                            follow_up_date=today + timedelta(days=fu) if fu else None)
        for name, kind, ward, place, status, days, coll in (("Checheche bus terminus toilets", "ABLUTION", 22, "Checheche", "NEEDS", 2, ""),
                                                            ("Chipinge CBD skip – market", "REFUSE", 1, "Chipinge market", "GOOD", 1, "Mon & Thu"),
                                                            ("Checheche dumpsite", "DUMPSITE", 22, "Checheche – 3 km east", "BLOCKED", 30, ""),
                                                            ("Birchenough Bridge market toilets", "ABLUTION", 30, "Birchenough Bridge", "GOOD", 1, "")):
            SanitationFacility.objects.create(name=name, kind=kind, ward=ward, location=place, status=status, last_serviced=today - timedelta(days=days),
                                              collection_days=coll, created_by=eho)
        so = u["social.officer"]
        for name, kind, ward, place, pop, rooms, cond, needs in (
                ("Chinyamukwakwa Primary School", "PRIMARY", 25, "Chinyamukwakwa", 860, 12, "POOR", "4 classroom block, 2 staff houses, borehole repair"),
                ("Mahenye Clinic", "CLINIC", 29, "Mahenye", 9400, 8, "FAIR", "Maternity waiting shelter, solar power for the fridge"),
                ("Checheche High School", "SECONDARY", 22, "Checheche", 1240, 22, "BUILDING", "Science laboratory under construction (CDF)"),
                ("Tamandai ECD centre", "ECD", 26, "Tamandai", 85, 2, "POOR", "Roofing, child-friendly toilets")):
            SocialFacility.objects.create(name=name, kind=kind, ward=ward, location=place, population_served=pop, classrooms_or_beds=rooms, condition=cond,
                                          needs=needs, responsible_authority="Ministry" if kind != "ECD" else "Community", created_by=so)
        # housing: stand applications at the growth points (Growth Point Manager)
        from departments import services as dsv
        from departments.models import StandApplication

        gp = u["growthpoint"]
        for name, nid, phone, kind, place, ward, act in (("Tendai Mapfumo", "63-221144K63", "0772110022", "RES", "Checheche growth point", 22, "allocate"),
                                                         ("Rufaro Sithole", "63-998877R63", "0773220011", "RES", "Checheche growth point", 22, "shortlist"),
                                                         ("Kudakwashe Moyo", "14-554433K14", "0774330022", "COM", "Birchenough Bridge growth point", 30, ""),
                                                         ("Mai Chipo Ncube", "63-776655C63", "0775440033", "RES", "Chisumbanje growth point", 25, "")):
            st = StandApplication.objects.create(applicant_name=name, national_id=nid, phone=phone, stand_type=kind, preferred_location=place,
                                                 ward=ward, created_by=gp)
            if act == "allocate":
                dsv.stand_action(gp, st, "shortlist")
                from finance.models import TradingArea

                che = TradingArea.objects.filter(name__icontains="Checheche").first()
                dsv.stand_action(gp, st, "approve", area=che.pk if che else None, price="1200", note="Serviced residential stand, 300 m²")
                st.refresh_from_db()
                from finance import services as fin
                fin.issue_receipt(u["cashier"], revenue_head=st.deposit_bill.revenue_head, amount=Decimal("720"), account=st.account,
                                  bill=st.deposit_bill, payer_name=name, method="BANK", reference="CBZ-DEP-77120")  # 60 % paid: stand allocated
            elif act:
                dsv.stand_action(gp, st, act)
        # leave at each approval step
        def apply(user, start, days, kind="ANNUAL", reason=""):
            r = LeaveRequest.objects.create(employee=user, leave_type=kind, start_date=today + timedelta(days=start),
                                            end_date=today + timedelta(days=start + days), reason=reason, created_by=user)
            lv.submit(r)
            r.refresh_from_db()
            return r
        a = apply(u["eho"], 14, 4, reason="Family wedding in Mutare")                         # waiting for the Director of Social Services
        b = apply(u["tech.officer"], 21, 6, reason="Annual leave")                            # Engineer approved → waiting for HR
        lv.decide(eng, b, True, "Grader work will be done by then")
        c = apply(u["cashier"], 30, 2, reason="Graduation")                                    # HOD + HR approved → waiting for CEO
        lv.decide(u["treasurer"], c, True, "Relief cashier arranged")
        lv.decide(u["hr.officer"], c, True, "Days available")
        d = apply(u["registry"], 9, 1, kind="COMPASS", reason="Funeral")                       # fully approved
        for who in (u["admin.officer"], u["hr.officer"], u["ceo"]):
            d.refresh_from_db()
            if d.status == "PENDING":
                lv.decide(who, d, True, "Condolences")

    def _demo_admin(self, u):
        """Demo land bank, stakeholder meetings, public notices, audit plan and a resident's sand permit (illustrative only)."""
        from datetime import timedelta

        from departments.models import AuditEngagement, Engagement, LandParcel, PublicNotice
        from social import services as sv

        today = timezone.localdate()
        lo = u["land.officer"]
        for no, name, ward, loc, ha, use, status, stands in (("CRDC/LP/014", "Checheche extension phase 2", 22, "Checheche growth point", 38, "RES", "PLANNED", 420),
                                                             ("CRDC/LP/015", "Checheche light industrial site", 22, "Checheche – Chipinge road", 12, "IND", "VACANT", 40),
                                                             ("CRDC/LP/021", "Birchenough Bridge market extension", 30, "Birchenough Bridge", 2.5, "COM", "ALLOCATED", 24),
                                                             ("CRDC/LP/033", "Chisumbanje clinic site", 25, "Chisumbanje", 1.2, "INST", "RESERVED", 0),
                                                             ("CRDC/LP/040", "Mutema open space", 12, "Mutema business centre", 0.8, "OPEN", "ENCROACHED", 0)):
            LandParcel.objects.create(parcel_number=no, name=name, ward=ward, location=loc, hectares=ha, land_use=use, status=status, stands_planned=stands,
                                      survey_diagram=f"GP {no[-3:]}/2024" if status != "VACANT" else "", created_by=lo,
                                      notes="Informal structures being put up – notice served" if status == "ENCROACHED" else "")
        li = u["liaison"]
        for title, kind, days, ward, venue, att, issues, res, status in (
                ("Ward 22 WADCO meeting", "WARD", -9, 22, "Checheche hall", 46, "Refuse collection at the rank; stand allocation waiting list",
                 "Refuse skip to be moved; Growth Point Manager to publish the waiting list", "FOLLOWUP"),
                ("2027 budget consultation – Chibuwe", "BUDGET", -20, 25, "Chibuwe Primary School", 132, "Road D-114, borehole repairs, clinic staff houses",
                 "Priorities captured for the 2027 budget", "HELD"),
                ("Chief Musikavanhu – traditional leaders' meeting", "TRAD", 6, 12, "Chief's court, Mutema", 0, "", "", "PLANNED"),
                ("World Vision WASH partners' meeting", "PARTNER", 13, None, "Council boardroom", 0, "", "", "PLANNED")):
            Engagement.objects.create(title=title, kind=kind, date=today + timedelta(days=days), ward=ward, venue=venue, attendance=att, issues_raised=issues,
                                      resolutions=res, status=status, officer=li, created_by=li)
        for title, cat, body, ward, until in (
                ("Water interruption – Checheche, Friday", "WATER", "Water supply to Checheche growth point will be off on Friday 08:00–16:00 while the main pump is repaired.", 22, 7),
                ("2027 budget consultation meetings", "MEETING", "Residents are invited to the ward budget consultation meetings. See the schedule at your ward centre or the council offices.", None, 30),
                ("Shop licences – renew by 31 January", "DEADLINE", "All shop and business licences expire on 31 December. Pay the licence fee, lease and levy in the app and your licence is issued automatically.", None, 60),
                ("Cholera alert – boil drinking water", "HEALTH", "Cases reported in a neighbouring district. Boil or treat drinking water, wash hands with soap and report diarrhoea cases to the nearest clinic.", None, 21)):
            PublicNotice.objects.create(title=title, category=cat, body=body, ward=ward, expires_on=today + timedelta(days=until), posted_by=li, created_by=li)
        ca = u["chief.auditor"]
        for title, kind, dept, q, who, status, concl in (
                ("Revenue collection & cash-ups", "FIN", "FINANCE", f"{today.year}-Q4", "auditor", "FIELDWORK", ""),
                ("Payroll & PAYE compliance", "COMP", "FINANCE", f"{today.year}-Q4", "chief.auditor", "PLANNED", ""),
                ("CAMPFIRE revenue sharing to wards", "PERF", "SOCIAL", f"{today.year}-Q3", "auditor", "DONE",
                 "Community shares paid within 30 days in 9 of 10 cases; one ward paid late – recommend quarterly reconciliations."),
                ("Fuel & vehicle usage", "STOCK", "TECH", f"{today.year + 1}-Q1", "auditor", "PLANNED", "")):
            AuditEngagement.objects.create(title=title, audit_type=kind, department=dept, quarter=q, auditor=u[who], status=status, conclusion=concl,
                                           created_by=ca)
        # a resident applies for a sand permit in the client app
        resident = u["resident"]
        acc = resident.client_accounts.first()
        if acc:
            demo = sv.client_apply_permit(resident, holder=acc, permit_type="SAND", location="Musikavanhu river, Mutema – collection point 3",
                                          quantity=6, ward=12, days=30, purpose="Building a house – 2 loads",
                                          vehicle_reg="ABZ 1234", vehicle_type="TRACTOR", driver_name="Tapiwa Dube", driver_id="14-998877 K 14",
                                          driver_phone="0771555012", destination="Stand 214, Gaza, Chipinge")
            # paid in the app (EcoCash) – issued at once, ready to show the sand monitor
            from finance import services as fin_sv
            from finance.models import Receipt

            fin_sv.issue_receipt(u["cashier"], revenue_head=demo.bill.revenue_head, amount=str(demo.fee), account=acc, bill=demo.bill,
                                 method=Receipt.Method.ECOCASH, reference="MP261203.0915.D04411")
        from departments.services import apply_for_stand
        from finance import services as fin
        from finance.models import Property

        # a renter: runs a bottle store in a shop owned by someone else – own account, linked as tenant
        User = get_user_model()
        renter, _ = User.objects.get_or_create(username="tenant", defaults=dict(first_name="Farai", last_name="Mutasa", phone="0773556677",
                                                                               national_id="63-778899F63", user_type=User.UserType.CLIENT, ward=22))
        renter.set_password("Chipinge@2026")
        renter.save()
        shop = Property.objects.filter(stand_number="B13").first()
        if shop:
            claim = fin.submit_claim(renter, stand_number="B13", area=shop.area, business_name="Farai's Bottle Store", claim_type="RENT",
                                     notes="Renting from Tendai Sibanda since March 2026")
            fin.decide_claim(u["cashier"], claim, True, note="Lease agreement seen")
        # the renter also applies for a residential stand of their own (waiting-list fee to pay)
        apply_for_stand(renter, stand_type="RES", preferred_location="Checheche growth point – extension phase 2", ward=22)

    def _demo_payroll(self, u):
        """Demo salaries and two months of payroll (illustrative amounts only – not real council salaries)."""
        from payroll import services as pr
        from payroll.models import Payslip

        User = get_user_model()
        bands = {"EXEC": ("D1", 2800), "HEAD": ("C2", 1800), "OFFICER": ("B3", 1000), "CLERK": ("A4", 650)}
        for user in User.objects.filter(user_type=User.UserType.STAFF, is_active=True).exclude(role=""):
            grade, basic = ("INT", 250) if user.role == "INTERN" else bands.get(user.level or "OFFICER", ("B3", 1000))
            basic = Decimal(basic)
            payer = u["accountant"] if user.pk != u["accountant"].pk else u["treasurer"]
            pr.update_salary(payer, user, grade=grade, basic_salary=basic, housing_allowance=(basic * Decimal("0.15")).quantize(Decimal("1")),
                             transport_allowance=Decimal("80"), paye=(basic * Decimal("0.12")).quantize(Decimal("1")), nssa=Decimal("27"),
                             pension=(basic * Decimal("0.06")).quantize(Decimal("1")), medical_aid=Decimal("25"), payment_method="EFT",
                             bank_name="CBZ Bank Chipinge", bank_account=f"01{user.pk:04d}77{user.pk:03d}")
        today = timezone.localdate()
        prev = (today.replace(day=1) - timezone.timedelta(days=1))
        for (y, m), paid_share in (((prev.year, prev.month), 1.0), ((today.year, today.month), 0.0)):
            pr.run_payroll(u["accountant"], y, m)
            pr.approve_payroll(u["treasurer"], y, m)
            pr.approve_payroll(u["ceo"], y, m)          # the Treasurer's own payslip
            for n, slip in enumerate(Payslip.objects.filter(year=y, month=m, status="APPROVED").order_by("employee__username")):
                payer = u["exp.clerk"] if slip.employee_id != u["exp.clerk"].pk else u["treasurer"]
                if paid_share == 1.0:
                    amount = slip.net if n % 5 else (slip.net / 2).quantize(Decimal("0.01"))    # a few people only half paid last month
                elif n % 3 == 0:
                    amount = (slip.net * Decimal("0.6")).quantize(Decimal("0.01"))             # this month: some advances
                else:
                    continue
                pr.pay_payslip(payer, slip, amount=amount, method="EFT", reference=f"RTGS-SAL-{y}{m:02d}-{n + 1:03d}")
