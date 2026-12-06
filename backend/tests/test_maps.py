"""Google Maps: GPS positions on business centres, stands and field registers; the Map page; location on record pages; the app's map."""
from django.core.exceptions import ValidationError
from django.test import Client, override_settings
from rest_framework.test import APIClient

from core.geo import embed_url, parse_gps, validate_gps
from departments.models import Road
from departments.registers import form_for
from finance.models import Property, TradingArea

from .base import CouncilTestCase

PW = "Chipinge@2026"


class MapTests(CouncilTestCase):
    def web(self, u):
        c = Client()
        c.login(username=u, password=PW)
        return c

    def api(self, u):
        c = APIClient()
        tok = c.post("/api/v1/auth/login/", {"username": u, "password": PW, "app": "council"}, format="json").data["access"]
        c.credentials(HTTP_AUTHORIZATION=f"Bearer {tok}")
        return c

    def test_positions_are_checked(self):
        self.assertEqual(parse_gps("-20.1883, 32.6236"), (-20.1883, 32.6236))
        validate_gps("-20.1883, 32.6236")
        validate_gps("")
        for bad in ("32.6236, -20.1883", "Chipinge", "-20.1883"):
            with self.assertRaises(ValidationError, msg=bad):
                validate_gps(bad)
        f = form_for("roads")(data={"name": "Chipinge–Checheche", "start_point": "Chipinge", "end_point": "Checheche", "surface": "GRAVEL",
                                    "condition": "FAIR", "bridges_culverts": 0, "start_gps": "32.62, -20.18", "end_gps": "-20.20, 32.70",
                                    "route": "-20.19, 32.64\nChipinge"})
        self.assertFalse(f.is_valid())
        self.assertIn("start_gps", f.errors)
        self.assertIn("route", f.errors)
        # both ends located: the length is measured from the line
        f = form_for("roads")(data={"name": "Chipinge–Checheche", "start_point": "Chipinge", "end_point": "Checheche", "surface": "GRAVEL",
                                    "condition": "FAIR", "bridges_culverts": 0, "start_gps": "-20.18, 32.62", "end_gps": "-20.20, 32.70",
                                    "route": "-20.19, 32.66"})
        self.assertTrue(f.is_valid(), f.errors)
        road = f.save()
        self.assertEqual(len(road.path()), 3)
        self.assertGreater(road.length_km, 8)
        self.assertTrue(road.gps)

    def test_demo_places_have_positions(self):
        self.assertFalse(TradingArea.objects.filter(parent__isnull=True, gps="").exists())
        self.assertFalse(Property.objects.filter(gps="").exists())
        self.assertFalse(Road.objects.filter(gps="").exists())

    def test_map_page_shows_what_each_officer_may_see(self):
        stand = Property.objects.exclude(business_name="").first()
        ceo = self.web("ceo").get("/staff/map/")
        self.assertEqual(ceo.status_code, 200)
        self.assertContains(ceo, stand.business_name)
        self.assertContains(ceo, "Roads")
        cashier = self.web("cashier").get("/staff/map/")
        self.assertContains(cashier, "Stands &amp; shops")
        self.assertNotContains(cashier, "Public lighting")
        self.assertEqual(self.web("reception").get("/staff/map/").status_code, 403)
        labels = lambda u: [i["label"] for s in self.user(u).nav_items() for i in s["items"]]  # noqa: E731
        self.assertIn("Map", labels("growthpoint"))
        self.assertNotIn("Map", labels("reception"))

    def test_record_pages_show_the_location(self):
        road = Road.objects.exclude(gps="").first()
        self.assertGreater(len(road.path()), 2)              # a road is a line, not a point
        page = self.web("engineer").get(f"/staff/technical/roads/{road.pk}/")
        self.assertContains(page, "Open the route in Google Maps")
        self.assertContains(page, "+to:")                    # drawn as a route between its GPS points
        self.assertContains(page, "output=embed")
        centre = TradingArea.objects.get(name="Checheche Growth Point")
        board = self.web("growthpoint").get(f"/staff/finance/areas/{centre.pk}/")
        self.assertContains(board, "Open in Google Maps")
        # the form takes a position and offers the device's location
        self.assertContains(self.web("engineer").get("/staff/technical/roads/new/"), 'data-gps="1"')

    @override_settings(GOOGLE_MAPS_API_KEY="test-key")
    def test_with_an_api_key_every_place_is_a_pin(self):
        self.assertIn("/maps/embed/v1/place?key=test-key", embed_url(-20.18, 32.62))
        page = self.web("ceo").get("/staff/map/")
        self.assertContains(page, 'id="map-canvas"')
        self.assertContains(page, "test-key")

    def test_app_map(self):
        res = self.api("natres.officer").get("/api/v1/map/")
        self.assertEqual(res.status_code, 200)
        layers = {p["layer"] for p in res.data["points"]}
        self.assertIn("farms", layers)
        self.assertNotIn("roads", layers)
        self.assertTrue(all(p["link"].startswith("https://www.google.com/maps/") for p in res.data["points"]))
        self.assertEqual(self.api("reception").get("/api/v1/map/").status_code, 403)
        # a register record saved from the app keeps its position
        pulled = self.api("engineer").post("/api/v1/sync/pull/", {"cursors": {}}, format="json").data["entities"]
        self.assertTrue(all(r["gps"] for r in pulled["roads"]["items"]))
