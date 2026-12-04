"""Shop licences paid in one go (fee + rent + levy) and renewed online; stands / farms added with the council code; stand
applications for any area, alerts when stands come out, the offer letter, the stand number issued at half the price, meetings."""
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
from departments.models import AvailableStand, StandApplication, StandMeeting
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
        self.assertContains(page, "Pay USD")
        self.assertContains(self.web("resident").get("/portal/"), "for my licence")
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
        r = self.web("resident").post(f"/portal/licences/{lic.pk}/renew/")
        self.assertEqual(r.status_code, 302)
        new = Licence.objects.get(renewal_of=lic)
        self.assertEqual(new.status, Licence.Status.APPROVED)
        self.assertIn("/portal/pay/bills/", r["Location"])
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
            c.post("/portal/my-stands/code/", {"code": "111111111111"})
        prop = Property.objects.filter(is_active=True, is_deleted=False).first()
        page = c.post("/portal/my-stands/code/", {"code": prop.link_code})
        self.assertContains(page, "Too many wrong codes")
        old = prop.link_code
        staff = next(x for x in self.u.values() if x.is_active and x.has_cap("accounts.manage"))
        self.web(staff.username).post(f"/staff/finance/stands/{prop.pk}/", {"new_code": "1"})
        prop.refresh_from_db()
        self.assertNotEqual(prop.link_code, old)
        cache.clear()
        page = c.post("/portal/my-stands/code/", {"code": old})
        self.assertContains(page, "not correct")
        r = c.post("/portal/my-stands/code/", {"code": prop.link_code})
        self.assertEqual(r.status_code, 302)
        letters = self.web(staff.username).get(f"/staff/finance/stands/codes/?ids={prop.pk}")
        self.assertContains(letters, prop.link_code_display)
        self.assertContains(letters, "COUNCIL CODE")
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
        self.assertContains(form, "none yet (waiting list)")

    def test_offer_letter_and_stand_number_at_half_the_price(self):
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
        price = st.deposit_bill.amount
        note = Notification.objects.filter(recipient=u, title=f"Stand application {st.reference} approved").latest("created_at")
        self.assertNotIn(st.allocated_stand, note.body)                                  # the number comes with payment
        self.assertIn("offer letter", note.body)
        c = Client()
        c.force_login(u)
        letter = c.get(f"/portal/stands/{st.pk}/offer/")
        self.assertContains(letter, "OFFER OF A RESIDENTIAL STAND")
        self.assertContains(letter, f"{price:.2f}")
        self.assertNotContains(letter, f"<strong>{st.allocated_stand}</strong>")
        link = APIClient()
        link.force_authenticate(u)
        url = link.post(f"/api/v1/stands/{st.pk}/offer-link/", {}, format="json").data["url"]
        self.assertContains(Client().get(url.split("testserver")[-1]), st.reference)
        self.assertEqual(self.api("tenant").post(f"/api/v1/stands/{st.pk}/offer-link/", {}, format="json").status_code, 403)
        self.assertContains(self.web("growthpoint").get(f"/staff/growth-points/stands/{st.pk}/offer/"), st.reference)
        # 40% paid: not yet; 50%: the stand number is issued and the balance sits on the new stand
        self._pay(st.deposit_bill, (price * Decimal("0.4")).quantize(Decimal("0.01")))
        st.refresh_from_db()
        self.assertEqual(st.status, "APPROVED")
        self.assertEqual(Decimal(sync.s.StandApplicationSerializer(st).data["to_get_stand_number"]),
                         (price * Decimal("0.5")).quantize(Decimal("0.01")) - (price * Decimal("0.4")).quantize(Decimal("0.01")))
        self._pay(st.deposit_bill, (price * Decimal("0.1")).quantize(Decimal("0.01")))
        st.refresh_from_db()
        self.assertEqual(st.status, "ALLOCATED")
        prop = Property.objects.get(account=st.account, stand_number=st.allocated_stand)
        st.deposit_bill.refresh_from_db()
        self.assertEqual(st.deposit_bill.property, prop)
        self.assertGreater(st.deposit_bill.outstanding, 0)
        self.assertIn("balance", Notification.objects.filter(recipient=u, title=f"Stand {st.allocated_stand} is yours").get().body)
        self.assertTrue(gp.has_cap("stands.allocate"))

    def test_book_a_meeting(self):
        u = self.new_client("meeter")
        monday = timezone.localdate() + timedelta(days=(7 - timezone.localdate().weekday()))
        res = sync.push(u, [{"op_id": str(uuid.uuid4()), "type": "stand_meeting.book", "payload": {
            "id": str(uuid.uuid4()), "purpose": "Payment plan for my stand", "preferred_date": monday.isoformat(), "preferred_time": "10:30"}}])[0]
        self.assertEqual(res["status"], "applied", res)
        m = StandMeeting.objects.get(pk=res["record"]["id"])
        self.assertEqual(m.status, "REQUESTED")
        sunday = monday - timedelta(days=1)
        with self.assertRaises(ValidationError):
            dept.book_stand_meeting(u, purpose="x", preferred_date=sunday)
        page = self.web("growthpoint").get("/staff/growth-points/meetings/")
        self.assertContains(page, "Payment plan for my stand")
        self.web("growthpoint").post("/staff/growth-points/meetings/", {"meeting": str(m.pk), "action": "confirm", "date": monday.isoformat(),
                                                                         "time": "11:00"})
        m.refresh_from_db()
        self.assertEqual(m.status, "CONFIRMED")
        self.assertEqual(timezone.localtime(m.meeting_at).hour, 11)
        self.assertTrue(Notification.objects.filter(recipient=u, title__startswith="Meeting confirmed").exists())
        c = Client()
        c.force_login(u)
        self.assertContains(c.get("/portal/stands/"), "Payment plan for my stand")
        self.assertIn("stand_meetings", sync.entities_for(u))
