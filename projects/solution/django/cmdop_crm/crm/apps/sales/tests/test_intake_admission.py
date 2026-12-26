"""An incoming lead gets a decision, never a record: ready or held for the owner."""
from unittest import SkipTest

from django.apps import apps
from django.test import TestCase

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.models import ContactChannel
from cmdop_crm.crm.apps.sales.models import Deal, Lead, LeadSource
from cmdop_crm.crm.apps.sales.reads import list_held_leads
from cmdop_crm.crm.apps.sales.services import APPLIED, EXCLUDED, configure_lead_sources

from .test_services import SalesServiceFixture


class IntakeAdmissionTests(SalesServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        configure_lead_sources(tenant_id=self.tenant.pk, project_id=self.project.pk, brands=[], sources=[
            {"key": "portal", "name": "Portal", "sender": "arrived", "excluded_markets": ["Far Shore", "Westland"]},
            {"key": "old", "name": "Old form", "sender": "arrived", "enabled": False}])

    def channel(self, binding, kind, value, lookup):
        return ContactChannel.objects.create(tenant=self.tenant, project=self.project, contact_id=binding.contact_id,
                                             kind=kind, value=value, lookup=lookup, source="operator")

    def admitted(self, key, **changes):
        lead_id, result = self.intake(key, **({"source": "portal"} | changes))
        self.assertEqual(result, APPLIED)
        lead = Lead.objects.get(pk=lead_id)
        return lead.admission, lead.admission_reason, lead.match_binding_id

    def test_the_source_decides_first(self):
        self.assertEqual(self.admitted("a", source="somewhere"), ("held", "unknown_source", None))
        self.assertEqual(self.admitted("b", source="old"), ("held", "unknown_source", None))
        self.assertIsNone(Lead.objects.get(intake_key="b").lead_source_id)
        self.assertEqual(self.admitted("c", email="", phone=""), ("held", "no_contact_details", None))
        self.assertEqual(self.admitted("d", email="new.person@example.invalid"), ("ready", "", None))
        self.assertEqual(Lead.objects.get(intake_key="d").lead_source.key, "portal")

    def test_one_email_match_is_clear_several_hold_and_a_phone_only_holds(self):
        self.channel(self.person, "email", "Dakota@Example.invalid", "Dakota@example.invalid")
        self.assertEqual(self.admitted("a", email="Dakota@EXAMPLE.invalid"), ("ready", "", self.person.pk))
        twin = self.binding(self.project, "Dakota R.")
        self.channel(twin, "email", "dakota@example.invalid", "dakota@example.invalid")
        self.channel(twin, "email", "Dakota@example.invalid", "Dakota@example.invalid")
        self.assertEqual(self.admitted("b", email="Dakota@example.invalid"), ("held", "several_matches", None))
        # A known phone under a new address: an existing client with a new email, never merged by itself.
        self.channel(self.person, "phone", "+1 555 0101", "+15550101")
        self.assertEqual(self.admitted("c", email="d.reyes@example.invalid", phone="+1 (555) 0101"),
                         ("held", "possible_duplicate", self.person.pk))
        # A name alone is never a match.
        self.assertEqual(self.admitted("d", name="Dakota Reyes", email="other@example.invalid"), ("ready", "", None))
        self.assertFalse(Deal.objects.filter(project=self.project).exists())

    def test_an_excluded_market_never_enters(self):
        self.assertEqual(self.intake("a", source="portal", market="far shore"), (None, EXCLUDED))
        self.assertEqual(self.intake("a", source="portal", market="FAR SHORE"), (None, EXCLUDED))
        self.assertFalse(Lead.objects.filter(intake_key="a").exists())
        self.assertEqual(self.intake("b", source="portal", market="North Bay")[1], APPLIED)
        # Another source has no such rule.
        self.assertEqual(self.intake("c", source="somewhere", market="Westland")[1], APPLIED)

    def test_the_held_list_is_newest_first_and_leaves_with_spam(self):
        self.channel(self.person, "phone", "+1 555 0101", "+15550101")
        first, _ = self.intake("a", source="somewhere")
        second, _ = self.intake("b", source="portal", email="x@example.invalid", phone="+15550101",
                                received_at=self.later())
        self.intake("c", source="portal", email="ready@example.invalid")
        held, truncated = list_held_leads(**self.scope)
        self.assertEqual([(h.card.id, h.reason) for h in held],
                         [(second, "possible_duplicate"), (first, "unknown_source")])
        self.assertEqual((held[0].candidate_contact_id, held[1].source, truncated),
                         (self.person.contact_id, "somewhere", False))
        self.status(first, "spam", 1)
        self.assertEqual([h.card.id for h in list_held_leads(**self.scope)[0]], [second])
        self.sales(self.project, read=False)
        with self.assertRaises(AccessUnavailable):
            list_held_leads(**self.scope)

    def later(self):
        from datetime import timedelta

        from .test_services import RECEIVED
        return RECEIVED + timedelta(hours=1)
