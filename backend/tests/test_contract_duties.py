"""Contracted personnel by department: engagements with the department's own duties, contract terms, work reports
confirmed by the supervisor or head of department, tasks from the head; and deleting a record asks for a reason."""
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client
from django.utils import timezone
from rest_framework.test import APIClient

from accounts import contracts as ct
from core.models import AuditLog
from departments.models import Road

from .base import CouncilTestCase


class ContractDutiesTests(CouncilTestCase):
    def setUp(self):
        cache.clear()

    def issue(self, issuer, features, **kw):
        today = timezone.localdate()
        data = dict(first_name="Rudo", last_name="Banda", national_id="63-555111 Q 12", phone="0772333444",
                    start_date=today - timedelta(days=3), end_date=today + timedelta(days=60), features=list(features))
        data.update(kw)
        return ct.issue(self.user(issuer), **data)

    def web(self, user):
        c = Client()
        c.force_login(user if not isinstance(user, str) else self.user(user))
        return c

    def test_each_department_offers_its_own_engagements_and_duties(self):
        social = {k for k, _l in ct.feature_choices(department="SOCIAL")}
        self.assertTrue({"diptanks", "pound", "burials", "permit_checks", "livestock", "health"} <= social)
        self.assertNotIn("revenue", social)
        tech = {k for k, _l in ct.feature_choices(department="TECH")}
        self.assertTrue({"works", "projects", "plans"} <= tech)
        self.assertFalse({"diptanks", "revenue", "pound"} & tech)
        for dept, items in ct.ENGAGEMENTS.items():
            offered = {k for k, _l in ct.feature_choices(department=dept)}
            for key, label, feats, duties in items:
                self.assertTrue(set(feats) <= offered, f"{dept}/{key}: {set(feats) - offered}")
                self.assertTrue(duties)
        # The Director of Social Services gives a dip tank attendant the department's dip tank rights,
        # never approval or payment rights.
        c, _code = self.issue("social.director", ["diptanks", "livestock"], engagement="diptank_attendant")
        self.assertEqual(c.position, "Dip tank attendant")
        self.assertIn("diptanks.manage", c.caps)
        self.assertFalse([x for x in c.caps if x.endswith((".approve", ".authorise", ".pay")) or x.startswith(("payroll", "users", "contracts."))])
        with self.assertRaises(ValidationError):
            self.issue("social.director", ["revenue"], national_id="1")
        with self.assertRaises(ValidationError):                 # an engagement from another department
            self.issue("social.director", ["pound"], engagement="artisan", national_id="2")

    def test_only_the_ceo_engages_for_another_department(self):
        with self.assertRaises(PermissionDenied):
            self.issue("engineer", ["diptanks"], department="SOCIAL")
        c, _code = self.issue("ceo", ["pound"], department="SOCIAL", engagement="pound_keeper")
        self.assertEqual((c.department, c.user.department), ("SOCIAL", "SOCIAL"))

    def test_terms_reports_and_earnings(self):
        sup = self.user("tech.officer")
        c, code = self.issue("engineer", ["works", "requests"], engagement="artisan", supervisor=sup, rate=Decimal("20"), rate_basis="DAY",
                             contract_value=Decimal("600"), deliverables="Repair 10 street lights.")
        with self.assertRaises(ValidationError):                 # a supervisor from another department
            self.issue("engineer", ["works"], supervisor=self.user("accountant"), national_id="3")
        person = c.user
        self.assertIn("contracts.report", person.capabilities)
        page = self.web(person).get("/staff/my-contract/")
        self.assertContains(page, "Repair 10 street lights.")
        self.assertContains(page, "Report work done")
        r = self.web(person).post("/staff/my-contract/", {"date": "", "work_done": ""})
        self.assertContains(r, "Describe the work done.")
        future = (timezone.localdate() + timedelta(days=2)).isoformat()
        self.assertContains(self.web(person).post("/staff/my-contract/", {"date": future, "work_done": "x"}), "cannot be in the future")
        ok = self.web(person).post("/staff/my-contract/", {"date": timezone.localdate().isoformat(), "work_done": "Replaced 4 lamps",
                                                           "quantity": "2", "location": "Main street"})
        self.assertEqual(ok.status_code, 302)
        rep = c.reports.get()
        self.assertTrue(sup.notifications.filter(title__contains=c.reference).exists())
        # The contracted person cannot confirm their own report; an officer in another department cannot see it.
        with self.assertRaises(PermissionDenied):
            ct.review_report(person, rep, confirm=True)
        self.assertEqual(self.web("accountant").get(f"/staff/contracts/{c.pk}/").status_code, 404)
        # The supervisor sees the contract (but not the head's actions), and returns without a reason is refused.
        page = self.web(sup).get(f"/staff/contracts/{c.pk}/")
        self.assertContains(page, "Replaced 4 lamps")
        self.assertNotContains(page, "Revoke access")
        self.web(sup).post(f"/staff/contracts/{c.pk}/", {"action": "return", "report": rep.pk, "note": ""})
        rep.refresh_from_db()
        self.assertEqual(rep.status, "SUBMITTED")
        self.web(sup).post(f"/staff/contracts/{c.pk}/", {"action": "confirm", "report": rep.pk})
        rep.refresh_from_db()
        self.assertEqual(rep.status, "CONFIRMED")
        e = ct.earnings(c)
        self.assertEqual((e["confirmed"], e["earned"], e["balance"]), (Decimal("2"), Decimal("40"), Decimal("560")))
        self.assertTrue(person.notifications.filter(title__contains="confirmed").exists())
        # The supervisor cannot revoke or issue codes.
        self.web(sup).post(f"/staff/contracts/{c.pk}/", {"action": "revoke", "reason": "x"})
        c.refresh_from_db()
        self.assertIsNone(c.revoked_at)

    def test_head_assigns_tasks_and_the_app_api(self):
        c, code = self.issue("engineer", ["works"], engagement="works_supervisor", rate=Decimal("2500"), rate_basis="MONTH")
        head = self.web("engineer")
        page = head.get(f"/staff/contracts/{c.pk}/")
        self.assertContains(page, f"/staff/tasks/new/?assigned_to={c.user_id}")
        form = head.get(f"/staff/tasks/new/?assigned_to={c.user_id}&department=TECH")
        self.assertContains(form, f'<option value="{c.user_id}" selected')
        r = head.post("/staff/tasks/new/", {"kind": "TASK", "title": "Inspect culverts on Checheche road", "department": "TECH",
                                            "assigned_to": c.user_id, "priority": "NORMAL"})
        self.assertEqual(r.status_code, 302)
        self.assertContains(head.get(f"/staff/contracts/{c.pk}/"), "Inspect culverts on Checheche road")
        # App: engagements and terms for the head; the contracted person submits a report through the API.
        api = APIClient()
        api.force_authenticate(self.user("engineer"))
        lst = api.get("/api/v1/contracts/").data
        self.assertIn("works_supervisor", {e["key"] for e in lst["engagements"]})
        self.assertNotIn("revenue", {f["key"] for f in lst["features"]})
        made = api.post("/api/v1/contracts/", {"first_name": "A", "last_name": "B", "national_id": "77-1 A 1", "phone": "0771",
                                               "engagement": "artisan", "rate": "18.50", "rate_basis": "DAY",
                                               "start_date": timezone.localdate().isoformat(),
                                               "end_date": (timezone.localdate() + timedelta(days=5)).isoformat(), "features": ["works"]}, format="json")
        self.assertEqual(made.status_code, 201, made.data)
        self.assertEqual((made.data["engagement_label"], made.data["rate"], made.data["position"]), ("Artisan (builder, electrician, plumber)", "18.50",
                                                                                                    "Artisan (builder, electrician, plumber)"))
        me = APIClient()
        me.force_authenticate(c.user)
        rep = me.post("/api/v1/my-contract/", {"date": timezone.localdate().isoformat(), "work_done": "Graded 2 km", "quantity": 1}, format="json")
        self.assertEqual(rep.status_code, 201, rep.data)
        rid = rep.data["reports"][0]["id"]
        done = api.post(f"/api/v1/contracts/{c.pk}/", {"action": "confirm_report", "report": rid}, format="json")
        self.assertEqual(done.data["reports"][0]["status"], "CONFIRMED")
        self.assertEqual(done.data["earned"], "2500.00")


class DeleteReasonTests(CouncilTestCase):
    def test_web_delete_needs_a_reason_and_the_bin_shows_it(self):
        c = Client()
        c.force_login(self.user("engineer"))
        road = Road.objects.create(name="Reason test road", length_km=1, created_by=self.user("engineer"))
        url = f"/delete/departments.Road/{road.pk}/"
        page = c.get(url)
        self.assertContains(page, 'name="reason"')
        r = c.post(url, {"reason": ""})
        self.assertContains(r, "Give the reason for deleting this.")
        road.refresh_from_db()
        self.assertFalse(road.is_deleted)
        c.post(url, {"reason": "Captured twice", "next": "/staff/"})
        road.refresh_from_db()
        self.assertTrue(road.is_deleted)
        self.assertTrue(AuditLog.objects.filter(action="DELETE", message__contains="Captured twice").exists())
        self.assertContains(c.get("/staff/deleted-records/"), "Captured twice")
