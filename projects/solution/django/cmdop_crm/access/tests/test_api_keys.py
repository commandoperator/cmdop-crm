"""API keys with a kind, stored as a hash, issued by a trusted command."""
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from cmdop_crm.access.api_keys import authenticate, issue_api_key, log_call, require, revoke_api_key
from cmdop_crm.access.models import ApiCall, ApiKey, Membership, Project, ProjectAccess
from cmdop_crm.access.services import AccessUnavailable, provision_organization


class ApiKeyTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(email="owner@example.invalid", password=None)
        self.tenant, _ = provision_organization(name="Realty", owner_user_id=self.owner.pk, projects=["Sales"])
        self.project = Project.objects.get(tenant_id=self.tenant)

    def issue(self, kind, label="Claude on the Mac"):
        return issue_api_key(tenant_id=self.tenant, project_id=self.project.pk, user_id=self.owner.pk, kind=kind,
                             label=label)

    def test_the_kind_caps_the_owners_grants(self):
        expected = {"read": {"sales_read"}, "write": {"sales_read", "sales_change"},
                    "admin": {"sales_read", "sales_change", "sales_final", "sales_private"}}
        for kind, grants in expected.items():
            _, token = self.issue(kind)
            principal = authenticate(token)
            self.assertEqual((set(principal.grants), principal.user_id, principal.project_id),
                             (grants, self.owner.pk, self.project.pk))
        read = authenticate(self.issue("read")[1])
        require(read, "sales_read")
        for grant in ("sales_change", "sales_final", "sales_private"):
            with self.assertRaises(AccessUnavailable):
                require(read, grant)

    def test_a_key_never_gives_more_than_its_person_has(self):
        _, token = self.issue("admin")
        ProjectAccess.objects.update(sales_final=False, sales_private=False)
        self.assertEqual(set(authenticate(token).grants), {"sales_read", "sales_change"})
        ProjectAccess.objects.update(sales_read=False, sales_change=False)
        with self.assertRaises(AccessUnavailable):
            authenticate(token)

    def test_only_the_hash_is_kept_and_a_wrong_or_revoked_key_is_refused(self):
        key_id, token = self.issue("read")
        row = ApiKey.objects.get(pk=key_id)
        self.assertNotIn(token.rsplit("_", 1)[1], (row.digest, row.prefix, row.label))
        self.assertEqual(len(row.digest), 64)
        for bad in ("", "crm_", token[:-1] + ("A" if token[-1] != "A" else "B"), "x" + token, None):
            with self.assertRaises(AccessUnavailable):
                authenticate(bad)
        authenticate(token)
        self.assertIsNotNone(ApiKey.objects.get(pk=key_id).last_used_at)
        revoke_api_key(key_id=key_id)
        revoke_api_key(key_id=key_id)
        with self.assertRaises(AccessUnavailable):
            authenticate(token)

    def test_a_disabled_person_or_project_stops_the_key(self):
        _, token = self.issue("write")
        Membership.objects.update(enabled=False)
        with self.assertRaises(AccessUnavailable):
            authenticate(token)
        Membership.objects.update(enabled=True)
        Project.objects.update(enabled=False)
        with self.assertRaises(AccessUnavailable):
            authenticate(token)

    def test_a_stranger_gets_no_key_and_bad_input_is_refused(self):
        stranger = get_user_model().objects.create_user(email="stranger@example.invalid", password=None)
        with self.assertRaises(AccessUnavailable):
            issue_api_key(tenant_id=self.tenant, project_id=self.project.pk, user_id=stranger.pk, kind="read",
                          label="x")
        with self.assertRaises(ValueError):
            self.issue("owner")
        with self.assertRaises(ValueError):
            self.issue("read", label="  ")

    def test_each_call_is_logged_by_action_and_outcome(self):
        principal = authenticate(self.issue("read")[1])
        log_call(principal, "deals.list", "ok")
        log_call(principal, "deal.move", "refused")
        self.assertEqual(list(ApiCall.objects.order_by("id").values_list("action", "outcome")),
                         [("deals.list", "ok"), ("deal.move", "refused")])
        with self.assertRaises(ValueError):
            log_call(principal, "deals.list", "maybe")

    def test_the_command_prints_the_key_once_and_lists_no_secret(self):
        out = StringIO()
        call_command("api_keys", "issue", "--tenant", str(self.tenant), "--project", str(self.project.pk),
                     "--email", "OWNER@example.invalid", "--kind", "read", "--label", "Codex", stdout=out)
        token = out.getvalue().split(": ", 1)[1].split()[0]
        self.assertEqual(authenticate(token).kind, "read")
        listing = StringIO()
        call_command("api_keys", "list", "--project", str(self.project.pk), stdout=listing)
        self.assertIn('"Codex"', listing.getvalue())
        self.assertNotIn(token, listing.getvalue())
        key_id = ApiKey.objects.get().pk
        call_command("api_keys", "revoke", "--key", str(key_id), stdout=StringIO())
        with self.assertRaises(AccessUnavailable):
            authenticate(token)
