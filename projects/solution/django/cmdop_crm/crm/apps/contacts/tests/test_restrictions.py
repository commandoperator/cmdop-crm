"""Contact restrictions: every case of the PostgreSQL policy rehearsal, the scoped read and its HTTP contract."""
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from rest_framework_simplejwt.tokens import AccessToken

if not apps.is_installed("cmdop_crm.crm.apps.contacts"):
    raise SkipTest("Native directory requires its registered PostgreSQL profile.")

from cmdop_crm.access.models import Membership
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.models import Contact, ContactRestriction, RestrictionObservation
from cmdop_crm.crm.apps.contacts.restrictions import (
    APPLIED, NEEDS_REVIEW, REPLAY, observe_restriction, read_restrictions,
)

from .test_directory import DirectoryFixture

CONTACT, FOLLOW = "contact", "followup"


class RestrictionFixture(DirectoryFixture):
    def setUp(self):
        super().setUp()
        self.person = self.create(name="Cameron Wolfe").id

    def observe(self, flag, position, value, contact=None, tenant=None, reason=""):
        return observe_restriction(tenant_id=(tenant or self.tenant).pk, contact_id=contact or self.person,
                                   flag=flag, position=position, value=value, reason=reason)

    def row(self, flag, tenant=None):
        return ContactRestriction.objects.get(tenant=tenant or self.tenant, contact_id=self.person, flag=flag)

    def states(self, **scope_changes):
        r = read_restrictions(**(self.scope | scope_changes), contact_id=self.person)
        return r.do_not_contact, r.do_not_follow_up


class ObservationTests(RestrictionFixture, TestCase):
    """The rehearsal's sequence, step by step, on native rows."""

    def test_missing_policy_is_unknown_for_both_flags(self):
        self.assertEqual(self.states(), ("unknown", "unknown"))

    def test_flags_are_independent_and_a_general_block_holds_follow_up_in_core(self):
        self.assertEqual(self.observe(CONTACT, 1, True), APPLIED)
        self.assertEqual(self.observe(FOLLOW, 1, False), APPLIED)
        self.assertEqual(self.states(), ("set", "clear"))
        # Core's restrictionGate treats follow-up as blocked whenever do-not-contact is set.

    def test_incomplete_or_explicit_false_never_relaxes_a_block(self):
        self.observe(CONTACT, 1, True)
        self.assertEqual(self.observe(CONTACT, 2, None), APPLIED)
        self.assertEqual((self.row(CONTACT).blocked, self.row(CONTACT).source_blocked), (True, None))
        self.assertEqual(self.observe(CONTACT, 3, False), APPLIED)
        row = self.row(CONTACT)
        self.assertEqual((row.blocked, row.source_blocked, row.revision), (True, False, 3))
        self.assertEqual(self.states()[0], "set")

    def test_first_incomplete_observation_stays_unknown(self):
        self.observe(FOLLOW, 1, None)
        self.assertEqual(self.states()[1], "unknown")

    def test_exact_replay_is_a_no_op_including_a_null_value(self):
        self.observe(CONTACT, 1, True)
        self.observe(CONTACT, 2, None)
        before = self.row(CONTACT).revision
        self.assertEqual(self.observe(CONTACT, 1, True), REPLAY)
        self.assertEqual(self.observe(CONTACT, 2, None), REPLAY)
        self.assertEqual(self.row(CONTACT).revision, before)
        self.assertEqual(RestrictionObservation.objects.count(), 2)

    def test_contradictory_retry_holds_the_flag_once_without_churn(self):
        self.observe(CONTACT, 1, False)
        self.assertEqual(self.states()[0], "clear")
        self.assertEqual(self.observe(CONTACT, 1, True), NEEDS_REVIEW)
        row = self.row(CONTACT)
        self.assertEqual((row.needs_review, row.revision), (True, 2))
        self.assertEqual(self.observe(CONTACT, 1, True), NEEDS_REVIEW)
        self.assertEqual(self.row(CONTACT).revision, 2)
        # A released-looking flag under review is not clear.
        self.assertEqual(self.states()[0], "unknown")

    def test_new_restrictive_evidence_reapplies_the_block_under_review(self):
        self.observe(CONTACT, 1, False)
        self.observe(CONTACT, 1, True)
        self.assertEqual(self.observe(CONTACT, 2, True), APPLIED)
        row = self.row(CONTACT)
        self.assertEqual((row.blocked, row.needs_review, row.revision), (True, True, 3))
        self.assertEqual(self.states()[0], "set")

    def test_older_unseen_snapshot_is_held_for_reconciliation(self):
        self.observe(FOLLOW, 5, True)
        self.assertEqual(self.observe(FOLLOW, 3, False), NEEDS_REVIEW)
        self.assertEqual(RestrictionObservation.objects.filter(position=3).count(), 0)

    def test_restriction_does_not_spread_to_another_tenant(self):
        other = Contact.objects.create(tenant=self.foreign_tenant, name="Cameron Wolfe")
        self.observe(CONTACT, 1, True)
        self.assertFalse(ContactRestriction.objects.filter(tenant=self.foreign_tenant).exists())
        with self.assertRaises(AccessUnavailable):
            # A contact of another tenant cannot be restricted through this tenant.
            self.observe(CONTACT, 1, True, contact=other.pk)

    def test_numeric_flags_cannot_clear_unknown_or_turn_a_replay_into_a_conflict(self):
        for value in (0, 1, 0.0, 1.0):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.observe(CONTACT, 1, value)
        self.assertEqual(self.states(), ("unknown", "unknown"))
        self.assertFalse(RestrictionObservation.objects.exists())
        self.observe(CONTACT, 1, False)
        with self.assertRaises(ValueError):
            self.observe(CONTACT, 1, 0)
        self.assertEqual(self.states(), ("clear", "unknown"))
        self.assertEqual(self.row(CONTACT).revision, 1)

    def test_invalid_input_is_rejected_before_any_write(self):
        for flag, position, value in (("outreach", 1, True), (CONTACT, 0, True), (CONTACT, 1, "yes"),
                                      (CONTACT, True, True)):
            with self.subTest(flag=flag, position=position, value=value), self.assertRaises(ValueError):
                self.observe(flag, position, value)
        self.assertFalse(ContactRestriction.objects.exists())


class RestrictionConstraintTests(RestrictionFixture, TestCase):
    def test_database_keeps_a_restriction_inside_its_contacts_tenant(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            ContactRestriction.objects.create(tenant=self.foreign_tenant, contact_id=self.person, flag=CONTACT)

    def test_database_refuses_an_unknown_flag_and_a_zero_position(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            ContactRestriction.objects.create(tenant=self.tenant, contact_id=self.person, flag="outreach")
        row = ContactRestriction.objects.create(tenant=self.tenant, contact_id=self.person, flag=CONTACT)
        with self.assertRaises(IntegrityError), transaction.atomic():
            RestrictionObservation.objects.create(restriction=row, position=0, value=True)

    def test_composite_key_exists_in_postgresql(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_constraint WHERE conname = 'dir_restriction_contact_tenant'")
            self.assertEqual(cursor.fetchone(), (1,))


class ReadScopeTests(RestrictionFixture, TestCase):
    def test_contact_outside_the_project_or_tenant_is_unavailable(self):
        self.grant(self.sibling)
        for scope in ({"project_id": self.sibling.pk}, {"tenant_id": self.foreign_tenant.pk,
                                                         "project_id": self.foreign_project.pk}):
            with self.subTest(scope=scope), self.assertRaises(AccessUnavailable):
                self.states(**scope)
        with self.assertRaises(AccessUnavailable):
            read_restrictions(**self.scope, contact_id=uuid4())

    def test_withdrawn_directory_read_hides_the_state(self):
        self.observe(CONTACT, 1, True)
        self.grant(self.project, read=False, create=False)
        with self.assertRaises(AccessUnavailable):
            self.states()

    def test_reason_never_leaves_through_the_read(self):
        self.observe(CONTACT, 1, True, reason="Private reason text")
        result = read_restrictions(**self.scope, contact_id=self.person)
        self.assertNotIn("Private reason text", repr(result))


class RestrictionHttpTests(RestrictionFixture, TestCase):
    def url(self, contact=None, project=None, tenant=None):
        return (f"/apix/crm/tenants/{(tenant or self.tenant).pk}/projects/{(project or self.project).pk}"
                f"/directory/contact/{contact or self.person}/restrictions/")

    def get(self, url, user=None, token=True, method="get"):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(user or self.user)}"} if token else {}
        return getattr(self.client, method)(url, HTTP_HOST="localhost", **headers)

    def test_states_and_no_reason_in_the_response(self):
        self.observe(CONTACT, 1, True, reason="Private reason text")
        response = self.get(self.url())
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json(), {"contactId": str(self.person),
                                           "doNotContact": {"state": "set", "revision": 1},
                                           "doNotFollowUp": {"state": "unknown", "revision": 0}})
        self.assertNotIn(b"Private reason text", response.content)
        self.assertEqual(set(response["Cache-Control"].split(", ")), {"private", "no-store"})

    def test_foreign_missing_and_unauthenticated_answers(self):
        self.assertEqual(self.get(self.url(contact=uuid4())).status_code, 403)
        self.assertEqual(self.get(self.url(project=self.sibling)).status_code, 403)
        self.assertEqual(self.get(self.url(), token=False).status_code, 401)
        self.assertEqual(self.get(self.url() + "?x=1").status_code, 400)
        stranger = get_user_model().objects.create_user(email="stranger@example.invalid", password=None)
        Membership.objects.create(tenant=self.tenant, user=stranger, enabled=True)
        self.assertEqual(self.get(self.url(), user=stranger).status_code, 403)

    def test_only_get_is_routed(self):
        self.assertEqual(self.get(self.url(), method="post").status_code, 405)
