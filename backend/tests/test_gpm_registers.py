"""Growth Point Manager: layout plans & stand surveys, development compliance inspections."""
import uuid

from django.test import Client
from django.utils import timezone
from rest_framework.test import APIClient

from departments import models as dm
from finance.models import TradingArea

from .base import CouncilTestCase

PW = "Chipinge@2026"


class GrowthPointRegisterTests(CouncilTestCase):
    def api(self, username):
        c = APIClient()
        tok = c.post("/api/v1/auth/login/", {"username": username, "password": PW, "app": "council"}, format="json").data["access"]
        c.credentials(HTTP_AUTHORIZATION=f"Bearer {tok}")
        return c

    def push(self, username, register, fields):
        return self.api(username).post("/api/v1/sync/push/", {"operations": [{"op_id": str(uuid.uuid4()), "type": "register.save", "payload": {
            "register": register, "id": str(uuid.uuid4()), "fields": fields}}]}, format="json").data["results"][0]

    def test_layout_and_inspection_from_the_app_and_staff_site(self):
        area = TradingArea.objects.alive().first()
        r = self.push("growthpoint", "stand_layouts", {"name": "Checheche Extension 3", "area": str(area.pk), "plan_number": "CH/LP/12",
                                                      "stand_type": "RES", "stands_planned": 40, "status": "SURVEYED", "surveyor": "J. Moyo"})
        self.assertEqual(r["status"], "applied", r)
        lp = dm.StandLayout.objects.get(name="Checheche Extension 3")
        self.assertTrue(lp.reference.startswith("LP"))
        r = self.push("growthpoint", "development_inspections", {"area": str(area.pk), "stand_number": "CH-H17", "owner_name": "Tendai Mapfumo",
                                                                "date": str(timezone.localdate()), "stage": "VACANT", "action": "WARNING"})
        self.assertEqual(r["status"], "applied", r)
        di = dm.DevelopmentInspection.objects.get(stand_number="CH-H17")
        self.assertEqual(di.inspector.username, "growthpoint")
        pulled = self.api("growthpoint").post("/api/v1/sync/pull/", {"cursors": {}}, format="json").data["entities"]
        self.assertTrue(any(x["name"] == "Checheche Extension 3" for x in pulled["stand_layouts"]["items"]))
        self.assertTrue(any(x["action_label"] == "Warning letter" for x in pulled["development_inspections"]["items"]))
        # a cashier cannot write to the Growth Point Manager's registers
        self.assertNotEqual(self.push("cashier", "stand_layouts", {"name": "x", "area": str(area.pk), "stands_planned": 1})["status"], "applied")
        w = Client()
        w.login(username="growthpoint", password=PW)
        for url in ("/staff/growth/layouts/", "/staff/growth/development-inspections/", "/staff/growth/layouts/new/",
                    f"/staff/growth/layouts/{lp.pk}/", f"/staff/growth/development-inspections/{di.pk}/"):
            self.assertEqual(w.get(url).status_code, 200, url)
        self.assertContains(w.get("/staff/"), "Layout Plans &amp; Stand Surveys")
