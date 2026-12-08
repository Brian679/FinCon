"""Shop licences paid in one go (fee + rent + levy) and renewed online; stands / farms added with the council code; stand
applications for any area, alerts when stands come out, the stand number issued at half the price."""
import uuid
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import Client
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from api import sync
from core.models import Notification
from departments import services as dept
from departments.models import AvailableStand, StandApplication
from finance import services as fin
from finance.models import Bill, Licence, Property, RevenueHead, link_code_ok

from .base import CouncilTestCase


class _Base(CouncilTestCase):
    def setUp(self):
        cache.clear()

    def web(self, name):
        c = Client()
        c.force_login(self.user(name))
        return c

    def api(self, name):
        a = APIClient()
        a.force_authenticate(self.user(name))
        return a

    def new_client(self, username, phone="0779000001"):
        return User.objects.create_user(username, password="x", first_name="New", last_name="Person", user_type=User.UserType.CLIENT,
                                        phone=phone, national_id=f"63-{uuid.uuid4().int % 10 ** 6:06d}X63")


class ShopLicenceTests(_Base):
    def test_fee_rent_and_levy_are_paid_together_and_issue_the_licence(self):
        resident = self.user("resident")
        shop = Property.objects.create(account=self.acc, stand_number="SHOP-77", location="Checheche", business_name="Mhlanga Hardware", land_use="COM")
        levy = RevenueHead.objects.filter(category=RevenueHead.Category.LEVY, payable_online=True).first()
        due = timezone.localdate() + timedelta(days=10)
        Bill.objects.create(account=self.acc, property=shop, revenue_head=levy, amount=Decimal("15"), description="Shop levy", due_date=due)
        lic = fin.apply_licence(resident, account=self.acc, licence_type="SHOP", business_name="Mhlanga Hardware", premises="Checheche",
                                property=shop)
        bills = fin.licence_bills(lic)
        self.assertEqual(len(bills), 2)                                             # the licence fee and the levy
        data = self.api("resident").post("/api/v1/sync/pull/", {"cursors": {}}, format="json").data["entities"]["licences"]["items"]
        item = next(i for i in data if i["id"] == str(lic.pk))
        self.assertEqual(sorted(item["bills_to_pay"]), sorted(str(b.pk) for b in bills))
        page = self.web("resident").get("/portal/licences/")
        self.assertContains(page, "Mhlanga Hardware")
        self.assertNotContains(page, "/portal/pay/")                                # licences are paid under My bills
        bills_page = self.web("resident").get("/portal/bills/")
        self.assertContains(bills_page, "Shop levy")
        self.assertContains(bills_page, bills[0].number)
        detail = self.web("resident").get(f"/portal/my-properties/{shop.pk}/")
        self.assertContains(detail, "Shop levy")
        self.assertContains(detail, lic.number)
        pay = self.web("resident").get(f"/portal/pay/bills/?ids={','.join(str(b.pk) for b in bills)}")
        self.assertContains(pay, "Shop levy")
        r = self.web("resident").post("/portal/pay/bills/", {"ids": ",".join(str(b.pk) for b in bills), "method": "ECOCASH", "phone": "0771234567"})
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context.get("error"))
        from finance.models import OnlinePayment

        payment = OnlinePayment.objects.filter(user=resident).latest("created_at")
        self.assertEqual(payment.amount, sum(b.outstanding for b in bills))
        fin.confirm_online_payment(payment, provider_reference="SIM1")
        lic.refresh_from_db()
        self.assertEqual(lic.status, Licence.Status.ISSUED)

    def test_renew_online(self):
        resident = self.user("resident")
        lic = fin.apply_licence(resident, account=self.acc, licence_type="HAWKER", business_name="Renew Me", premises="Market")
        Licence.objects.filter(pk=lic.pk).update(status=Licence.Status.ISSUED, expiry_date=timezone.localdate() + timedelta(days=200))
        lic.refresh_from_db()
        self.assertFalse(fin.licence_can_renew(lic))                               # not yet: too early
        with self.assertRaises(ValidationError):
            fin.renew_licence(resident, lic)
        Licence.objects.filter(pk=lic.pk).update(status=Licence.Status.EXPIRED, expiry_date=timezone.localdate() - timedelta(days=1))
        lic.refresh_from_db()
        self.assertTrue(fin.licence_can_renew(lic))
        new = fin.renew_licence(resident, lic)
        self.assertEqual(new.status, Licence.Status.APPROVED)
        self.assertFalse(fin.licence_can_renew(lic))                               # only once
        res = sync.push(resident, [{"op_id": str(uuid.uuid4()), "type": "licence.renew", "payload": {"licence": str(lic.pk)}}])[0]
        self.assertEqual(res["status"], "rejected")


class CouncilCodeTests(_Base):
    def test_every_stand_has_a_code_and_the_owner_adds_it(self):
        prop = Property.objects.filter(is_active=True, is_deleted=False).exclude(account__phone="").first()
        self.assertTrue(link_code_ok(prop.link_code))
        self.assertFalse(Property.objects.filter(link_code__isnull=True).exists())
        self.assertEqual(Property.objects.create(account=self.acc, stand_number="NEW-1", location="Here").link_code.__len__(), 12)
        u = self.new_client("codeuser")
        api = APIClient()
        api.force_authenticate(u)
        bad = api.post("/api/v1/stands/link-code/", {"code": "1234 5678 9012"}, format="json")
        self.assertEqual(bad.status_code, 400)
        ok = api.post("/api/v1/stands/link-code/", {"code": prop.link_code_display}, format="json")
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertTrue(prop.account.portal_users.filter(pk=u.pk).exists())
        self.assertEqual(ok.data["claim"]["status"], "APPROVED")
        bills = sync.entities_for(u)["bills"][0]
        self.assertTrue(bills.filter(account=prop.account).exists() or not prop.account.bills.exists())
        again = api.post("/api/v1/stands/link-code/", {"code": prop.link_code}, format="json")
        self.assertIn("already", again.data["detail"])

    def test_wrong_codes_are_limited_and_a_new_code_stops_the_old(self):
        u = self.new_client("guesser")
        c = Client()
        c.force_login(u)
        for _ in range(fin.LINK_CODE_TRIES):
            c.post("/portal/my-properties/link/", {"code": "111111111111"})
        prop = Property.objects.filter(is_active=True, is_deleted=False).first()
        page = c.post("/portal/my-properties/link/", {"code": prop.link_code})
        self.assertContains(page, "Too many incorrect codes")
        old = prop.link_code
        staff = next(x for x in self.u.values() if x.is_active and x.has_cap("accounts.manage"))
        self.web(staff.username).post(f"/staff/finance/stands/{prop.pk}/", {"new_code": "1"})
        prop.refresh_from_db()
        self.assertNotEqual(prop.link_code, old)
        cache.clear()
        page = c.post("/portal/my-properties/link/", {"code": old})
        self.assertContains(page, "not recognised")
        r = c.post("/portal/my-properties/link/", {"code": prop.link_code})
        self.assertEqual(r.status_code, 302)
        letters = self.web(staff.username).get(f"/staff/finance/stands/codes/?ids={prop.pk}")
        self.assertContains(letters, prop.link_code_display)
        self.assertContains(letters, "PROPERTY CODE")
        if prop.area_id:
            self.assertContains(self.web(staff.username).get(f"/staff/finance/stands/codes/?area={prop.area_id}"), prop.link_code_display)


class StandApplicationTests(_Base):
    def _area_without_stands(self):
        from finance.models import TradingArea

        return TradingArea.objects.alive().exclude(available_stands__status="AVAILABLE").first()

    def _pay(self, bill, amount):
        fin.issue_receipt(self.user("cashier"), revenue_head=bill.revenue_head, amount=str(amount), account=bill.account, bill=bill)

    def test_waiting_list_for_an_area_with_no_stands_then_told_when_they_come_out(self):
        empty = self._area_without_stands()
        u1, u2, u3 = self.new_client("wait1", "0779000011"), self.new_client("wait2", "0779000012"), self.new_client("wait3", "0779000013")
        mine = dept.apply_for_stand(u1, stand_type="RES", area=empty)                       # no stands there yet – allowed
        anyw = dept.apply_for_stand(u2, stand_type="RES")                                   # any area
        self.assertEqual(anyw.preferred_location, dept.ANY_AREA)
        other_area = next(a for a, _n in dept.stand_areas("RES"))
        other = dept.apply_for_stand(u3, stand_type="RES", area=other_area)
        for st in (mine, anyw, other):
            self._pay(st.fee_bill, st.fee_bill.amount)
            st.refresh_from_db()
            self.assertEqual(st.status, "RECEIVED")
        with self.captureOnCommitCallbacks(execute=True):
            AvailableStand.objects.create(stand_number="NEW-101", area=empty, stand_type="RES", price=Decimal("800"))
            AvailableStand.objects.create(stand_number="NEW-102", area=empty, stand_type="RES", price=Decimal("800"))   # one alert only
        self.assertEqual(Notification.objects.filter(recipient=u1, title=f"Stands now available in {empty.name}").count(), 1)
        self.assertTrue(Notification.objects.filter(recipient=u2, title=f"New stands in {empty.name}").exists())
        self.assertTrue(Notification.objects.filter(recipient=u3, title=f"New stands in {empty.name} (not your chosen area)").exists())
        # the website form offers every area, with how many stands each has
        form = self.web("resident").get("/portal/stands/new/")
        self.assertContains(form, "Any area")
        self.assertContains(form, "none available")

    def test_growth_point_manager_approves_from_the_app_and_the_named_centre_is_used(self):
        """An application for 'any area' is approved from the app once a centre is chosen; one that names a centre
        in words is approved for that centre without choosing it again."""
        import uuid
        from api import sync
        area = next(a for a, _n in dept.stand_areas("RES"))
        u1, u2 = self.new_client("appbuyer", "0779000021"), self.new_client("namedbuyer", "0779000022")
        anyw = dept.apply_for_stand(u1, stand_type="RES")
        named = dept.apply_for_stand(u2, stand_type="RES")
        StandApplication.objects.filter(pk=named.pk).update(preferred_location=area.name.lower())
        for st in (anyw, named):
            self._pay(st.fee_bill, st.fee_bill.amount)
        gp = self.user("growthpoint")
        res = sync.push(gp, [{"op_id": str(uuid.uuid4()), "type": "stand.action", "payload": {
            "stand": str(anyw.pk), "action": "approve", "area": str(area.pk), "percent": "60", "pay_days": "30"}}])[0]
        self.assertEqual(res["status"], "applied", res)
        anyw.refresh_from_db()
        self.assertEqual((anyw.status, anyw.area_id), ("APPROVED", area.pk))
        res = sync.push(gp, [{"op_id": str(uuid.uuid4()), "type": "stand.action", "payload": {"stand": str(named.pk), "action": "approve"}}])[0]
        self.assertEqual(res["status"], "applied", res)
        named.refresh_from_db()
        self.assertEqual((named.status, named.area_id), ("APPROVED", area.pk))

    def test_stand_issued_at_the_percentage_in_the_approval_letter(self):
        u = self.new_client("buyer")
        area = next(a for a, _n in dept.stand_areas("RES"))
        st = dept.apply_for_stand(u, stand_type="RES", area=area)
        self._pay(st.fee_bill, st.fee_bill.amount)
        st.refresh_from_db()
        gp = self.user("growthpoint")
        r = self.web("growthpoint").post(f"/staff/growth-points/stands/{st.pk}/action/", {"action": "approve"})   # the staff button works
        self.assertEqual(r.status_code, 302)
        st.refresh_from_db()
        self.assertEqual(st.status, "APPROVED", st.notes)
        self.assertEqual(st.issue_percent, 60)                                           # the council default
        self.assertTrue(st.letter_number.startswith("SAL-"))
        self.assertIsNotNone(st.pay_by)
        price = st.deposit_bill.amount
        note = Notification.objects.filter(recipient=u, title__startswith=f"Stand application {st.reference} approved").latest("created_at")
        self.assertIn(st.letter_number, note.body)
        self.assertIn("60%", note.body)
        self.assertEqual(note.link, f"/portal/stands/{st.pk}/letter/")                 # the letter opens from the notification
        # no stand number before payment – none reserved, none in the letter or the message
        self.assertEqual(st.allocated_stand, "")
        self.assertFalse(AvailableStand.objects.filter(application=st).exists())
        numbers = list(AvailableStand.objects.filter(area=st.area).values_list("stand_number", flat=True))
        letter = self.web(u.username).get(f"/portal/stands/{st.pk}/letter/").content.decode()
        for n in numbers:
            self.assertNotIn(n, letter)
            self.assertNotIn(n, note.body)
        self.assertNotIn("<table class=\"d\"", letter)
        self.assertNotIn("council app", letter)
        # the resident's app is told how many stands are free, never their numbers
        pulled = self.api_pull(u)
        self.assertTrue(pulled["available_stands"]["items"])
        self.assertTrue(all(x["stand_number"] == "" for x in pulled["available_stands"]["items"]))
        # the approval letter prints (staff and resident) and can be verified
        self.assertContains(self.web("growthpoint").get(f"/staff/growth-points/stands/{st.pk}/letter/"), st.letter_number)
        self.assertContains(self.web(u.username).get(f"/portal/stands/{st.pk}/letter/"), "Approval of application for a")
        self.assertContains(self.client.get(f"/verify/letter/?number={st.letter_number}"), "Stand approval letter")
        # 40% paid: not yet; 60%: the stand number is issued and the balance sits on the new stand
        self._pay(st.deposit_bill, (price * Decimal("0.4")).quantize(Decimal("0.01")))
        st.refresh_from_db()
        self.assertEqual(st.status, "APPROVED")
        self.assertEqual(Decimal(sync.s.StandApplicationSerializer(st).data["to_get_stand_number"]),
                         (price * Decimal("0.6")).quantize(Decimal("0.01")) - (price * Decimal("0.4")).quantize(Decimal("0.01")))
        self._pay(st.deposit_bill, (price * Decimal("0.2")).quantize(Decimal("0.01")))
        st.refresh_from_db()
        self.assertEqual(st.status, "ALLOCATED")
        prop = Property.objects.get(account=st.account, stand_number=st.allocated_stand)
        st.deposit_bill.refresh_from_db()
        self.assertEqual(st.deposit_bill.property, prop)
        self.assertGreater(st.deposit_bill.outstanding, 0)
        self.assertIn("Balance", Notification.objects.filter(recipient=u, title=f"Stand {st.allocated_stand} allocated to you").get().body)
        self.assertEqual(AvailableStand.objects.get(area=st.area, stand_number=st.allocated_stand).status, "SOLD")
        self.assertIn(st.allocated_stand, [x["stand_number"] for x in self.api_pull(u)["available_stands"]["items"]])   # their own stand
        self.assertTrue(gp.has_cap("stands.allocate"))

    def api_pull(self, user):
        from rest_framework.test import APIClient

        c = APIClient()
        c.force_authenticate(user)
        return c.post("/api/v1/sync/pull/", {"cursors": {}}, format="json").data["entities"]

    def test_only_as_many_approvals_as_stands_and_unpaid_approvals_lapse(self):
        from finance.models import TradingArea

        gp = self.user("growthpoint")
        area = TradingArea.objects.alive().exclude(available_stands__isnull=False).first()
        AvailableStand.objects.create(stand_number="Z-1", area=area, stand_type="COM", price=Decimal("2000"), monthly_rates=Decimal("40"))
        a = dept.apply_for_stand(gp, stand_type="COM", area=area, applicant_name="First Trader", national_id="63-000001-A-63", phone="0771000001")
        b = dept.apply_for_stand(gp, stand_type="COM", area=area, applicant_name="Second Trader", national_id="63-000002-B-63", phone="0771000002")
        dept.stand_action(gp, a, "approve")
        with self.assertRaises(ValidationError):                 # the only stand is already promised to the first applicant
            dept.stand_action(gp, b, "approve")
        # the first does not pay: the approval cannot lapse before the date, then lapses and the bill is cancelled
        with self.assertRaises(ValidationError):
            dept.stand_action(gp, a, "lapse")
        StandApplication.objects.filter(pk=a.pk).update(pay_by=timezone.localdate() - timedelta(days=1))
        a.refresh_from_db()
        dept.stand_action(gp, a, "lapse")
        a.refresh_from_db()
        a.deposit_bill.refresh_from_db()
        self.assertEqual((a.status, a.deposit_bill.status), ("REJECTED", "CANCELLED"))
        # the place goes to the next applicant, who pays in full: the commercial stand goes on the rates roll
        dept.stand_action(gp, b, "approve")
        b.refresh_from_db()
        self._pay(b.deposit_bill, b.deposit_bill.amount)
        b.refresh_from_db()
        self.assertEqual((b.status, b.allocated_stand), ("ALLOCATED", "Z-1"))
        prop = Property.objects.get(account=b.account, stand_number="Z-1")
        self.assertEqual((prop.land_use, prop.monthly_rates), ("COM", Decimal("40")))
        self.assertTrue(Notification.objects.filter(title__startswith="New stand on the rates roll: Z-1").exists())

    def test_paid_but_no_stand_left_the_manager_allocates_one(self):
        from finance.models import TradingArea

        gp = self.user("growthpoint")
        area = TradingArea.objects.alive().exclude(available_stands__isnull=False).first()
        stand = AvailableStand.objects.create(stand_number="Y-1", area=area, stand_type="RES", price=Decimal("500"))
        st = dept.apply_for_stand(gp, stand_type="RES", area=area, applicant_name="Late Payer", national_id="63-000003-C-63", phone="0771000003")
        dept.stand_action(gp, st, "approve")
        AvailableStand.objects.filter(pk=stand.pk).update(status="SOLD")          # sold off-system in the meantime
        st.refresh_from_db()
        self._pay(st.deposit_bill, st.deposit_bill.amount)
        st.refresh_from_db()
        self.assertEqual(st.status, "APPROVED")
        self.assertTrue(Notification.objects.filter(recipient=gp, title=f"Stand to allocate: {st.reference}").exists())
        AvailableStand.objects.create(stand_number="Y-2", area=area, stand_type="RES", price=Decimal("500"))
        dept.stand_action(gp, st, "issue", stand="Y-2")
        st.refresh_from_db()
        self.assertEqual((st.status, st.allocated_stand), ("ALLOCATED", "Y-2"))

    def test_office_applicant_is_billed_and_gets_the_stand_on_payment(self):
        gp = self.user("growthpoint")
        area = next(a for a, _n in dept.stand_areas("RES"))
        st = dept.apply_for_stand(gp, stand_type="RES", area=area, applicant_name="Office Applicant", national_id="63-111222-X-63", phone="0771000999")
        self.assertEqual(st.status, "RECEIVED")
        dept.stand_action(gp, st, "approve", percent=75)
        st.refresh_from_db()
        self.assertEqual(st.status, "APPROVED")                                         # not issued before payment
        self.assertIsNotNone(st.account)
        self.assertEqual(st.account.id_number, "63-111222-X-63")
        price = st.deposit_bill.amount
        self._pay(st.deposit_bill, (price * Decimal("0.75")).quantize(Decimal("0.01")))
        st.refresh_from_db()
        self.assertEqual(st.status, "ALLOCATED")
        self.assertTrue(Property.objects.filter(account=st.account, stand_number=st.allocated_stand).exists())



class RegisterBusinessTests(_Base):
    def test_a_business_found_at_a_centre_is_put_on_the_books_from_the_app(self):
        from finance.models import BusinessType, ClientAccount, TradingArea

        area = TradingArea.objects.alive().first()
        bt = BusinessType.objects.alive().filter(is_active=True).first()
        from django.core.exceptions import PermissionDenied
        with self.assertRaises(PermissionDenied):
            fin.register_business(self.user("growthpoint"), owner_name="X", area=area, stand_number="B-1")
        op = {"op_id": str(uuid.uuid4()), "type": "business.register", "payload": {
            "owner_name": "Rudo Sibanda", "phone": "0772000999", "id_number": "63-777777-R-63", "area": str(area.pk),
            "stand_number": "b-901", "business_name": "Rudo's Tuckshop", "business_type": str(bt.pk) if bt else ""}}
        r = self.api("treasurer").post("/api/v1/sync/push/", {"device_id": "t1", "operations": [op]}, format="json").data["results"][0]
        self.assertEqual(r["status"], "applied", r)
        prop = Property.objects.get(location=area.name, stand_number="B-901")
        self.assertEqual(prop.account.name, "Rudo Sibanda")
        self.assertEqual(prop.area, area)
        # the same stand cannot be registered twice; a second shop for the same owner reuses the account
        with self.assertRaises(ValidationError):
            fin.register_business(self.user("treasurer"), owner_name="Someone Else", area=area, stand_number="B-901")
        again = fin.register_business(self.user("treasurer"), owner_name="Rudo Sibanda", id_number="63-777777-r-63", area=area, stand_number="B-902")
        self.assertEqual(again.account, prop.account)
        self.assertEqual(ClientAccount.objects.filter(id_number="63-777777-R-63").count(), 1)
        self.assertIn("business_types", self.api_pull_as("treasurer"))

    def api_pull_as(self, name):
        return self.api(name).post("/api/v1/sync/pull/", {"cursors": {}}, format="json").data["entities"]
