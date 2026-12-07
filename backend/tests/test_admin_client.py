import uuid
from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.test import Client
from rest_framework.test import APIClient

from api import sync
from finance import services as fin
from finance.models import Fine, Offence
from social import services as sv
from social.models import ResourcePermit

from .base import CouncilTestCase


def nav_labels(user):
    return [i["label"] for s in user.nav_items() for i in s["items"]]


class AdministrationRolesTests(CouncilTestCase):
    def test_each_admin_officer_sees_own_work(self):
        labels = {u: nav_labels(self.user(u)) for u in ("admin.officer", "liaison", "land.officer", "data.officer", "hr.officer", "admin.intern")}
        self.assertIn("Stakeholder Engagement", labels["liaison"])
        self.assertIn("Public Notices", labels["liaison"])
        self.assertNotIn("Land Bank Register", labels["liaison"])
        self.assertIn("Land Bank Register", labels["land.officer"])
        self.assertIn("Assets & infrastructure", labels["land.officer"])
        self.assertNotIn("Public Notices", labels["land.officer"])
        self.assertIn("Information Management & Data Quality", labels["data.officer"])
        self.assertNotIn("Personnel Records", labels["data.officer"])
        for item in ("Land Bank Register", "Stakeholder Engagement", "Information Management & Data Quality",
                     "Personnel Records"):
            self.assertIn(item, labels["admin.officer"], item)          # HR & Administration Officer (HOD) oversees everything
        self.assertNotIn("Land Bank Register", labels["admin.intern"])
        c = Client()
        c.force_login(self.user("land.officer"))
        self.assertEqual(c.get("/staff/admin/land/").status_code, 200)
        self.assertEqual(c.get("/staff/admin/engagements/").status_code, 403)
        c.force_login(self.user("data.officer"))
        r = c.get("/staff/admin/data/")
        self.assertContains(r, "Data quality")
        self.assertEqual(c.get("/staff/admin/data/?export=no-phone").status_code, 200)
        c.force_login(self.user("auditor"))
        self.assertEqual(c.get("/staff/audit/plan/").status_code, 200)
        c.force_login(self.user("cashier"))
        self.assertEqual(c.get("/staff/admin/data/").status_code, 403)


class ClientAppTests(CouncilTestCase):
    def api(self, user):
        c = APIClient()
        c.force_authenticate(self.user(user))
        return c

    def test_resident_finds_and_pays_a_fine(self):
        fine = fin.issue_fine(self.user("eho"), offence=Offence.objects.get(code="HLT-02"), offender_name="Johannes Visitor", national_id="77-123456X77",
                              phone="0779998877", location="Market")
        c = self.api("resident")
        self.assertEqual(c.post("/api/v1/fines/claim/", {"reference": fine.reference, "id_or_phone": "0711111111"}, format="json").status_code, 400)
        r = c.post("/api/v1/fines/claim/", {"reference": fine.reference.lower(), "id_or_phone": "0779 998 877"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        ents = sync.entities_for(self.user("resident"))
        self.assertTrue(ents["fines"][0].filter(pk=fine.pk).exists())
        pay = c.post("/api/v1/payments/", {"account": str(fine.account_id), "bill": str(fine.bill_id), "amount": str(fine.amount), "method": "ECOCASH",
                                           "phone": "0779998877"}, format="json")
        self.assertIn(pay.status_code, (200, 201), pay.content)
        c.post(f"/api/v1/payments/{pay.json()['reference']}/", {"action": "confirm"}, format="json")
        fine.refresh_from_db()
        self.assertEqual(fine.status, Fine.Status.PAID)

    def test_sand_collector_applies_pays_and_gets_permit(self):
        from datetime import timedelta

        from django.utils import timezone

        collect = timezone.localdate() + timedelta(days=2)
        res = sync.push(self.user("resident"), [{"op_id": str(uuid.uuid4()), "type": "permit.apply", "payload": {
            "id": str(uuid.uuid4()), "permit_type": "SAND", "location": "Rusitu river", "quantity": "10", "ward": 12, "days": 14,
            "collection_date": str(collect), "purpose": "House foundation", "vehicle_reg": "aez 4521", "vehicle_type": "TRUCK",
            "driver_name": "Tendai Moyo", "driver_id": "63-123456 a 12", "driver_phone": "0772000111", "destination": "Stand 45, Checheche"}}])[0]
        self.assertEqual(res["status"], "applied", res)
        p = ResourcePermit.objects.get(pk=res["record"]["id"])
        self.assertEqual((p.vehicle_reg, p.vehicle_type, p.driver_name, p.purpose, p.conditions), ("AEZ4521", "TRUCK", "Tendai Moyo", "House foundation", ""))
        self.assertEqual(res["record"]["vehicle_type_label"], "Truck / tipper")
        # no approval step: billed at once, waiting only for payment
        self.assertEqual((p.unit, p.unit_fee, p.fee, p.status), ("M3", Decimal("3"), Decimal("30"), "APPROVED"))
        self.assertEqual((p.collection_date, p.valid_from), (collect, collect))
        self.assertTrue(p.bill_id)
        c = self.api("resident")
        pay = c.post("/api/v1/payments/", {"account": str(p.holder_id), "bill": str(p.bill_id), "amount": "30", "method": "INNBUCKS", "phone": "0771234567"},
                     format="json")
        c.post(f"/api/v1/payments/{pay.json()['reference']}/", {"action": "confirm"}, format="json")
        p.refresh_from_db()
        self.assertEqual(p.status, "ACTIVE")
        self.assertIsNotNone(p.issued_at)
        # printable permit through a signed link, only for the holder
        link = c.post(f"/api/v1/permits/{p.pk}/print-link/", {}, format="json")
        self.assertEqual(link.status_code, 200, link.content)
        page = self.client.get(link.json()["url"].split("testserver", 1)[-1])
        self.assertContains(page, p.reference)
        self.assertContains(page, "Sand extraction permit")
        for text in ("AEZ4521", "truck / tipper", "Tendai Moyo", "Stand 45, Checheche", "house foundation"):
            self.assertContains(page, text)
        verify = self.client.get("/verify/permit/", {"number": p.reference})
        self.assertContains(verify, "AEZ4521")
        self.assertEqual(self.api("tsitsi").post(f"/api/v1/permits/{p.pk}/print-link/", {}, format="json").status_code, 403)

    def test_monitor_checks_in_and_out_until_collected(self):
        from datetime import timedelta

        from django.core.exceptions import ValidationError
        from django.utils import timezone

        from finance import services as fin

        holder = sync.push(self.user("resident"), [{"op_id": str(uuid.uuid4()), "type": "permit.apply", "payload": {
            "permit_type": "SAND", "location": "Save river", "quantity": "6", "collection_date": str(timezone.localdate())}}])[0]
        p = ResourcePermit.objects.get(pk=holder["record"]["id"])
        monitor = self.user("sand.monitor")
        self.assertTrue(monitor.has_cap("permits.monitor"))
        # not paid yet: the monitor refuses it
        with self.assertRaises(ValidationError):
            sv.check_in(monitor, p, vehicle_reg="AAA 1111")
        fin.issue_receipt(self.user("cashier"), revenue_head=p.bill.revenue_head, amount=str(p.fee), account=p.holder, bill=p.bill)
        p.refresh_from_db()
        self.assertEqual(p.status, "ACTIVE")
        # check in by permit number through the app, then check out with 4 m³ collected
        vid = str(uuid.uuid4())
        r = sync.push(monitor, [{"op_id": str(uuid.uuid4()), "type": "permit.check_in", "payload": {"id": vid, "number": p.reference.lower(),
                                                                                                   "vehicle_reg": "ABZ 1234"}}])[0]
        self.assertEqual(r["status"], "applied", r)
        r = sync.push(monitor, [{"op_id": str(uuid.uuid4()), "type": "permit.check_out", "payload": {"visit": vid, "quantity": "4", "collected": True,
                                                                                                    "destination": "Checheche"}}])[0]
        self.assertEqual(r["status"], "applied", r)
        p.refresh_from_db()
        self.assertEqual((p.quantity_left, p.status), (Decimal("2"), "ACTIVE"))
        # a visit with nothing collected does not count
        v = sv.check_in(monitor, p, vehicle_reg="ABZ 1234")
        sv.check_out(monitor, v, collected=False)
        p.vehicle_reg = "ACD9999"; p.save(update_fields=["vehicle_reg"])
        v = sv.check_in(monitor, p)
        self.assertEqual(v.vehicle_reg, "ACD9999")
        sv.check_out(monitor, v, collected=False)
        p.refresh_from_db()
        self.assertEqual(p.quantity_left, Decimal("2"))
        # more than is left is refused; the rest completes the permit
        v = sv.check_in(monitor, p, vehicle_reg="ABZ 1234")
        with self.assertRaises(ValidationError):
            sv.check_out(monitor, v, quantity="3", collected=True)
        sv.check_out(monitor, v, quantity="2", collected=True)
        p.refresh_from_db()
        self.assertEqual(p.status, "COLLECTED")
        self.assertIsNotNone(p.collected_at)
        with self.assertRaises(ValidationError):
            sv.check_in(monitor, p, vehicle_reg="ABZ 1234")
        # staff register page, public verification, menu item for monitors
        c = Client()
        c.force_login(monitor)
        self.assertContains(c.get("/staff/social/permit-checks/?number=" + p.reference), "Collected")
        self.assertContains(c.get("/staff/"), "Permit check-in / check-out")
        self.assertContains(self.client.get("/verify/permit/?number=" + p.reference), "COLLECTED")
        # a resident cannot run the register
        with self.assertRaises(Exception):
            sv.check_in(self.user("resident"), p)
        self.assertGreaterEqual(p.valid_to, timezone.localdate() + timedelta(days=0))

    def test_new_resident_without_account_gets_one_for_permit(self):
        from accounts.models import User

        u = User.objects.create_user("sandman", password="x", first_name="Simba", last_name="Collector", user_type=User.UserType.CLIENT, phone="0778880000")
        res = sync.push(u, [{"op_id": str(uuid.uuid4()), "type": "permit.apply", "payload": {"permit_type": "SAND", "location": "Save river", "quantity": 3}}])[0]
        self.assertEqual(res["status"], "applied", res)
        self.assertEqual(u.client_accounts.count(), 1)

    def test_app_save_fills_blank_fields_with_defaults(self):
        """A field the app leaves blank takes the register's default (the website form pre-fills it), and a
        refusal names the field by its label."""
        res = sync.push(self.user("ceo.pa"), [{"op_id": str(uuid.uuid4()), "type": "register.save", "payload": {
            "register": "appointments", "id": str(uuid.uuid4()), "fields": {
                "date": "2026-12-10", "start_time": "08:00", "end_time": "", "with_whom": "Mayor", "purpose": "Briefing",
                "venue": "", "status": "SCHEDULED"}}}])[0]
        self.assertEqual(res["status"], "applied", res)
        self.assertEqual(res["record"]["venue"], "CEO's office")
        res = sync.push(self.user("ceo.pa"), [{"op_id": str(uuid.uuid4()), "type": "register.save", "payload": {
            "register": "appointments", "id": str(uuid.uuid4()), "fields": {"date": "2026-12-10", "start_time": "08:00", "with_whom": "Mayor"}}}])[0]
        self.assertEqual(res["status"], "rejected", res)
        self.assertIn("Purpose", res["error"])

    def test_notices_reach_residents(self):
        titles = [n.title for n in sync.entities_for(self.user("resident"))["public_notices"][0]]
        self.assertIn("Water interruption – Checheche, Friday", titles)
        with self.assertRaises(PermissionDenied):
            sync.op_register_save(self.user("cashier"), {"register": "public_notices", "fields": {"title": "x", "body": "y"}})
        res = sync.push(self.user("liaison"), [{"op_id": str(uuid.uuid4()), "type": "register.save", "payload": {
            "register": "public_notices", "id": str(uuid.uuid4()), "fields": {"title": "Ward 25 meeting", "category": "MEETING", "body": "Tuesday 10:00"}}}])[0]
        self.assertEqual(res["status"], "applied", res)
