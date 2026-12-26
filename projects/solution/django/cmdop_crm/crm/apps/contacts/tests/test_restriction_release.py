"""Reviewed release of a contact restriction: every release case of the PostgreSQL policy rehearsal, and HTTP."""
import json
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework_simplejwt.tokens import AccessToken

if not apps.is_installed("cmdop_crm.crm.apps.contacts"):
    raise SkipTest("Native directory requires its registered PostgreSQL profile.")

from cmdop_crm.access.directory import set_directory_access
from cmdop_crm.access.models import Membership, ProjectAccess
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.models import Contact, ContactProject, RestrictionRelease
from cmdop_crm.crm.apps.contacts.restrictions import NEEDS_REVIEW, ReleaseRefused, release_restriction
from cmdop_crm.crm.apps.contacts.services import CommandConflict, VersionConflict

from .test_restrictions import CONTACT, FOLLOW, RestrictionFixture

EVIDENCE = "Source record shows the person asked to be contacted again (reviewed)."


class ReleaseFixture(RestrictionFixture):
    def setUp(self):
        super().setUp()
        self.steward(self.project)

    def steward(self, project, release=True):
        return set_directory_access(tenant_id=project.tenant_id, project_id=project.pk, user_id=self.user.pk,
                                    read=True, create=True, restriction_release=release)

    def release(self, flag=CONTACT, revision=None, evidence=EVIDENCE, key=None, **scope_changes):
        return release_restriction(**(self.scope | scope_changes), contact_id=self.person, flag=flag,
                                   expected_revision=revision if revision is not None else self.row(flag).revision,
                                   evidence=evidence, command_id=key or uuid4())

    def releasable(self, flag=CONTACT):
        self.observe(flag, 1, True)
        self.observe(flag, 2, False)
        return self.row(flag).revision


class ReleaseTests(ReleaseFixture, TestCase):
    def test_an_active_source_block_is_refused_even_for_a_steward(self):
        self.observe(CONTACT, 1, True)
        with self.assertRaises(ReleaseRefused):
            self.release()
        self.assertEqual(self.states()[0], "set")

    def test_incomplete_evidence_keeps_the_block(self):
        self.observe(CONTACT, 1, True)
        self.observe(CONTACT, 2, None)
        with self.assertRaises(ReleaseRefused):
            self.release()
        self.assertTrue(self.row(CONTACT).blocked)

    def test_explicit_false_alone_does_not_relax_but_a_reviewed_release_does_once(self):
        revision = self.releasable()
        self.assertEqual(self.states()[0], "set")
        result = self.release(revision=revision)
        self.assertEqual((result.do_not_contact, result.do_not_contact_revision), ("clear", revision + 1))
        row = self.row(CONTACT)
        self.assertEqual((row.blocked, row.source_blocked, row.revision), (False, False, revision + 1))
        receipt = RestrictionRelease.objects.get()
        self.assertEqual((receipt.from_revision, receipt.to_revision, receipt.evidence, receipt.actor_id),
                         (revision, revision + 1, EVIDENCE, self.user.pk))
        with self.assertRaises(ReleaseRefused):
            self.release()  # already clear: a second release has nothing to do

    def test_flags_release_independently(self):
        self.releasable(CONTACT)
        self.releasable(FOLLOW)
        self.release(FOLLOW)
        self.assertEqual(self.states(), ("set", "clear"))

    def test_an_editor_without_release_authority_is_refused(self):
        self.releasable()
        self.steward(self.project, release=False)
        with self.assertRaises(AccessUnavailable):
            self.release()
        self.assertTrue(self.row(CONTACT).blocked)
        self.assertFalse(RestrictionRelease.objects.exists())

    def test_withdrawn_read_withdraws_the_release_authority(self):
        self.grant(self.project, read=False, create=False)
        self.assertFalse(ProjectAccess.objects.get(project=self.project, membership=self.member).restriction_release)

    def test_release_authority_requires_read_in_the_database(self):
        access = ProjectAccess.objects.get(project=self.project, membership=self.member)
        with transaction.atomic(), self.assertRaises(IntegrityError):
            ProjectAccess.objects.filter(pk=access.pk).update(directory_read=False, directory_create=False)
        with self.assertRaises(ValueError):
            set_directory_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk,
                                 read=False, create=False, restriction_release=True)

    def test_cross_project_and_cross_tenant_callers_are_refused(self):
        revision = self.releasable()
        self.steward(self.sibling)  # authority in a project that does not hold this contact
        for scope in ({"project_id": self.sibling.pk},
                      {"tenant_id": self.foreign_tenant.pk, "project_id": self.foreign_project.pk}):
            with self.subTest(scope=scope), self.assertRaises(AccessUnavailable):
                self.release(revision=revision, **scope)
        self.assertTrue(self.row(CONTACT).blocked)

    def test_a_steward_of_any_project_holding_the_contact_releases_the_tenant_flag(self):
        # As the rehearsal: admission is per project that holds the contact; the flag itself is per tenant.
        revision = self.releasable()
        ContactProject.objects.create(tenant=self.tenant, project=self.sibling, contact=Contact.objects.get(pk=self.person))
        self.steward(self.sibling)
        self.steward(self.project, release=False)
        result = self.release(revision=revision, project_id=self.sibling.pk)
        self.assertEqual(result.do_not_contact, "clear")
        self.assertEqual(self.states()[0], "clear")
        self.assertEqual(RestrictionRelease.objects.get().project_id, self.sibling.pk)

    def test_a_stale_revision_is_refused(self):
        revision = self.releasable()
        with self.assertRaises(VersionConflict):
            self.release(revision=revision - 1)
        self.assertTrue(self.row(CONTACT).blocked)

    def test_the_same_command_returns_the_same_result_and_writes_one_audit(self):
        revision, key = self.releasable(), uuid4()
        first = self.release(revision=revision, key=key)
        self.assertEqual(self.release(revision=revision, key=key), first)
        self.assertEqual(self.release(revision=revision, key=key, evidence=f"  {EVIDENCE} "), first)
        self.assertEqual(RestrictionRelease.objects.count(), 1)
        with self.assertRaises(CommandConflict):
            self.release(revision=revision, key=key, evidence="Different evidence.")
        with self.assertRaises(CommandConflict):
            self.release(FOLLOW, revision=revision, key=key)

    def test_a_flag_held_for_review_is_refused(self):
        self.observe(CONTACT, 1, True)
        self.observe(CONTACT, 2, False)
        self.assertEqual(self.observe(CONTACT, 2, True), NEEDS_REVIEW)
        with self.assertRaises(ReleaseRefused):
            self.release()

    def test_a_flag_never_set_is_refused(self):
        with self.assertRaises(ReleaseRefused):
            self.release(revision=1)
        self.observe(CONTACT, 1, False)
        with self.assertRaises(ReleaseRefused):
            self.release()

    def test_a_later_restrictive_observation_reapplies_the_block(self):
        self.release(revision=self.releasable())
        self.observe(CONTACT, 3, True)
        self.assertEqual(self.states()[0], "set")

    def test_invalid_input_writes_nothing(self):
        revision = self.releasable()
        for change in ({"evidence": "   "}, {"evidence": "x" * 10_001}, {"flag": "other"}, {"revision": 0}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.release(**({"revision": revision} | change))
        with self.assertRaises(ValueError):
            release_restriction(**self.scope, contact_id=str(self.person), flag=CONTACT, expected_revision=revision,
                                evidence=EVIDENCE, command_id=uuid4())
        self.assertTrue(self.row(CONTACT).blocked)
        self.assertFalse(RestrictionRelease.objects.exists())

    def test_the_database_keeps_one_step_per_receipt(self):
        self.release(revision=self.releasable())
        receipt = RestrictionRelease.objects.get()
        for change in ({"to_revision": receipt.from_revision + 2}, {"evidence": ""}):
            with self.subTest(change=change), transaction.atomic(), self.assertRaises(IntegrityError):
                RestrictionRelease.objects.filter(pk=receipt.pk).update(**change)


class ReleaseHttpTests(ReleaseFixture, TestCase):
    def url(self, flag="do-not-contact", contact=None, project=None):
        return (f"/apix/crm/tenants/{self.tenant.pk}/projects/{(project or self.project).pk}"
                f"/directory/contact/{contact or self.person}/restrictions/{flag}/release/")

    def post(self, url, body, user=None, token=True):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(user or self.user)}"} if token else {}
        return self.client.post(url, data=json.dumps(body), content_type="application/json", HTTP_HOST="localhost",
                                **headers)

    def body(self, revision, **changes):
        return {"commandId": str(uuid4()), "expectedRevision": revision, "evidence": EVIDENCE} | changes

    def test_release_answers_the_new_state_with_revisions(self):
        revision = self.releasable()
        response = self.post(self.url(), self.body(revision))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json(), {
            "contactId": str(self.person),
            "doNotContact": {"state": "clear", "revision": revision + 1},
            "doNotFollowUp": {"state": "unknown", "revision": 0}})
        self.assertNotIn(EVIDENCE.encode(), response.content)

    def test_refusals(self):
        revision = self.releasable()
        self.assertEqual(self.post(self.url(), self.body(revision - 1)).status_code, 409)
        self.assertEqual(self.post(self.url("do-not-follow-up"), self.body(1)).status_code, 409)
        self.assertEqual(self.post(self.url(), self.body(revision), token=False).status_code, 401)
        self.assertEqual(self.post(self.url(contact=uuid4()), self.body(revision)).status_code, 403)
        self.assertEqual(self.post(self.url(project=self.sibling), self.body(revision)).status_code, 403)
        self.assertEqual(self.post(self.url("other"), self.body(revision)).status_code, 400)
        self.assertEqual(self.post(self.url(), self.body(revision, extra=1)).status_code, 400)
        self.assertEqual(self.post(self.url(), self.body(str(revision))).status_code, 400)
        self.assertEqual(self.post(self.url(), self.body(revision, evidence=" ")).status_code, 400)
        stranger = get_user_model().objects.create_user(email="stranger@example.invalid", password=None)
        Membership.objects.create(tenant=self.tenant, user=stranger, enabled=True)
        self.assertEqual(self.post(self.url(), self.body(revision), user=stranger).status_code, 403)
        self.steward(self.project, release=False)
        self.assertEqual(self.post(self.url(), self.body(revision)).status_code, 403)
        self.assertTrue(self.row(CONTACT).blocked)

    def test_same_command_replays_and_changed_input_conflicts(self):
        body = self.body(self.releasable())
        first = self.post(self.url(), body)
        self.assertEqual(self.post(self.url(), body).json(), first.json())
        self.assertEqual(self.post(self.url(), body | {"evidence": "Other."}).status_code, 409)
        self.assertEqual(RestrictionRelease.objects.count(), 1)

    def test_only_post_is_routed(self):
        response = self.client.get(self.url(), HTTP_HOST="localhost",
                                   HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}")
        self.assertEqual(response.status_code, 405)
