"""Contracted personnel: the head of department issues an access code with chosen features; the code alone logs in;
access ends with the contract, on revocation or when a new code is issued; everything they do is recorded."""
import uuid
from datetime import timedelta

from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client
from django.utils import timezone
from rest_framework.test import APIClient

from accounts import contracts as ct
from accounts.models import ContractAccess
from core.models import AuditLog

from .base import CouncilTestCase

PW = "Chipinge@2026"


class ContractTests(CouncilTestCase):
    def setUp(self):
        cache.clear()

    def issue(self, issuer="treasurer", features=("revenue",), **kw):
        today = timezone.localdate()
        data = dict(first_name="Tendai", last_name="Moyo", national_id="63-123456 X 12", phone="0772000111", position="Revenue collector (Checheche)",
                    start_date=today, end_date=today + timedelta(days=90), features=list(features))
        data.update(kw)
        return ct.issue(self.user(issuer), **data)

    def login(self, code):
        return APIClient().post("/api/v1/auth/login/", {"username": code, "password": "", "app": "council"}, format="json")

    def bearer(self, code):
        r = self.login(code)
        self.assertEqual(r.status_code, 200, r.content)
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f"Bearer {r.data['access']}")
        return c

    def test_code_logs_in_with_only_the_chosen_features(self):
        contract, code = self.issue()
        self.assertEqual(len(ct.normalise(code)), 16)
        self.assertNotIn(ct.normalise(code), contract.code_hash)               # only the hash is stored
        r = self.login(code.lower().replace("-", " "))                          # typed loosely still works
        self.assertEqual(r.status_code, 200, r.content)
        caps = set(r.data["user"]["capabilities"])
        self.assertIn("receipt.create", caps)
        for denied in ("voucher.approve", "voucher.pay", "payroll.view", "funds.request", "leave.apply", "users.manage", "receipt.void_approve"):
            self.assertNotIn(denied, caps)
        self.assertEqual(r.data["user"]["department"], "FINANCE")
        self.assertEqual(r.data["user"]["full_name"], "Tendai Moyo")
        # they can collect revenue from the app
        c = self.bearer(code)
        res = c.post("/api/v1/sync/push/", {"operations": [{"op_id": str(uuid.uuid4()), "type": "receipt.create", "payload": {
            "id": str(uuid.uuid4()), "account": str(self.acc.pk), "revenue_head": str(self.rates.pk), "amount": "10", "currency": "USD", "method": "CASH"}}]},
            format="json").data["results"][0]
        self.assertEqual(res["status"], "applied", res)
        pulled = c.post("/api/v1/sync/pull/", {"cursors": {}}, format="json").data["entities"]
        self.assertNotIn("vouchers", pulled)
        self.assertEqual(pulled.get("payslips", {"items": []})["items"], [])
        # and on the website
        w = Client()
        r = w.post("/staff/login/", {"username": code, "password": ""})
        self.assertEqual(r.status_code, 302, r.content[:400])
        self.assertEqual(w.get("/staff/finance/receipts/").status_code, 200)
        self.assertNotEqual(w.get("/staff/finance/vouchers/").status_code, 200)

    def test_activity_is_recorded_and_shown_to_the_head(self):
        contract, code = self.issue()
        w = Client()
        w.post("/staff/login/", {"username": code, "password": ""})
        w.get("/staff/finance/receipts/")
        self.bearer(code).post("/api/v1/sync/push/", {"operations": [{"op_id": str(uuid.uuid4()), "type": "receipt.create", "payload": {
            "id": str(uuid.uuid4()), "account": str(self.acc.pk), "revenue_head": str(self.rates.pk), "amount": "7", "currency": "USD"}}]}, format="json")
        log = AuditLog.objects.filter(user=contract.user)
        self.assertTrue(log.filter(action="LOGIN").exists())
        self.assertTrue(log.filter(message__contains="/staff/finance/receipts/").exists())
        self.assertTrue(log.filter(action="PAYMENT").exists())
        head = APIClient()
        tok = head.post("/api/v1/auth/login/", {"username": "treasurer", "password": PW, "app": "council"}, format="json").data["access"]
        head.credentials(HTTP_AUTHORIZATION=f"Bearer {tok}")
        detail = head.get(f"/api/v1/contracts/{contract.pk}/").data
        self.assertEqual(detail["national_id"], "63-123456 X 12")
        self.assertTrue(any(a["action"] == "Payment" for a in detail["activity"]))
        t = Client()
        t.login(username="treasurer", password=PW)
        self.assertContains(t.get(f"/staff/contracts/{contract.pk}/"), "Tendai Moyo")

    def test_head_cannot_give_what_they_do_not_hold_and_officers_cannot_issue(self):
        with self.assertRaises(ValidationError):
            self.issue("engineer", features=("revenue",))
        with self.assertRaises(PermissionDenied):
            self.issue("cashier")
        c, _code = self.issue("engineer", features=("works", "projects"))
        self.assertTrue(set(c.caps) <= self.user("engineer").capabilities)
        self.assertNotIn("works.assign", c.caps)
        # another department's head does not see it
        self.assertFalse(ct.scope(self.user("treasurer")).filter(pk=c.pk).exists())
        self.assertTrue(ct.scope(self.user("ceo")).filter(pk=c.pk).exists())

    def test_revoke_new_code_and_contract_end_stop_access(self):
        contract, code = self.issue()
        app = self.bearer(code)
        new = ct.reissue_code(self.user("treasurer"), contract)
        self.assertEqual(self.login(code).status_code, 401)                     # old code dead
        self.assertEqual(app.post("/api/v1/sync/pull/", {"cursors": {}}, format="json").status_code, 401)   # old session dead
        app = self.bearer(new)
        ct.revoke(self.user("treasurer"), contract, "Contract terminated")
        self.assertEqual(self.login(new).status_code, 401)
        self.assertEqual(app.post("/api/v1/sync/pull/", {"cursors": {}}, format="json").status_code, 401)
        # contract period over
        c2, code2 = self.issue(national_id="63-999 Y 12")
        app2 = self.bearer(code2)
        ContractAccess.objects.filter(pk=c2.pk).update(end_date=timezone.localdate() - timedelta(days=1))
        self.assertEqual(app2.post("/api/v1/sync/pull/", {"cursors": {}}, format="json").status_code, 401)
        self.assertEqual(self.login(code2).status_code, 401)
        self.assertEqual(c2.user.__class__.objects.get(pk=c2.user_id).capabilities, set())

    def test_guessing_codes_is_blocked_and_codes_never_reach_the_log(self):
        contract, code = self.issue()
        for _ in range(ct.MAX_FAILED_CODES):
            self.login("ABCD-EFGH-JKMN-PQRS")
        self.assertEqual(self.login(code).status_code, 401)                     # this address is blocked for a while
        cache.clear()
        self.assertEqual(self.login(code).status_code, 200)
        self.assertFalse(AuditLog.objects.filter(message__contains=ct.normalise(code)).exists())
        self.assertFalse(AuditLog.objects.filter(message__contains=code).exists())
        # a staff username with an empty password is not accepted
        self.assertEqual(APIClient().post("/api/v1/auth/login/", {"username": "treasurer", "password": "", "app": "council"},
                                          format="json").status_code, 401)

    def test_api_issue_and_menu(self):
        head = APIClient()
        tok = head.post("/api/v1/auth/login/", {"username": "treasurer", "password": PW, "app": "council"}, format="json").data["access"]
        head.credentials(HTTP_AUTHORIZATION=f"Bearer {tok}")
        lst = head.get("/api/v1/contracts/").data
        self.assertIn("revenue", {f["key"] for f in lst["features"]})
        today = timezone.localdate()
        r = head.post("/api/v1/contracts/", {"first_name": "Rudo", "last_name": "Sithole", "national_id": "75-1 Z 75", "phone": "0773",
                                             "position": "Market fees collector", "start_date": today.isoformat(),
                                             "end_date": (today + timedelta(days=30)).isoformat(), "features": ["revenue", "fines"]}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(self.login(r.data["code"]).status_code, 200)
        bad = head.post("/api/v1/contracts/", {"first_name": "X", "features": []}, format="json")
        self.assertEqual(bad.status_code, 400)
        off = APIClient()
        tok = off.post("/api/v1/auth/login/", {"username": "cashier", "password": PW, "app": "council"}, format="json").data["access"]
        off.credentials(HTTP_AUTHORIZATION=f"Bearer {tok}")
        self.assertEqual(off.get("/api/v1/contracts/").status_code, 403)
        t = Client()
        t.login(username="treasurer", password=PW)
        self.assertContains(t.get("/staff/contracts/new/"), "Revenue collection")

    def test_contracted_personnel_stay_out_of_payroll_hr_and_user_admin(self):
        contract, _code = self.issue()
        t = Client()
        t.login(username="treasurer", password=PW)
        self.assertNotContains(t.get("/staff/finance/payroll/salaries/"), "Tendai Moyo")
        self.assertNotEqual(t.get(f"/staff/finance/payroll/salaries/{contract.user_id}/").status_code, 200)
        from departments.registers import form_for

        self.assertFalse(form_for("staff_records")().fields["employee"].queryset.filter(pk=contract.user_id).exists())
        a = Client()
        a.login(username="ict.admin", password=PW)
        self.assertRedirects(a.get(f"/staff/users/{contract.user_id}/"), "/staff/users/", fetch_redirect_response=False)

    def test_ending_notices_and_uncashed_collections(self):
        from finance import services as fs
        from finance.models import CashUp
        from core.models import Notification

        contract, code = self.issue()
        self.bearer(code).post("/api/v1/sync/push/", {"operations": [{"op_id": str(uuid.uuid4()), "type": "receipt.create", "payload": {
            "id": str(uuid.uuid4()), "account": str(self.acc.pk), "revenue_head": str(self.rates.pk), "amount": "40", "currency": "USD", "method": "CASH"}}]},
            format="json")
        self.assertEqual(ct.collections(contract)[0]["outstanding"], 40)
        ContractAccess.objects.filter(pk=contract.pk).update(end_date=timezone.localdate() + timedelta(days=3))
        self.assertEqual(ct.notify_ending(), 1)
        self.assertTrue(Notification.objects.filter(recipient=contract.user, title__contains="ends in 3 days").exists())
        # Finance cannot cash up for someone whose access is still current
        with self.assertRaises(PermissionDenied):
            fs.submit_cashup(self.user("accountant"), currency="USD", declared_cash="40", cashier=contract.user)
        contract.refresh_from_db()
        ct.revoke(self.user("treasurer"), contract, "Contract terminated")
        self.assertTrue(Notification.objects.filter(recipient=self.user("accountant"), title__contains="Uncashed collections").exists())
        cu = fs.submit_cashup(self.user("accountant"), currency="USD", declared_cash="40", cashier=contract.user)
        self.assertEqual((cu.cashier, cu.expected_cash, cu.variance), (contract.user, 40, 0))
        with self.assertRaises(PermissionDenied):
            fs.verify_cashup(self.user("accountant"), cu, True)        # the officer who recorded it cannot verify it
        fs.verify_cashup(self.user("treasurer"), cu, True)
        self.assertEqual(ct.collections(contract)[0]["outstanding"], 0)
        self.assertEqual(CashUp.objects.get(pk=cu.pk).status, "VERIFIED")
