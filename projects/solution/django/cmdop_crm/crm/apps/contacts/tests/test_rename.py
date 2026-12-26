"""Shared-identity rename: explicit grant, exact version, idempotent receipt and audit."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest import SkipTest
from unittest.mock import patch
from uuid import uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

if not apps.is_installed("cmdop_crm.crm.apps.contacts"):
    raise SkipTest("Native directory requires its registered PostgreSQL profile.")

from cmdop_crm.access.directory import set_directory_access
from cmdop_crm.access.models import Membership, ProjectAccess, Tenant
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts import api
from cmdop_crm.crm.apps.contacts.models import (
    Company,
    CompanyProject,
    Contact,
    ContactProject,
    DirectoryIdentityRevision,
)
from cmdop_crm.crm.apps.contacts.services import (
    CommandConflict,
    VersionConflict,
    create_record,
    get_record,
    rename_record,
)

from . import test_races
from .test_directory import DirectoryFixture


class RenameFixture(DirectoryFixture):
    def setUp(self):
        super().setUp()
        self.editor(self.project)

    def editor(self, project, user=None, identity_change=True):
        return set_directory_access(tenant_id=project.tenant_id, project_id=project.pk,
                                    user_id=(user or self.user).pk, read=True, create=True,
                                    identity_change=identity_change)

    def rename(self, record_id, name, version=1, key=None, kind="contact", **scope_changes):
        return rename_record(**(self.scope | scope_changes), kind=kind, record_id=record_id, name=name,
                             expected_version=version, command_id=key or uuid4())


class RenameServiceTests(RenameFixture, TestCase):
    def test_rename_bumps_shared_version_and_writes_one_audit_row(self):
        for kind, model in (("contact", Contact), ("company", Company)):
            with self.subTest(kind=kind):
                card = self.create(kind, "Old name")
                renamed = self.rename(card.id, " New name ", kind=kind)
                self.assertEqual((renamed.name, renamed.version, renamed.project_version), ("New name", 2, 1))
                self.assertEqual(get_record(**self.scope, kind=kind, record_id=card.id), renamed)
                row = DirectoryIdentityRevision.objects.get(**{kind: model.objects.get(pk=card.id)})
                self.assertEqual((row.kind, row.from_version, row.to_version, row.previous_name, row.name,
                                  row.actor_id, row.project_id),
                                 (kind, 1, 2, "Old name", "New name", self.user.pk, self.project.pk))

    def test_shared_identity_change_is_visible_in_other_bound_project_without_touching_its_context(self):
        card = self.create(name="Shared person")
        contact = Contact.objects.get(pk=card.id)
        sibling_binding = ContactProject.objects.create(tenant=self.tenant, project=self.sibling, contact=contact)
        self.rename(card.id, "Shared person renamed")
        sibling_binding.refresh_from_db()
        self.assertEqual(sibling_binding.version, 1)
        self.grant(self.sibling, read=True, create=False)
        seen = get_record(**(self.scope | {"project_id": self.sibling.pk}), kind="contact", record_id=card.id)
        self.assertEqual((seen.name, seen.version, seen.project_version), ("Shared person renamed", 2, 1))
        self.assertEqual(ContactProject.objects.filter(contact=contact).count(), 2)

    def test_same_command_replays_and_changed_payload_conflicts(self):
        card = self.create(name="Replay me")
        key = uuid4()
        first = self.rename(card.id, "Replayed", key=key)
        self.assertEqual(self.rename(card.id, "Replayed", key=key), first)
        for name, version in (("Other", 1), ("Replayed", 2)):
            with self.assertRaises(CommandConflict):
                self.rename(card.id, name, version=version, key=key)
        self.assertEqual(DirectoryIdentityRevision.objects.count(), 1)

    def test_stale_version_conflicts_after_access_and_first_change_survives(self):
        card = self.create(name="Base")
        self.rename(card.id, "First editor")
        with self.assertRaises(VersionConflict):
            self.rename(card.id, "Second editor", version=1)
        self.assertEqual(Contact.objects.get(pk=card.id).name, "First editor")
        self.editor(self.project, identity_change=False)
        with self.assertRaises(AccessUnavailable):
            self.rename(card.id, "Second editor", version=1)
        self.assertEqual(DirectoryIdentityRevision.objects.count(), 1)

    def test_read_and_create_grants_do_not_imply_identity_authority(self):
        card = self.create(name="Read only")
        self.grant(self.project, read=True, create=True)
        self.assertFalse(ProjectAccess.objects.get(project=self.project).directory_identity_change)
        with self.assertRaises(AccessUnavailable):
            self.rename(card.id, "Changed")
        with self.assertRaises(ValueError):
            set_directory_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk,
                                 read=False, create=False, identity_change=True)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProjectAccess.objects.filter(project=self.project).update(directory_read=False, directory_create=False,
                                                                      directory_identity_change=True)
        self.assertEqual(Contact.objects.get(pk=card.id).name, "Read only")

    def test_unbound_foreign_disabled_and_missing_records_are_neutrally_unavailable(self):
        bound = self.create(name="Bound")
        self.editor(self.sibling)
        unbound = self.create(name="Elsewhere", project_id=self.sibling.pk)
        foreign_user = get_user_model().objects.create_user(email="foreign@example.invalid", password=None)
        Membership.objects.create(tenant=self.foreign_tenant, user=foreign_user, enabled=True)
        self.editor(self.foreign_project, user=foreign_user)
        foreign = create_record(actor_id=foreign_user.pk, tenant_id=self.foreign_tenant.pk,
                                project_id=self.foreign_project.pk, kind="contact", name="Foreign",
                                command_id=uuid4())
        for record_id in (unbound.id, foreign.id, uuid4()):
            with self.subTest(record=record_id), self.assertRaises(AccessUnavailable):
                self.rename(record_id, "Probe")
        with self.assertRaises(AccessUnavailable):
            self.rename(bound.id, "Probe", kind="company")
        ContactProject.objects.filter(project=self.project).update(enabled=False)
        with self.assertRaises(AccessUnavailable):
            self.rename(bound.id, "Probe")
        self.assertEqual(DirectoryIdentityRevision.objects.count(), 0)
        self.assertEqual(set(Contact.objects.values_list("name", flat=True)), {"Bound", "Elsewhere", "Foreign"})

    def test_invalid_input_is_rejected_without_writes(self):
        card = self.create(name="Valid")
        for kwargs in ({"name": " "}, {"name": "x" * 256}, {"name": "a\x00b"}, {"name": "Valid"},
                       {"name": "Other", "version": 0}, {"name": "Other", "version": True},
                       {"name": "Other", "version": "1"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.rename(card.id, **kwargs)
        with self.assertRaises(ValueError):
            self.rename(card.id, "Other", kind="unknown")
        self.assertEqual((Contact.objects.get(pk=card.id).version, DirectoryIdentityRevision.objects.count()), (1, 0))

    def test_database_rejects_unbound_or_non_incremental_revision_rows(self):
        card = self.create(name="Guarded")
        contact = Contact.objects.get(pk=card.id)
        base = {"actor": self.user, "kind": "contact", "command_id": uuid4(), "payload_digest": "0" * 64,
                "contact": contact, "previous_name": "Guarded", "name": "Next"}
        bad_rows = (
            dict(base, project=self.sibling, from_version=1, to_version=2),
            dict(base, project=self.project, from_version=1, to_version=3),
            dict(base, project=self.project, from_version=1, to_version=2, name="Guarded"),
            dict(base, project=self.project, from_version=1, to_version=2, kind="company"),
        )
        for row in bad_rows:
            with self.subTest(row=row), self.assertRaises(IntegrityError), transaction.atomic():
                DirectoryIdentityRevision.objects.create(**row)


class RenameHTTPTests(RenameFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.token = str(AccessToken.for_user(self.user))

    def put(self, record_id, body, *, kind="contact", token=None, query=""):
        url = (f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/directory/{kind}/"
               f"{record_id}/{query}")
        bearer = self.token if token is None else token
        headers = {"HTTP_AUTHORIZATION": f"Bearer {bearer}"} if bearer else {}
        response = self.client.put(url, data=json.dumps(body), content_type="application/json",
                                     HTTP_HOST="localhost", **headers)
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertEqual(set(response["Cache-Control"].split(", ")), {"private", "no-store"})
        self.assertIn("Authorization", response.get("Vary", "").split(", "))
        return response

    def body(self, name="Renamed", version=1, key=None):
        return {"commandId": str(key or uuid4()), "expectedVersion": version, "name": name}

    def test_put_renames_replays_and_reports_conflicts(self):
        card = self.create(kind="company", name="Harbor Group")
        payload = self.body("Harbor Holdings")
        first = self.put(card.id, payload, kind="company")
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(first.json(), {"id": str(card.id), "kind": "company", "name": "Harbor Holdings",
                                        "version": 2, "projectVersion": 1})
        self.assertEqual(self.put(card.id, payload, kind="company").json(), first.json())
        changed = self.put(card.id, {**payload, "name": "Other"}, kind="company")
        self.assertEqual((changed.status_code, changed.json()),
                         (409, {"detail": "Command already used with different input."}))
        stale = self.put(card.id, self.body("Late edit"), kind="company")
        self.assertEqual((stale.status_code, stale.json()), (409, {"detail": "Record changed; reload before editing."}))
        self.assertEqual((CompanyProject.objects.get().version, DirectoryIdentityRevision.objects.count()), (1, 1))

    def test_put_without_identity_grant_or_for_foreign_record_is_neutral_403(self):
        card = self.create(name="Protected")
        unknown = self.put(uuid4(), self.body())
        self.editor(self.project, identity_change=False)
        missing_grant = self.put(card.id, self.body())
        for response in (unknown, missing_grant):
            self.assertEqual((response.status_code, response.json()), (403, {"detail": "Directory unavailable."}))
        self.assertEqual(Contact.objects.get(pk=card.id).name, "Protected")

    def test_put_inputs_are_closed_and_validated(self):
        card = self.create(name="Closed")
        for body in ({}, {"commandId": str(uuid4()), "name": "X"},
                     self.body() | {"expectedVersion": "1"}, self.body() | {"expectedVersion": True},
                     self.body() | {"expectedVersion": 0}, self.body(name=" "), self.body(name="Closed"),
                     self.body() | {"projectVersion": 1}, self.body() | {"actorId": str(self.user.pk)}):
            with self.subTest(body=body):
                self.assertEqual(self.put(card.id, body).status_code, 400)
        self.assertEqual(self.put(card.id, self.body(), query="?format=json").status_code, 400)
        self.assertEqual(self.put(card.id, self.body(), kind="unknown").status_code, 400)
        self.assertEqual(self.put(card.id, self.body(), token="").status_code, 401)
        self.assertEqual(self.client.patch(
            f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/directory/contact/{card.id}/",
            data=json.dumps(self.body()), content_type="application/json", HTTP_HOST="localhost",
            HTTP_AUTHORIZATION=f"Bearer {self.token}").status_code, 405)
        self.assertEqual(DirectoryIdentityRevision.objects.count(), 0)

    def test_put_rolls_back_when_session_is_revoked_before_commit(self):
        card = self.create(name="Before revoke")
        rename = api.rename_record
        def revoke_before_commit(**scope):
            result = rename(**scope)
            get_user_model().objects.filter(pk=self.user.pk).update(
                tokens_valid_after=timezone.now() + timedelta(seconds=1))
            return result
        with patch.object(api, "rename_record", side_effect=revoke_before_commit):
            response = self.put(card.id, self.body("After revoke"))
        self.assertEqual(response.status_code, 401)
        self.assertEqual((Contact.objects.get(pk=card.id).name, Contact.objects.get(pk=card.id).version,
                          DirectoryIdentityRevision.objects.count()), ("Before revoke", 1, 0))


class RenameRaceTests(RenameFixture, test_races.DirectoryRaceTests):
    # Reuse the committed-session helpers, not the create-specific race cases.
    test_two_committed_callers_recover_one_identity_and_receipt = None
    test_directory_grant_withdrawal_wins_against_inflight_create = None
    test_account_deactivation_commits_while_replay_waits_on_account_row = None

    def test_two_editors_on_one_version_yield_one_change_and_one_conflict(self):
        card = self.create(name="Contended")
        outcomes = []
        with ThreadPoolExecutor(max_workers=2) as pool:
            with transaction.atomic():
                Tenant.objects.select_for_update().get(pk=self.tenant.pk)
                first = self.launch(pool, lambda: self.rename(card.id, "Editor A"))
                second = self.launch(pool, lambda: self.rename(card.id, "Editor B"))
                self.wait_until_blocked(first, second)
            for running in (first, second):
                try:
                    outcomes.append(running.future.result(timeout=15).name)
                except VersionConflict:
                    outcomes.append("conflict")
        self.assertEqual(outcomes.count("conflict"), 1)
        winner = next(name for name in outcomes if name != "conflict")
        self.assertEqual((Contact.objects.get(pk=card.id).name, Contact.objects.get(pk=card.id).version), (winner, 2))
        self.assertEqual(DirectoryIdentityRevision.objects.count(), 1)

    def test_identity_grant_withdrawal_wins_against_inflight_rename(self):
        card = self.create(name="Withdraw")
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                Tenant.objects.select_for_update().get(pk=self.tenant.pk)
                pending = self.launch(pool, lambda: self.rename(card.id, "Too late"))
                self.wait_until_blocked(pending)
                self.editor(self.project, identity_change=False)
            with self.assertRaises(AccessUnavailable):
                pending.future.result(timeout=15)
        self.assertEqual((Contact.objects.get(pk=card.id).name, DirectoryIdentityRevision.objects.count()),
                         ("Withdraw", 0))
