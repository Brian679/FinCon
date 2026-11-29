"""Administration department: HR file, recruitment, training, discipline, fleet, supplier quotations, dashboard alerts."""
import uuid
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import Client
from django.utils import timezone
from rest_framework.test import APIClient

from departments import models as dm
from departments.registers import form_for
from departments.services import admin_alerts
from finance import services as fs
from finance.models import Requisition, RequisitionItem, Supplier

from .base import CouncilTestCase

PW = "Chipinge@2026"


class AdminDepartmentTests(CouncilTestCase):
    def api(self, username):
        c = APIClient()
        tok = c.post("/api/v1/auth/login/", {"username": username, "password": PW, "app": "council"}, format="json").data["access"]
        c.credentials(HTTP_AUTHORIZATION=f"Bearer {tok}")
        return c

    def pull(self, username):
        return self.api(username).post("/api/v1/sync/pull/", {"cursors": {}}, format="json").data["entities"]

    def test_contract_needs_end_date(self):
        f = form_for("staff_records")(data={"employee": self.user("liaison").pk, "employment_type": "CONTRACT"})
        self.assertFalse(f.is_valid())
        self.assertIn("contract_end", f.errors)

    def test_log_book_and_fuel_keep_the_odometer_honest(self):
        v = dm.Vehicle.objects.get(reg_number="AEZ 4471")
        start = v.odometer
        bad = form_for("trips")(data={"vehicle": v.pk, "driver": self.user("ceo").pk, "date": timezone.localdate(), "purpose": "x",
                                      "destination": "y", "odometer_out": start - 100})
        self.assertFalse(bad.is_valid())                         # cannot go below the last reading
        back = form_for("trips")(data={"vehicle": v.pk, "driver": self.user("ceo").pk, "date": timezone.localdate(), "purpose": "x",
                                       "destination": "y", "odometer_out": start, "odometer_in": start - 1})
        self.assertFalse(back.is_valid())                        # in < out
        ok = form_for("trips")(data={"vehicle": v.pk, "driver": self.user("ceo").pk, "date": timezone.localdate(), "purpose": "x",
                                     "destination": "y", "odometer_out": start, "odometer_in": start + 120})
        self.assertTrue(ok.is_valid(), ok.errors)
        ok.save()
        v.refresh_from_db()
        self.assertEqual(v.odometer, start + 120)
        latest = dm.FuelIssue.objects.filter(vehicle=v).order_by("-odometer").first()
        self.assertEqual(latest.km_per_litre, round((91610 - 90800) / 55, 1))

    def _requisition(self, total):
        officer = self.user("tech.officer")
        req = Requisition.objects.create(requested_by=officer, department="TECH", purpose="Culvert pipes", created_by=officer)
        RequisitionItem.objects.create(requisition=req, description="Pipe", quantity=1, unit_cost=Decimal(total))
        fs.submit_requisition(officer, req)
        for who in ("engineer", "procurement", "admin.officer", "ceo", "accountant", "treasurer"):
            fs.decide_requisition(self.user(who), req, True)
        return req

    def test_three_quotations_and_selected_supplier_for_large_purchases(self):
        req = self._requisition("1500")
        sups = list(Supplier.objects.filter(status="ACTIVE")[:3])
        with self.assertRaises(ValidationError):
            fs.raise_purchase_order(self.user("procurement"), req, sups[0])          # no quotations
        for i, sup in enumerate(sups):
            dm.SupplierQuotation.objects.create(requisition=req, supplier=sup, supplier_name=sup.name, amount=Decimal(1400 + i * 50))
        with self.assertRaises(ValidationError):
            fs.raise_purchase_order(self.user("procurement"), req, sups[0])          # none selected
        q = dm.SupplierQuotation.objects.get(requisition=req, supplier=sups[1])
        q.selected, q.selection_reason = True, "Fastest delivery"
        q.save()
        with self.assertRaises(ValidationError):
            fs.raise_purchase_order(self.user("procurement"), req, sups[0])          # not the selected supplier
        po = fs.raise_purchase_order(self.user("procurement"), req, sups[1])
        self.assertEqual(po.supplier, sups[1])
        small = self._requisition("200")
        self.assertTrue(fs.raise_purchase_order(self.user("procurement"), small, sups[0]).pk)   # below the threshold

    def test_selected_quotation_needs_a_reason(self):
        req = self._requisition("300")
        f = form_for("quotations")(data={"requisition": req.pk, "supplier_name": "Manica Fuels", "amount": "300", "selected": "on"})
        self.assertFalse(f.is_valid())

    def test_recruitment_positions_and_discipline_outcome(self):
        vac = dm.Vacancy.objects.create(title="Driver", department="ADMIN", positions=1, closing_date=timezone.localdate())
        dm.Applicant.objects.create(vacancy=vac, full_name="A", status="APPOINTED")
        f = form_for("applicants")(data={"vacancy": vac.pk, "full_name": "B", "status": "APPOINTED"})
        self.assertFalse(f.is_valid())                           # only one position
        case = dm.DisciplinaryCase.objects.first()
        f = form_for("discipline")(instance=case, data={"employee": case.employee_id, "kind": case.kind, "opened_on": case.opened_on,
                                                         "description": case.description, "status": "CLOSED", "outcome": "PENDING"})
        self.assertFalse(f.is_valid())

    def test_confidential_registers_stay_with_hr(self):
        self.assertIn("disciplinary_cases", self.pull("hr.officer"))
        self.assertIn("staff_records", self.pull("hr.officer"))
        tech = self.pull("tech.officer")
        self.assertNotIn("disciplinary_cases", tech)
        self.assertNotIn("staff_records", tech)
        self.assertEqual(tech["trainings"]["items"], [])        # only their own training records
        w = Client()
        w.login(username="tech.officer", password=PW)
        self.assertNotEqual(w.get("/staff/admin/discipline/").status_code, 200)

    def test_pages_alerts_and_app_save(self):
        w = Client()
        w.login(username="admin.officer", password=PW)
        for url in ("/staff/admin/staff-records/", "/staff/admin/vehicles/", "/staff/admin/vehicle-trips/", "/staff/admin/fuel/",
                    "/staff/admin/vacancies/", "/staff/admin/applicants/", "/staff/admin/trainings/", "/staff/admin/discipline/",
                    "/staff/admin/staff-records/new/", "/staff/admin/vehicles/new/"):
            self.assertEqual(w.get(url).status_code, 200, url)
        labels = dict((label, n) for label, n, _u in admin_alerts(self.user("admin.officer")))
        self.assertGreaterEqual(labels["Contracts ending in 60 days"], 2)
        self.assertGreaterEqual(labels["Vehicle licence / insurance due in 30 days"], 2)
        self.assertNotContains(w.get("/staff/"), "Administration – action required")
        r = self.api("land.officer").post("/api/v1/sync/push/", {"operations": [{"op_id": str(uuid.uuid4()), "type": "register.save", "payload": {
            "register": "vehicles", "id": str(uuid.uuid4()), "fields": {"reg_number": "AFZ 9001", "make_model": "Honda XR150", "kind": "MOTO",
                                                                          "department": "SOCIAL", "odometer": 1200, "status": "ACTIVE"}}}]},
                                           format="json").data["results"][0]
        self.assertEqual(r["status"], "applied", r)
        self.assertTrue(dm.Vehicle.objects.filter(reg_number="AFZ 9001").exists())
        lend = dm.RecordFile.objects.filter(status="LOAN").first()
        if lend:
            dm.RecordFile.objects.filter(pk=lend.pk).update(due_back=timezone.localdate() - timedelta(days=2))
            self.assertContains(w.get("/staff/admin/records/"), "OVERDUE")
