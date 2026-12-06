"""Annual procurement plan (PRAZ), the social welfare register, demo accounts for every role, and the permit document."""
from django.test import Client
from rest_framework.test import APIClient

from accounts.models import User
from accounts.roles import ROLES
from departments.models import ProcurementPlanItem, WelfareAssistance
from social.models import ResourcePermit

from .base import CouncilTestCase

PW = "Chipinge@2026"


class PlanWelfareTests(CouncilTestCase):
    def web(self, u):
        c = Client()
        c.login(username=u, password=PW)
        return c

    def labels(self, u):
        return [i["label"] for s in User.objects.get(username=u).nav_items() for i in s["items"]]

    def test_every_role_has_a_demo_account(self):
        have = set(User.objects.filter(user_type="STAFF").values_list("role", flat=True))
        self.assertEqual(set(ROLES) - have, set())

    def test_procurement_officer_keeps_the_plan(self):
        self.assertIn("Annual Procurement Plan", self.labels("procurement"))
        self.assertIn("Annual Procurement Plan", self.labels("treasurer"))
        self.assertNotIn("Annual Procurement Plan", self.labels("reception"))
        c = self.web("procurement")
        res = c.post("/staff/admin/procurement-plan/new/", {"year": 2026, "department": "TECH", "description": "Tipper truck tyres",
                                                            "category": "GOODS", "estimated_cost": "3200", "method": "RFQ", "quarter": 2,
                                                            "status": "PLANNED"})
        self.assertEqual(res.status_code, 302, getattr(res, "context", None) and res.context["form"].errors)
        self.assertTrue(ProcurementPlanItem.objects.filter(description="Tipper truck tyres").exists())
        # finance can read the plan but not change it
        self.assertEqual(self.web("treasurer").get("/staff/admin/procurement-plan/").status_code, 200)
        self.assertEqual(self.web("treasurer").get("/staff/admin/procurement-plan/new/").status_code, 403)

    def test_social_officer_keeps_the_welfare_register(self):
        self.assertIn("Social welfare – households & assistance", self.labels("social.officer"))
        self.assertNotIn("Social welfare – households & assistance", self.labels("engineer"))
        res = self.web("social.officer").post("/staff/social/welfare/new/", {
            "household_head": "Maria Chitima", "ward": 12, "village": "Mutema", "household_size": 5, "category": "ELDERLY",
            "assistance": "FOOD", "assessed_on": "2026-11-01", "given_on": "2026-11-20", "status": "ASSESSED"})
        self.assertEqual(res.status_code, 302)
        self.assertEqual(WelfareAssistance.objects.get(household_head="Maria Chitima").status, "GIVEN")
        self.assertEqual(self.web("engineer").get("/staff/social/welfare/").status_code, 403)

    def test_app_sync_carries_the_new_registers(self):
        c = APIClient()
        tok = c.post("/api/v1/auth/login/", {"username": "procurement", "password": PW, "app": "council"}, format="json").data["access"]
        c.credentials(HTTP_AUTHORIZATION=f"Bearer {tok}")
        entities = c.post("/api/v1/sync/pull/", {"cursors": {}}, format="json").data["entities"]
        self.assertIn("procurement_plan", entities)

    def test_engineer_sees_plant_but_not_administration(self):
        labels = self.labels("engineer")
        self.assertIn("Fleet Register – plant & vehicles", labels)
        self.assertNotIn("Fuel Register", labels)

    def test_permit_document(self):
        p = ResourcePermit.objects.filter(status="ACTIVE").first()
        page = self.web("social.director").get(f"/staff/social/permits/{p.pk}/print/")
        self.assertContains(page, "Rural District Councils Act [Chapter 29:13]")
        self.assertContains(page, "Environmental Management Act [Chapter 20:27]")
        self.assertContains(page, "Holder's copy")
