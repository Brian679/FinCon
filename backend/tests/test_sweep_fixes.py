"""Fixes from the page-by-page sweep: no Edit on others' requisitions, readable resolutions and leave follow-up, no 'None' label."""
from django.test import Client
from django.urls import reverse

from departments.models import LeaveRequest, Resolution
from finance.models import Requisition

from .base import CouncilTestCase


class SweepFixTests(CouncilTestCase):
    def web(self, u):
        c = Client()
        c.force_login(self.user(u))
        return c

    def test_requisition_list_offers_edit_only_to_the_author_of_a_draft(self):
        body = self.web("ceo").get(reverse("finance:requisitions")).content.decode()
        for r in Requisition.objects.alive():
            if r.requested_by != self.user("ceo") or r.status != Requisition.Status.DRAFT:
                self.assertNotIn(reverse("finance:requisition_edit", args=[r.pk]), body)

    def test_anyone_who_reads_the_minutes_reads_every_resolution(self):
        r = Resolution.objects.alive().exclude(department="ADMIN").first()
        if r is None:
            self.skipTest("no resolution outside Administration in the demo data")
        self.assertEqual(self.web("hr.officer").get(reverse("departments:resolution", args=[r.pk])).status_code, 200)

    def test_personal_assistant_opens_leave_waiting_for_the_ceo(self):
        lv = LeaveRequest.objects.alive().exclude(employee__username="ceo.pa").first()
        LeaveRequest.objects.filter(pk=lv.pk).update(stage="CEO", status="PENDING")
        self.assertEqual(self.web("ceo.pa").get(reverse("departments:leave_detail", args=[lv.pk])).status_code, 200)
        LeaveRequest.objects.filter(pk=lv.pk).update(stage="HR")
        self.assertEqual(self.web("ceo.pa").get(reverse("departments:leave_detail", args=[lv.pk])).status_code, 404)

    def test_other_peoples_draft_requisitions_stay_private(self):
        draft = Requisition.objects.alive().filter(status=Requisition.Status.DRAFT).exclude(requested_by=self.user("ceo")).first()
        if draft is None:
            self.skipTest("no draft requisition in the demo data")
        ceo = self.web("ceo")
        self.assertNotIn(draft.number, ceo.get(reverse("finance:requisitions")).content.decode())
        self.assertEqual(ceo.get(reverse("finance:requisition", args=[draft.pk])).status_code, 404)
        self.assertEqual(self.web(draft.requested_by.username).get(reverse("finance:requisition", args=[draft.pk])).status_code, 200)
        from api.sync import _requisition_scope
        self.assertFalse(_requisition_scope(self.user("ceo")).filter(pk=draft.pk).exists())
