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
        for url in ["/portal/letters/", "/portal/letters/request/", "/portal/my-stands/people/", "/portal/fines/", "/portal/fines/find/",
                    "/portal/permits/", "/portal/permits/apply/", "/portal/notices/", "/portal/profile/"]:
            self.assertEqual(c.get(url).status_code, 200, url)
        for label in ["Letters &amp; certificates", "People on my stands", "Fines", "Sand &amp; resource permits", "Council notices", "My profile",
                      "Proof of residence"]:
            self.assertContains(home, label)

    def test_proof_of_residence_for_me_then_pay_and_open_the_letter(self):
        tsitsi = User.objects.get(username="tsitsi")
        house = Property.objects.get(stand_number="612")
        c = self.web()
        r = c.post("/portal/letters/request/", {"kind": "RESIDENCE", "property": str(house.pk), "letter_for": "ME", "first_name": "Tsitsi",
                                                "last_name": "Mapfumo", "id_number": "63-445566m63", "purpose": "Bank account"})
        req = CertificateRequest.objects.filter(user=tsitsi, purpose="Bank account").get()
        self.assertEqual((req.subject_name, req.subject_id, req.property), ("Tsitsi Mapfumo", "63-445566M63", house))
        if req.fee_bill_id:
            self.assertRedirects(r, f"/portal/pay/?bill={req.fee_bill_id}", fetch_redirect_response=False)
            self.assertContains(c.get("/portal/letters/"), "fee")
        # not issued yet: the letter cannot be opened; once issued it can, and only by its owner
        self.assertEqual(c.get(f"/portal/letters/{req.pk}/").status_code, 404)
        CertificateRequest.objects.filter(pk=req.pk).update(status=CertificateRequest.Status.ISSUED, number="POR-1")
        self.assertContains(c.get(f"/portal/letters/{req.pk}/"), "Tsitsi Mapfumo")
        self.assertEqual(self.web("resident").get(f"/portal/letters/{req.pk}/").status_code, 404)

    def test_letter_for_a_new_person_on_the_stand_and_clear_errors(self):
        tsitsi = User.objects.get(username="tsitsi")
        house = Property.objects.get(stand_number="612")
        c = self.web()
        c.post("/portal/letters/request/", {"kind": "RESIDENCE", "property": str(house.pk), "letter_for": "NEW", "first_name": "Rudo",
                                            "last_name": "Mapfumo", "id_number": "63-123123R63", "relationship": "SIBLING", "purpose": "School"})
        self.assertTrue(StandBeneficiary.objects.filter(property=house, full_name="Rudo Mapfumo", relationship="SIBLING").exists())
        self.assertTrue(CertificateRequest.objects.filter(user=tsitsi, subject_name="Rudo Mapfumo").exists())
        # a burial order without the date of death: the council's own message is shown, nothing is saved
        r = c.post("/portal/letters/request/", {"kind": "BURIAL", "other_party_name": "T. Chiwara", "place": "Gaza"})
        self.assertContains(r, "date of death")
        self.assertFalse(CertificateRequest.objects.filter(user=tsitsi, kind="BURIAL", place="Gaza").exists())

    def test_people_on_my_stand_add_edit_remove(self):
        house = Property.objects.get(stand_number="612")
        c = self.web()
        self.assertContains(c.get("/portal/my-stands/people/"), "Tafadzwa Mapfumo")
        c.post(f"/portal/my-stands/{house.pk}/people/add/", {"full_name": "Gogo Mapfumo", "relationship": "PARENT", "lives_here": "on"})
        b = StandBeneficiary.objects.get(property=house, full_name="Gogo Mapfumo")
        c.post(f"/portal/my-stands/{house.pk}/people/{b.pk}/", {"full_name": "Gogo Mapfumo", "relationship": "PARENT", "phone": "0771000000",
                                                                "lives_here": "on"})
        b.refresh_from_db()
        self.assertEqual(b.phone, "0771000000")
        c.post(f"/portal/my-stands/{house.pk}/people/{b.pk}/", {"remove": "1"})
        b.refresh_from_db()
        self.assertFalse(b.is_active)
        # someone else's stand is not reachable
        other = Property.objects.get(stand_number="101")
        self.assertEqual(c.get(f"/portal/my-stands/{other.pk}/people/add/").status_code, 404)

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
            self.assertContains(page, f"?bill={fine.bill_id}")

    def test_apply_for_a_sand_permit(self):
        c = self.web("resident")
        c.post("/portal/permits/apply/", {"permit_type": "SAND", "location": "Save river", "ward": "5", "quantity": "10", "days": "30"})
        p = ResourcePermit.objects.get(location="Save river")
        self.assertEqual((p.status, p.fee), (ResourcePermit.Status.APPLIED, 30))
        self.assertContains(c.get("/portal/permits/"), p.reference)

    def test_edit_my_profile(self):
        c = self.web("resident")
        c.post("/portal/profile/", {"first_name": "Rita", "last_name": "Resident", "phone": "0772222222", "email": "", "national_id": "63-1x63", "ward": "4"})
        u = User.objects.get(username="resident")
        self.assertEqual((u.first_name, u.phone, u.national_id, u.ward), ("Rita", "0772222222", "63-1X63", 4))
        r = c.post("/portal/profile/", {"first_name": "", "last_name": "Resident", "phone": "0772222222"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(User.objects.get(username="resident").first_name, "Rita")
