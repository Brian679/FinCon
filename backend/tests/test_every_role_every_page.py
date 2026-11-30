"""Every role, every page: each demo user opens every page in their own menu (and its Add form), searches each list and
synchronises the council or client app – nothing may fail, and nobody may open another department's restricted pages."""
from django.test import Client
from rest_framework.test import APIClient

from accounts.models import User

from .base import CouncilTestCase

PW = "Chipinge@2026"


class EveryRoleEveryPageTests(CouncilTestCase):
    def test_every_menu_page_opens_and_searches_for_every_role(self):
        failures = []
        staff = User.objects.filter(user_type="STAFF", is_active=True).exclude(role__in=["", "CONTRACTOR"]).order_by("username")
        self.assertGreater(staff.count(), 20)
        for u in staff:
            c = Client()
            self.assertTrue(c.login(username=u.username, password=PW), u.username)
            for section in u.nav_items():
                for item in section["items"]:
                    url = item["url"]
                    r = c.get(url)
                    if r.status_code != 200:
                        failures.append(f"{u.username} ({u.role}) {section['title']} › {item['label']}: {url} → {r.status_code}")
                        continue
                    if b'name="q"' in r.content:
                        rq = c.get(url, {"q": "a"})
                        if rq.status_code != 200:
                            failures.append(f"{u.username} search {url} → {rq.status_code}")
                    add = item.get("add")
                    if add and c.get(add).status_code != 200:
                        failures.append(f"{u.username} add form {add} → {c.get(add).status_code}")
        self.assertEqual(failures, [], "\n".join(failures))

    def test_every_role_synchronises_the_app(self):
        failures = []
        for u in User.objects.filter(is_active=True).exclude(role="CONTRACTOR").order_by("username"):
            app = "client" if u.is_client else "council"
            c = APIClient()
            r = c.post("/api/v1/auth/login/", {"username": u.username, "password": PW, "app": app}, format="json")
            if r.status_code != 200:
                failures.append(f"{u.username} login {r.status_code}")
                continue
            c.credentials(HTTP_AUTHORIZATION=f"Bearer {r.data['access']}")
            p = c.post("/api/v1/sync/pull/", {"cursors": {}}, format="json")
            if p.status_code != 200:
                failures.append(f"{u.username} pull {p.status_code}")
            me = c.get("/api/v1/me/")
            if me.status_code != 200:
                failures.append(f"{u.username} me {me.status_code}")
        self.assertEqual(failures, [], "\n".join(failures))

    def test_departments_cannot_open_each_others_restricted_pages(self):
        checks = [("engineer", "/staff/finance/vouchers/"), ("engineer", "/staff/finance/payroll/salaries/"), ("tech.officer", "/staff/admin/discipline/"),
                  ("cashier", "/staff/finance/payroll/salaries/"), ("eho", "/staff/finance/accounts/"), ("receptionist", "/staff/finance/reports/"),
                  ("intern", "/staff/finance/receipts/"), ("liaison", "/staff/contracts/"), ("collector", "/staff/finance/vouchers/")]
        for username, url in checks:
            c = Client()
            c.login(username=username, password=PW)
            self.assertNotEqual(c.get(url).status_code, 200, f"{username} could open {url}")
