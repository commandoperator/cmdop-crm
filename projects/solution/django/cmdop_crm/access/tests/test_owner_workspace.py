"""A named owner gets exactly one enabled workspace with a fully granted project, once."""
from unittest import SkipTest

from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import TestCase

if not apps.is_installed("cmdop_crm.access"):
    raise SkipTest("Owner workspaces need the registered access host.")

from cmdop_crm.access.models import Membership, Project, ProjectAccess, Tenant
from cmdop_crm.access.services import OWNER_GRANTS, provision_owner_workspace


class OwnerWorkspaceTests(TestCase):
    def test_creates_one_enabled_workspace_and_is_idempotent(self):
        user = get_user_model().objects.create_user(email="owner@example.invalid", password=None)
        self.assertTrue(provision_owner_workspace(user_id=user.pk))
        self.assertFalse(provision_owner_workspace(user_id=user.pk))
        member = Membership.objects.get(user=user)
        self.assertTrue(member.enabled and member.tenant.enabled)
        project = Project.objects.get(tenant=member.tenant)
        self.assertTrue(project.enabled)
        access = ProjectAccess.objects.get(membership=member, project=project)
        self.assertTrue(all(getattr(access, name) for name in OWNER_GRANTS))
        self.assertEqual(Tenant.objects.count(), 1)

    def test_existing_member_gets_nothing_new(self):
        user = get_user_model().objects.create_user(email="member@example.invalid", password=None)
        Membership.objects.create(tenant=Tenant.objects.create(enabled=True), user=user, enabled=False)
        self.assertFalse(provision_owner_workspace(user_id=user.pk))
        self.assertEqual(Tenant.objects.count(), 1)
