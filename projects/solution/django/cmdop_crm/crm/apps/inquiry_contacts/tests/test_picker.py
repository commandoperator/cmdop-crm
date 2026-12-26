"""Project discovery against native grants, stable UUID cursors and pre-name project rows.

Every directory-granted project is listed; mailConnected says whether a readable mail route serves it.
"""
from datetime import timedelta
from unittest import SkipTest
from unittest.mock import patch
from uuid import UUID, uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

if not apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts"):
    raise SkipTest("Project discovery requires the optional PostgreSQL inbox host.")

from cmdop_crm.access.models import Membership, Project, ProjectAccess, Tenant
from cmdop_crm.communications.models import Mailbox, MailGrant, MailRoute
from cmdop_crm.crm.apps.inquiry_contacts import workspace_api
from .test_workspace import InboxFixture


class WorkspaceProjectPickerTests(InboxFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.picker_url = f"/apix/crm/tenants/{self.tenant.pk}/workspace/inbox/projects/"

    def project_for(self, member, *, name=None, pk=None, directory=True, mail=True):
        project = Project.objects.create(pk=pk or uuid4(), tenant_id=member.tenant_id, enabled=True, display_name=name)
        grant = ProjectAccess.objects.create(membership=member, project=project, directory_read=directory)
        route = self.create_route(member.tenant, project)
        MailGrant.objects.create(route=route, access=grant, read=mail)
        return project, grant

    def page(self, *, after=None):
        response = self.request(url=self.picker_url + (f"?after={after}" if after else ""))
        self.assertEqual(response.status_code, 200, response.content)
        page = response.json()
        self.assertEqual(set(page), {"viewerId", "tenantId", "projects", "nextCursor"})
        self.assertEqual((page["viewerId"], page["tenantId"]), (str(self.user.pk), str(self.tenant.pk)))
        return page

    def test_lists_current_directory_projects_once_and_marks_the_ones_with_mail(self):
        named, _ = self.project_for(self.member, name="  Demo workspace  ")
        same, _ = self.project_for(self.member, name="Demo workspace")
        blank, _ = self.project_for(self.member, name="   ")
        astral, _ = self.project_for(self.member, name="🌊" * 160)
        self.project_for(self.member, directory=False)
        no_mail, _ = self.project_for(self.member, name="No mail yet", mail=False)
        inactive, _ = self.project_for(self.member)
        Project.objects.filter(pk=inactive.pk).update(enabled=False)
        duplicate_route = self.create_route(self.tenant, self.project)
        MailGrant.objects.create(route=duplicate_route, access=self.access, read=True)
        with CaptureQueriesContext(connection) as queries:
            page = self.page()
        admitted = {self.project.pk: (None, True), named.pk: ("Demo workspace", True), same.pk: ("Demo workspace", True),
                    blank.pk: (None, True), astral.pk: ("🌊" * 160, True), no_mail.pk: ("No mail yet", False)}
        self.assertEqual(page["projects"], [{"projectId": str(pk), "displayName": admitted[pk][0],
                                             "mailConnected": admitted[pk][1]} for pk in sorted(admitted)])
        self.assertIsNone(page["nextCursor"])
        # The project rows' query (the organization also has a display_name too).
        row_queries = [q["sql"].upper() for q in queries if '"crm_access_project"."display_name"' in q["sql"]]
        self.assertEqual(len(row_queries), 1)
        sql, = row_queries
        self.assertIn("LIMIT 26", sql)
        self.assertIn("EXISTS", sql)
        for unwanted in ("COUNT(", "GROUP BY", "DISTINCT", "CRM_COMMUNICATIONS_REPLYSOURCE", "CRM_CONTACTS_CONTACT"):
            self.assertNotIn(unwanted, sql)
        for query in queries:
            sql = query["sql"].upper().lstrip()
            if sql.startswith(("INSERT ", "UPDATE ", "DELETE ", "MERGE ")):
                self.assertNotIn('"CRM_', sql)

    def test_wrong_tenant_nonmember_inactive_and_signed_out(self):
        foreign = Tenant.objects.create(enabled=True)
        other_url = self.picker_url.replace(str(self.tenant.pk), str(foreign.pk))
        denied = self.request(url=other_url)
        self.assertEqual((denied.status_code, set(denied.json())), (403, {"detail"}))
        missing = self.request(url=self.picker_url.replace(str(self.tenant.pk), str(uuid4())))
        self.assertEqual((missing.status_code, missing.json()), (403, denied.json()))
        Membership.objects.filter(pk=self.member.pk).update(enabled=False)
        self.assertEqual(self.request(url=self.picker_url).status_code, 403)
        Membership.objects.filter(pk=self.member.pk).update(enabled=True)
        Tenant.objects.filter(pk=self.tenant.pk).update(enabled=False)
        self.assertEqual(self.request(url=self.picker_url).status_code, 403)
        self.assertEqual(self.request(url=self.picker_url, token="").status_code, 401)

    def test_project_without_readable_mail_and_cross_tenant_routes_never_count_as_connected(self):
        own = [{"projectId": str(self.project.pk), "displayName": None, "mailConnected": False}]
        self.mail_read(False)
        self.assertEqual(self.page()["projects"], own)
        foreign = Tenant.objects.create(enabled=True)
        other_member = Membership.objects.create(tenant=foreign, user=self.user, enabled=True)
        foreign_project, _ = self.project_for(other_member, name="Other tenant")
        # Deliberately malformed direct ORM rows: wrong project on the grant, then wrong tenant on the mailbox.
        for mailbox_tenant, route_project in ((foreign, foreign_project), (foreign, self.project)):
            route = self.create_route(mailbox_tenant, route_project)
            MailGrant.objects.create(route=route, access=self.access, read=True)
        self.assertEqual(self.page()["projects"], own)
        foreign_page = self.request(url=self.picker_url.replace(str(self.tenant.pk), str(foreign.pk)))
        self.assertEqual(foreign_page.json()["projects"],
                         [{"projectId": str(foreign_project.pk), "displayName": "Other tenant", "mailConnected": True}])

    def test_uuid_boundary_looks_ahead_one_visible_row_and_rechecks_grants_on_each_page(self):
        Project.objects.filter(pk=self.project.pk).update(enabled=False)
        ordered = []
        grants = []
        for position in range(30):
            pk = UUID(f"00000000-0000-4000-8000-{position:012x}")
            project, grant = self.project_for(self.member, name="Same name", pk=pk, directory=position % 11 != 0)
            if grant.directory_read:
                ordered.append(project.pk)
                grants.append(grant)
        first = self.page()
        self.assertEqual([p["projectId"] for p in first["projects"]], list(map(str, ordered[:25])))
        cursor = first["nextCursor"]
        self.assertEqual(cursor, str(ordered[24]))
        # Shrinking access before the next page cannot make the newly hidden result visible.
        ProjectAccess.objects.filter(pk=grants[25].pk).update(directory_read=False)
        second = self.page(after=cursor)
        self.assertEqual([p["projectId"] for p in second["projects"]], list(map(str, ordered[26:])))
        self.assertIsNone(second["nextCursor"])
        self.assertEqual(self.page(after=ordered[-1])["projects"], [])

    def test_route_belongs_to_the_exact_directory_grant_and_must_still_be_active(self):
        self.mail_read(False)
        other = get_user_model().objects.create_user(email="second-picker@example.invalid", password=None)
        member = Membership.objects.create(tenant=self.tenant, user=other, enabled=True)
        other_access = ProjectAccess.objects.create(membership=member, project=self.project, directory_read=True)
        MailGrant.objects.create(route=self.route, access=other_access, read=True)
        connected = lambda: [p["mailConnected"] for p in self.page()["projects"]]
        self.assertEqual(connected(), [False])
        self.assertEqual(self.request().status_code, 403)
        self.mail_read(True)
        for rows in (Mailbox.objects.filter(pk=self.route.mailbox_id), MailRoute.objects.filter(pk=self.route.pk)):
            with self.subTest(model=rows.model.__name__):
                rows.update(enabled=False)
                self.assertEqual(connected(), [False])
                self.assertEqual(self.request().status_code, 403)
                rows.update(enabled=True)
        self.assertEqual(self.request().status_code, 200)

    def test_native_cutoff_after_lookup_discards_the_whole_project_page(self):
        read = workspace_api.list_workspace_inbox_projects

        def revoke_after_read(**scope):
            result = read(**scope)
            self.assertEqual(len(result["projects"]), 1)
            get_user_model()._base_manager.filter(pk=self.user.pk).update(tokens_valid_after=timezone.now() + timedelta(seconds=1))
            return result

        with patch.object(workspace_api, "list_workspace_inbox_projects", side_effect=revoke_after_read):
            response = self.request(url=self.picker_url)
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("projects", response.json())

    def test_exact_cursor_syntax_and_methods(self):
        valid = "12abcdef-3456-4789-8abc-123456789abc"
        self.assertEqual(self.request(url=f"{self.picker_url}?after={valid}").status_code, 200)
        for params in ("after=", "after=nope", f"after={valid.upper()}", f"after={valid}&after={valid}",
                       "limit=999", "viewerId=1", "tenantId=other", "format=json"):
            with self.subTest(params=params):
                self.assertEqual(self.request(url=f"{self.picker_url}?{params}").status_code, 400)
        self.assertEqual(self.request(url=self.picker_url, method="post").status_code, 405)


class ProjectDisplayNameMigrationTests(TransactionTestCase):
    def test_project_created_with_the_previous_schema_keeps_its_identity_and_null_name(self):
        previous = ("crm_access", "0003_projectaccess_directory_create_and_more")
        executor = MigrationExecutor(connection)
        # Restore every current leaf, not this migration's successor: later access
        # migrations and their dependents must be present for the following tests.
        leaves = executor.loader.graph.leaf_nodes()
        try:
            executor.migrate([previous])
            old_apps = executor.loader.project_state([previous]).apps
            old_tenant = old_apps.get_model("crm_access", "Tenant").objects.create(enabled=True)
            old_project = old_apps.get_model("crm_access", "Project").objects.create(tenant=old_tenant, enabled=True)
        finally:
            MigrationExecutor(connection).migrate(leaves)
        row = Project.objects.get(pk=old_project.pk)
        self.assertEqual(row.tenant_id, old_tenant.pk)
        self.assertTrue(row.enabled)
        self.assertIsNone(row.display_name)
