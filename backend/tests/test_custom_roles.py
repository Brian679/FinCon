"""Roles page: the ICT administrator makes a role (name, department, level, capabilities) and gives it to staff."""
from django.test import Client
from django.urls import reverse
from rest_framework.test import APIClient

from accounts import roles
from accounts.models import CustomRole, User

from .base import CouncilTestCase

PW = "Chipinge@2026"


class CustomRoleTests(CouncilTestCase):
    def web(self, u):
        c = Client()
        c.login(username=u, password=PW)
        return c

    def make_role(self, w, **extra):
        data = {"name": "Fleet Officer", "department": "ADMIN", "level": "OFFICER", "is_active": "on",
                "capabilities": ["fleet.view", "fleet.manage", "assets.view"], **extra}
        return w.post(reverse("accounts:role_new"), data)

    def test_admin_makes_a_role_and_gives_it_to_a_new_employee(self):
        w = self.web("ict.admin")
        self.assertEqual(w.get(reverse("accounts:roles")).status_code, 200)
        self.assertContains(w.get(reverse("accounts:role_new")), "What this role can do")
        r = self.make_role(w)
        self.assertEqual(r.status_code, 302)
        role = CustomRole.objects.get(name="Fleet Officer")
        self.assertTrue(role.code.startswith("C_FLEET_OFFICER"))
        role.capabilities = role.capabilities + ["system.settings"]
        role.save()
        self.assertNotIn("system.settings", role.capabilities)          # never grantable, even outside the form
        self.assertEqual(self.make_role(w, name="Other", capabilities=["system.settings"]).status_code, 200)   # refused by the form
        self.assertIn("Fleet Officer", w.get(reverse("accounts:user_new")).content.decode())

        r = w.post(reverse("accounts:user_new"), {"username": "fleet.officer", "first_name": "Tino", "last_name": "Moyo", "role": role.code,
                                                  "temporary_password": "Temp@12345", "is_active": "on"})
        self.assertEqual(r.status_code, 302, r.content[:2000])
        u = User.objects.get(username="fleet.officer")
        self.assertEqual(u.department, "ADMIN")
        self.assertEqual(u.role_label, "Fleet Officer")
        self.assertEqual(u.get_role_display(), "Fleet Officer")
        self.assertTrue(u.has_cap("fleet.manage") and u.has_cap("tasks.view"))     # its own + every staff member's
        self.assertFalse(u.has_cap("receipt.create") or u.has_cap("system.settings"))
        self.assertTrue(u.must_change_password)

        u.must_change_password = False
        u.save()
        me = Client()
        self.assertTrue(me.login(username="fleet.officer", password="Temp@12345"))
        home = me.get(reverse("accounts:home"), follow=True)
        self.assertEqual(home.status_code, 200)
        self.assertEqual(me.get(reverse("accounts:roles")).status_code, 403)
        api = APIClient()
        tok = api.post("/api/v1/auth/login/", {"username": "fleet.officer", "password": "Temp@12345", "app": "council"}, format="json")
        self.assertEqual(tok.status_code, 200, tok.content[:500])
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {tok.data['access']}")
        me_api = api.get("/api/v1/me/")                       # the council app builds its menu from these
        self.assertEqual(me_api.status_code, 200)
        self.assertEqual(me_api.data["role_label"], "Fleet Officer")
        self.assertIn("fleet.manage", me_api.data["capabilities"])

    def test_head_level_role_can_engage_contractors_and_changes_apply_at_once(self):
        w = self.web("ict.admin")
        self.make_role(w, name="Head of Planning", department="TECH", level="HEAD", capabilities=["plans.view", "plans.approve"])
        role = CustomRole.objects.get(name="Head of Planning")
        self.assertIn("contracts.issue", roles.capabilities_for(role.code))
        self.assertEqual(roles.role_level(role.code), roles.Level.HEAD)
        w.post(reverse("accounts:role_edit", args=[role.pk]), {"name": "Head of Planning", "department": "TECH", "level": "HEAD",
                                                                "is_active": "on", "capabilities": ["plans.view"]})
        self.assertNotIn("plans.approve", roles.capabilities_for(role.code))
        w.post(reverse("accounts:role_edit", args=[role.pk]), {"name": "Head of Planning", "department": "TECH", "level": "HEAD",
                                                                "capabilities": ["plans.view"]})
        self.assertEqual(roles.capabilities_for(role.code), set(roles.STAFF_BASE))   # switched off: no extra access

    def test_only_the_ict_administrator_manages_roles(self):
        for name in ("ceo", "treasurer", "hr.officer"):
            w = self.web(name)
            self.assertEqual(w.get(reverse("accounts:role_new")).status_code, 403, name)
            self.assertEqual(self.make_role(w).status_code, 403, name)
        self.assertFalse(CustomRole.objects.exists())

    def test_roles_page_is_in_the_administrators_menu(self):
        from accounts.navigation import build_nav

        labels = [i["label"] for s in build_nav(self.user("ict.admin")) for i in s["items"] if i]
        self.assertIn("Roles", labels)
