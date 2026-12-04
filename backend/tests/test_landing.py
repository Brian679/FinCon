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
        for text in ("About the council", "Vision", "Mission", "Core values", "Mandate", "Departments and committees", "Technical Services",
                     "Permits and licences – requirements", "Fees and timelines", "Ways to pay", "Help centre", "office hours",
                     "Verify a council document", "Checheche Growth Point", "Rates due 31 January", 'href="/portal/login/"',
                     "Create an account", 'href="/portal/register/"'):
            self.assertContains(r, text)
        self.assertNotContains(r, "Withdrawn notice")
        self.assertNotContains(r, 'name="password"')

    def test_log_in_from_the_landing_page(self):
        self.c.get("/")
        r = self.c.post("/portal/login/", {"username": "resident", "password": "Chipinge@2026", "next": "/portal/"})
        self.assertRedirects(r, "/portal/", fetch_redirect_response=False)
        # logged-in residents go straight to their home page
        self.assertEqual(self.c.get("/").status_code, 302)

    def test_verify_links_resolve(self):
        for url in ("/verify/permit/", "/verify/licence/", "/verify/letter/"):
            self.assertEqual(self.c.get(url, {"number": "X-1"}).status_code, 200, url)
