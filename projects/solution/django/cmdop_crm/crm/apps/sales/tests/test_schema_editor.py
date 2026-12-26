"""The owner's stage and choice editor."""
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.test import TestCase

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.sales.models import Deal, SchemaChange, Stage
from cmdop_crm.crm.apps.sales.reads import read_schema
from cmdop_crm.crm.apps.sales.schema import (SchemaConflict, add_stage, edit_stage, reorder_stages, save_choice,
                                        undo_schema_change)
from cmdop_crm.crm.apps.sales.services import configure_pipelines, set_deal_fields

from .test_services import SalesServiceFixture


class SchemaEditorTests(SalesServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.sales(self.project, change=True, final=True)
        lead, _ = self.intake("a")
        self.deal_id = self.convert(lead).deal_id  # on buyers / new

    def run_(self, command, **fields):
        return command(**self.scope, command_id=uuid4(), **fields)

    def undo(self, change_id):
        return self.run_(undo_schema_change, change_id=change_id)

    def stage(self, key, pipeline="buyers"):
        return Stage.objects.get(pipeline__project=self.project, pipeline__key=pipeline, key=key)

    def edit_deal(self, **values):
        return set_deal_fields(**self.scope, deal_id=self.deal_id, values=values,
                               expected_version=Deal.objects.get(pk=self.deal_id).version, command_id=uuid4())

    def test_a_stage_edit_is_recorded_and_undone_and_is_the_owners(self):
        change = self.run_(edit_stage, pipeline_key="buyers", stage_key="viewing",
                           values={"name": "Site visit", "weight": 55, "follow_up_days": [1, 6], "owner_only": True})
        self.assertEqual((self.stage("viewing").name, self.stage("viewing").weight), ("Site visit", 55))
        self.assertEqual(SchemaChange.objects.get(pk=change).changes["name"], ["Viewing", "Site visit"])
        self.undo(change)
        viewing = self.stage("viewing")
        self.assertEqual((viewing.name, viewing.weight, viewing.follow_up_days, viewing.owner_only),
                         ("Viewing", 40, [], False))
        with self.assertRaises(SchemaConflict):
            self.undo(change)
        self.sales(self.project, change=True)
        with self.assertRaises(AccessUnavailable):
            self.run_(edit_stage, pipeline_key="buyers", stage_key="viewing", values={"name": "Visit"})

    def test_add_reorder_and_archive_keep_every_deal_where_it_is(self):
        added = self.run_(add_stage, pipeline_key="buyers", key="call_booked", name="Call booked", weight=20)
        self.run_(reorder_stages, pipeline_key="buyers", keys=["new", "call_booked", "viewing"])
        self.assertEqual([s.key for s in read_schema(**self.scope).pipelines[0].stages],
                         ["new", "call_booked", "viewing"])
        self.move(self.deal_id, "call_booked", Deal.objects.get(pk=self.deal_id).version)
        with self.assertRaises(SchemaConflict):  # undoing the addition would strand the deal
            self.undo(added)
        with self.assertRaises(SchemaConflict):
            self.run_(edit_stage, pipeline_key="buyers", stage_key="call_booked", values={"outcome": "lost"})
        self.move(self.deal_id, "new", Deal.objects.get(pk=self.deal_id).version)
        self.undo(added)
        self.assertTrue(self.stage("call_booked").archived)
        with self.assertRaises(ValueError):
            self.move(self.deal_id, "call_booked", Deal.objects.get(pk=self.deal_id).version)
        schema = read_schema(**self.scope).pipelines[0]
        self.assertEqual([(s.key, s.archived, s.deals) for s in schema.stages],
                         [("new", False, 1), ("call_booked", True, 0), ("viewing", False, 0)])

    def test_a_pipeline_keeps_an_open_stage(self):
        self.run_(edit_stage, pipeline_key="sellers", stage_key="viewing", values={"archived": True})
        with self.assertRaises(SchemaConflict):
            self.run_(edit_stage, pipeline_key="sellers", stage_key="new", values={"archived": True})
        with self.assertRaises(SchemaConflict):
            self.run_(edit_stage, pipeline_key="buyers", stage_key="new", values={"archived": True})  # a deal is there

    def test_choices_bind_the_field_and_a_retired_one_stays_where_it_is(self):
        self.edit_deal(budget_band="anything goes")  # no list yet: free text
        for key, label in (("1-2m", "$1–2M"), ("2-5m", "$2–5M")):
            self.run_(save_choice, field="budget_band", key=key, label=label)
        with self.assertRaises(ValueError):
            self.edit_deal(budget_band="3m")
        self.edit_deal(budget_band="1-2m")
        retired = self.run_(save_choice, field="budget_band", key="1-2m", enabled=False)
        self.edit_deal(budget_band="1-2m", area="North Bay")  # what the deal holds stays valid
        lead, _ = self.intake("b")
        other = self.convert(lead).deal_id
        with self.assertRaises(ValueError):
            set_deal_fields(**self.scope, deal_id=other, values={"budget_band": "1-2m"},
                            expected_version=Deal.objects.get(pk=other).version, command_id=uuid4())
        self.undo(retired)
        set_deal_fields(**self.scope, deal_id=other, values={"budget_band": "1-2m"},
                        expected_version=Deal.objects.get(pk=other).version, command_id=uuid4())
        self.run_(save_choice, field="product", key="villa", label="Villa")
        with self.assertRaises(ValueError):
            self.edit_deal(product=["villa", "yacht"])
        self.edit_deal(product=["villa"])
        self.assertEqual([(c.field, c.key, c.enabled) for c in read_schema(**self.scope).choices],
                         [("budget_band", "1-2m", True), ("budget_band", "2-5m", True), ("product", "villa", True)])

    def test_a_reseed_adds_what_is_missing_and_keeps_the_owners_edits(self):
        pipelines = [{"key": "buyers", "name": "Buyers", "stages": [
            {"key": "new", "name": "New lead"}, {"key": "data_room", "name": "Data room"}]}]
        configure_pipelines(tenant_id=self.tenant.pk, project_id=self.project.pk, pipelines=pipelines)
        self.run_(edit_stage, pipeline_key="buyers", stage_key="new", values={"name": "Inquiry"})
        configure_pipelines(tenant_id=self.tenant.pk, project_id=self.project.pk, pipelines=pipelines)
        self.assertEqual(self.stage("new").name, "Inquiry")
        keys = [s.key for s in read_schema(**self.scope).pipelines[0].stages]
        self.assertEqual(keys[:2], ["new", "viewing"])  # the fixture's own, then the configured one, appended
        self.assertIn("data_room", keys)
        configure_pipelines(tenant_id=self.tenant.pk, project_id=self.project.pk, pipelines=[
            {"key": "buyers", "name": "Buyers", "stages": [{"key": "brand_new", "name": "Brand new"}]}])
        self.assertEqual([s.key for s in read_schema(**self.scope).pipelines[0].stages][-1], "brand_new")
