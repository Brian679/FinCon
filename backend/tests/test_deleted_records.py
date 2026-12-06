"""Deleted records stay in the database, are listed under Deleted Records and can be restored when deleted in error."""
from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.test import Client
from django.utils import timezone

from core import deletion
from departments import models as dm
from finance.models import Bill

from .base import CouncilTestCase


class DeletedRecordsTests(CouncilTestCase):
    def test_deleted_record_is_kept_listed_and_restored_with_its_bill(self):
        burial = dm.Burial.objects.create(cemetery="Town", grave_number="Z-9", deceased_name="Test Person", date_of_death=timezone.localdate(),
                                          date_of_burial=timezone.localdate(), next_of_kin="Kin")
        eho = self.user("eho")
        deletion.delete(eho, burial)
        self.assertTrue(dm.Burial.objects.filter(pk=burial.pk, is_deleted=True).exists())     # still in the database
        c = Client()
        c.force_login(eho)
        page = c.get("/staff/deleted-records/")
        self.assertContains(page, "Test Person")
        with self.assertRaises(PermissionDenied):                                           # someone else cannot restore it
            deletion.restore(self.user("treasurer"), burial)
        c.post("/staff/deleted-records/", {"label": "departments.Burial", "pk": str(burial.pk)})
        burial.refresh_from_db()
        self.assertFalse(burial.is_deleted)
        self.assertFalse([e for e in deletion.deleted_records(eho) if e.object_id == str(burial.pk)])

    def test_restoring_an_application_reinstates_the_unpaid_fee(self):
        from social import services as sv

        resident = self.user("resident")
        lic = sv.client_apply_permit(resident, holder=resident.client_accounts.first(), permit_type="SAND", location="Restore test river",
                                     quantity=2, collection_date=timezone.localdate())
        bills = [b for b in deletion._bills(lic) if b.status == "UNPAID"]
        self.assertTrue(bills)
        deletion.delete(resident, lic)
        bill = Bill.objects.get(pk=bills[0].pk)
        self.assertEqual(bill.status, "CANCELLED")
        deletion.restore(self.user("ict.admin"), lic)                                     # the system administrator may restore anything
        bill.refresh_from_db()
        self.assertEqual(bill.status, "UNPAID")

    def test_old_deletes_need_the_administrator(self):
        item = dm.StoreItem.objects.create(code="OLD-1", name="Old item")
        proc = self.user("procurement")
        deletion.delete(proc, item)
        from unittest import mock

        item.refresh_from_db()
        later = timezone.now() + timedelta(days=200)
        with mock.patch("core.deletion.timezone.now", return_value=later):
            self.assertIn("more than", deletion.why_not_restore(proc, item))
        self.assertEqual(deletion.why_not_restore(self.user("ceo"), item), "")
