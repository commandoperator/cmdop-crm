"""A reply the mail poller sees is one engine event, for readers of its route only."""
from unittest import SkipTest

from django.apps import apps
from django.test import TestCase

if not apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts"):
    raise SkipTest("Production mail requires the optional PostgreSQL inbox host.")

from cmdop_crm.access.models import ProjectAccess
from cmdop_crm.communications.models import ReplySource
from cmdop_crm.crm.apps.sales.events import list_events

from .test_production_mail import LATER, ProductionMailTests, thread


class ReplyEventTests(TestCase):
    bind = ProductionMailTests.bind
    poll = ProductionMailTests.poll

    def setUp(self):
        ProductionMailTests.setUp(self)
        self.bind()
        self.scope = dict(actor_id=self.user.pk, tenant_id=self.tenant.pk, project_id=self.project.pk)

    def test_only_a_message_from_someone_else_is_a_reply_and_each_revision_once(self):
        self.poll([thread("a1", sender=("Ann", "ann@example.invalid")),
                   thread("b2", latest=LATER + 60, sender=("Owner", "OWNER@example.INVALID"))])
        self.poll([thread("a1", sender=("Ann", "ann@example.invalid"))])  # nothing new
        self.poll([thread("a1", latest=LATER + 120, count=2, sender=("Ann", "ann@example.invalid"))])
        a1 = str(ReplySource.objects.get(occurrence_ref="a1").pk)
        events, _ = list_events(**self.scope)
        self.assertEqual([(e.kind, e.ref) for e in events], [("reply_received", a1), ("reply_received", a1)])
        ProjectAccess.objects.filter(pk=self.access.pk).update(directory_read=False)
        with self.assertRaises(Exception):
            list_events(**self.scope)


class ReplyMovesDealTests(TestCase):
    """A reply the poller sees moves the person's open deal, as the project's intake account."""
    bind = ProductionMailTests.bind
    poll = ProductionMailTests.poll

    def setUp(self):
        from uuid import uuid4

        from cmdop_crm.crm.apps.contacts.channels import add_channel
        from cmdop_crm.crm.apps.contacts.models import ContactProject
        from cmdop_crm.crm.apps.contacts.services import create_record
        from cmdop_crm.crm.apps.sales.intake_actor import provision_intake_actor
        from cmdop_crm.crm.apps.sales.models import Deal, DealParticipant, Pipeline, Stage
        from cmdop_crm.crm.apps.sales.services import configure_pipelines

        ProductionMailTests.setUp(self)
        self.bind()
        where = dict(tenant_id=self.tenant.pk, project_id=self.project.pk)
        actor = provision_intake_actor(**where)
        configure_pipelines(**where, pipelines=[{"key": "buyers", "name": "Buyers", "stages": [
            {"key": "new", "name": "New", "after_reply": "talking"},
            {"key": "talking", "name": "In conversation", "follow_up_days": [3]}]}])
        card = create_record(actor_id=actor, **where, kind="contact", name="Ann", command_id=uuid4())
        add_channel(actor_id=actor, **where, contact_id=card.id, kind="email", value="ann@example.invalid",
                    command_id=uuid4())
        pipeline = Pipeline.objects.get(project=self.project, key="buyers")
        self.deal = Deal.objects.create(tenant=self.tenant, project=self.project, pipeline=pipeline,
                                        stage=Stage.objects.get(pipeline=pipeline, key="new"), name="Ann · villa")
        DealParticipant.objects.create(project=self.project, deal=self.deal, role=DealParticipant.Role.CLIENT,
                                       contact_binding=ContactProject.objects.get(project=self.project,
                                                                                  contact_id=card.id))

    def test_a_reply_moves_the_deal_once_and_our_own_mail_does_not(self):
        self.poll([thread("a1", sender=("Owner", "OWNER@example.INVALID"))])
        self.deal.refresh_from_db()
        self.assertEqual(self.deal.stage.key, "new")
        self.poll([thread("a1", latest=LATER + 60, count=2, sender=("Ann", "ann@example.invalid"))])
        self.poll([thread("a1", latest=LATER + 60, count=2, sender=("Ann", "ann@example.invalid"))])
        self.deal.refresh_from_db()
        self.assertEqual((self.deal.stage.key, self.deal.version, self.deal.stage_evidence),
                         ("talking", 2, "They replied."))
