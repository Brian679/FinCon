"""The client website offers what the client app offers: letters & certificates, people on my stand, fines,
natural-resource permits, notices and my profile."""
from django.test import Client, override_settings

from accounts.models import User
from finance.models import CertificateRequest, Offence, Property, StandBeneficiary
from social.models import ResourcePermit

from .base import CouncilTestCase

HOST = "www.crdc.test"


@override_settings(CLIENT_HOSTS=[HOST], STAFF_HOSTS=["staff.crdc.test"], ALLOWED_HOSTS=["*"])
class ClientWebsiteParityTests(CouncilTestCase):
    def web(self, username="tsitsi"):
        c = Client(HTTP_HOST=HOST)
        c.force_login(User.objects.get(username=username))
        return c

    def test_every_new_page_opens_and_is_in_the_menu(self):
        c = self.web()
        home = c.get("/portal/")
        for url in ["/portal/letters/", "/portal/letters/request/", "/portal/my-properties/people/", "/portal/fines/", "/portal/fines/find/",
                    "/portal/permits/", "/portal/permits/apply/", "/portal/notices/", "/portal/profile/"]:
            self.assertEqual(c.get(url).status_code, 200, url)
        for label in ["My bills", "My properties", "Statements", "Letters &amp; certificates", "Proof of residence", "Licences", "Permits", "Fines",
                      "Council notices", "My profile"]:
            self.assertContains(home, label)

    def test_proof_of_residence_for_me_then_pay_and_open_the_letter(self):
        tsitsi = User.objects.get(username="tsitsi")
        house = Property.objects.get(stand_number="612")
        c = self.web()
        r = c.post("/portal/letters/request/", {"kind": "RESIDENCE", "stand_number": "Stand 612", "letter_for": "ME", "first_name": "Tsitsi",
                                                "last_name": "Mapfumo", "id_number": "63-445566m63", "purpose": "Bank account"})
        req = CertificateRequest.objects.filter(user=tsitsi, purpose="Bank account").get()
        self.assertEqual((req.subject_name, req.subject_id, req.property), ("Tsitsi Mapfumo", "63-445566M63", house))
        # no approval needed: the letter is ready straight away, and only its owner can open it
        self.assertEqual(req.status, CertificateRequest.Status.ISSUED)
        self.assertRedirects(r, "/portal/letters/", fetch_redirect_response=False)
        self.assertContains(c.get("/portal/letters/"), "View / print")
        self.assertContains(c.get(f"/portal/letters/{req.pk}/"), "Tsitsi Mapfumo")
        self.assertEqual(self.web("resident").get(f"/portal/letters/{req.pk}/").status_code, 404)

    def test_letter_for_a_new_person_on_the_stand_and_clear_errors(self):
        tsitsi = User.objects.get(username="tsitsi")
        house = Property.objects.get(stand_number="612")
        c = self.web()
        c.post("/portal/letters/request/", {"kind": "RESIDENCE", "stand_number": "Stand 612", "letter_for": "NEW", "first_name": "Rudo",
                                            "last_name": "Mapfumo", "id_number": "63-123123R63", "relationship": "SIBLING", "purpose": "School enrolment"})
        self.assertTrue(StandBeneficiary.objects.filter(property=house, full_name="Rudo Mapfumo", relationship="SIBLING").exists())
        self.assertTrue(CertificateRequest.objects.filter(user=tsitsi, subject_name="Rudo Mapfumo").exists())
        # burial orders are no longer offered; a cession without the new owner shows the council's own message
        self.assertNotContains(c.get("/portal/letters/request/"), "Burial order")
        c.post("/portal/letters/request/", {"kind": "BURIAL", "other_party_name": "T. Chiwara"})
        self.assertFalse(CertificateRequest.objects.filter(user=tsitsi, kind="BURIAL").exists())
        r = c.post("/portal/letters/request/", {"kind": "CESSION", "stand_number": "612"})
        self.assertContains(r, "new owner")

    def test_people_on_my_stand_add_edit_remove(self):
        house = Property.objects.get(stand_number="612")
        c = self.web()
        self.assertContains(c.get("/portal/my-properties/people/"), "Tafadzwa Mapfumo")
        c.post(f"/portal/my-properties/{house.pk}/people/add/", {"full_name": "Gogo Mapfumo", "relationship": "PARENT", "lives_here": "on"})
        b = StandBeneficiary.objects.get(property=house, full_name="Gogo Mapfumo")
        c.post(f"/portal/my-properties/{house.pk}/people/{b.pk}/", {"full_name": "Gogo Mapfumo", "relationship": "PARENT", "phone": "0771000000",
                                                                "lives_here": "on"})
        b.refresh_from_db()
        self.assertEqual(b.phone, "0771000000")
        c.post(f"/portal/my-properties/{house.pk}/people/{b.pk}/", {"remove": "1"})
        b.refresh_from_db()
        self.assertFalse(b.is_active)
        # someone else's stand is not reachable
        other = Property.objects.get(stand_number="101")
        self.assertEqual(c.get(f"/portal/my-properties/{other.pk}/people/add/").status_code, 404)

    def test_find_a_fine_and_pay_it(self):
        from finance import services as fin

        officer = next(u for u in User.objects.filter(user_type="STAFF", is_active=True) if u.has_cap("fines.issue"))
        fine = fin.issue_fine(officer, offence=Offence.objects.first(), offender_name="Someone", location="Checkpoint",
                              national_id="63-777888X63", phone="0779999999")
        c = self.web("resident")
        r = c.post("/portal/fines/find/", {"reference": fine.reference, "id_or_phone": "0770000000"})
        self.assertContains(r, "does not match")
        c.post("/portal/fines/find/", {"reference": fine.reference.lower(), "id_or_phone": "63-777888x63"})
        page = c.get("/portal/fines/")
        self.assertContains(page, fine.reference)
        if fine.bill_id:
            self.assertContains(c.get("/portal/bills/"), fine.bill.number)

    def test_apply_for_a_sand_permit(self):
        from django.utils import timezone

        c = self.web("resident")
        r = c.post("/portal/permits/apply/", {"permit_type": "SAND", "location": "Save river", "ward": "5", "quantity": "10", "days": "7",
                                              "collection_date": str(timezone.localdate())})
        p = ResourcePermit.objects.get(location="Save river")
        # no approval: billed straight away and the resident goes to pay it (EcoCash / InnBucks only)
        self.assertEqual((p.status, p.fee), (ResourcePermit.Status.APPROVED, 30))
        self.assertRedirects(r, f"/portal/pay/bills/?ids={p.bill_id}", fetch_redirect_response=False)
        pay = c.get(f"/portal/pay/bills/?ids={p.bill_id}")
        self.assertContains(pay, "InnBucks")
        self.assertNotContains(pay, "OneMoney")
        self.assertContains(c.get("/portal/permits/"), p.reference)
        self.assertEqual(c.get(f"/portal/permits/{p.pk}/print/").status_code, 404)      # not issued until paid

    def test_building_plan_with_several_files(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from departments.models import BuildingPlan

        c = self.web("resident")
        files = [SimpleUploadedFile("floor.pdf", b"%PDF-1.4 a", "application/pdf"), SimpleUploadedFile("site.jpg", b"jpg", "image/jpeg")]
        r = c.post("/portal/building-plans/new/", {"stand_number": "55", "location": "Checheche", "ward": "5", "development_type": "RES",
                                                    "description": "3 rooms", "floor_area": "60", "phone": "0771111111", "files": files})
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["form"].errors)
        plan = BuildingPlan.objects.get(stand_number="55")
        self.assertEqual(sorted(plan.files.values_list("name", flat=True)), ["floor.pdf", "site.jpg"])
        self.assertTrue(plan.drawing)
        c.post(f"/portal/building-plans/{plan.pk}/files/", {"files": [SimpleUploadedFile("deeds.pdf", b"%PDF", "application/pdf")]})
        self.assertEqual(plan.files.count(), 3)
        bad = c.post(f"/portal/building-plans/{plan.pk}/files/", {"files": [SimpleUploadedFile("virus.exe", b"x")]})
        self.assertContains(bad, "virus.exe")
        self.assertEqual(plan.files.count(), 3)
        # the app sends several files at once; the officer sees every file
        from rest_framework.test import APIClient

        api = APIClient()
        api.force_authenticate(User.objects.get(username="resident"))
        res = api.post(f"/api/v1/plans/{plan.pk}/drawing/", {"file": [SimpleUploadedFile("a.png", b"p", "image/png"),
                                                                      SimpleUploadedFile("b.png", b"p", "image/png")]}, format="multipart")
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(len(res.json()["files"]), 5)
        staff = Client()
        staff.force_login(next(u for u in User.objects.filter(user_type="STAFF", is_active=True) if u.has_cap("plans.view")))
        page = staff.get(f"/staff/technical/plans/{plan.pk}/")
        for name in ("floor.pdf", "site.jpg", "deeds.pdf", "a.png", "b.png"):
            self.assertContains(page, name)
        f = plan.files.get(name="deeds.pdf")
        self.assertEqual(staff.get(f"/staff/technical/plans/{plan.pk}/files/{f.pk}/").status_code, 200)

    def test_edit_my_profile(self):
        c = self.web("resident")
        c.post("/portal/profile/", {"first_name": "Rita", "last_name": "Resident", "phone": "0772222222", "email": "", "national_id": "63-1x63", "ward": "4"})
        u = User.objects.get(username="resident")
        self.assertEqual((u.first_name, u.phone, u.national_id, u.ward), ("Rita", "0772222222", "63-1X63", 4))
        r = c.post("/portal/profile/", {"first_name": "", "last_name": "Resident", "phone": "0772222222"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(User.objects.get(username="resident").first_name, "Rita")

    def test_stand_numbers_are_typed_and_there_is_no_link_account_option(self):
        import uuid

        from api import sync
        from finance.models import Licence

        tsitsi = User.objects.get(username="tsitsi")
        c = self.web()
        self.assertEqual(c.get("/portal/accounts/link/").status_code, 404)
        self.assertEqual(c.get("/portal/licences/apply/").status_code, 404)
        for url in ["/portal/", "/portal/statements/", "/portal/bills/", "/portal/my-properties/", "/portal/letters/request/"]:
            page = c.get(url)
            self.assertNotContains(page, "/portal/accounts/link/")
            self.assertNotContains(page, "Link an account")
        self.assertContains(c.get("/portal/letters/request/"), 'name="stand_number"')
        # a clearance for a stand that is not hers: plain message, nothing saved
        r = c.post("/portal/letters/request/", {"kind": "CLEARANCE", "stand_number": "101"})
        self.assertContains(r, "Stand 101 is not registered to you")
        # proof of residence at a stand that is not registered to her: written as her address
        c.post("/portal/letters/request/", {"kind": "RESIDENCE", "stand_number": "999", "letter_for": "ME", "first_name": "Tsitsi",
                                            "last_name": "Mapfumo", "id_number": "63-445566M63", "purpose": "Other",
                                            "purpose_other": "Passport"})
        por = CertificateRequest.objects.get(user=tsitsi, purpose="Passport")
        self.assertEqual((por.property, por.address, por.status), (None, "Stand 999", "ISSUED"))
        # licence: typed stand number -> that stand and its account
        fin_apply = __import__("finance.services", fromlist=["apply_licence"])
        prop, acc = fin_apply.find_my_stand(tsitsi, "b20")
        fin_apply.apply_licence(tsitsi, account=acc, licence_type="SHOP", business_name="Mapfumo Hardware", business_activity="Hardware",
                                premises="Stand B20", property=prop)
        lic = Licence.objects.get(applicant=tsitsi, business_name="Mapfumo Hardware", premises="Stand B20")
        self.assertEqual((lic.property.stand_number, lic.account), ("B20", lic.property.account))
        # the client app sends the typed stand number the same way
        house = Property.objects.get(stand_number="612")
        res = sync.push(tsitsi, [{"op_id": str(uuid.uuid4()), "type": "certificate.request", "payload": {
            "id": str(uuid.uuid4()), "kind": "OWNERSHIP", "stand_number": "612", "purpose": "Bank loan"}}])[0]
        self.assertEqual(res["status"], "applied", res)
        self.assertEqual(CertificateRequest.objects.get(user=tsitsi, purpose="Bank loan").property, house)
        res = sync.push(tsitsi, [{"op_id": str(uuid.uuid4()), "type": "licence.apply", "payload": {
            "id": str(uuid.uuid4()), "stand_number": "C21", "licence_type": "SHOP", "business_name": "Tuck shop 2", "premises": "Stand C21"}}])[0]
        self.assertEqual(res["status"], "applied", res)
        res = sync.push(tsitsi, [{"op_id": str(uuid.uuid4()), "type": "licence.apply", "payload": {
            "id": str(uuid.uuid4()), "stand_number": "101", "licence_type": "SHOP", "business_name": "X", "premises": "Stand 101"}}])[0]
        self.assertNotEqual(res["status"], "applied")
