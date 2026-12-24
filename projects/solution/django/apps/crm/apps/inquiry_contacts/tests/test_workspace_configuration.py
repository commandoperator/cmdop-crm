"""It uses the real workspace JWT and PostgreSQL policy readers. No public URL is registered."""

from datetime import timedelta
from unittest import SkipTest
from unittest.mock import patch
from uuid import uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import path
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIRequestFactory
from rest_framework_simplejwt.tokens import AccessToken

if not all(apps.is_installed(f"apps.crm.apps.{name}") for name in ("inquiry_contacts", "sales")):
    raise SkipTest("The configuration read needs the optional workspace host.")

from apps.access.directory import set_directory_access
from apps.access.models import Membership, Project, ProjectAccess, Tenant
from apps.access.sales import set_sales_access
from apps.communications.models import MailGrant
from apps.crm.apps.inquiry_contacts import workspace_configuration as configuration
from apps.crm.apps.sales.models import Brand, FieldChoice, LeadSource, Pipeline, SchemaChange, Stage

from .test_workspace import InboxFixture


# Only the test client uses this URLconf. The normal host must still return 404.
urlpatterns = [
    path("apix/crm/tenants/<uuid:tenant_id>/projects/<uuid:project_id>/sales/schema/",
         configuration.WorkspaceConfigurationView.as_view(), name="crm_workspace_configuration"),
]


class WorkspaceConfigurationFixture(InboxFixture):
    def setUp(self):
        super().setUp()
        self.scope = dict(tenant_id=self.tenant.pk, project_id=self.project.pk)
        self.url = self.url.replace("workspace/inbox/", "sales/schema/")
        self.grant(True)
        self.pipeline = Pipeline.objects.create(tenant=self.tenant, project=self.project, key="buyers", name="Buyers")
        self.stage = Stage.objects.create(pipeline=self.pipeline, key="offer", name="Offer", weight=65)
        FieldChoice.objects.create(project=self.project, field="area", key="island", label="Island", enabled=False)
        brand = Brand.objects.create(project=self.project, key="local", name="Local", sending_address="hidden@example.invalid")
        self.source = LeadSource.objects.create(
            project=self.project, key="web", name="Listings", brand=brand, bcc="hidden-bcc@example.invalid",
            reply_standard="hidden internal text", excluded_markets=["Example"], pipeline_key="buyers",
        )
        self.change(self.source, {"bcc": [None, "hidden-bcc@example.invalid"],
                                  "reply_standard": ["before", "hidden instructions"],
                                  "weight": [5, 10], "unknown": {"actor": "hidden"}})
        self.change(self.stage, {"weight": [50, 65], "other": ["hidden", "hidden"]})

    def grant(self, read):
        set_sales_access(user_id=self.user.pk, read=read, **self.scope)

    def change(self, row, changes):
        SchemaChange.objects.create(project=self.project, actor=self.user, command_id=uuid4(), payload_digest="0" * 64,
                                    model=row._meta.label, row=str(row.pk), changes=changes)

    def read(self, *, token=None, method="get", query="", accept="application/json", **scope):
        bearer = self.token if token is None else token
        headers = {"HTTP_AUTHORIZATION": f"Bearer {bearer}"} if bearer else {}
        request = getattr(APIRequestFactory(), method)(self.url + query, HTTP_HOST="localhost",
                                                       HTTP_ACCEPT=accept, **headers)
        response = configuration.WorkspaceConfigurationView.as_view()(request, **(self.scope | scope))
        response.render()
        self.assertEqual(set(response["Cache-Control"].split(", ")), {"private", "no-store"})
        self.assertIn("Authorization", response["Vary"])
        if response.status_code != 200:
            self.assertNotIn(b"schema", response.content)
            self.assertNotIn(b"Listings", response.content)
        return response


class WorkspaceConfigurationTests(WorkspaceConfigurationFixture, TestCase):
    def test_configuration_view_returns_scoped_display_data_without_writes(self):
        sibling = Project.objects.create(tenant=self.tenant, enabled=True)
        Brand.objects.create(project=sibling, key="foreign", name="Other project")
        with CaptureQueriesContext(connection) as queries:
            response = self.read()
        self.assertEqual(response.status_code, 200)
        for query in queries:
            sql = query["sql"].lstrip().upper()
            if sql.startswith(("INSERT ", "UPDATE ", "DELETE ", "MERGE ")):
                self.assertNotIn('"CRM_', sql)
        self.assertNotIn(b"hidden", response.content)
        self.assertNotIn(b"@", response.content)
        data = response.data
        self.assertEqual(set(data), {"tenantId", "projectId", "viewerId", "schema"})
        self.assertEqual((data["tenantId"], data["projectId"], data["viewerId"]),
                         tuple(map(str, (self.tenant.pk, self.project.pk, self.user.pk))))
        schema = data["schema"]
        self.assertEqual(schema["brands"], [{"key": "local", "name": "Local"}])
        self.assertEqual(schema["sources"], [{
            "key": "web", "name": "Listings", "brand": "local", "sender": "brand", "replies": "draft",
            "enabled": True, "autopilot": False, "excludedMarkets": ["Example"], "pipelineKey": "buyers",
        }])
        self.assertEqual(schema["pipelines"][0]["stages"][0]["weight"], 65)
        self.assertEqual(schema["choices"][0]["enabled"], False)
        self.assertEqual([(row["who"], row["changes"]) for row in schema["changes"]],
                         [("Team member", {"weight": [50, 65]}), ("Team member", {})])

    @override_settings(ROOT_URLCONF=__name__)
    def test_configuration_http_limits_each_account_to_its_project_and_honors_revocation(self):
        # A second fully authorized account in another project of the same tenant.
        other = get_user_model().objects.create_user(email="another@example.invalid", password=None)
        project = Project.objects.create(tenant=self.tenant, enabled=True)
        Membership.objects.create(tenant=self.tenant, user=other, enabled=True)
        scope = dict(tenant_id=self.tenant.pk, project_id=project.pk, user_id=other.pk)
        access = set_directory_access(**scope, read=True, create=False)
        MailGrant.objects.create(route=self.create_route(self.tenant, project), access=access, read=True)
        set_sales_access(**scope, read=True)
        Brand.objects.create(project=project, key="other", name="Another brand")
        other_token = str(AccessToken.for_user(other))
        other_url = self.url.replace(str(self.project.pk), str(project.pk))

        for token, own, foreign, viewer, brand in (
            (self.token, self.url, other_url, self.user, "Local"),
            (other_token, other_url, self.url, other, "Another brand"),
        ):
            response = self.request(url=own, token=token)
            self.assertEqual(response.status_code, 200)
            data = response.json()
            self.assertEqual(data["viewerId"], str(viewer.pk))
            self.assertIn(f"/projects/{data['projectId']}/", own)
            self.assertEqual([row["name"] for row in data["schema"]["brands"]], [brand])
            rejected = self.request(url=foreign, token=token)
            self.assertEqual(rejected.status_code, 403)
            self.assertNotIn(b"schema", rejected.content)
            self.assertNotIn(b"hidden", response.content)

        self.assertEqual(self.request(token="").status_code, 401)
        self.assertEqual(self.request(url=self.url + "?viewerId=other").status_code, 400)
        self.assertEqual(self.request(method="post").status_code, 405)
        self.grant(False)
        self.assertEqual(self.request().status_code, 403)
        self.assertEqual(self.request(url=other_url, token=other_token).status_code, 200)

    def test_configuration_view_stays_unmounted_and_refuses_selectors_and_writes(self):
        self.assertEqual(self.client.get(self.url, HTTP_HOST="localhost").status_code, 404)
        for method in ("post", "put", "patch", "delete", "head"):
            self.assertEqual(self.read(method=method).status_code, 405)
        for query in ("?history_limit=1", "?viewerId=other", "?format=json"):
            self.assertEqual(self.read(query=query).status_code, 400)
        self.assertEqual(self.read(accept="text/html").status_code, 406)

    def test_configuration_view_requires_current_account_and_all_project_reads(self):
        self.assertEqual(self.read(token="").status_code, 401)
        expired = AccessToken.for_user(self.user)
        expired["exp"] = 1
        self.assertEqual(self.read(token=str(expired)).status_code, 401)
        sibling = Project.objects.create(tenant=self.tenant, enabled=True)
        other = Tenant.objects.create(enabled=True)
        denied = self.read(project_id=sibling.pk)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(self.read(tenant_id=other.pk).data, denied.data)
        self.grant(False)
        self.assertEqual(self.read().status_code, 403)
        self.grant(True)
        self.directory(False)
        self.assertEqual(self.read().status_code, 403)
        self.directory(True)
        self.mail_read(False)
        self.assertEqual(self.read().status_code, 403)

    def test_configuration_view_rechecks_grant_even_without_a_policy_generation_change(self):
        original = configuration.read_schema

        def withdraw(**scope):
            schema = original(**scope)
            ProjectAccess.objects.filter(pk=self.access.pk).update(sales_read=False)
            return schema

        with patch.object(configuration, "read_schema", side_effect=withdraw):
            self.assertEqual(self.read().status_code, 403)

    def test_configuration_view_discards_result_if_access_was_revoked_and_reissued(self):
        original = configuration.read_schema

        def reissue(**scope):
            schema = original(**scope)
            self.grant(False)
            self.grant(True)
            return schema

        with patch.object(configuration, "read_schema", side_effect=reissue):
            self.assertEqual(self.read().status_code, 403)

    def test_configuration_view_rechecks_jwt_before_publishing(self):
        original = configuration.read_schema

        def revoke(**scope):
            schema = original(**scope)
            get_user_model().objects.filter(pk=self.user.pk).update(tokens_valid_after=timezone.now() + timedelta(seconds=1))
            return schema

        with patch.object(configuration, "read_schema", side_effect=revoke):
            self.assertEqual(self.read().status_code, 401)

    def test_configuration_view_rejects_invalid_market_lists_before_string_coercion(self):
        source = LeadSource.objects.filter(pk=self.source.pk)
        edge = ["🌍" * 120] + ["Island"] * 127
        source.update(excluded_markets=edge)
        self.assertEqual(self.read().data["schema"]["sources"][0]["excludedMarkets"], edge)
        for markets in (edge + ["Another"], ["🌍" * 121], ["x" * 121], ["A\nB"], [" "], [{"hidden": 1}], "hidden"):
            with self.subTest(kind=type(markets).__name__, size=len(markets)):
                source.update(excluded_markets=markets)
                response = self.read()
                self.assertEqual(response.status_code, 503)
                self.assertNotIn(b"hidden", response.content)

    def test_configuration_view_never_returns_nested_values_or_an_oversized_response(self):
        with patch.object(configuration, "MAX_RESPONSE_BYTES", 256):
            self.assertEqual(self.read().status_code, 503)
        self.change(self.pipeline, {"order": [["offer"], [{"leak": "hidden"}]]})
        response = self.read()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b"hidden", response.content)
