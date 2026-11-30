"""The two apps working together: what a revenue collector records in the council app reaches the client app, and the
reverse (complaints, online payments, applications); a collector can receipt every kind of council income."""
import uuid
from datetime import date
from decimal import Decimal

from django.utils import timezone
from rest_framework.test import APIClient

from finance import services as fs
from finance.models import Bill, Receipt, RevenueHead

from .base import CouncilTestCase

PW = "Chipinge@2026"


class AppLinkTests(CouncilTestCase):
    def api(self, username, app="council"):
        c = APIClient()
        r = c.post("/api/v1/auth/login/", {"username": username, "password": PW, "app": app}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        c.credentials(HTTP_AUTHORIZATION=f"Bearer {r.data['access']}")
        return c

    def pull(self, c):
        return c.post("/api/v1/sync/pull/", {"cursors": {}}, format="json").data["entities"]

    def push(self, c, kind, payload):
        r = c.post("/api/v1/sync/push/", {"device_id": "t", "operations": [{"op_id": str(uuid.uuid4()), "type": kind, "payload": payload}]},
                   format="json").data["results"][0]
        self.assertEqual(r["status"], "applied", r)
        return r["record"]

    def bill(self, code, amount, **kw):
        b = Bill.objects.create(account=self.acc, revenue_head=RevenueHead.objects.get(code=code), amount=Decimal(amount),
                                description=f"{code} test", due_date=timezone.localdate(), **kw)
        self.acc.recalculate()
        return b

    def test_collector_receipts_levy_lease_licence_fine_and_other_income(self):
        self.acc.recalculate()
        Receipt.objects.create(account=self.acc, revenue_head=self.rates, amount=self.acc.balance, payer_name="x", bank_account=self.usd_bank) \
            if self.acc.balance > 0 else None
        self.acc.recalculate()
        prop = self.acc.properties.first()
        lease = fs.create_lease(self.user("treasurer"), lessee=self.acc, premises=prop, purpose="Shop", monthly_rent=Decimal("150"),
                                deposit=Decimal("0"), start_date=date(timezone.localdate().year, 1, 1), end_date=date(timezone.localdate().year, 12, 31))
        today = timezone.localdate()
        fs.run_lease_billing(self.user("treasurer"), today.year, today.month)
        rent = Bill.objects.get(account=self.acc, revenue_head__code="RENT", description__contains=lease.number)
        levy = self.bill("RES-LEVY", "60")
        licence = self.bill("LIC-SHOP", "120")
        fine = self.bill("FINES", "25")
        bank_before = self.usd_bank.balance()

        collector = self.api("collector")
        seen = self.pull(collector)
        self.assertIn(str(rent.pk), {b["id"] for b in seen["bills"]["items"]})      # the collector's phone has the bills
        for b in (levy, rent, licence, fine):
            self.push(collector, "receipt.create", {"id": str(uuid.uuid4()), "account": str(self.acc.pk), "bill": str(b.pk),
                                                    "revenue_head": str(b.revenue_head_id), "amount": str(b.amount), "currency": "USD", "method": "CASH"})
        # other income: a walk-in payer with no account
        sundry = RevenueHead.objects.get(code="MARKET")
        self.push(collector, "receipt.create", {"id": str(uuid.uuid4()), "payer_name": "Market vendor", "revenue_head": str(sundry.pk),
                                                "amount": "5", "currency": "USD", "method": "CASH"})
        for b in (levy, rent, licence, fine):
            b.refresh_from_db()
            self.assertEqual(b.status, Bill.Status.PAID, b.revenue_head.code)
        self.assertEqual(self.usd_bank.balance() - bank_before, Decimal("360.00"))   # 60 + 150 + 120 + 25 + 5

        # the resident sees every receipt and a payment notification in the client app
        client = self.pull(self.api("resident", "client"))
        mine = {r["revenue_head_name"] for r in client["receipts"]["items"]}
        for code in ("RES-LEVY", "RENT", "LIC-SHOP", "FINES"):
            self.assertIn(RevenueHead.objects.get(code=code).name, mine)
        self.assertTrue(any("Payment received" in n.get("title", "") + n.get("subject", "") for n in client["notifications"]["items"]))
        self.assertIn(lease.number, {x["number"] for x in client["leases"]["items"]})

    def test_payment_without_a_bill_goes_to_the_bill_of_that_revenue_head(self):
        old_rates = self.bill("RATES", "80")
        levy = self.bill("LIC-HAWKER", "40")
        self.push(self.api("collector"), "receipt.create", {"id": str(uuid.uuid4()), "account": str(self.acc.pk), "revenue_head": str(levy.revenue_head_id),
                                                             "amount": "40", "currency": "USD", "method": "CASH"})
        levy.refresh_from_db()
        old_rates.refresh_from_db()
        self.assertEqual(levy.status, Bill.Status.PAID)           # not swallowed by an older bill of another kind
        self.assertNotEqual(old_rates.status, Bill.Status.PAID)

    def test_client_actions_reach_the_council_and_answers_come_back(self):
        resident = self.api("resident", "client")
        comp = self.push(resident, "complaint.create", {"id": str(uuid.uuid4()), "kind": "COMPLAINT", "department": "TECH",
                                                        "subject": "Street light out", "details": "Ward 3, near the clinic"})
        eng = self.pull(self.api("engineer"))
        self.assertIn(comp["id"], {c["id"] for c in eng["complaints"]["items"]})
        # online payment becomes a council receipt the cashier sees
        self.bill("RES-LEVY", "30")
        p = resident.post("/api/v1/payments/", {"account": str(self.acc.pk), "amount": "30", "method": "ECOCASH", "phone": "0771234567"}, format="json")
        self.assertEqual(p.status_code, 201, p.content)
        done = resident.post(f"/api/v1/payments/{p.data['reference']}/", {"action": "confirm"}, format="json").data
        accounts_office = self.pull(self.api("accountant"))
        self.assertIn(done["receipt_number"], {r["number"] for r in accounts_office["receipts"]["items"]})
        # a public notice posted from the council app appears in the client app
        self.push(self.api("liaison"), "register.save", {"register": "public_notices", "id": str(uuid.uuid4()), "fields": {
            "title": "Water supply interruption", "body": "Chipinge town, Saturday 08:00–14:00", "category": "WATER",
            "published_on": timezone.localdate().isoformat()}})
        self.assertIn("Water supply interruption", {n["title"] for n in self.pull(resident)["public_notices"]["items"]})

    def test_financial_reports_page_names_channels_and_officers(self):
        from django.test import Client

        self.push(self.api("collector"), "receipt.create", {"id": str(uuid.uuid4()), "account": str(self.acc.pk), "revenue_head": str(self.rates.pk),
                                                             "amount": "15", "currency": "USD", "method": "CASH"})
        w = Client()
        w.login(username="accountant", password=PW)
        r = w.get("/staff/finance/reports/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Revenue collectors (field)")
        self.assertContains(r, self.user("collector").get_full_name())
        self.assertNotContains(r, ">FIELD<")
        self.assertContains(w.get("/staff/finance/accounts/?debtors=1"), "Debtors – largest balance first")
