"""Councillors, cemeteries, the pound, dip tanks and council stores: each is linked to Finance and the right officers."""
import uuid
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import Client
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.navigation import build_nav
from core import deletion
from core.models import Notification
from departments import models as dm
from departments.services import statutory_alerts

from .base import CouncilTestCase


def labels(user):
    return [i["label"] for s in build_nav(user) for i in s["items"]]


class StatutoryRegisterTests(CouncilTestCase):
    def push(self, name, register, fields):
        c = APIClient()
        c.force_authenticate(self.user(name))
        op = {"op_id": str(uuid.uuid4()), "type": "register.save", "payload": {"register": register, "id": str(uuid.uuid4()), "fields": fields}}
        return c.post("/api/v1/sync/push/", {"device_id": "d1", "operations": [op]}, format="json").data["results"][0]

    def test_released_animals_are_billed_to_the_owner_and_cannot_be_deleted_while_billed(self):
        a = dm.ImpoundedAnimal.objects.create(date_impounded=timezone.localdate() - timedelta(days=3), kind="CATTLE", number=2,
                                              where_found="Main road")
        self.assertEqual(a.fees_due, Decimal("16.00"))                     # (5 + 1 × 3 days) × 2
        a.status = "RELEASED"
        with self.assertRaises(ValidationError):                            # owner and account needed first
            a.full_clean()
        a.owner_name, a.account = "Johannes Mhlanga", self.acc
        a.full_clean()
        a.save()
        self.assertIsNotNone(a.bill)
        self.assertEqual(a.bill.account, self.acc)
        self.assertEqual(a.bill.revenue_head.code, "POUND")
        self.assertIn("Cancel the bill", deletion.why_not(self.user("social.director"), a))
        self.assertTrue(Notification.objects.filter(title__startswith="Pound fees").exists())   # the owner is told in the app

    def test_burial_fee_goes_on_the_family_account_and_a_grave_is_used_once(self):
        today = timezone.localdate()
        b = dm.Burial.objects.create(cemetery="Town Cemetery", grave_number="a-1", deceased_name="Late Person", date_of_death=today - timedelta(days=3),
                                     date_of_burial=today, next_of_kin="Kin", account=self.acc, fee=Decimal("10"))
        self.assertEqual(b.grave_number, "A-1")
        self.assertEqual(b.bill.amount, Decimal("10"))
        dup = dm.Burial(cemetery="town cemetery", grave_number="A-1", deceased_name="Other", date_of_death=today, date_of_burial=today, next_of_kin="K")
        with self.assertRaises(ValidationError):
            dup.full_clean()

    def test_stores_balance_low_stock_and_no_negative_issue(self):
        item = dm.StoreItem.objects.create(code="x-1", name="Paper", unit="ream", reorder_level=5)
        dm.StoreMovement.objects.create(item=item, kind="IN", quantity=10)
        bad = dm.StoreMovement(item=item, kind="OUT", quantity=20, department="FINANCE", issued_to=self.user("treasurer"))
        with self.assertRaises(ValidationError):
            bad.full_clean()
        with self.captureOnCommitCallbacks(execute=True):
            dm.StoreMovement.objects.create(item=item, kind="OUT", quantity=6, department="FINANCE", issued_to=self.user("treasurer"))
        item.refresh_from_db()
        self.assertEqual(item.quantity_on_hand, 4)
        self.assertTrue(Notification.objects.filter(recipient=self.user("procurement"), title="Stores: Paper is low").exists())
        self.assertIn("cannot be deleted", deletion.why_not(self.user("procurement"), item.movements.first()))
        self.assertIn("stores entries", deletion.why_not(self.user("procurement"), item))

    def test_one_serving_councillor_per_ward(self):
        dm.Councillor.objects.create(name="A", ward=40)
        with self.assertRaises(ValidationError):
            dm.Councillor(name="B", ward=40).full_clean()
        dm.Councillor(name="C", ward=40, position="PR").full_clean()      # proportional representation seats are not per ward

    def test_app_saves_and_officers_see_the_right_registers(self):
        r = self.push("social.director", "dip_tanks", {"name": "Test tank", "ward": 9, "status": "NOCHEM", "cattle_registered": 100})
        self.assertEqual(r["status"], "applied", r)
        r = self.push("treasurer", "dip_tanks", {"name": "Not allowed", "ward": 9})
        self.assertNotEqual(r["status"], "applied")
        self.assertIn("Dip Tanks – Livestock Dipping", labels(self.user("social.director")))
        self.assertIn("Pound Register – Impounded Livestock", labels(self.user("treasurer")))   # fees are checked by Finance
        self.assertIn("Stores – Stock Items", labels(self.user("procurement")))
        self.assertNotIn("Pound Register – Impounded Livestock", labels(self.user("procurement")))
        for url in ("/staff/social/dip-tanks/", "/staff/social/pound/", "/staff/social/burials/", "/staff/admin/stores-items/",
                    "/staff/admin/stores-ledger/", "/staff/council/councillors/"):
            c = Client()
            c.force_login(self.user("ceo"))
            self.assertEqual(c.get(url).status_code, 200, url)
        self.assertGreaterEqual(statutory_alerts(), 1)
        self.assertTrue(Notification.objects.filter(recipient=self.user("social.director"), title__startswith="Dip tanks").exists())
