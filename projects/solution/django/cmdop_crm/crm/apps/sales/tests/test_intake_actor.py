"""The intake service account opens the contact and the deal from a ready lead, and nothing else."""
from unittest import SkipTest

from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import TestCase

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.access.models import ProjectAccess
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.models import ContactChannel, DirectoryCreation
from cmdop_crm.crm.apps.sales.intake_actor import act_on_ready_lead, act_on_ready_leads, provision_intake_actor
from cmdop_crm.crm.apps.sales.models import Deal, DealParticipant, IntakeActor, Lead, SalesCommand
from cmdop_crm.crm.apps.sales.services import configure_lead_sources

from .test_services import SalesServiceFixture


class IntakeActorTests(SalesServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        configure_lead_sources(tenant_id=self.tenant.pk, project_id=self.project.pk, brands=[], sources=[
            {"key": "portal", "name": "Portal", "sender": "arrived", "pipeline_key": "buyers"},
            {"key": "own_forms", "name": "Own forms", "sender": "arrived"},
            {"key": "zoom", "name": "Zoom", "sender": "arrived", "replies": "timeline", "pipeline_key": "buyers"}])
        self.actor = provision_intake_actor(tenant_id=self.tenant.pk, project_id=self.project.pk)

    def act(self, lead_id):
        return act_on_ready_lead(tenant_id=self.tenant.pk, project_id=self.project.pk, lead_id=lead_id)

    def test_the_account_cannot_sign_in_and_holds_only_the_change_grants(self):
        self.assertEqual(provision_intake_actor(tenant_id=self.tenant.pk, project_id=self.project.pk), self.actor)
        user = get_user_model().objects.get(pk=self.actor)
        self.assertFalse(user.has_usable_password())
        self.assertTrue(user.email.endswith(".invalid"))
        self.assertFalse(getattr(user, "is_staff", False) or getattr(user, "is_superuser", False))
        grant = ProjectAccess.objects.get(project=self.project, membership__user=user)
        self.assertEqual((grant.sales_read, grant.sales_change, grant.sales_final), (True, True, False))
        self.assertEqual((grant.directory_read, grant.directory_create, grant.channel_change,
                          grant.directory_identity_change, grant.directory_relation_change),
                         (True, True, True, False, False))
        self.assertFalse(ProjectAccess.objects.filter(project=self.sibling, membership__user=user).exists())
        with self.assertRaises(AccessUnavailable):
            act_on_ready_lead(tenant_id=self.tenant.pk, project_id=self.sibling.pk, lead_id=self.intake("x")[0])

    def test_a_ready_new_person_becomes_a_contact_and_a_deal_once(self):
        lead_id, _ = self.intake("a", source="portal", name="Avery Quinn", email="avery@example.invalid",
                                 phone="+1 555 0199")
        state = self.act(lead_id)
        lead = Lead.objects.get(pk=lead_id)
        self.assertEqual((lead.status, state.status), ("converted", "converted"))
        deal = Deal.objects.get(pk=lead.deal_id)
        self.assertEqual((deal.pipeline.key, deal.stage.position == deal.pipeline.stages.order_by("position")
                          .first().position, deal.next_follow_up_on), ("buyers", True, lead.received_at.date()))
        client = DealParticipant.objects.get(deal=deal)
        self.assertEqual(client.contact_binding.contact.name, "Avery Quinn")
        self.assertEqual(set(ContactChannel.objects.filter(contact_id=client.contact_binding.contact_id)
                             .values_list("kind", "lookup")),
                         {("email", "avery@example.invalid"), ("phone", "+15550199")})
        # Audited under the account, and a second run (or a retry) opens nothing new.
        self.assertTrue(SalesCommand.objects.filter(actor_id=self.actor, lead_id=lead_id).exists())
        self.assertTrue(DirectoryCreation.objects.filter(actor_id=self.actor).exists())
        self.assertIsNone(self.act(lead_id))
        self.assertEqual(Deal.objects.filter(project=self.project).count(), 1)

    def test_a_ready_known_person_gets_the_deal_without_a_new_contact(self):
        ContactChannel.objects.create(tenant=self.tenant, project=self.project, contact_id=self.person.contact_id,
                                      kind="email", value="morgan@example.invalid", lookup="morgan@example.invalid",
                                      source="operator")
        lead_id, _ = self.intake("a", source="portal")
        self.act(lead_id)
        self.assertEqual(DealParticipant.objects.get(deal__leads__pk=lead_id).contact_binding_id, self.person.pk)
        self.assertFalse(DirectoryCreation.objects.filter(actor_id=self.actor).exists())

    def test_held_unpiped_timeline_and_handled_leads_are_left_alone(self):
        held, _ = self.intake("a", source="somewhere")
        unpiped, _ = self.intake("b", source="own_forms")
        timeline, _ = self.intake("c", source="zoom")
        spam, _ = self.intake("d", source="portal", email="spam@example.invalid")
        self.status(spam, "spam", 1)
        for lead_id in (held, unpiped, timeline, spam):
            self.assertIsNone(self.act(lead_id))
        self.assertEqual(act_on_ready_leads(tenant_id=self.tenant.pk, project_id=self.project.pk), 0)
        self.assertFalse(Deal.objects.filter(project=self.project).exists())
        self.intake("e", source="portal", email="e@example.invalid")
        self.assertEqual(act_on_ready_leads(tenant_id=self.tenant.pk, project_id=self.project.pk), 1)

    def test_switching_the_account_off_stops_it(self):
        lead_id, _ = self.intake("a", source="portal")
        get_user_model().objects.filter(pk=self.actor).update(is_active=False)
        with self.assertRaises(AccessUnavailable):
            self.act(lead_id)
        self.assertEqual(Lead.objects.get(pk=lead_id).status, "new")
        self.assertTrue(IntakeActor.objects.filter(project=self.project).exists())
