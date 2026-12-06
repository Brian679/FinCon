"""Lists and pages only link to records the signed-in person may open (no links that end on "not allowed")."""
import re

from django.test import Client

from finance.models import Supplier

from .base import CouncilTestCase


class LinksAllowedTests(CouncilTestCase):
    def page(self, username, url):
        c = Client()
        c.force_login(self.user(username))
        r = c.get(url)
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def test_supplier_rows_link_only_for_procurement(self):
        Supplier.objects.create(name="Link Test Supplies", category="General")
        pat = r"/staff/finance/suppliers/[0-9a-f]{8}-"
        self.assertFalse(re.search(pat, self.page("ceo", "/staff/finance/suppliers/")))         # the CEO views the list but cannot edit
        self.assertTrue(re.search(pat, self.page("procurement", "/staff/finance/suppliers/")))

    def test_open_url_tag_hides_pages_the_user_cannot_open(self):
        from django.template import Context, Template
        from django.test import RequestFactory

        req = RequestFactory().get("/")
        tpl = Template("{% load links %}{% open_url 'finance:vouchers' as u %}[{{ u }}]")
        req.user = self.user("tech.officer")
        self.assertEqual(tpl.render(Context({"request": req})), "[]")
        req.user = self.user("treasurer")
        self.assertEqual(tpl.render(Context({"request": req})), "[/staff/finance/vouchers/]")
