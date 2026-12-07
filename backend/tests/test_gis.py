"""GIS module: layers of points, lines and areas, measured on the server, drawn on the map, imported and exported."""
import io
import json
import zipfile

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, SimpleTestCase
from django.urls import reverse

from gis import geometry
from gis.models import GisFeature, GisLayer

from .base import CouncilTestCase

PW = "Chipinge@2026"
# A square of 0.01° at Chipinge (about 1.04 km × 1.11 km)
SQUARE = {"type": "Polygon", "coordinates": [[[32.62, -20.19], [32.63, -20.19], [32.63, -20.18], [32.62, -20.18]]]}


class GeometryTests(SimpleTestCase):
    def test_area_length_and_inside(self):
        g = geometry.clean(SQUARE)
        self.assertEqual(g["coordinates"][0][0], g["coordinates"][0][-1])          # ring closed
        self.assertAlmostEqual(geometry.area_ha(g), 116.1, delta=1.5)
        self.assertAlmostEqual(geometry.length_km(g), 4.31, delta=0.05)          # perimeter
        self.assertTrue(geometry.contains(g, -20.185, 32.625))
        self.assertFalse(geometry.contains(g, -20.175, 32.625))
        line = geometry.clean({"type": "LineString", "coordinates": [[32.62, -20.19], [32.63, -20.19]]})
        self.assertAlmostEqual(geometry.length_km(line), 1.044, delta=0.01)
        self.assertEqual(geometry.area_ha(line), 0)

    def test_bad_geometry_is_refused(self):
        for bad in ({"type": "Polygon", "coordinates": [[[1, 1], [2, 2]]]}, {"type": "Point", "coordinates": [500, 1]},
                    {"type": "Circle", "coordinates": []}, "x", {"type": "LineString", "coordinates": [[1, 1]]}):
            with self.assertRaises(ValidationError):
                geometry.clean(bad)


class GisTests(CouncilTestCase):
    def web(self, u):
        c = Client()
        self.assertTrue(c.login(username=u, password=PW))
        return c

    def test_who_sees_and_who_draws(self):
        self.assertTrue(GisLayer.objects.filter(name__startswith="Zoning").exists())
        for name in ("land.officer", "engineer", "growthpoint", "ceo"):
            r = self.web(name).get(reverse("gis:map"))
            self.assertEqual(r.status_code, 200, name)
            self.assertContains(r, "gis-canvas")
        self.assertContains(self.web("land.officer").get(reverse("gis:map")), 'data-draw="polygon"')
        self.assertNotContains(self.web("ceo").get(reverse("gis:map")), 'data-draw="polygon"')
        self.assertEqual(self.web("cashier").get(reverse("gis:map")).status_code, 403)
        ceo = self.web("ceo")
        layer = GisLayer.objects.first()
        self.assertEqual(ceo.post(reverse("gis:feature_new"), json.dumps({"layer": str(layer.pk), "geometry": SQUARE}),
                                  content_type="application/json").status_code, 403)
        self.assertEqual(ceo.get(reverse("gis:layer_new")).status_code, 403)

        from accounts.navigation import build_nav
        labels = lambda u: [i["label"] for s in build_nav(self.user(u)) for i in s["items"] if i]
        self.assertIn("GIS", labels("land.officer"))
        self.assertNotIn("GIS", labels("cashier"))

    def test_draw_edit_and_delete_a_feature(self):
        w = self.web("land.officer")
        r = w.post(reverse("gis:layer_new"), {"name": "Parcels – Chipinge", "kind": "polygon", "colour": "#123456", "visible": "on"})
        self.assertEqual(r.status_code, 302)
        layer = GisLayer.objects.get(name="Parcels – Chipinge")
        r = w.post(reverse("gis:feature_new"), json.dumps({"layer": str(layer.pk), "name": "Stand 101", "ward": "3", "geometry": SQUARE,
                                                           "properties": {"owner": "Council"}}), content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        f = GisFeature.objects.get(name="Stand 101")
        self.assertEqual(f.ward, 3)
        self.assertAlmostEqual(float(f.area_ha), 116.1, delta=1.5)
        self.assertEqual(r.json()["properties"]["owner"], "Council")

        smaller = {"type": "Polygon", "coordinates": [[[32.62, -20.19], [32.625, -20.19], [32.625, -20.185], [32.62, -20.185]]]}
        r = w.post(reverse("gis:feature_save", args=[f.pk]), json.dumps({"geometry": smaller, "name": "Stand 101A"}), content_type="application/json")
        self.assertEqual(r.status_code, 200)
        f.refresh_from_db()
        self.assertLess(float(f.area_ha), 40)
        bad = w.post(reverse("gis:feature_save", args=[f.pk]), json.dumps({"geometry": {"type": "Polygon", "coordinates": [[[1, 1]]]}}),
                     content_type="application/json")
        self.assertEqual(bad.status_code, 400)
        offices = GisLayer.objects.get(name="Council offices")         # a points layer does not take an area
        r = w.post(reverse("gis:feature_new"), json.dumps({"layer": str(offices.pk), "geometry": SQUARE}), content_type="application/json")
        self.assertEqual(r.status_code, 400)

        self.assertEqual(w.post(reverse("gis:feature_delete", args=[f.pk])).status_code, 200)
        f.refresh_from_db()
        self.assertTrue(f.is_deleted)
        self.assertNotIn("Stand 101A", w.get(reverse("gis:map")).content.decode())

    def test_import_and_export(self):
        w = self.web("engineer")
        doc = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"WARD_NAME": "Ward 1", "WARD": 1}, "geometry": SQUARE},
            {"type": "Feature", "properties": {"name": "Ward 2", "ward": "2"},
             "geometry": {"type": "Polygon", "coordinates": [[[32.63, -20.19], [32.64, -20.19], [32.64, -20.18], [32.63, -20.18], [32.63, -20.19]]]}}]}
        up = SimpleUploadedFile("wards.geojson", json.dumps(doc).encode(), content_type="application/geo+json")
        r = w.post(reverse("gis:import"), {"file": up, "new_name": "Ward boundaries"})
        self.assertEqual(r.status_code, 302, r.content[:1500])
        layer = GisLayer.objects.get(name="Ward boundaries")
        self.assertEqual(layer.kind, "polygon")
        self.assertEqual(sorted(layer.features.values_list("ward", flat=True)), [1, 2])

        kml = w.get(reverse("gis:export", args=[layer.pk, "kml"]))
        self.assertEqual(kml.status_code, 200)
        self.assertIn(b"<Polygon>", kml.content)
        csv = w.get(reverse("gis:export", args=[layer.pk, "csv"])).content.decode()
        self.assertIn("Ward 2", csv)
        gj = json.loads(w.get(reverse("gis:export", args=[layer.pk, "geojson"])).content)
        self.assertEqual(len(gj["features"]), 2)

        # the KML goes back in, replacing what the layer had
        r = w.post(reverse("gis:import"), {"file": SimpleUploadedFile("wards.kml", kml.content), "layer": str(layer.pk), "replace": "on"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(layer.features.alive().count(), 2)
        self.assertEqual(layer.features.count(), 4)

        r = w.post(reverse("gis:import"), {"file": SimpleUploadedFile("x.txt", b"hello"), "new_name": "Junk"})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(GisLayer.objects.filter(name="Junk").exists())

    def test_shapefile_import(self):
        import shapefile

        shp, shx, dbf = io.BytesIO(), io.BytesIO(), io.BytesIO()
        with shapefile.Writer(shp=shp, shx=shx, dbf=dbf, shapeType=shapefile.POLYLINE) as sw:
            sw.field("NAME", "C")
            sw.line([[[32.62, -20.19], [32.63, -20.18]]])
            sw.record("Pipeline A")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("pipes.shp", shp.getvalue())
            z.writestr("pipes.shx", shx.getvalue())
            z.writestr("pipes.dbf", dbf.getvalue())
        r = self.web("engineer").post(reverse("gis:import"), {"file": SimpleUploadedFile("pipes.zip", buf.getvalue()), "new_name": "Pipelines"})
        self.assertEqual(r.status_code, 302, r.content[:1500])
        f = GisFeature.objects.get(layer__name="Pipelines")
        self.assertEqual(f.name, "Pipeline A")
        self.assertGreater(float(f.length_km), 1.4)

    def test_delete_layer_needs_a_reason(self):
        w = self.web("land.officer")
        layer = GisLayer.objects.get(name__startswith="Zoning")
        self.assertEqual(w.get(reverse("gis:layer_delete", args=[layer.pk])).status_code, 200)
        self.assertEqual(w.post(reverse("gis:layer_delete", args=[layer.pk]), {"reason": ""}).status_code, 200)
        self.assertEqual(w.post(reverse("gis:layer_delete", args=[layer.pk]), {"reason": "Replaced by the new survey"}).status_code, 302)
        layer.refresh_from_db()
        self.assertTrue(layer.is_deleted)
        self.assertFalse(layer.features.alive().exists())


class GisApiTests(CouncilTestCase):
    def test_app_reads_layers_and_features(self):
        from rest_framework.test import APIClient

        api = APIClient()
        tok = api.post("/api/v1/auth/login/", {"username": "engineer", "password": PW, "app": "council"}, format="json")
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {tok.data['access']}")
        r = api.get("/api/v1/gis/")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.data["layers"])
        zone = next(f for f in r.data["features"] if f["name"] == "Central business district")
        self.assertGreater(zone["area_ha"], 10)
        self.assertAlmostEqual(zone["lat"], -20.1883, delta=0.01)
        api2 = APIClient()
        tok = api2.post("/api/v1/auth/login/", {"username": "cashier", "password": PW, "app": "council"}, format="json")
        api2.credentials(HTTP_AUTHORIZATION=f"Bearer {tok.data['access']}")
        self.assertEqual(api2.get("/api/v1/gis/").status_code, 403)
