"""Deleting records: residents delete their own items until the council acts on them, staff delete register records
they manage, money records are never deleted, and the apps learn about deletions at the next sync."""
import uuid

from django.test import Client
from django.utils import timezone
from rest_framework.test import APIClient

from api import sync
from core import deletion
from core.models import AuditLog, Notification
from departments.models import Road, WorkOrder
from finance.models import Bill, Receipt
from social import services as sv
from social.models import ResourcePermit
from workflow.models import Complaint

from .base import CouncilTestCase


class DeletionTests(CouncilTestCase):
    def web(self, name):
        c = Client()
        c.force_login(self.user(name))
        return c

    def _permit(self):
        resident = self.user("resident")
        return sv.client_apply_permit(resident, holder=resident.client_accounts.first(), permit_type="SAND", location="Delete test river",
                                      quantity=2, collection_date=timezone.localdate())

    def test_resident_deletes_an_unpaid_permit_and_its_bill_is_cancelled(self):
        p = self._permit()
        bill = p.bill
        c = self.web("resident")
        page = c.get("/portal/permits/")
        self.assertContains(page, f"/delete/social.ResourcePermit/{p.pk}/")
        # another resident cannot even see the delete page
        self.assertEqual(self.web("tsitsi").post(f"/delete/social.ResourcePermit/{p.pk}/").status_code, 404)
        r = c.post(f"/delete/social.ResourcePermit/{p.pk}/", {"next": "/portal/permits/", "reason": "Applied by mistake"})
        self.assertRedirects(r, "/portal/permits/", fetch_redirect_response=False)
        p.refresh_from_db()
        bill.refresh_from_db()
        self.assertTrue(p.is_deleted)
        self.assertEqual(bill.status, Bill.Status.CANCELLED)
        page = c.get("/portal/permits/")
        self.assertContains(page, f"“{p}” was deleted.")                    # the confirmation message
        self.assertNotContains(page, f"/delete/social.ResourcePermit/{p.pk}/")
        self.assertNotIn(p, page.context["items"])
        self.assertTrue(AuditLog.objects.filter(action=AuditLog.Action.DELETE, object_id=str(p.pk)).exists())

    def test_paid_and_issued_things_and_money_records_cannot_be_deleted(self):
        issued = ResourcePermit.objects.get(location__startswith="Musikavanhu river, Mutema – collection point 3")   # seeded, paid
        resident = self.user("resident")
        self.assertIn("kept on record", deletion.why_not(resident, issued))
        c = self.web("resident")
        self.assertNotContains(c.get("/portal/permits/"), f"/delete/social.ResourcePermit/{issued.pk}/")
        receipt = Receipt.objects.filter(status="VALID").first()
        cashier = self.user("cashier")
        self.assertIn("void", deletion.why_not(cashier, receipt))
        page = self.web("cashier").get(f"/delete/finance.Receipt/{receipt.pk}/")
        self.assertContains(page, "Receipts cannot be deleted")
        self.web("cashier").post(f"/delete/finance.Receipt/{receipt.pk}/")
        receipt.refresh_from_db()
        self.assertFalse(receipt.is_deleted)

    def test_complaint_owner_until_the_council_acts(self):
        resident = self.user("resident")
        comp = Complaint.objects.create(client=resident, subject="Noise", details="Loud bar", name="R", phone="0770000000")
        self.assertEqual(deletion.why_not(resident, comp), "")
        self.assertContains(self.web("resident").get("/portal/complaints/"), f"/delete/workflow.Complaint/{comp.pk}/")
        comp.status = Complaint.Status.IN_PROGRESS
        comp.save()
        self.assertIn("already dealing", deletion.why_not(resident, comp))

    def test_staff_deletes_a_road_unless_work_orders_point_to_it(self):
        eng = next(u for u in self.u.values() if u.is_active and u.has_cap("roads.manage"))
        road = Road.objects.create(name="Test road", ward=3, length_km=2)
        c = self.web(eng.username)
        edit = c.get(f"/staff/technical/roads/{road.pk}/edit/")     # as in the admin, Delete sits on the change form
        self.assertContains(edit, f"/delete/departments.Road/{road.pk}/")
        WorkOrder.objects.create(title="Grade it", road=road, location="x")
        self.assertIn("work order", deletion.why_not(eng, road))
        self.assertNotContains(c.get(f"/staff/technical/roads/{road.pk}/edit/"), "/delete/departments.Road/")
        WorkOrder.objects.filter(road=road).update(is_deleted=True)
        r = c.post(f"/delete/departments.Road/{road.pk}/", {"next": f"/staff/technical/roads/{road.pk}/", "reason": "Duplicate entry"})
        self.assertRedirects(r, "/staff/technical/roads/", fetch_redirect_response=False)
        self.assertTrue(Road.objects.get(pk=road.pk).is_deleted)
        # a resident has no access to staff registers
        self.assertFalse(deletion.can_delete(self.user("resident"), Road.objects.create(name="Other", length_km=1)))

    def test_apps_see_can_delete_and_delete_through_sync(self):
        p = self._permit()
        api = APIClient()
        api.force_authenticate(self.user("resident"))
        items = api.post("/api/v1/sync/pull/", {"cursors": {}}, format="json").data["entities"]["resource_permits"]["items"]
        mine = {i["id"]: i for i in items}
        self.assertTrue(mine[str(p.pk)]["can_delete"])
        self.assertFalse([i for i in items if i["status"] == "ACTIVE"][0]["can_delete"])
        res = sync.push(self.user("resident"), [{"op_id": str(uuid.uuid4()), "type": "record.delete",
                                                 "payload": {"entity": "resource_permits", "id": str(p.pk)}}])[0]
        self.assertEqual(res["status"], "rejected", res)                # a reason is required
        self.assertIn("reason", res["error"])
        res = sync.push(self.user("resident"), [{"op_id": str(uuid.uuid4()), "type": "record.delete",
                                                 "payload": {"entity": "resource_permits", "id": str(p.pk), "reason": "Not needed any more"}}])[0]
        self.assertEqual(res["status"], "applied", res)
        self.assertTrue(res["record"]["is_deleted"])
        # receipts are refused with a plain message
        r = Receipt.objects.filter(account__portal_users=self.user("resident")).first()
        if r:
            res = sync.push(self.user("resident"), [{"op_id": str(uuid.uuid4()), "type": "record.delete",
                                                     "payload": {"entity": "receipts", "id": str(r.pk)}}])[0]
            self.assertEqual(res["status"], "rejected")
            self.assertIn("cannot be deleted", res["error"])

    def test_notifications_and_plan_files(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from departments import services as dept

        resident = self.user("resident")
        n = Notification.objects.create(recipient=resident, title="Hello", body="x")
        c = self.web("resident")
        c.post(f"/delete/core.Notification/{n.pk}/", {"next": "/portal/notifications/"})
        self.assertTrue(Notification.objects.get(pk=n.pk).is_deleted)
        plan = dept.submit_building_plan(resident, stand_number="77", location="Here", development_type="RES", description="x",
                                         floor_area=10, phone="0771111111")
        f1, f2 = dept.attach_plan_files(resident, plan, [SimpleUploadedFile("a.pdf", b"%PDF"), SimpleUploadedFile("b.pdf", b"%PDF")])
        c.post(f"/delete/departments.PlanFile/{f1.pk}/", {"next": "/portal/building-plans/", "reason": "Wrong file"})
        self.assertEqual(list(plan.files.alive().values_list("name", flat=True)), ["b.pdf"])
        # deleting the plan takes its files with it and cancels the unpaid fee
        c.post(f"/delete/departments.BuildingPlan/{plan.pk}/", {"reason": "No longer building"})
        plan.refresh_from_db()
        self.assertTrue(plan.is_deleted)
        self.assertFalse(plan.files.alive().exists())
        if plan.bill_id:
            self.assertEqual(plan.bill.status, Bill.Status.CANCELLED)

    def test_app_removes_one_plan_file_and_staff_delete_pages(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from departments import services as dept

        resident = self.user("resident")
        plan = dept.submit_building_plan(resident, stand_number="78", location="Here", development_type="RES", description="x",
                                         floor_area=10, phone="0771111111")
        f1, _f2 = dept.attach_plan_files(resident, plan, [SimpleUploadedFile("a.pdf", b"%PDF"), SimpleUploadedFile("b.pdf", b"%PDF")])
        res = sync.push(resident, [{"op_id": str(uuid.uuid4()), "type": "record.delete", "payload": {"entity": "plan_files", "id": str(f1.pk), "reason": "Wrong file"}}])[0]
        self.assertEqual(res["status"], "applied", res)
        self.assertEqual([f["name"] for f in res["record"]["files"]], ["b.pdf"])
        # the confirm page explains a refusal instead of deleting
        eng = next(u for u in self.u.values() if u.is_active and u.has_cap("roads.manage"))
        road = Road.objects.create(name="Linked road", ward=3, length_km=1)
        WorkOrder.objects.create(title="Patch", road=road, location="x")
        page = self.web(eng.username).get(f"/delete/departments.Road/{road.pk}/")
        self.assertContains(page, "work order")
        self.assertNotContains(page, "Reason")
        self.assertContains(self.web(eng.username).get(f"/delete/departments.Road/{Road.objects.create(name='Free', length_km=1).pk}/"), "Reason")
