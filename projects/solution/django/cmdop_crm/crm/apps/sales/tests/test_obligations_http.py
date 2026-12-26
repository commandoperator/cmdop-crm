"""The desk's obligations read over HTTP: sources by grant, deal follow-ups, honest unavailability."""
from datetime import date
from unittest import SkipTest

from django.apps import apps
from django.test import TestCase
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("The obligations read requires the native sales profile.")

from cmdop_crm.crm.apps.sales.models import DealParticipant

from .test_services import SalesServiceFixture


class ObligationsHTTPTests(SalesServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.token = str(AccessToken.for_user(self.user))
        self.late = self.deal(name="Dakota Reyes · plot", next_follow_up_on=date(2026, 12, 3))
        DealParticipant.objects.create(project=self.project, deal=self.late, contact_binding=self.person, role="client")

    def call(self, query="", project=None, token=True):
        url = f"/apix/crm/tenants/{self.tenant.pk}/projects/{(project or self.project).pk}/workspace/obligations/{query}"
        headers = {"HTTP_AUTHORIZATION": f"Bearer {self.token}"} if token else {}
        response = self.client.get(url, HTTP_HOST="localhost", **headers)
        self.assertEqual(set(response["Cache-Control"].split(", ")), {"private", "no-store"})
        return response

    def test_follow_ups_with_every_source_declared(self):
        response = self.call()
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["today"], timezone.localdate().isoformat())
        # This operator has no mail grant, and tasks are not built: both say so instead of a zero.
        self.assertEqual(body["sources"], [
            {"id": "mail", "kinds": ["reply", "waiting"], "coverage": "unavailable", "truncated": False},
            {"id": "deals", "kinds": ["followup"], "coverage": "complete", "truncated": False},
            {"id": "tasks", "kinds": ["promised", "waiting"], "coverage": "unavailable", "truncated": False},
        ])
        self.assertEqual(body["items"], [{
            "id": f"deals:{self.late.pk}", "kind": "followup", "sourceId": "deals",
            "contactId": str(self.person.contact_id), "contactName": "Dakota Reyes",
            "dealId": str(self.late.pk), "dealName": "Dakota Reyes · plot", "dueOn": "2026-12-03", "revision": "1",
        }])

    def test_no_readable_source_is_one_refusal(self):
        self.sales(self.project, read=False)
        self.assertEqual(self.call().status_code, 403)
        self.assertEqual(self.call(project=self.sibling).status_code, 403)
        self.assertEqual(self.call(token=False).status_code, 401)

    def test_queries_are_refused(self):
        self.assertEqual(self.call("?today=2026-12-01").status_code, 400)
