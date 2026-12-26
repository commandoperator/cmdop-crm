"""Visibility and pagination of the selected project's local inbox observations."""
from datetime import timedelta
from unittest import SkipTest
from unittest.mock import patch
from uuid import UUID, uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

if not apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts"):
    raise SkipTest("The inquiry queue requires its registered PostgreSQL host.")

from cmdop_crm.access.models import Membership, Project, ProjectAccess, Tenant
from cmdop_crm.communications.models import Mailbox, MailGrant, MailRoute, ReplySource
from cmdop_crm.communications.registry import read_selected_conversation
from cmdop_crm.crm.apps.inquiry_contacts import workspace_api
from .test_workspace import InboxFixture


class WorkspaceInquiryQueueTests(InboxFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.queue_url = self.url + "inquiries/"

    def source(self, route=None, **overrides):
        route = route or self.route
        values = {"id": uuid4(), "route": route, "mailbox_id": route.mailbox_id, "occurrence_ref": str(uuid4()),
                  "source_revision": "provider-private", "source_sha256": "a" * 64, "complete": True,
                  "binding_generation": route.mailbox.binding_generation, "route_generation": route.generation}
        return ReplySource.objects.create(**{**values, **overrides})

    def page(self, after=None):
        url = self.queue_url if after is None else f"{self.queue_url}?after={after}"
        response = self.request(url=url)
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(set(body), {"tenantId", "projectId", "viewerId", "inquiries", "nextCursor"})
        self.assertEqual((body["tenantId"], body["projectId"], body["viewerId"]),
                         (str(self.tenant.pk), str(self.project.pk), str(self.user.pk)))
        return body

    def test_register_and_select_share_the_observation_and_read_only_query(self):
        complete = self.source()
        incomplete = self.source(complete=False)
        stale_binding = self.source(complete=False, binding_generation=self.route.mailbox.binding_generation + 1)
        stale_route = self.source(route_generation=self.route.generation + 1)
        with CaptureQueriesContext(connection) as reads:
            page = self.page()
        states = {complete.pk: "complete", incomplete.pk: "incomplete",
                  stale_binding.pk: "stale", stale_route.pk: "stale"}
        expected = [{"sourceId": str(pk), "observation": states[pk]} for pk in sorted(states)]
        self.assertEqual(page["inquiries"], expected)
        self.assertIsNone(page["nextCursor"])
        for item in expected:
            self.assertEqual(read_selected_conversation(user_id=self.user.pk, tenant_id=self.tenant.pk,
                project_id=self.project.pk, source_id=UUID(item["sourceId"])), item)
        queries = [q["sql"].upper().lstrip() for q in reads]
        select, = [sql for sql in queries if 'FROM "CRM_COMMUNICATIONS_REPLYSOURCE"' in sql]
        self.assertIn("LIMIT 26", select)
        for field in ("COUNT(", "OCCURRENCE_REF", "SOURCE_REVISION", "SENDER_ADDRESS", "SOURCE_SHA256",
                      "PHYSICAL_REF", "PROVIDER_TARGET_SHA256"):
            self.assertNotIn(field, select)
        for sql in queries:
            self.assertNotIn("CRM_COMMUNICATIONS_DRAFT", sql)
            self.assertNotIn("CRM_CONTACTS_CONTACT", sql)
            if sql.startswith(("INSERT ", "UPDATE ", "DELETE ")):
                self.assertNotIn('"CRM_', sql)

    def test_empty_is_available_only_with_both_current_grants(self):
        self.assertEqual(self.page()["inquiries"], [])
        self.mail_read(False)
        first = self.request(url=self.queue_url)
        self.assertEqual((first.status_code, set(first.json())), (403, {"detail"}))
        self.mail_read(True)
        self.directory(False)
        second = self.request(url=self.queue_url)
        self.assertEqual((second.status_code, second.json()), (403, first.json()))
        self.assertEqual(self.request(url=self.queue_url, token="").status_code, 401)

    def test_excludes_disabled_and_mismatched_route_and_mailbox_rows(self):
        good = self.source()
        hidden_route = self.create_route(self.tenant, self.project)
        self.source(route=hidden_route)
        # A malformed source can point at a correct route and an unrelated mailbox in the same tenant.
        self.source(mailbox_id=hidden_route.mailbox_id)
        other_tenant = Tenant.objects.create(enabled=True)
        foreign_route = self.create_route(other_tenant, Project.objects.create(tenant=other_tenant, enabled=True))
        self.source(mailbox_id=foreign_route.mailbox_id)
        self.source(route=foreign_route)
        self.assertEqual([row["sourceId"] for row in self.page()["inquiries"]], [str(good.pk)])
        MailGrant.objects.create(route=hidden_route, access=self.access, read=True)
        for qs in (Mailbox.objects.filter(pk=hidden_route.mailbox_id), MailRoute.objects.filter(pk=hidden_route.pk)):
            with self.subTest(model=qs.model.__name__):
                qs.update(enabled=False)
                self.assertEqual([row["sourceId"] for row in self.page()["inquiries"]], [str(good.pk)])
                qs.update(enabled=True)

    def test_other_actors_and_other_projects_do_not_supply_a_grant_for_these_rows(self):
        self.mail_read(False)
        other = get_user_model().objects.create_user(email="queue.other@example.invalid", password=None)
        m = Membership.objects.create(tenant=self.tenant, user=other, enabled=True)
        other_access = ProjectAccess.objects.create(membership=m, project=self.project, directory_read=True)
        MailGrant.objects.create(route=self.route, access=other_access, read=True)
        self.source()
        self.assertEqual(self.request(url=self.queue_url).status_code, 403)
        sibling = Project.objects.create(tenant=self.tenant, enabled=True)
        sibling_access = ProjectAccess.objects.create(membership=self.member, project=sibling, directory_read=True)
        sibling_route = self.create_route(self.tenant, sibling)
        MailGrant.objects.create(route=sibling_route, access=sibling_access, read=True)
        self.source(route=sibling_route)
        # Inconsistent provisioned row must still match route AND grant project.
        MailGrant.objects.create(route=self.route, access=sibling_access, read=True)
        self.assertEqual(self.request(url=self.queue_url).status_code, 403)
        sibling_url = self.queue_url.replace(str(self.project.pk), str(sibling.pk))
        page = self.request(url=sibling_url)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(len(page.json()["inquiries"]), 1)
        self.assertEqual(self.request(url=self.queue_url.replace(str(self.tenant.pk), str(uuid4()))).status_code, 403)

    def test_page_filters_before_limiting_and_rechecks_routes_after_withdrawal(self):
        auxiliary = self.create_route(self.tenant, self.project)
        MailGrant.objects.create(route=auxiliary, access=self.access, read=True)
        hidden = self.create_route(self.tenant, self.project)
        visible = []
        surviving = []
        for n in range(1, 35):
            pk = UUID(int=n)
            route = hidden if n % 9 == 0 else auxiliary if n % 2 else self.route
            self.source(route=route, id=pk)
            if route != hidden:
                visible.append(str(pk))
            if route == auxiliary:
                surviving.append(str(pk))
        page = self.page()
        self.assertEqual([row["sourceId"] for row in page["inquiries"]], visible[:25])
        self.assertEqual(page["nextCursor"], visible[24])
        self.mail_read(False)
        next_page = self.page(after=page["nextCursor"])
        self.assertEqual([row["sourceId"] for row in next_page["inquiries"]], [s for s in surviving if s > visible[24]])
        self.assertIsNone(next_page["nextCursor"])
        self.assertEqual(self.page(after=visible[-1])["inquiries"], [])

    def test_cutoff_during_authorized_read_invalidates_entire_page(self):
        self.source()
        read = workspace_api.list_workspace_inbox_inquiries

        def revoke_after_read(**scope):
            body = read(**scope)
            self.assertEqual(len(body["inquiries"]), 1)
            get_user_model()._base_manager.filter(pk=self.user.pk).update(tokens_valid_after=timezone.now() + timedelta(seconds=1))
            return body

        with patch.object(workspace_api, "list_workspace_inbox_inquiries", side_effect=revoke_after_read):
            response = self.request(url=self.queue_url)
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("inquiries", response.json())

    def test_the_only_query_is_one_canonical_exclusive_cursor(self):
        valid = "12abcdef-3456-4789-8abc-123456789abc"
        self.assertEqual(self.page(after=valid)["inquiries"], [])
        for query in ("after=", "after=bad", f"after={valid.upper()}", f"after={valid}&after={valid}",
                      "sourceId=x", "sort=subject", "limit=1000", "format=json"):
            with self.subTest(query=query):
                self.assertEqual(self.request(url=f"{self.queue_url}?{query}").status_code, 400)
        self.assertEqual(self.request(url=self.queue_url, method="post").status_code, 405)
