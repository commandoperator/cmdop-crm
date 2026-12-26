"""Real bearer-token HTTP contract for the native Contact/Company directory."""
import json
from datetime import timedelta
from unittest import SkipTest
from unittest.mock import patch
from uuid import uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

if not apps.is_installed("cmdop_crm.crm.apps.contacts"):
    raise SkipTest("Native directory HTTP requires its registered PostgreSQL profile.")

from cmdop_crm.access.models import Membership, Project
from cmdop_crm.crm.apps.contacts import api
from cmdop_crm.crm.apps.contacts.models import (
    Company,
    CompanyProject,
    Contact,
    ContactProject,
    DirectoryCreation,
)
from cmdop_crm.crm.apps.contacts.services import create_record

from .test_directory import DirectoryFixture


class DirectoryHTTPTests(DirectoryFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.token = str(AccessToken.for_user(self.user))

    def url(self, kind="contact", *, project=None, tenant=None, record=None):
        root = f"/apix/crm/tenants/{(tenant or self.tenant).pk}/projects/{(project or self.project).pk}/directory/{kind}/"
        record_id = getattr(record, "pk", getattr(record, "id", record))
        return root if record is None else root + f"{record_id}/"

    def request(self, *, url=None, token=None, method="get", body=None, query=""):
        bearer = self.token if token is None else token
        headers = {"HTTP_AUTHORIZATION": f"Bearer {bearer}"} if bearer else {}
        target = (url or self.url()) + query
        with CaptureQueriesContext(connection) as captured:
            if method == "post":
                response = self.client.post(target, data=json.dumps(body or {}), content_type="application/json",
                                             HTTP_HOST="localhost", **headers)
            else:
                response = getattr(self.client, method)(target, HTTP_HOST="localhost", **headers)
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertEqual(set(response["Cache-Control"].split(", ")), {"private", "no-store"})
        self.assertIn("Authorization", response.get("Vary", "").split(", "))
        return response, captured

    def test_list_detail_and_keyset_cursor_are_project_scoped(self):
        cards = [self.create(name=f"Harbor {name}") for name in ("North", "East", "West")]
        self.create(name="Other place")
        first, _ = self.request(query="?search=harbor&limit=2")
        self.assertEqual(first.status_code, 200, first.content)
        body = first.json()
        self.assertEqual([r["id"] for r in body["records"]], [str(x.id) for x in sorted(cards, key=lambda x: x.name)[:2]])
        self.assertEqual(body["nextCursor"], body["records"][-1]["id"])
        second, _ = self.request(query=f"?search=harbor&limit=2&after={body['nextCursor']}")
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual([r["id"] for r in second.json()["records"]], [str(x.id) for x in sorted(cards, key=lambda x: x.name)[2:]])
        missing, _ = self.request(query="?after=00000000-0000-4000-8000-000000000000")
        self.assertEqual(missing.status_code, 400)
        detail, _ = self.request(url=self.url(record=cards[0]))
        self.assertEqual(detail.status_code, 200, detail.content)
        self.assertEqual(detail.json(), {"id": str(cards[0].id), "kind": "contact", "name": cards[0].name,
                                         "version": 1, "projectVersion": 1})

    def test_company_family_uses_the_same_scoped_contract(self):
        card = self.create(kind="company", name="South Coast Group")
        response, _ = self.request(url=self.url("company"))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["records"][0]["id"], str(card.id))
        detail, _ = self.request(url=self.url("company", record=Company.objects.get(pk=card.id)))
        self.assertEqual(detail.json()["kind"], "company")

    def test_anonymous_invalid_expired_and_revoked_jwt_are_unauthorized(self):
        expired = AccessToken.for_user(self.user)
        expired["exp"] = 1
        for token in ("", "invalid", str(expired)):
            response, _ = self.request(token=token)
            self.assertEqual(response.status_code, 401)
            self.assertNotIn("records", response.json())
        get_user_model().objects.filter(pk=self.user.pk).update(tokens_valid_after=timezone.now() + timedelta(seconds=1))
        self.assertEqual(self.request()[0].status_code, 401)

    def test_read_rechecks_session_after_scoped_snapshot(self):
        read = api.list_records
        def revoke_after_read(**scope):
            result = read(**scope)
            get_user_model().objects.filter(pk=self.user.pk).update(
                tokens_valid_after=timezone.now() + timedelta(seconds=1))
            return result
        with patch.object(api, "list_records", side_effect=revoke_after_read):
            response, _ = self.request()
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("records", response.json())

    def test_create_is_idempotent_and_rejects_key_reuse_with_changed_payload(self):
        command = uuid4()
        payload = {"commandId": str(command), "name": "North Shore Realty"}
        first, _ = self.request(url=self.url("company"), method="post", body=payload)
        second, _ = self.request(url=self.url("company"), method="post", body=payload)
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(first.json(), second.json())
        conflict, _ = self.request(url=self.url("company"), method="post", body={**payload, "name": "Different company"})
        self.assertEqual(conflict.status_code, 409, conflict.content)
        self.assertEqual((Company.objects.count(), CompanyProject.objects.count(), DirectoryCreation.objects.count()), (1, 1, 1))

    def test_create_uses_server_actor_and_withdrawn_or_create_only_grant_denies(self):
        other = get_user_model().objects.create_user(email="other@example.invalid", password=None)
        Membership.objects.create(tenant=self.tenant, user=other, enabled=True)
        token = str(AccessToken.for_user(other))
        denied, _ = self.request(token=token, method="post", body={"commandId": str(uuid4()), "name": "No grant"})
        self.assertEqual(denied.status_code, 403)
        self.grant(self.project, read=True, create=False)
        denied, _ = self.request(method="post", body={"commandId": str(uuid4()), "name": "Read only"})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual((Contact.objects.count(), DirectoryCreation.objects.count()), (0, 0))

    def test_create_rolls_back_when_native_session_is_revoked_before_commit(self):
        create = api.create_record
        def revoke_before_commit(**scope):
            card = create(**scope)
            get_user_model().objects.filter(pk=self.user.pk).update(
                tokens_valid_after=timezone.now() + timedelta(seconds=1))
            return card
        with patch.object(api, "create_record", side_effect=revoke_before_commit):
            response, _ = self.request(method="post", body={"commandId": str(uuid4()), "name": "Must roll back"})
        self.assertEqual(response.status_code, 401)
        self.assertEqual((Contact.objects.count(), ContactProject.objects.count(), DirectoryCreation.objects.count()), (0, 0, 0))

    def test_foreign_sibling_missing_and_disabled_scope_share_neutral_denial(self):
        foreign = Project.objects.create(tenant=self.foreign_tenant, enabled=True)
        other_user = get_user_model().objects.create_user(email="foreign@example.invalid", password=None)
        Membership.objects.create(tenant=self.foreign_tenant, user=other_user, enabled=True)
        from cmdop_crm.access.directory import set_directory_access
        set_directory_access(tenant_id=self.foreign_tenant.pk, project_id=foreign.pk,
                             user_id=other_user.pk, read=True, create=True)
        other_tenant_record = create_record(actor_id=other_user.pk, tenant_id=self.foreign_tenant.pk,
                                            project_id=foreign.pk, kind="contact", name="Foreign",
                                            command_id=uuid4())
        unknown, _ = self.request(url=self.url(record=uuid4()))
        self.assertEqual(unknown.status_code, 403)
        responses = [unknown,
            self.request(url=self.url(project=self.sibling, record=uuid4()))[0],
            self.request(url=self.url(tenant=self.foreign_tenant, project=foreign, record=other_tenant_record.id))[0],
        ]
        self.grant(self.project, read=False, create=False)
        responses.append(self.request()[0])
        for response in responses:
            self.assertEqual((response.status_code, response.json()), (403, {"detail": "Directory unavailable."}))

    def test_query_and_body_inputs_are_closed_and_validated(self):
        for query in ("?user_id=1", "?format=json", "?search=a&search=b", "?limit=0", "?after=bad"):
            with self.subTest(query=query):
                self.assertEqual(self.request(query=query)[0].status_code, 400)
        for payload in ({}, {"commandId": "bad", "name": "X"},
                        {"commandId": str(uuid4()), "name": " "},
                        {"commandId": str(uuid4()), "name": "X", "actorId": str(self.user.pk)}):
            with self.subTest(payload=payload):
                self.assertEqual(self.request(method="post", body=payload)[0].status_code, 400)
        self.assertEqual(self.request(url=self.url("unknown"))[0].status_code, 400)
        self.assertEqual(self.request(method="delete")[0].status_code, 405)
