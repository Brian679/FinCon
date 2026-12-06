"""Bank reconciliation (two people), the valuation roll (sets the rates) and livestock movement permits (levy billed)."""
import uuid
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client
from django.utils import timezone
from rest_framework.test import APIClient

from core import deletion
from departments import models as dm
from departments import services as dept
from finance import services as fin
from finance.models import Property

from .base import CouncilTestCase


class ReconciliationValuationLivestockTests(CouncilTestCase):
    def push(self, name, op, payload):
        c = APIClient()
        c.force_authenticate(self.user(name))
        o = {"op_id": str(uuid.uuid4()), "type": op, "payload": payload}
        return c.post("/api/v1/sync/push/", {"device_id": "d1", "operations": [o]}, format="json").data["results"][0]

    def test_bank_reconciliation_must_balance_and_is_reviewed_by_someone_else(self):
        end = timezone.localdate() - timedelta(days=1)
        cb = dm.cashbook_balance(self.usd_bank, end)
        rec = dm.BankReconciliation(bank_account=self.usd_bank, period_end=end, statement_balance=cb + 100, created_by=self.user("accountant"))
        rec.full_clean()
        rec.save()
        self.assertEqual(rec.cashbook_balance, cb)
        with self.assertRaises(ValidationError):                       # USD 100 unexplained
            dept.reconciliation_action(self.user("accountant"), rec, "submit")
        rec.unpresented_payments = Decimal("100")
        rec.save()
        with self.assertRaises(ValidationError):                       # the item must be explained
            dept.reconciliation_action(self.user("accountant"), rec, "submit")
        rec.explanation = "Cheque 1001 not yet presented"
        rec.save()
        dept.reconciliation_action(self.user("accountant"), rec, "submit")
        with self.assertRaises(PermissionDenied):
            dept.reconciliation_action(self.user("accountant"), rec, "approve")
        r = self.push("treasurer", "bankrec.action", {"reconciliation": str(rec.pk), "action": "approve"})
        self.assertEqual(r["status"], "applied", r)
        rec.refresh_from_db()
        self.assertEqual(rec.status, "APPROVED")
        self.assertEqual(rec.reviewed_by, self.user("treasurer"))
        self.assertIn("kept for the auditors", deletion.why_not(self.user("accountant"), rec))
        rec.statement_balance += 1
        with self.assertRaises(ValidationError):
            rec.full_clean()

    def test_approved_valuation_sets_the_rates_and_tells_the_owner(self):
        prop = Property.objects.filter(account=self.acc).first()
        v = dm.ValuationEntry.objects.create(property=prop, land_value=Decimal("3000"), improvements_value=Decimal("9000"),
                                             rate_in_dollar=Decimal("0.01"), created_by=self.user("accountant"))
        self.assertEqual(v.monthly_rates, Decimal("10.00"))
        with self.assertRaises(ValidationError):                       # one entry per property per roll year
            dm.ValuationEntry(property=prop, land_value=1, roll_year=v.roll_year).full_clean()
        dept.valuation_action(self.user("accountant"), v, "object", objection="Value too high – no electricity")
        v.refresh_from_db()
        self.assertEqual(v.status, "OBJECTION")
        with self.assertRaises(PermissionDenied):
            dept.valuation_action(self.user("accountant"), v, "approve")
        dept.valuation_action(self.user("treasurer"), v, "approve")
        prop.refresh_from_db()
        self.assertEqual(prop.monthly_rates, Decimal("10.00"))
        self.assertEqual(prop.valuation, Decimal("12000"))
        from core.models import MessageLog

        self.assertTrue(MessageLog.objects.filter(campaign="Valuation roll").exists())

    def test_livestock_permit_bills_the_levy_and_is_valid_only_once_paid(self):
        tank = dm.DipTank.objects.create(name="T", ward=12)
        bad = dm.LivestockPermit(account=self.acc, number=3, from_ward=12, destination="Sale pens", purpose="SALE")
        with self.assertRaises(ValidationError):                       # sale needs the veterinary permit number
            bad.full_clean()
        bad.vet_permit_number, bad.dip_tank = "DVS-1", tank
        bad.full_clean()
        bad.save()
        self.assertEqual(bad.bill.amount, Decimal("6.00"))
        self.assertFalse(bad.valid_now)
        fin.issue_receipt(self.user("cashier"), account=self.acc, amount=bad.bill.amount, revenue_head=bad.bill.revenue_head, bill=bad.bill,
                          payer_name="Owner", bank_account=self.usd_bank)
        bad.refresh_from_db()
        self.assertTrue(bad.levy_paid)
        self.assertTrue(bad.valid_now)
        r = self.push("sand.monitor", "livestock.action", {"permit": str(bad.pk), "action": "complete"})
        self.assertEqual(r["status"], "applied", r)
        other = dm.LivestockPermit.objects.create(account=self.acc, number=2, from_ward=3, destination="Grazing", purpose="GRAZING")
        dept.livestock_permit_action(self.user("natres.officer"), other, "cancel")
        other.bill.refresh_from_db()
        self.assertEqual(other.bill.status, "CANCELLED")

    def test_pages_and_menus(self):
        for who, url in (("accountant", "/staff/finance/bank-reconciliations/"), ("treasurer", "/staff/finance/valuation-roll/"),
                         ("natres.officer", "/staff/social/livestock-permits/"), ("accountant", "/staff/finance/bank-reconciliations/new/")):
            c = Client()
            c.force_login(self.user(who))
            self.assertEqual(c.get(url).status_code, 200, url)
        c = Client()
        c.force_login(self.user("eho"))
        self.assertEqual(c.get("/staff/finance/bank-reconciliations/").status_code, 403)
