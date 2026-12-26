"""Real native JWT and PostgreSQL project selection, including permission changes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from queue import Queue
from time import monotonic, sleep
from unittest import SkipTest
from unittest.mock import patch
from uuid import uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import connection, connections, transaction
from django.test import TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

if not apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts"):
    raise SkipTest("The selected inbox requires its registered PostgreSQL host.")

from cmdop_crm.access.directory import set_directory_access
from cmdop_crm.access.models import Membership, Project, ProjectAccess, Tenant
from cmdop_crm.communications.models import Mailbox, MailGrant, MailRoute
from cmdop_crm.communications.registry import MailUnavailable, configure_binding, set_mail_grant
from cmdop_crm.crm.apps.inquiry_contacts import workspace_api
from cmdop_crm.crm.apps.inquiry_contacts.workspace import read_workspace_inbox_access


class InboxFixture:
    def setUp(self):
        super().setUp()
        self.tenant = Tenant.objects.create(enabled=True)
        self.project = Project.objects.create(tenant=self.tenant, enabled=True)
        self.user = get_user_model().objects.create_user(email="workspace@example.invalid", password=None)
        self.member = Membership.objects.create(tenant=self.tenant, user=self.user, enabled=True)
        self.access = self.directory(True)
        self.route = self.create_route(self.tenant, self.project)
        self.mail = MailGrant.objects.create(route=self.route, access=self.access, read=True)
        self.url = f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/workspace/inbox/"
        self.token = str(AccessToken.for_user(self.user))

    @staticmethod
    def create_route(tenant, project):
        box = Mailbox.objects.create(tenant=tenant, provider="fixture", physical_ref=str(uuid4()), enabled=True)
        return MailRoute.objects.create(mailbox=box, project=project, enabled=True,
                                       sender_ref="fixture-ref", sender_address="fixture@example.invalid")

    def directory(self, enabled):
        return set_directory_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk,
                                    read=enabled, create=False)

    def mail_read(self, enabled):
        self.mail.generation = set_mail_grant(tenant_id=self.tenant.pk, mailbox_id=self.route.mailbox_id,
            route_id=self.route.pk, access_id=self.access.pk, expected_generation=self.mail.generation,
            read=enabled, prepare=False, review=False)

    def request(self, *, url=None, token=None, method="get"):
        bearer = self.token if token is None else token
        headers = {"HTTP_AUTHORIZATION": f"Bearer {bearer}"} if bearer else {}
        response = getattr(self.client, method)(url or self.url, HTTP_HOST="localhost", **headers)
        self.assertEqual(set(response["Cache-Control"].split(", ")), {"private", "no-store"})
        self.assertIn("Authorization", response.get("Vary", "").split(", "))
        return response

    def revision(self):
        response = self.request()
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["accessRevision"]


class WorkspaceInboxTests(InboxFixture, TestCase):
    def test_selected_empty_inbox_has_only_a_stable_receipt_and_creates_no_rows(self):
        with CaptureQueriesContext(connection) as queries:
            first = self.request()
        self.assertEqual(first.status_code, 200, first.content)
        body = first.json()
        self.assertRegex(body["accessRevision"], r"^[0-9a-f]{64}$")
        self.assertEqual(body, {
            "viewerId": str(self.user.pk), "tenantId": str(self.tenant.pk), "projectId": str(self.project.pk),
            "viewId": "inbox", "accessRevision": body["accessRevision"],
        })
        self.assertEqual(self.request(token=str(AccessToken.for_user(self.user))).json(), body)
        for query in queries:
            sql = query["sql"].upper().lstrip()
            self.assertNotIn("CRM_COMMUNICATIONS_REPLYSOURCE", sql)
            self.assertNotIn("CRM_CONTACTS_CONTACT", sql)
            if sql.startswith(("INSERT ", "UPDATE ", "DELETE ", "MERGE ")):
                self.assertNotIn('"CRM_', sql)

    def test_anonymous_expired_and_revoked_jwt_are_unauthorized(self):
        expired = AccessToken.for_user(self.user)
        expired["exp"] = 1
        for token in ("", "invalid", str(expired)):
            with self.subTest(token=bool(token)):
                self.assertEqual(self.request(token=token).status_code, 401)
        get_user_model().objects.filter(pk=self.user.pk).update(tokens_valid_after=timezone.now() + timedelta(seconds=1))
        self.assertEqual(self.request().status_code, 401)

    def test_native_cutoff_during_a_positive_read_discards_the_receipt(self):
        read = workspace_api.read_workspace_inbox_access

        def revoke_after_read(**scope):
            result = read(**scope)
            get_user_model().objects.filter(pk=self.user.pk).update(tokens_valid_after=timezone.now() + timedelta(seconds=1))
            return result

        with patch.object(workspace_api, "read_workspace_inbox_access", side_effect=revoke_after_read):
            response = self.request()
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("accessRevision", response.json())

    def test_each_independent_grant_is_required_and_reissue_changes_the_revision(self):
        first = self.revision()
        self.directory(False)
        denied = self.request()
        self.assertEqual((denied.status_code, set(denied.json())), (403, {"detail"}))
        self.directory(True)
        second = self.revision()
        self.assertNotEqual(first, second)
        self.mail_read(False)
        rejected = self.request()
        self.assertEqual((rejected.status_code, rejected.json()), (403, denied.json()))
        self.mail_read(True)
        self.assertNotEqual(second, self.revision())

    def test_unavailable_foreign_sibling_and_actor_share_a_neutral_denial(self):
        foreign = Tenant.objects.create(enabled=True)
        sibling = Project.objects.create(tenant=self.tenant, enabled=True)
        other = get_user_model().objects.create_user(email="elsewhere@example.invalid", password=None,
                                                     is_staff=True, is_superuser=True)
        unknown = self.request(url=self.url.replace(str(self.project.pk), str(uuid4())))
        self.assertEqual((unknown.status_code, set(unknown.json())), (403, {"detail"}))
        for response in (self.request(url=self.url.replace(str(self.project.pk), str(sibling.pk))),
                         self.request(url=self.url.replace(str(self.tenant.pk), str(foreign.pk))),
                         self.request(token=str(AccessToken.for_user(other)))):
            self.assertEqual((response.status_code, response.json()), (403, unknown.json()))

    def test_sibling_routes_foreign_mailboxes_and_disabled_scope_never_qualify(self):
        self.mail_read(False)
        foreign = Tenant.objects.create(enabled=True)
        sibling = Project.objects.create(tenant=self.tenant, enabled=True)
        for tenant, project in ((self.tenant, sibling), (foreign, self.project)):
            route = self.create_route(tenant, project)
            MailGrant.objects.create(route=route, access=self.access, read=True)
        self.assertEqual(self.request().status_code, 403)
        self.mail_read(True)
        for rows in (Membership.objects.filter(pk=self.member.pk), Tenant.objects.filter(pk=self.tenant.pk),
                     Project.objects.filter(pk=self.project.pk), MailRoute.objects.filter(pk=self.route.pk),
                     Mailbox.objects.filter(pk=self.route.mailbox_id)):
            with self.subTest(model=rows.model.__name__):
                rows.update(enabled=False)
                self.assertEqual(self.request().status_code, 403)
                rows.update(enabled=True)

    def test_receipt_tracks_all_and_only_current_project_mail_assignments(self):
        before = self.revision()
        sibling = Project.objects.create(tenant=self.tenant, enabled=True)
        sibling_access = ProjectAccess.objects.create(membership=self.member, project=sibling, directory_read=True)
        sibling_route = self.create_route(self.tenant, sibling)
        MailGrant.objects.create(route=sibling_route, access=sibling_access, read=True)
        self.assertEqual(self.revision(), before)
        extra = self.create_route(self.tenant, self.project)
        extra_grant = MailGrant.objects.create(route=extra, access=self.access, read=True)
        joined = self.revision()
        self.assertNotEqual(joined, before)
        configure_binding(tenant_id=self.tenant.pk, mailbox_id=extra.mailbox_id,
                          expected_generation=extra.mailbox.binding_generation, enabled=True, replace_connection=True)
        rotated = self.revision()
        self.assertNotEqual(rotated, joined)
        set_mail_grant(tenant_id=self.tenant.pk, mailbox_id=extra.mailbox_id, route_id=extra.pk,
                       access_id=self.access.pk, expected_generation=extra_grant.generation,
                       read=False, prepare=False, review=False)
        self.assertNotEqual(self.revision(), rotated)

    def test_actor_view_revision_and_method_cannot_be_overridden(self):
        for key in ("user_id", "viewerId", "viewId", "accessRevision", "format"):
            with self.subTest(key=key):
                self.assertEqual(self.request(url=f"{self.url}?{key}=inbox").status_code, 400)
        self.assertEqual(self.request(method="post").status_code, 405)


class WorkspaceInboxRaceTests(InboxFixture, TransactionTestCase):
    def test_pending_selection_observes_withdrawal_committed_by_the_tenant_writer(self):
        pid = Queue(maxsize=1)
        scope = dict(user_id=self.user.pk, tenant_id=self.tenant.pk, project_id=self.project.pk)

        def wait_for_receipt():
            try:
                with connections["default"].cursor() as cursor:
                    cursor.execute("SET statement_timeout = '12s'")
                    cursor.execute("SELECT pg_backend_pid()")
                    pid.put(cursor.fetchone()[0])
                return read_workspace_inbox_access(**scope)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                Tenant.objects.select_for_update().get(pk=self.tenant.pk)
                pending = pool.submit(wait_for_receipt)
                reader_pid = pid.get(timeout=5)
                deadline = monotonic() + 6
                with connection.cursor() as cursor:
                    while monotonic() < deadline:
                        cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [reader_pid])
                        if cursor.fetchone()[0]:
                            break
                        sleep(0.02)
                    else:
                        self.fail("Inbox selection did not wait on the tenant writer.")
                self.mail_read(False)
            with self.assertRaises(MailUnavailable):
                pending.result(timeout=10)
