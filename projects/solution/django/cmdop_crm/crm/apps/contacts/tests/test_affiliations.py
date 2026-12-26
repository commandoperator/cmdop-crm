"""Contact-Company affiliation: explicit grant, scoped edge, exact version, receipt and audit."""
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
    Affiliation,
    Company,
    CompanyProject,
    Contact,
    ContactProject,
    DirectoryRelationChange,
)
from cmdop_crm.crm.apps.contacts.services import (
    CommandConflict,
    VersionConflict,
    create_record,
    list_affiliations,
    set_affiliation,
)

from . import test_races
from .test_directory import DirectoryFixture


class AffiliationFixture(DirectoryFixture):
    def setUp(self):
        super().setUp()
        self.linker(self.project)
        self.person = self.create("contact", "Robin Vale")
        self.firm = self.create("company", "Northwind")

    def linker(self, project, user=None, relation_change=True):
        return set_directory_access(tenant_id=project.tenant_id, project_id=project.pk,
                                    user_id=(user or self.user).pk, read=True, create=True,
                                    relation_change=relation_change)

    def link(self, active=True, version=0, key=None, contact=None, company=None, **scope_changes):
        return set_affiliation(**(self.scope | scope_changes),
                               contact_id=contact or self.person.id, company_id=company or self.firm.id,
                               active=active, expected_version=version, command_id=key or uuid4())

    def related(self, kind="contact", record=None, **kwargs):
        record_id = record or (self.person.id if kind == "contact" else self.firm.id)
        return list_affiliations(**self.scope, kind=kind, record_id=record_id, **kwargs)


class AffiliationServiceTests(AffiliationFixture, TestCase):
    def test_a_pair_taken_apart_reads_as_not_linked_and_is_linked_again(self):
        self.link()
        self.assertEqual(self.link(active=False, version=1).relation_version, 2)
        with self.assertRaises(VersionConflict):
            self.link(active=False, version=0)
        again = self.link(version=0)
        self.assertEqual((again.active, again.relation_version), (True, 3))
        with self.assertRaises(VersionConflict):
            self.link(version=0)

    def test_add_then_remove_versions_the_edge_and_audits_each_step(self):
        added = self.link()
        self.assertEqual((added.active, added.relation_version), (True, 1))
        [company] = self.related("contact")
        self.assertEqual((company.id, company.kind, company.name, company.relation_version),
                         (self.firm.id, "company", "Northwind", 1))
        [person] = self.related("company")
        self.assertEqual((person.id, person.kind), (self.person.id, "contact"))
        removed = self.link(active=False, version=1)
        self.assertEqual((removed.active, removed.relation_version), (False, 2))
        self.assertEqual((self.related("contact"), self.related("company")), ([], []))
        readded = self.link(version=2)
        self.assertEqual(readded.relation_version, 3)
        self.assertEqual(Affiliation.objects.count(), 1)
        steps = list(DirectoryRelationChange.objects.order_by("id").values_list(
            "action", "from_version", "to_version", "actor_id", "project_id"))
        self.assertEqual(steps, [("add", 0, 1, self.user.pk, self.project.pk),
                                 ("remove", 1, 2, self.user.pk, self.project.pk),
                                 ("add", 2, 3, self.user.pk, self.project.pk)])

    def test_a_person_may_belong_to_several_companies(self):
        second = self.create("company", "Southwind")
        self.link()
        self.link(company=second.id)
        self.assertEqual({c.id for c in self.related("contact")}, {self.firm.id, second.id})
        self.assertEqual([c.id for c in self.related("contact", limit=1)], [min(self.firm.id, second.id)])
        after = self.related("contact", after_id=min(self.firm.id, second.id))
        self.assertEqual([c.id for c in after], [max(self.firm.id, second.id)])

    def test_same_command_replays_and_changed_payload_conflicts(self):
        key = uuid4()
        first = self.link(key=key)
        self.assertEqual(self.link(key=key), first)
        other = self.create("company", "Other")
        for kwargs in ({"active": False}, {"version": 1}, {"company": other.id}):
            with self.subTest(kwargs=kwargs), self.assertRaises(CommandConflict):
                self.link(key=key, **kwargs)
        self.assertEqual(DirectoryRelationChange.objects.count(), 1)

    def test_stale_or_redundant_change_is_rejected_after_access(self):
        self.link()
        with self.assertRaises(VersionConflict):
            self.link(active=False, version=0)
        with self.assertRaises(ValueError):
            self.link(version=1)
        self.linker(self.project, relation_change=False)
        with self.assertRaises(AccessUnavailable):
            self.link(active=False, version=0)
        self.assertEqual(DirectoryRelationChange.objects.count(), 1)

    def test_read_create_and_identity_grants_do_not_imply_relation_authority(self):
        set_directory_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk,
                             read=True, create=True, identity_change=True)
        self.assertFalse(ProjectAccess.objects.get(project=self.project).directory_relation_change)
        with self.assertRaises(AccessUnavailable):
            self.link()
        with self.assertRaises(ValueError):
            set_directory_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk,
                                 read=False, create=False, relation_change=True)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProjectAccess.objects.filter(project=self.project).update(
                directory_read=False, directory_create=False, directory_relation_change=True)
        self.assertEqual(Affiliation.objects.count(), 0)

    def test_records_outside_the_project_or_tenant_are_neutrally_unavailable(self):
        self.linker(self.sibling)
        elsewhere = self.create("company", "Elsewhere", project_id=self.sibling.pk)
        foreign_user = get_user_model().objects.create_user(email="foreign@example.invalid", password=None)
        Membership.objects.create(tenant=self.foreign_tenant, user=foreign_user, enabled=True)
        self.linker(self.foreign_project, user=foreign_user)
        foreign = create_record(actor_id=foreign_user.pk, tenant_id=self.foreign_tenant.pk,
                                project_id=self.foreign_project.pk, kind="company", name="Foreign",
                                command_id=uuid4())
        for company in (elsewhere.id, foreign.id, uuid4()):
            with self.subTest(company=company), self.assertRaises(AccessUnavailable):
                self.link(company=company)
        with self.assertRaises(AccessUnavailable):
            self.link(contact=self.firm.id, company=self.person.id)
        with self.assertRaises(AccessUnavailable):
            self.related("contact", record=uuid4())
        self.assertEqual(Affiliation.objects.count(), 0)

    def test_withdrawn_visibility_hides_the_edge_and_blocks_changes(self):
        self.link()
        CompanyProject.objects.filter(project=self.project).update(enabled=False)
        self.assertEqual(self.related("contact"), [])
        with self.assertRaises(AccessUnavailable):
            self.link(active=False, version=1)
        CompanyProject.objects.filter(project=self.project).update(enabled=True)
        ContactProject.objects.filter(project=self.project).update(enabled=False)
        with self.assertRaises(AccessUnavailable):
            self.related("contact")
        self.assertEqual(self.related("company"), [])
        ContactProject.objects.filter(project=self.project).update(enabled=True)
        self.grant(self.project, read=False, create=False)
        with self.assertRaises(AccessUnavailable):
            self.related("contact")
        self.assertEqual(Affiliation.objects.get().active, True)

    def test_edge_in_one_project_is_not_visible_from_a_sibling_binding(self):
        self.link()
        self.linker(self.sibling)
        ContactProject.objects.create(tenant=self.tenant, project=self.sibling,
                                      contact=Contact.objects.get(pk=self.person.id))
        CompanyProject.objects.create(tenant=self.tenant, project=self.sibling,
                                      company=Company.objects.get(pk=self.firm.id))
        sibling_scope = self.scope | {"project_id": self.sibling.pk}
        self.assertEqual(list_affiliations(**sibling_scope, kind="contact", record_id=self.person.id), [])
        state = self.link(project_id=self.sibling.pk)
        self.assertEqual(state.relation_version, 1)
        self.assertEqual(Affiliation.objects.count(), 2)

    def test_invalid_input_is_rejected_without_writes(self):
        for kwargs in ({"version": -1}, {"version": True}, {"version": "0"}, {"active": 1}, {"active": None}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.link(**kwargs)
        with self.assertRaises(ValueError):
            self.related("unknown")
        with self.assertRaises(ValueError):
            self.related("contact", limit=0)
        self.assertEqual((Affiliation.objects.count(), DirectoryRelationChange.objects.count()), (0, 0))

    def test_database_rejects_cross_project_or_non_incremental_audit_rows(self):
        self.link()
        edge = Affiliation.objects.get()
        base = {"actor": self.user, "command_id": uuid4(), "payload_digest": "0" * 64, "affiliation": edge}
        bad_rows = (
            dict(base, project=self.sibling, action="remove", from_version=1, to_version=2),
            dict(base, project=self.project, action="remove", from_version=1, to_version=3),
            dict(base, project=self.project, action="move", from_version=1, to_version=2),
        )
        for row in bad_rows:
            with self.subTest(row=row), self.assertRaises(IntegrityError), transaction.atomic():
                DirectoryRelationChange.objects.create(**row)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Affiliation.objects.filter(pk=edge.pk).update(version=0)


class AffiliationHTTPTests(AffiliationFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.token = str(AccessToken.for_user(self.user))

    def headers(self, token=None):
        bearer = self.token if token is None else token
        return {"HTTP_AUTHORIZATION": f"Bearer {bearer}"} if bearer else {}

    def check(self, response):
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertEqual(set(response["Cache-Control"].split(", ")), {"private", "no-store"})
        self.assertIn("Authorization", response.get("Vary", "").split(", "))
        return response

    def put(self, body, *, contact=None, company=None, token=None, query=""):
        url = (f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/directory/affiliations/"
               f"{contact or self.person.id}/{company or self.firm.id}/{query}")
        return self.check(self.client.put(url, data=json.dumps(body), content_type="application/json",
                                          HTTP_HOST="localhost", **self.headers(token)))

    def get(self, kind="contact", record=None, query="", token=None):
        record_id = record or (self.person.id if kind == "contact" else self.firm.id)
        url = (f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/directory/{kind}/"
               f"{record_id}/affiliations/{query}")
        return self.check(self.client.get(url, HTTP_HOST="localhost", **self.headers(token)))

    def body(self, active=True, version=0, key=None):
        return {"commandId": str(key or uuid4()), "expectedVersion": version, "active": active}

    def test_put_adds_lists_replays_and_reports_conflicts(self):
        payload = self.body()
        first = self.put(payload)
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(first.json(), {"contactId": str(self.person.id), "companyId": str(self.firm.id),
                                        "active": True, "relationVersion": 1})
        self.assertEqual(self.put(payload).json(), first.json())
        listed = self.get("contact")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json(), {"records": [{"id": str(self.firm.id), "kind": "company",
                                                      "name": "Northwind", "version": 1, "projectVersion": 1,
                                                      "relationVersion": 1}], "nextCursor": None})
        self.assertEqual(self.get("company", query="?limit=1").json()["nextCursor"], str(self.person.id))
        changed = self.put({**payload, "active": False})
        self.assertEqual((changed.status_code, changed.json()),
                         (409, {"detail": "Command already used with different input."}))
        stale = self.put(self.body(active=False, version=0))
        self.assertEqual((stale.status_code, stale.json()),
                         (409, {"detail": "Relation changed; reload before editing."}))
        self.assertEqual(self.put(self.body(active=False, version=1)).json()["active"], False)
        self.assertEqual(self.get("contact").json()["records"], [])

    def test_missing_grant_or_unknown_records_are_neutral_403(self):
        unknown = self.put(self.body(), company=uuid4())
        unknown_list = self.get("contact", record=uuid4())
        self.linker(self.project, relation_change=False)
        missing_grant = self.put(self.body())
        for response in (unknown, unknown_list, missing_grant):
            self.assertEqual((response.status_code, response.json()), (403, {"detail": "Directory unavailable."}))
        self.assertEqual(Affiliation.objects.count(), 0)

    def test_inputs_are_closed_and_validated(self):
        for body in ({}, {"commandId": str(uuid4()), "active": True},
                     self.body() | {"expectedVersion": "0"}, self.body() | {"expectedVersion": True},
                     self.body() | {"expectedVersion": -1}, self.body() | {"active": "true"},
                     self.body() | {"active": 1},
                     self.body() | {"projectId": str(self.sibling.pk)}):
            with self.subTest(body=body):
                self.assertEqual(self.put(body).status_code, 400)
        self.assertEqual(self.put(self.body(), query="?format=json").status_code, 400)
        self.assertEqual(self.put(self.body(), token="").status_code, 401)
        for query in ("?limit=0", "?limit=01", "?after=x", "?limit=1&limit=2", "?search=a"):
            with self.subTest(query=query):
                self.assertEqual(self.get(query=query).status_code, 400)
        self.assertEqual(self.get(kind="unknown").status_code, 400)
        self.assertEqual(self.get(token="").status_code, 401)
        self.assertEqual(DirectoryRelationChange.objects.count(), 0)

    def test_put_rolls_back_when_session_is_revoked_before_commit(self):
        change = api.set_affiliation
        def revoke_before_commit(**scope):
            result = change(**scope)
            get_user_model().objects.filter(pk=self.user.pk).update(
                tokens_valid_after=timezone.now() + timedelta(seconds=1))
            return result
        with patch.object(api, "set_affiliation", side_effect=revoke_before_commit):
            response = self.put(self.body())
        self.assertEqual(response.status_code, 401)
        self.assertEqual((Affiliation.objects.count(), DirectoryRelationChange.objects.count()), (0, 0))


class AffiliationRaceTests(AffiliationFixture, test_races.DirectoryRaceTests):
    test_two_committed_callers_recover_one_identity_and_receipt = None
    test_directory_grant_withdrawal_wins_against_inflight_create = None
    test_account_deactivation_commits_while_replay_waits_on_account_row = None

    def test_two_first_links_yield_one_edge_and_one_conflict(self):
        outcomes = []
        with ThreadPoolExecutor(max_workers=2) as pool:
            with transaction.atomic():
                Tenant.objects.select_for_update().get(pk=self.tenant.pk)
                first = self.launch(pool, self.link)
                second = self.launch(pool, self.link)
                self.wait_until_blocked(first, second)
            for running in (first, second):
                try:
                    outcomes.append(running.future.result(timeout=15).relation_version)
                except VersionConflict:
                    outcomes.append("conflict")
        self.assertCountEqual(outcomes, [1, "conflict"])
        self.assertEqual((Affiliation.objects.count(), DirectoryRelationChange.objects.count()), (1, 1))

    def test_relation_grant_withdrawal_wins_against_inflight_link(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                Tenant.objects.select_for_update().get(pk=self.tenant.pk)
                pending = self.launch(pool, self.link)
                self.wait_until_blocked(pending)
                self.linker(self.project, relation_change=False)
            with self.assertRaises(AccessUnavailable):
                pending.future.result(timeout=15)
        self.assertEqual((Affiliation.objects.count(), DirectoryRelationChange.objects.count()), (0, 0))

    def test_binding_withdrawal_wins_against_inflight_link(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                Tenant.objects.select_for_update().get(pk=self.tenant.pk)
                pending = self.launch(pool, self.link)
                self.wait_until_blocked(pending)
                CompanyProject.objects.filter(project=self.project).update(enabled=False)
            with self.assertRaises(AccessUnavailable):
                pending.future.result(timeout=15)
        self.assertEqual(Affiliation.objects.count(), 0)
