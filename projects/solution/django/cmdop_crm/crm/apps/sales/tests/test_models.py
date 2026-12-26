"""Leads and Deals on PostgreSQL: every edge stays inside one project, and the audit row keeps its shape."""
from datetime import date
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase
from django.utils import timezone

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.crm.apps.contacts.models import ContactProject
from cmdop_crm.crm.apps.contacts.tests.test_directory import DirectoryFixture
from cmdop_crm.crm.apps.sales.models import Deal, DealParticipant, Lead, Pipeline, Stage, StageChange


class SalesFixture(DirectoryFixture):
    def setUp(self):
        super().setUp()
        self.grant(self.sibling)
        self.buyers, self.new, self.viewing = self.pipeline(self.project)
        self.sellers, self.listed, _ = self.pipeline(self.project, key="sellers")
        self.other_buyers, self.other_new, _ = self.pipeline(self.sibling)
        self.person = self.binding(self.project, "Dakota Reyes")
        self.elsewhere = self.binding(self.sibling, "Blair Sutton")

    def pipeline(self, project, key="buyers"):
        pipeline = Pipeline.objects.create(tenant=project.tenant, project=project, key=key, name=key.title())
        first = Stage.objects.create(pipeline=pipeline, key="new", name="New", position=0, weight=10)
        second = Stage.objects.create(pipeline=pipeline, key="viewing", name="Viewing", position=1, weight=40)
        return pipeline, first, second

    def binding(self, project, name):
        card = self.create(name=name, project_id=project.pk)
        return ContactProject.objects.get(project=project, contact_id=card.id)

    def deal(self, **changes):
        fields = dict(tenant=self.tenant, project=self.project, name="Dakota Reyes · plot",
                      pipeline=self.buyers, stage=self.new) | changes
        return Deal.objects.create(**fields)

    def lead(self, **changes):
        fields = dict(tenant=self.tenant, project=self.project, name="Morgan Lee",
                      received_at=timezone.now(), status="new") | changes
        return Lead.objects.create(**fields)

    def refused(self, make):
        with self.assertRaises(IntegrityError), transaction.atomic():
            make()


class SalesConstraintTests(SalesFixture, TestCase):
    def test_a_deal_and_its_pipeline_and_stage_share_one_project(self):
        deal = self.deal(next_follow_up_on=date(2026, 12, 3), product=["plot"], close_probability=65)
        self.assertEqual((deal.version, deal.stage.pipeline_id), (1, self.buyers.pk))
        self.refused(lambda: self.deal(pipeline=self.other_buyers, stage=self.other_new))
        self.refused(lambda: self.deal(stage=self.listed))
        self.refused(lambda: self.deal(tenant=self.foreign_tenant))
        self.refused(lambda: self.deal(close_probability=101))
        self.refused(lambda: self.deal(name=""))

    def test_a_pipeline_belongs_to_its_project_tenant_and_stages_are_configured_rows(self):
        self.refused(lambda: Pipeline.objects.create(tenant=self.foreign_tenant, project=self.project, key="x", name="X"))
        self.refused(lambda: Pipeline.objects.create(tenant=self.tenant, project=self.project, key="buyers", name="Again"))
        self.refused(lambda: Stage.objects.create(pipeline=self.buyers, key="new", name="Again"))
        self.refused(lambda: Stage.objects.create(pipeline=self.buyers, key="won", name="Won", weight=101))
        Stage.objects.create(pipeline=self.buyers, key="contract", name="Contract", outcome=Stage.Outcome.WON, weight=100)

    def test_a_lead_links_only_a_contact_and_a_deal_of_its_own_project(self):
        deal = self.deal()
        lead = self.lead(contact_binding=self.person, deal=deal, intake_email="morgan@example.invalid")
        self.assertEqual(list(deal.leads.all()), [lead])
        self.refused(lambda: self.lead(contact_binding=self.elsewhere))
        other = Deal.objects.create(tenant=self.tenant, project=self.sibling, name="Elsewhere",
                                    pipeline=self.other_buyers, stage=self.other_new)
        self.refused(lambda: self.lead(deal=other))
        self.refused(lambda: self.lead(status=""))
        self.refused(lambda: self.lead(tenant=self.foreign_tenant))

    def test_the_same_submission_is_one_lead_per_project(self):
        self.lead(intake_key="form:42")
        self.refused(lambda: self.lead(intake_key="form:42"))
        self.lead(project=self.sibling, intake_key="form:42")
        self.lead(intake_key=None)
        self.lead(intake_key=None)

    def test_the_import_key_is_unique_per_tenant_and_comes_in_pairs(self):
        self.lead(source_collection="collection://leads", source_page="page-1")
        self.refused(lambda: self.lead(source_collection="collection://leads", source_page="page-1"))
        self.refused(lambda: self.lead(source_page="page-2"))
        self.refused(lambda: self.deal(source_collection="collection://deals"))

    def test_a_contact_may_hold_several_roles_but_each_role_once(self):
        deal = self.deal()
        DealParticipant.objects.create(project=self.project, deal=deal, contact_binding=self.person, role="client")
        DealParticipant.objects.create(project=self.project, deal=deal, contact_binding=self.person, role="referrer")
        self.refused(lambda: DealParticipant.objects.create(project=self.project, deal=deal,
                                                            contact_binding=self.person, role="client"))
        self.refused(lambda: DealParticipant.objects.create(project=self.project, deal=deal,
                                                            contact_binding=self.person, role="friend"))
        self.refused(lambda: DealParticipant.objects.create(project=self.project, deal=deal,
                                                            contact_binding=self.elsewhere, role="lawyer"))
        self.refused(lambda: DealParticipant.objects.create(project=self.sibling, deal=deal,
                                                            contact_binding=self.elsewhere, role="lawyer"))
        self.assertEqual(sorted(deal.participants.values_list("role", flat=True)), ["client", "referrer"])

    def test_a_stage_change_needs_evidence_one_version_step_and_a_real_move(self):
        deal = self.deal()
        row = dict(project=self.project, deal=deal, actor=self.user, payload_digest="0" * 64,
                   from_stage=self.new, to_stage=self.viewing, from_version=1, to_version=2,
                   evidence="Booked two viewings by phone on Monday")
        first = StageChange.objects.create(command_id=uuid4(), **row)
        self.refused(lambda: StageChange.objects.create(**(row | {"command_id": first.command_id})))
        self.refused(lambda: StageChange.objects.create(command_id=uuid4(), **(row | {"evidence": ""})))
        self.refused(lambda: StageChange.objects.create(command_id=uuid4(), **(row | {"to_version": 3})))
        self.refused(lambda: StageChange.objects.create(command_id=uuid4(), **(row | {"to_stage": self.new})))
        self.refused(lambda: StageChange.objects.create(command_id=uuid4(), **(row | {"project": self.sibling})))
        undo = StageChange.objects.create(command_id=uuid4(), **(row | {
            "from_stage": self.viewing, "to_stage": self.new, "from_version": 2, "to_version": 3,
            "evidence": "Undo: moved by mistake", "reverses": first}))
        self.assertEqual(first.reversed_by, undo)
        self.refused(lambda: StageChange.objects.create(command_id=uuid4(), **(row | {
            "from_version": 3, "to_version": 4, "evidence": "Second undo", "reverses": first})))

    def test_records_are_protected_not_cascaded(self):
        deal = self.deal()
        self.lead(deal=deal)
        for record in (deal, self.buyers, self.new):
            with self.assertRaises(ProtectedError), transaction.atomic():
                record.delete()
