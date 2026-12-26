"""The exact unsent reply through the CRM workspace route, with real bearer tokens on PostgreSQL."""
from hashlib import sha256
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import resolve
from rest_framework_simplejwt.tokens import AccessToken

if not apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts"):
    raise SkipTest("The CRM workspace inquiry host is not registered.")

from cmdop_crm.access.models import Membership, Project, ProjectAccess, Tenant
from cmdop_crm.access.services import set_membership_enabled, set_project_enabled, set_tenant_enabled
from cmdop_crm.communications.drafts import ReplyTarget, save_manual_draft
from cmdop_crm.communications.models import DraftRevision, ReviewTicket, SendAttempt, SendIntent
from cmdop_crm.communications.registry import (
    configure_binding, configure_sender, observe_source, register_mailbox, register_route,
    resolve_authority, set_mail_grant,
)
from cmdop_crm.crm.apps.inquiry_contacts import api

BODY = "  Synthetic reply 😀\r\nSecond line\t"


class InquiryDraftHTTPTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.author = User.objects.create_user(email="author@example.invalid", password=None)
        self.reviewer = User.objects.create_user(email="reviewer@example.invalid", password=None)
        self.tenant = Tenant.objects.create()
        self.project = Project.objects.create(tenant=self.tenant)
        self.sibling = Project.objects.create(tenant=self.tenant)
        set_tenant_enabled(tenant_id=self.tenant.pk, enabled=True)
        for user in (self.author, self.reviewer):
            set_membership_enabled(tenant_id=self.tenant.pk, user_id=user.pk, enabled=True)
        for project in (self.project, self.sibling):
            set_project_enabled(tenant_id=self.tenant.pk, project_id=project.pk, enabled=True)
        box = register_mailbox(tenant_id=self.tenant.pk, provider="fixture", physical_ref="synthetic-mailbox")
        self.box = configure_binding(tenant_id=self.tenant.pk, mailbox_id=box.mailbox_id,
                                     expected_generation=box.generation, enabled=True)
        route = register_route(tenant_id=self.tenant.pk, mailbox_id=self.box.mailbox_id, project_id=self.project.pk)
        self.route = configure_sender(tenant_id=self.tenant.pk, mailbox_id=self.box.mailbox_id,
                                      route_id=route.route_id, expected_generation=route.generation, enabled=True,
                                      sender_ref="sender-a", sender_address="brand-a@example.invalid")
        self.author_access = self.access(self.author, self.project)
        self.grant(self.author_access, 0, prepare=True)
        self.review_access = self.access(self.reviewer, self.project)
        self.review_generation = self.grant(self.review_access, 0, review=True)
        self.source = observe_source(
            tenant_id=self.tenant.pk, mailbox_id=self.box.mailbox_id, route_id=self.route.route_id,
            binding_generation=self.box.generation, route_generation=self.route.generation, expected_generation=0,
            occurrence_ref="synthetic-occurrence", source_revision="inbound-v1",
            source_sha256=sha256(b"complete").hexdigest(), complete=True, eligible=True)
        self.first = self.save(BODY, 0)
        self.token = str(AccessToken.for_user(self.reviewer))

    def access(self, user, project):
        member = Membership.objects.get(tenant=self.tenant, user=user)
        return ProjectAccess.objects.create(project=project, membership=member)

    def grant(self, access, generation, *, prepare=False, review=False):
        return set_mail_grant(tenant_id=self.tenant.pk, mailbox_id=self.box.mailbox_id, route_id=self.route.route_id,
                              access_id=access.pk, expected_generation=generation,
                              read=True, prepare=prepare, review=review)

    def save(self, body, number):
        authority = resolve_authority(user_id=self.author.pk, source_id=self.source.source_id, purpose="prepare")
        target = ReplyTarget(authority.source_id, authority.source_context_sha256, ("client@example.invalid",),
                             (), (), "Re: Synthetic")
        return save_manual_draft(user_id=self.author.pk, initial=authority, target=target,
                                 expected_number=number, operation_id=uuid4(), body=body)

    def url(self, *, project=None, revision=None, query=None):
        base = (f"/apix/crm/tenants/{self.tenant.pk}/projects/{(project or self.project).pk}"
                f"/inquiries/{self.source.source_id}/draft/")
        if revision is not None:
            return base + f"?revision_id={revision}"
        return base + (query or "")

    def request(self, url=None, *, token=None):
        bearer = self.token if token is None else token
        headers = {"HTTP_AUTHORIZATION": f"Bearer {bearer}"} if bearer else {}
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(url or self.url(), HTTP_HOST="localhost", **headers)
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertEqual(set(response["Cache-Control"].split(", ")), {"private", "no-store"})
        self.assertIn("Authorization", response.get("Vary", "").split(", "))
        for query in captured:
            sql = query["sql"].lstrip().upper()
            if sql.startswith(("INSERT ", "UPDATE ", "DELETE ", "MERGE ")):
                self.assertNotIn('"CRM_', sql, "The draft read wrote to a CRM table.")
        return response

    def ready(self, receipt, body):
        return {"sourceId": str(self.source.source_id), "state": "ready", "draft": {
            "revisionId": str(receipt.revision_id), "number": receipt.number,
            "sender": "brand-a@example.invalid", "body": body}}

    def unavailable(self):
        return {"sourceId": str(self.source.source_id), "state": "unavailable"}

    @staticmethod
    def rows():
        return [list(m.objects.order_by("pk").values()) for m in (DraftRevision, ReviewTicket, SendIntent, SendAttempt)]

    def test_exact_unpinned_and_pinned_reads_change_nothing(self):
        self.assertIs(resolve(self.url()).func.view_class, api.SelectedInquiryDraftView)
        before = self.rows()
        for url in (self.url(), self.url(revision=self.first.revision_id)):
            response = self.request(url)
            self.assertEqual((response.status_code, response.json()), (200, self.ready(self.first, BODY)))
        self.assertEqual(before, self.rows())

    def test_newer_revision_withholds_the_pinned_one(self):
        latest = self.save("Replacement.", 1)
        self.assertEqual(self.request(self.url(revision=self.first.revision_id)).json(), self.unavailable())
        self.assertEqual(self.request(self.url(revision=uuid4())).json(), self.unavailable())
        for url in (self.url(), self.url(revision=latest.revision_id)):
            self.assertEqual(self.request(url).json(), self.ready(latest, "Replacement."))

    def test_lost_review_authority_never_returns_the_body(self):
        self.grant(self.review_access, self.review_generation, review=False)
        response = self.request(self.url(revision=self.first.revision_id))
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("draft", response.json())

    def test_second_project_and_author_without_review(self):
        response = self.request(self.url(project=self.sibling))
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("draft", response.json())
        response = self.request(token=str(AccessToken.for_user(self.author)))
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("draft", response.json())

    def test_invalid_queries_and_missing_bearer(self):
        for query in ("?revision_id=not-a-uuid", f"?revision_id={uuid4()}&revision_id={uuid4()}",
                      f"?revision_id={str(uuid4()).upper()}", "?format=json"):
            with self.subTest(query=query):
                response = self.request(self.url(query=query))
                self.assertEqual(response.status_code, 400)
                self.assertNotIn("draft", response.json())
        response = self.request(token="")
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("draft", response.json())
