"""The residents' website landing page: council information, log in and create an account."""
from django.test import Client, override_settings

from departments.models import PublicNotice

from .base import CouncilTestCase


@override_settings(CLIENT_HOSTS=["www.crdc.test"], STAFF_HOSTS=["staff.crdc.test"], ALLOWED_HOSTS=["*"])
class LandingPageTests(CouncilTestCase):
    def setUp(self):
        self.c = Client(HTTP_HOST="www.crdc.test")

    def test_shows_council_information_and_account_links(self):
        PublicNotice.objects.create(title="Rates due 31 January", body="Pay before the due date.", category="DEADLINE")
        PublicNotice.objects.create(title="Withdrawn notice", body="x", is_published=False)
        r = self.c.get("/")
        for text in ("About the council", "326 476", "Vision", "Mission", "Core values", "Mandate", "Our leadership",
                     "Chief Executive Officer", "Departments and committees", "Finance Committee", "Help centre",
                     "Residential stands", "Maunganidze Growth Point", "Council notices", "Rates due 31 January",
                     "Checheche Growth Point", "+263 772 181 307", 'href="/portal/login/"', 'href="/portal/register/"'):
            self.assertContains(r, text)
        self.assertNotContains(r, "Withdrawn notice")
        self.assertNotContains(r, 'name="password"')

    def test_log_in_from_the_landing_page(self):
        self.c.get("/")
        r = self.c.post("/portal/login/", {"username": "resident", "password": "Chipinge@2026", "next": "/portal/"})
        self.assertRedirects(r, "/portal/", fetch_redirect_response=False)
        # logged-in residents go straight to their home page
        self.assertEqual(self.c.get("/").status_code, 302)

    def test_no_logo_or_login_fields_in_the_page_body(self):
        body = self.c.get("/").content.decode().split('id="content-start"', 1)[1]
        self.assertNotIn("logo.png", body)
        self.assertNotIn('name="password"', body)
        # information only: no service shortcuts before logging in
        self.assertNotIn("Pay bills", body)
        self.assertNotIn("Apply for a permit", body)

    def test_verify_links_resolve(self):
        for url in ("/verify/", "/verify/permit/", "/verify/licence/", "/verify/letter/", "/verify/receipt/"):
            r = self.c.get(url, {"number": "X-1"})
            self.assertContains(r, "NOT FOUND", msg_prefix=url)

    def test_verify_a_receipt(self):
        from finance.models import Receipt

        rc = Receipt.objects.filter(status="VALID").first()
        r = self.c.get("/verify/", {"type": "receipt", "number": rc.number.lower()})
        self.assertContains(r, "VALID")
        self.assertContains(r, f"{rc.amount:,.2f}")
        rc.status = "VOIDED"
        rc.save(update_fields=["status"])
        self.assertContains(self.c.get("/verify/receipt/", {"number": rc.number}), "CANCELLED")
