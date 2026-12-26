"""A held lead is released by one decision: its source, its person, or not a lead."""
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.test import TestCase

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.models import ContactChannel
from cmdop_crm.crm.apps.contacts.services import CommandConflict, VersionConflict
from cmdop_crm.crm.apps.sales.models import FieldChange, Lead, SalesCommand
from cmdop_crm.crm.apps.sales.reads import list_held_leads
from cmdop_crm.crm.apps.sales.services import configure_lead_sources, release_held_lead

from .test_services import SalesServiceFixture


class ReleaseHeldLeadTests(SalesServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        configure_lead_sources(tenant_id=self.tenant.pk, project_id=self.project.pk, brands=[], sources=[
            {"key": "portal", "name": "Portal", "sender": "arrived"},
            {"key": "old", "name": "Old form", "sender": "arrived", "enabled": False}])

    def channel(self, binding, kind, value, lookup):
        return ContactChannel.objects.create(tenant=self.tenant, project=self.project, contact_id=binding.contact_id,
                                             kind=kind, value=value, lookup=lookup, source="operator")

    def release(self, lead_id, decision, version=1, key=None, **fields):
        return release_held_lead(**self.scope, lead_id=lead_id, decision=decision, expected_version=version,
                                 command_id=key or uuid4(), **fields)

    def lead(self, lead_id):
        lead = Lead.objects.get(pk=lead_id)
        return lead.admission, lead.admission_reason, lead.match_binding_id, lead.status, lead.version

    def test_naming_the_source_admits_the_lead_again(self):
        lead_id, _ = self.intake("a", source="somewhere")
        state = self.release(lead_id, "source", source_key="portal")
        self.assertEqual((state.status, state.version), ("new", 2))
        self.assertEqual(self.lead(lead_id), ("ready", "", None, "new", 2))
        self.assertEqual(Lead.objects.get(pk=lead_id).lead_source.key, "portal")
        change = FieldChange.objects.get(lead_id=lead_id)
        self.assertEqual(change.changes, {"admission": ["held", "ready"], "admission_reason": ["unknown_source", ""],
                                          "lead_source": [None, "portal"]})
        self.assertEqual(list_held_leads(**self.scope)[0], [])
        # The same source on a lead without contact details: still held, now for that.
        bare, _ = self.intake("b", source="somewhere", email="", phone="")
        self.release(bare, "source", source_key="portal")
        self.assertEqual(self.lead(bare)[:2], ("held", "no_contact_details"))

    def test_a_source_must_be_known_and_enabled_and_only_for_an_unknown_source(self):
        lead_id, _ = self.intake("a", source="somewhere")
        for key in ("old", "missing"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.release(lead_id, "source", source_key=key)
        bare, _ = self.intake("b", source="portal", email="", phone="")
        with self.assertRaises(VersionConflict):
            self.release(bare, "source", source_key="portal")
        with self.assertRaises(VersionConflict):
            self.release(bare, "contact")
        self.assertEqual(self.lead(bare)[:2], ("held", "no_contact_details"))

    def test_a_possible_duplicate_is_the_known_client_or_a_new_person(self):
        self.channel(self.person, "phone", "+1 555 0101", "+15550101")
        same, _ = self.intake("a", source="portal", email="d.reyes@example.invalid", phone="+1 (555) 0101")
        self.release(same, "contact", contact_id=self.person.contact_id)
        self.assertEqual(self.lead(same), ("ready", "", self.person.pk, "new", 2))
        other, _ = self.intake("b", source="portal", email="d.other@example.invalid", phone="+15550101")
        self.release(other, "contact", contact_id=None)
        self.assertEqual(self.lead(other), ("ready", "", None, "new", 2))
        self.assertEqual(FieldChange.objects.get(lead_id=other).changes["match_binding"],
                         [str(self.person.contact_id), None])

    def test_the_contact_must_share_the_leads_email_or_phone(self):
        self.channel(self.person, "email", "dakota@example.invalid", "dakota@example.invalid")
        twin = self.binding(self.project, "Dakota R.")
        self.channel(twin, "email", "dakota@example.invalid", "dakota@example.invalid")
        stranger = self.binding(self.project, "Someone Else")
        lead_id, _ = self.intake("a", source="portal", email="dakota@example.invalid")
        self.assertEqual(self.lead(lead_id)[:2], ("held", "several_matches"))
        with self.assertRaises(ValueError):
            self.release(lead_id, "contact", contact_id=stranger.contact_id)
        with self.assertRaises(ValueError):
            self.release(lead_id, "contact", contact_id="not-a-uuid")
        self.release(lead_id, "contact", contact_id=twin.contact_id)
        self.assertEqual(self.lead(lead_id)[:3], ("ready", "", twin.pk))

    def test_not_a_lead_is_spam_and_leaves_the_held_list(self):
        lead_id, _ = self.intake("a", source="portal", email="", phone="")
        self.release(lead_id, "not_a_lead")
        self.assertEqual(self.lead(lead_id), ("ready", "", None, "spam", 2))
        self.assertEqual(list_held_leads(**self.scope)[0], [])
        with self.assertRaises(VersionConflict):
            self.release(lead_id, "not_a_lead", version=2)

    def test_one_command_once_at_the_read_version_with_the_change_grant(self):
        lead_id, _ = self.intake("a", source="somewhere")
        key = uuid4()
        self.release(lead_id, "source", key=key, source_key="portal")
        self.assertEqual(self.release(lead_id, "source", key=key, source_key="portal").version, 2)
        self.assertEqual(SalesCommand.objects.filter(lead_id=lead_id, kind="release").count(), 1)
        with self.assertRaises(CommandConflict):
            self.release(lead_id, "not_a_lead", key=key)
        other, _ = self.intake("b", source="somewhere")
        with self.assertRaises(VersionConflict):
            self.release(other, "source", version=2, source_key="portal")
        for bad in (dict(decision="merge"), dict(decision="source"), dict(decision="not_a_lead", source_key="portal"),
                    dict(decision="source", source_key="portal", contact_id=uuid4())):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                release_held_lead(**self.scope, lead_id=other, expected_version=1, command_id=uuid4(), **bad)
        self.sales(self.project, read=True, change=False)
        with self.assertRaises(AccessUnavailable):
            self.release(other, "source", source_key="portal")
        self.assertEqual(self.lead(other)[:2], ("held", "unknown_source"))
