"""The actor's current directory actions: server-derived, scoped, neutral when absent."""
from unittest import SkipTest

from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework_simplejwt.tokens import AccessToken

if not apps.is_installed("cmdop_crm.crm.apps.contacts"):
    raise SkipTest("Native directory requires its registered PostgreSQL profile.")

from cmdop_crm.access.directory import set_directory_access
from cmdop_crm.access.models import Membership, Project
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.services import DirectoryAccess, get_directory_access

from .test_directory import DirectoryFixture


class DirectoryAccessTests(DirectoryFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.token = str(AccessToken.for_user(self.user))

    def set(self, project=None, **grants):
        flags = {"read": True, "create": False, "identity_change": False, "relation_change": False} | grants
        set_directory_access(tenant_id=self.tenant.pk, project_id=(project or self.project).pk,
                             user_id=self.user.pk, **flags)

    def get(self, project=None, tenant=None, token=None, query=""):
        url = (f"/apix/crm/tenants/{(tenant or self.tenant).pk}/projects/{(project or self.project).pk}"
               f"/directory-access/{query}")
        bearer = self.token if token is None else token
        headers = {"HTTP_AUTHORIZATION": f"Bearer {bearer}"} if bearer else {}
        response = self.client.get(url, HTTP_HOST="localhost", **headers)
        self.assertEqual(set(response["Cache-Control"].split(", ")), {"private", "no-store"})
        return response

    def test_each_grant_is_reported_separately_and_reflects_the_current_row(self):
        cases = [
            ({}, DirectoryAccess(True, False, False, False)),
            ({"create": True}, DirectoryAccess(True, True, False, False)),
            ({"identity_change": True}, DirectoryAccess(True, False, True, False)),
            ({"relation_change": True}, DirectoryAccess(True, False, False, True)),
            ({"create": True, "identity_change": True, "relation_change": True}, DirectoryAccess(True, True, True, True)),
        ]
        for grants, expected in cases:
            with self.subTest(grants=grants):
                self.set(**grants)
                self.assertEqual(get_directory_access(**self.scope), expected)
                response = self.get()
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {"read": expected.read, "create": expected.create,
                                                   "identityChange": expected.identity_change,
                                                   "relationChange": expected.relation_change})

    def test_no_read_sibling_foreign_disabled_and_inactive_share_the_neutral_denial(self):
        foreign = Project.objects.create(tenant=self.foreign_tenant, enabled=True)
        self.assertEqual(self.get(project=self.sibling).status_code, 403)
        self.assertEqual(self.get(project=foreign, tenant=self.foreign_tenant).status_code, 403)
        self.set(read=False)
        self.assertEqual(self.get().json(), {"detail": "Directory unavailable."})
        with self.assertRaises(AccessUnavailable):
            get_directory_access(**self.scope)
        self.set()
        Project.objects.filter(pk=self.project.pk).update(enabled=False)
        self.assertEqual(self.get().status_code, 403)
        Project.objects.filter(pk=self.project.pk).update(enabled=True)
        Membership.objects.filter(pk=self.member.pk).update(enabled=False)
        self.assertEqual(self.get().status_code, 403)
        Membership.objects.filter(pk=self.member.pk).update(enabled=True)
        self.assertEqual(self.get().status_code, 200)
        get_user_model().objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertEqual(self.get().status_code, 401)

    def test_inputs_are_closed(self):
        self.assertEqual(self.get(query="?format=json").status_code, 400)
        self.assertEqual(self.get(token="").status_code, 401)
        self.assertEqual(self.client.post(
            f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/directory-access/",
            HTTP_HOST="localhost", HTTP_AUTHORIZATION=f"Bearer {self.token}").status_code, 405)
