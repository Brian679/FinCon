"""Office of the CEO (Personal Assistant, the CEO's diary, what awaits the CEO) and itemised payment vouchers."""
import uuid
from datetime import time, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import Client
from django.utils import timezone
from rest_framework.test import APIClient

from departments.models import Appointment
from departments.registers import form_for
from finance import services as fs
from finance.models import PaymentVoucher, Supplier

from .base import CouncilTestCase

PW = "Chipinge@2026"


class CeoOfficeTests(CouncilTestCase):
    def web(self, u):
        c = Client()
        c.login(username=u, password=PW)
        return c

    def test_personal_assistant_keeps_the_diary_and_follows_up(self):
        pa = self.user("ceo.pa")
        self.assertEqual(pa.role_label, "Personal Assistant to the CEO")
        w = self.web("ceo.pa")
        page = w.get("/staff/")
        self.assertEqual(page.status_code, 200)
        labels = [i["label"] for s in pa.nav_items() for i in s["items"]]
        for want in ("CEO's Diary – Appointments", "Pending CEO Action", "Incoming Correspondence", "Telephone Messages", "Council Meetings"):
            self.assertIn(want, labels)
        self.assertEqual(w.get("/staff/ceo/diary/").status_code, 200)
        self.assertEqual(w.get("/staff/awaiting-ceo/").status_code, 200)
        # no clashing appointments
        day = timezone.localdate() + timedelta(days=10)
        f = form_for("diary")(data={"date": day, "start_time": "09:00", "end_time": "10:00", "with_whom": "Minister", "purpose": "Visit",
                                    "venue": "Boardroom", "status": "SCHEDULED"})
        self.assertTrue(f.is_valid(), f.errors)
        f.save()
        clash = Appointment(date=day, start_time=time(9, 30), end_time=time(10, 30), with_whom="Chief", purpose="Talk", venue="Office")
        with self.assertRaises(ValidationError):
            clash.full_clean()
        # the CEO reads the diary; other officers cannot open it
        self.assertEqual(self.web("ceo").get("/staff/ceo/diary/").status_code, 200)
        self.assertNotEqual(self.web("cashier").get("/staff/ceo/diary/").status_code, 200)
        self.assertNotEqual(self.web("cashier").get("/staff/awaiting-ceo/").status_code, 200)
        # the app: diary synchronised, awaiting list online
        api = APIClient()
        tok = api.post("/api/v1/auth/login/", {"username": "ceo.pa", "password": PW, "app": "council"}, format="json").data["access"]
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {tok}")
        pulled = api.post("/api/v1/sync/pull/", {"cursors": {}}, format="json").data["entities"]
        self.assertIn("Minister", {a["with_whom"] for a in pulled["appointments"]["items"]})
        self.assertEqual(api.get("/api/v1/ceo/awaiting/").status_code, 200)

    def test_awaiting_the_ceo_lists_vouchers_needing_authorisation(self):
        v = fs.prepare_voucher(self.user("exp.clerk"), supplier=Supplier.objects.filter(status="ACTIVE").first(), description="Diesel",
                               category="SUPPLIER", method="EFT", lines=[{"description": "Diesel", "quantity": "400", "unit": "LITRE", "unit_price": "1.55"}])
        page = self.web("ceo.pa").get("/staff/awaiting-ceo/")
        self.assertContains(page, v.number)


class VoucherLineTests(CouncilTestCase):
    def test_voucher_lists_items_and_its_amount_is_their_total(self):
        sup = Supplier.objects.filter(status="ACTIVE").first()
        v = fs.prepare_voucher(self.user("exp.clerk"), supplier=sup, description="Fuel for the grader", purpose="Road maintenance – Ward 22",
                               category="SUPPLIER", method="EFT",
                               lines=[{"description": "Diesel", "quantity": "400", "unit": "LITRE", "unit_price": "1.55"},
                                      {"description": "Engine oil 5 L", "quantity": "2", "unit": "EACH", "unit_price": "38"}])
        self.assertEqual(v.amount, Decimal("696.00"))                      # 400 × 1.55 + 2 × 38
        self.assertEqual([(ln.unit, ln.total) for ln in v.lines.all()], [("LITRE", Decimal("620.00")), ("EACH", Decimal("76.00"))])
        with self.assertRaises(ValidationError):
            fs.prepare_voucher(self.user("exp.clerk"), supplier=sup, description="x", category="SUPPLIER", method="EFT",
                               lines=[{"description": "Diesel", "quantity": "0", "unit": "LITRE", "unit_price": "1.55"}])
        with self.assertRaises(ValidationError):
            fs.prepare_voucher(self.user("exp.clerk"), supplier=sup, description="x", category="SUPPLIER", method="EFT", lines=[])
        # website: the form takes the items; the voucher page lists them
        w = Client()
        w.login(username="exp.clerk", password=PW)
        self.assertContains(w.get("/staff/finance/vouchers/new/"), "Items being paid for")
        r = w.post("/staff/finance/vouchers/new/", {
            "category": "SUPPLIER", "supplier": sup.pk, "department": "TECH", "description": "Gravel for culverts", "purpose": "Culvert repairs",
            "currency": "USD", "method": "EFT", "lines-TOTAL_FORMS": "2", "lines-INITIAL_FORMS": "0", "lines-MIN_NUM_FORMS": "0", "lines-MAX_NUM_FORMS": "40",
            "lines-0-description": "Gravel", "lines-0-quantity": "12", "lines-0-unit": "M3", "lines-0-unit_price": "25",
            "lines-1-description": "", "lines-1-quantity": "", "lines-1-unit": "EACH", "lines-1-unit_price": ""})
        self.assertEqual(r.status_code, 302, r.content[:500])
        made = PaymentVoucher.objects.get(description="Gravel for culverts")
        self.assertEqual(made.amount, Decimal("300.00"))
        page = w.get(f"/staff/finance/vouchers/{made.pk}/")
        self.assertContains(page, "Cubic metres")
        self.assertContains(page, "Culvert repairs")
        # app: lines in, lines out
        api = APIClient()
        tok = api.post("/api/v1/auth/login/", {"username": "exp.clerk", "password": PW, "app": "council"}, format="json").data["access"]
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {tok}")
        res = api.post("/api/v1/sync/push/", {"operations": [{"op_id": str(uuid.uuid4()), "type": "voucher.prepare", "payload": {
            "id": str(uuid.uuid4()), "category": "SUPPLIER", "supplier": str(sup.pk), "description": "Stationery", "purpose": "Revenue office",
            "currency": "USD", "method": "EFT", "lines": [{"description": "A4 paper", "quantity": "10", "unit": "REAM", "unit_price": "6.5"}]}}]},
            format="json").data["results"][0]
        self.assertEqual(res["status"], "applied", res)
        self.assertEqual(Decimal(res["record"]["amount"]), Decimal("65.00"))
        self.assertEqual(res["record"]["lines"][0]["unit_label"], "Reams")
