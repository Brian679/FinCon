"""Business centres with residential / industrial sections, farms with their farmers, and the printable licence that a paid
licence fee produces – from the client app payment through the account balance to the licence."""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import Client
from rest_framework.test import APIClient

from finance import services as fs
from finance.models import Bill, Licence, Property, RevenueHead, TradingArea
from social.models import Farm

from .base import CouncilTestCase

PW = "Chipinge@2026"


class CentresFarmsLicencesTests(CouncilTestCase):
    def web(self, username):
        c = Client()
        c.login(username=username, password=PW)
        return c

    def api(self, username, app="council"):
        c = APIClient()
        r = c.post("/api/v1/auth/login/", {"username": username, "password": PW, "app": app}, format="json")
        c.credentials(HTTP_AUTHORIZATION=f"Bearer {r.data['access']}")
        return c

    def test_residential_and_industrial_areas_belong_to_their_business_centre(self):
        centre = TradingArea.objects.get(name="Checheche Growth Point")
        res = TradingArea(name="Checheche Test Residential", kind="RES")
        with self.assertRaises(ValidationError):
            res.full_clean()                                   # a residential area needs its centre
        res.parent = centre
        res.full_clean()
        res.save()
        bad = TradingArea(name="Nested", kind="IND", parent=res)
        with self.assertRaises(ValidationError):
            bad.full_clean()                                   # not under another section
        before = next(r for r in fs.area_overview()[0] if r["area"] == centre)
        p = Property.objects.create(account=self.acc, area=res, stand_number="CH-R900", location=res.name, land_use="RES", monthly_rates=Decimal("10"))
        Bill.objects.create(account=self.acc, property=p, revenue_head=RevenueHead.objects.get(code="RES-LEVY"), amount=Decimal("120"),
                            description="Residential levy", due_date=p.created_at.date())
        rows, _t = fs.area_overview()
        row = next(r for r in rows if r["area"] == centre)
        self.assertEqual(row["shops"], before["shops"] + 1)       # the section's stands count under the centre
        self.assertNotIn(res, [r["area"] for r in rows])          # sections are not separate lines
        self.assertIn(res, row["sections"])
        w = self.web("treasurer")
        page = w.get(f"/staff/finance/areas/{centre.pk}/")
        self.assertContains(page, "Checheche Test Residential")
        self.assertContains(page, "CH-R900")
        only = w.get(f"/staff/finance/areas/{centre.pk}/?section={res.pk}")
        self.assertContains(only, "CH-R900")
        self.assertRedirects(w.get(f"/staff/finance/areas/{res.pk}/"), f"/staff/finance/areas/{centre.pk}/?section={res.pk}",
                             fetch_redirect_response=False)

    def test_farms_list_their_farmers_and_farm_levy(self):
        scheme = TradingArea.objects.create(name="Test Irrigation Scheme", kind="FARM", ward=25)
        acc_ids = []
        for i, ha in enumerate((5, 7, 10), start=1):
            acc = self.acc.__class__.objects.create(name=f"Farmer {i}", account_type="FARM", phone=f"077100000{i}")
            acc_ids.append(acc.pk)
            Farm(name=f"Plot {i}", owner=acc, farm_number=f"TS-P{i}", scheme=scheme, hectares=Decimal(ha), created_by=self.user("natres.officer")).save()
        plots = Farm.objects.filter(scheme=scheme)
        self.assertEqual(plots.count(), 3)
        self.assertTrue(all(f.property.area_id == scheme.pk and f.location == scheme.name for f in plots))
        fs.run_levy_billing(self.user("treasurer"), RevenueHead.objects.get(code="FARM-LEVY"), 2026)
        self.assertEqual(sum(f.property.bills.get().amount for f in plots), Decimal("110.00"))     # $5 x (5 + 7 + 10) ha
        self.assertNotIn(scheme, [r["area"] for r in fs.area_overview()[0]])                         # farms are not business centres
        w = self.web("natres.officer")
        board = w.get("/staff/social/farms/")
        self.assertContains(board, "Test Irrigation Scheme")
        detail = w.get(f"/staff/social/farms/scheme/{scheme.pk}/")
        for i in (1, 2, 3):
            self.assertContains(detail, f"TS-P{i}")
        self.assertContains(detail, "110.00")
        pulled = self.api("natres.officer").post("/api/v1/sync/pull/", {"cursors": {}}, format="json").data["entities"]
        self.assertIn(str(scheme.pk), {a["id"] for a in pulled["trading_areas"]["items"]})
        mine = [f for f in pulled["farms"]["items"] if f["farm_number"].startswith("TS-")]
        self.assertEqual(len(mine), 3, mine[:1])
        self.assertTrue(all(str(f["scheme"]) == str(scheme.pk) for f in mine))

    def test_online_payment_lowers_the_balance_issues_the_licence_and_prints_it(self):
        resident = self.user("resident")
        lic = fs.apply_licence(resident, account=self.acc, licence_type="HAWKER", business_name="Mhlanga Fresh Produce", premises="Chipinge market bay 4")
        if lic.status == Licence.Status.INSPECTION:
            fs.inspect_licence(self.user("eho"), lic, True, "Stall clean, scale verified")
        if lic.status in (Licence.Status.APPLIED, Licence.Status.INSPECTED):
            fs.decide_licence(self.user("treasurer"), lic, True, fee=Decimal("25"))
        lic.refresh_from_db()
        fee = lic.bill.amount
        self.assertEqual(lic.status, Licence.Status.APPROVED)
        self.acc.refresh_from_db()
        owed = self.acc.balance
        app = self.api("resident", "client")
        p = app.post("/api/v1/payments/", {"account": str(self.acc.pk), "bill": str(lic.bill_id), "amount": str(fee), "method": "ECOCASH",
                                           "phone": "0771234567"}, format="json")
        self.assertEqual(p.status_code, 201, p.content)
        done = app.post(f"/api/v1/payments/{p.data['reference']}/", {"action": "confirm"}, format="json").data
        self.assertEqual(done["status"], "PAID")
        self.acc.refresh_from_db()
        lic.refresh_from_db()
        self.assertEqual(self.acc.balance, owed - fee)         # the account balance goes down
        self.assertEqual(lic.status, Licence.Status.ISSUED)               # and the licence is issued at once
        # printable A4 licence from the client app (signed link), the portal and the staff site
        link = app.post(f"/api/v1/licences/{lic.pk}/print-link/", {}, format="json")
        self.assertEqual(link.status_code, 200)
        page = Client().get(link.data["url"].split("testserver")[-1])
        self.assertContains(page, lic.number)
        self.assertContains(page, "Hawker")
        self.assertContains(page, done["receipt_number"])
        self.assertContains(page, "Yours faithfully")
        self.assertNotContains(page, "Conditions")
        other = self.api("tenant", "client").post(f"/api/v1/licences/{lic.pk}/print-link/", {}, format="json")
        self.assertEqual(other.status_code, 403)
        self.assertContains(self.web("treasurer").get(f"/staff/finance/licences/{lic.pk}/certificate/"), lic.number)
        verify = Client().get(f"/verify/licence/?number={lic.number}")
        self.assertContains(verify, "VALID")
        self.assertNotContains(verify, self.acc.phone)


class BusinessTypeTests(CouncilTestCase):
    def test_licence_fee_follows_the_business_type_and_only_treasury_changes_it(self):
        from core.models import Notification
        from finance.models import BusinessType

        clinic = BusinessType.objects.get(name="Private clinic / surgery")       # demo fees: clinic $200 a year, rates $60 a month
        grocery = BusinessType.objects.get(name="Grocery / general dealer")
        centre = TradingArea.objects.get(name="Checheche Growth Point")
        clerk = Client()
        clerk.login(username="cashier", password=PW)
        r = clerk.post(f"/staff/finance/accounts/{self.other_acc.pk}/property/", {"stand_number": "B99", "area": centre.pk, "location": centre.name,
                                                                                 "land_use": "COM", "business_name": "Sabi Surgery",
                                                                                 "business_type": clinic.pk, "valuation": "0", "monthly_rates": "0",
                                                                                 "is_active": "on"})
        self.assertEqual(r.status_code, 302)
        prop = Property.objects.get(stand_number="B99")
        self.assertEqual(prop.monthly_rates, Decimal("60.00"))                     # standard rates of the type
        self.assertTrue(Notification.objects.filter(recipient=self.user("treasurer"), title__contains="Business type set").exists())
        lic = fs.apply_licence(self.user("cashier"), account=self.other_acc, licence_type="SHOP", business_name="Sabi Surgery", premises="B99",
                               property=prop)
        self.assertEqual(lic.fee, Decimal("200.00"))                               # the clinic's licence fee, not the shop default
        # a clerk cannot reclassify the stand; the Treasury can
        self.assertNotEqual(clerk.post(f"/staff/finance/stands/{prop.pk}/business-type/", {"business_type": grocery.pk}).status_code, 302)
        t = Client()
        t.login(username="treasurer", password=PW)
        self.assertEqual(t.post(f"/staff/finance/stands/{prop.pk}/business-type/", {"business_type": grocery.pk}).status_code, 302)
        prop.refresh_from_db()
        self.assertEqual(prop.business_type, grocery)
        # the centre board finds shops by name, owner and type
        board = t.get(f"/staff/finance/areas/{centre.pk}/", {"q": "surgery"})
        self.assertContains(board, "Sabi Surgery")
        self.assertNotContains(board, "Tafara Hardware")
        by_type = t.get(f"/staff/finance/areas/{centre.pk}/", {"type": grocery.pk})
        self.assertContains(by_type, "Sabi Surgery")
        self.assertContains(t.get("/staff/finance/business-types/"), "Private clinic / surgery")


class HalfYearLicenceTests(CouncilTestCase):
    def test_licences_run_six_months_and_are_renewed_each_half_year(self):
        from datetime import date

        self.assertEqual(fs.licence_period(date(2026, 3, 4)), (date(2026, 1, 1), date(2026, 6, 30)))
        self.assertEqual(fs.licence_period(date(2026, 11, 30)), (date(2026, 7, 1), date(2026, 12, 31)))
        lic = fs.apply_licence(self.user("cashier"), account=self.acc, licence_type="HAWKER", business_name="Mhlanga Veg", premises="Market bay 9")
        fs.issue_receipt(self.user("cashier"), revenue_head=lic.bill.revenue_head, amount=lic.bill.amount, account=self.acc, bill=lic.bill)
        lic.refresh_from_db()
        self.assertEqual(lic.status, Licence.Status.ISSUED)
        self.assertEqual(lic.expiry_date, fs.licence_period()[1])                   # valid to the end of this half-year only
        # next half-year: the renewal licence and its fee are raised by the billing run, once
        Licence.objects.filter(pk=lic.pk).update(expiry_date=date(2026, 6, 30), issue_date=date(2026, 1, 5))
        self.assertGreaterEqual(fs.run_licence_renewals(self.user("treasurer"), 2026, 2), 1)
        renewal = Licence.objects.get(renewal_of=lic)
        self.assertEqual(renewal.status, Licence.Status.APPROVED)
        self.assertEqual(renewal.bill.amount, lic.fee)
        fs.run_licence_renewals(self.user("treasurer"), 2026, 2)
        self.assertEqual(Licence.objects.filter(renewal_of=lic).count(), 1)
        self.assertEqual(RevenueHead.objects.get(code="LIC-SHOP").frequency, "HALF")
