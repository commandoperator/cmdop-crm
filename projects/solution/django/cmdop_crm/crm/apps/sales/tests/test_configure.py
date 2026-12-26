"""Configuration through one command: plan, apply, undo, drift and blocked steps."""
import json
from copy import deepcopy
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.core.management import call_command
from django.test import TestCase

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.access.models import ProjectAccess
from cmdop_crm.access.sales import FIELDS
from cmdop_crm.crm.apps.sales import configure
from cmdop_crm.crm.apps.sales.models import Brand, FieldChoice, LeadSource, Pipeline, SchemaChange, Stage
from cmdop_crm.crm.apps.sales.reads import read_schema
from cmdop_crm.crm.apps.sales.schema import SchemaConflict, edit_stage
from cmdop_crm.crm.apps.sales.settings_api import SchemaSerializer

from .test_services import SalesServiceFixture


class ConfigureFixture(SalesServiceFixture):
    def setUp(self):
        super().setUp()
        self.where = dict(tenant_id=self.tenant.pk, project_id=self.project.pk)
        self.actor = configure.provision_config_actor(**self.where)
        lead, _ = self.intake("a")
        self.convert(lead)  # one deal on buyers / new

    def document(self):
        return configure.dump(**self.where)

    def stages(self, pipeline="buyers"):
        return {s["key"]: s for s in next(p for p in self.document()["pipelines"] if p["key"] == pipeline)["stages"]}

    def order(self, pipeline="buyers"):
        return list(Stage.objects.filter(pipeline__project=self.project, pipeline__key=pipeline)
                    .order_by("position", "key").values_list("key", flat=True))

    def with_sources(self):
        document = self.document()
        document["brands"] = [{"key": "harbour", "name": "Harbour Realty"}]
        document["sources"] = [
            {"key": "forms", "name": "Website forms", "brand": "harbour", "pipeline_key": "buyers"},
            {"key": "zoom", "name": "Zoom", "sender": "arrived", "replies": "timeline"}]
        configure.apply(**self.where, document=document)
        return document

    def source(self, key):
        return LeadSource.objects.select_related("brand").get(project=self.project, key=key)


class ConfigureTests(ConfigureFixture, TestCase):
    def test_the_account_has_the_schema_grant_and_provisioning_is_idempotent(self):
        self.assertEqual(configure.provision_config_actor(**self.where), self.actor)
        grant = ProjectAccess.objects.get(project=self.project, membership__user_id=self.actor)
        self.assertEqual(tuple(getattr(grant, f) for f in FIELDS), (True, True, True, False))

    def test_the_dump_plans_nothing_and_applies_nothing(self):
        document = self.document()
        self.assertEqual(configure.plan(**self.where, document=document).lines(), [])
        _, done, skipped = configure.apply(**self.where, document=document)
        self.assertEqual((done, skipped), ([], []))
        self.assertFalse(SchemaChange.objects.exists())

    def test_an_edit_add_and_order_apply_as_the_account_once_and_undo(self):
        document = self.document()
        buyers = next(p for p in document["pipelines"] if p["key"] == "buyers")
        first = buyers["stages"][0]["key"]
        last = buyers["stages"][-1]
        last["name"], last["weight"] = "Renamed by the agent", 33
        buyers["stages"].insert(1, {"key": "call_booked", "name": "Call booked", "weight": 20})
        lines = configure.plan(**self.where, document=document).lines()
        self.assertIn("[apply] buyers: add stage call_booked", lines)
        self.assertTrue(any(line.startswith(f"[apply] buyers/{last['key']}:") and "'Renamed by the agent'" in line for line in lines))
        result, done, skipped = configure.apply(**self.where, document=document)
        self.assertEqual((len(done), skipped), (3, []))
        self.assertEqual(self.order()[:2], [first, "call_booked"])
        self.assertEqual(self.stages()[last["key"]]["name"], "Renamed by the agent")
        self.assertEqual(set(SchemaChange.objects.values_list("actor_id", flat=True)), {self.actor})
        self.assertEqual(configure.plan(**self.where, document=document).lines(), [])
        edit = SchemaChange.objects.get(model=Stage._meta.label, created=False, changes__has_key="name")
        configure.undo(**self.where, change_id=edit.pk)
        self.assertNotEqual(self.stages()[last["key"]]["name"], "Renamed by the agent")

    def test_a_stage_left_out_is_archived_unless_deals_are_on_it(self):
        document = self.document()
        buyers = next(p for p in document["pipelines"] if p["key"] == "buyers")
        held, spare = buyers["stages"][0]["key"], buyers["stages"][1]["key"]  # the deal sits on the first
        buyers["stages"] = buyers["stages"][2:]
        if not any(s.get("outcome", "open") == "open" for s in buyers["stages"]):
            buyers["stages"].append({"key": "working", "name": "Working"})
        result, done, skipped = configure.apply(**self.where, document=document)
        self.assertTrue(Stage.objects.get(pipeline__key="buyers", pipeline__project=self.project, key=spare).archived)
        self.assertFalse(Stage.objects.get(pipeline__key="buyers", pipeline__project=self.project, key=held).archived)
        self.assertEqual([s.says for s in skipped if s.blocked], [f"buyers/{held}: not in the configuration, archive"])

    def test_a_change_made_elsewhere_is_drift_and_kept_unless_overwritten(self):
        document = self.document()
        key = next(p for p in document["pipelines"] if p["key"] == "buyers")["stages"][-1]["key"]
        self.sales(self.project, change=True, final=True)
        edit_stage(**self.scope, pipeline_key="buyers", stage_key=key, values={"weight": 77}, command_id=uuid4())
        steps = configure.plan(**self.where, document=document).steps
        self.assertEqual(len(steps), 1)
        self.assertIn("changed in the database by", steps[0].drift)
        configure.apply(**self.where, document=document)
        self.assertEqual(self.stages()[key]["weight"], 77)
        configure.apply(**self.where, document=document, overwrite=True)
        self.assertNotEqual(self.stages()[key].get("weight", 0), 77)

    def test_choices_are_added_relabelled_ordered_and_retired_never_deleted(self):
        document = self.document()
        document["choices"] = {"area": [{"key": "north_bay", "label": "North Bay"}, {"key": "old_town", "label": "Old Town"}]}
        configure.apply(**self.where, document=document)
        document["choices"]["area"] = [{"key": "old_town", "label": "The Old Town"}]
        lines = configure.plan(**self.where, document=document).lines()
        self.assertIn("[apply] area/north_bay: not in the configuration, retire", lines)
        configure.apply(**self.where, document=document)
        rows = {c.key: c for c in FieldChoice.objects.filter(project=self.project, field="area")}
        self.assertEqual((rows["old_town"].label, rows["old_town"].position, rows["north_bay"].enabled), ("The Old Town", 0, False))
        self.assertEqual(self.document()["choices"]["area"][1], {"key": "north_bay", "label": "North Bay", "enabled": False})

    def test_a_new_pipeline_is_created_with_its_stages(self):
        document = self.document()
        document["pipelines"].append({"key": "rentals", "name": "Rentals", "stages": [
            {"key": "new", "name": "New rental"}, {"key": "let", "name": "Let", "outcome": "won", "weight": 100}]})
        self.assertIn("[apply] new pipeline rentals with 2 stages", configure.plan(**self.where, document=document).lines())
        configure.apply(**self.where, document=document)
        self.assertEqual(self.order("rentals"), ["new", "let"])
        self.assertTrue(Pipeline.objects.filter(project=self.project, key="rentals").exists())

    def test_a_bad_document_changes_nothing(self):
        for document in ({"stages": []}, {"pipelines": [{"key": "x", "name": "X", "stages": []}]},
                         {"choices": {"colour": []}}, {"choices": {"area": [{"key": "a"}]}}):
            with self.assertRaises(ValueError):
                configure.plan(**self.where, document=document)

    def test_the_command_plans_from_a_file_and_applies_on_request(self):
        document = self.document()
        changed = deepcopy(document)
        changed["choices"] = {"product": [{"key": "land", "label": "Land plot"}]}
        args = ["configure", "--tenant", str(self.tenant.pk), "--project", str(self.project.pk)]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "sales.json"
            path.write_text(json.dumps(changed))
            out = StringIO()
            call_command(*args, "--file", str(path), stdout=out)
            self.assertIn("[apply] product: add choice land", out.getvalue())
            self.assertFalse(FieldChoice.objects.filter(project=self.project).exists())
            out = StringIO()
            call_command(*args, "--file", str(path), "--apply", stdout=out)
            self.assertIn("1 applied, 0 skipped", out.getvalue())
            toml = Path(folder) / "sales.toml"
            toml.write_text('[[choices.product]]\nkey = "land"\nlabel = "Land plot"\n')
            out = StringIO()
            call_command(*args, "--file", str(toml), stdout=out)
            self.assertEqual(out.getvalue().strip(), "nothing to change")  # what it does not name stays as it is
        out = StringIO()
        call_command(*args, "--dump", stdout=out)
        self.assertEqual(json.loads(out.getvalue())["choices"]["product"], [{"key": "land", "label": "Land plot"}])


class ConfigureSourcesTests(ConfigureFixture, TestCase):
    """Brands, lead sources and a pipeline's follow-up bands go the same way."""
    def test_brands_and_sources_are_added_changed_and_switched_off_never_removed(self):
        document = self.with_sources()
        self.assertEqual((self.source("forms").brand.key, self.source("zoom").position), ("harbour", 1))
        document["sources"] = [{"key": "zoom", "name": "Zoom", "sender": "arrived", "replies": "timeline"},
                               {"key": "forms", "name": "Website forms", "reply_standard": "Thank them, offer a call."}]
        document["brands"] = []
        result = configure.plan(**self.where, document=document)
        self.assertEqual([s.says for s in result.steps if s.blocked], ["brand/harbour: not in the configuration"])
        configure.apply(**self.where, document=document)
        forms = self.source("forms")
        self.assertEqual((forms.position, forms.reply_standard, forms.brand.key), (1, "Thank them, offer a call.", "harbour"))
        document["sources"] = document["sources"][1:]
        configure.apply(**self.where, document=document)
        self.assertEqual((self.source("zoom").enabled, self.source("zoom").position), (False, 1))
        self.assertTrue(Brand.objects.filter(project=self.project, key="harbour").exists())
        self.assertEqual(self.document()["sources"][1], {"key": "zoom", "name": "Zoom", "sender": "arrived",
                                                         "replies": "timeline", "enabled": False})

    def test_a_source_change_undoes_and_a_new_brand_stays(self):
        document = self.with_sources()
        document["sources"][0]["reply_standard"] = "Short and warm."
        configure.apply(**self.where, document=document)
        change = SchemaChange.objects.filter(model=LeadSource._meta.label, changes__has_key="reply_standard").get()
        configure.undo(**self.where, change_id=change.pk)
        self.assertEqual(self.source("forms").reply_standard, "")
        added = SchemaChange.objects.get(model=Brand._meta.label, created=True)
        with self.assertRaises(SchemaConflict):
            configure.undo(**self.where, change_id=added.pk)
        added = SchemaChange.objects.get(model=LeadSource._meta.label, created=True, row=str(self.source("zoom").pk))
        configure.undo(**self.where, change_id=added.pk)
        self.assertFalse(self.source("zoom").enabled)

    def test_the_source_rules_hold(self):
        document = self.with_sources()
        document["sources"][1]["autopilot"] = True  # a timeline source never drafts
        with self.assertRaises(SchemaConflict):
            configure.apply(**self.where, document=document)
        self.assertFalse(self.source("zoom").autopilot)
        document["sources"][1].pop("autopilot")
        document["sources"].append({"key": "listings", "name": "Listings", "brand": "nobody"})
        with self.assertRaises(ValueError):
            configure.apply(**self.where, document=document)
        for bad in ({"sources": [{"key": "x", "name": "X", "position": 3}]}, {"brands": [{"key": "b", "colour": "red"}]}):
            with self.assertRaises(ValueError):
                configure.plan(**self.where, document=bad)

    def test_follow_up_bands_are_set_and_undone(self):
        document = self.document()
        buyers = next(p for p in document["pipelines"] if p["key"] == "buyers")
        buyers["follow_up_bands"] = [[60, 21], [1, 90]]
        configure.apply(**self.where, document=document)
        pipeline = Pipeline.objects.get(project=self.project, key="buyers")
        self.assertEqual(pipeline.follow_up_bands, [[60, 21], [1, 90]])
        configure.undo(**self.where, change_id=SchemaChange.objects.get(model=Pipeline._meta.label).pk)
        pipeline.refresh_from_db()
        self.assertNotEqual(pipeline.follow_up_bands, [[60, 21], [1, 90]])
        buyers["follow_up_bands"] = [[1, 90], [60, 21]]
        with self.assertRaises(ValueError):
            configure.apply(**self.where, document=document)


class SettingsReadTests(ConfigureFixture, TestCase):
    """Settings reads the configuration and who changed it, by hand or through the file."""

    def test_settings_reads_the_configuration_and_its_history(self):
        self.with_sources()
        self.sales(self.project, change=True, final=True)
        key = self.order()[-1]
        edit_stage(**self.scope, pipeline_key="buyers", stage_key=key, values={"weight": 77}, command_id=uuid4())
        schema = read_schema(**self.scope)
        self.assertEqual([(b.key, b.name) for b in schema.brands], [("harbour", "Harbour Realty")])
        self.assertEqual([(s.key, s.brand, s.position) for s in schema.sources], [("forms", "harbour", 0),
                                                                                 ("zoom", None, 1)])
        by_hand, *configured = schema.changes
        self.assertEqual((by_hand.by, by_hand.subject, by_hand.key, by_hand.changes["weight"][1]),
                         ("person", "stage", f"buyers/{key}", 77))
        self.assertEqual({(c.by, c.who) for c in configured}, {("configuration", "The configuration file")})
        self.assertEqual({(c.subject, c.key, c.created) for c in configured},
                         {("brand", "harbour", True), ("source", "forms", True), ("source", "zoom", True)})
        data = SchemaSerializer(schema).data
        self.assertEqual(data["sources"][0]["pipelineKey"], "buyers")
        self.assertEqual((data["changes"][0]["by"], data["changes"][0]["reversesId"]), ("person", None))
        configure.undo(**self.where, change_id=by_hand.id)
        undone = read_schema(**self.scope).changes
        self.assertEqual((undone[0].by, undone[0].reverses_id, undone[1].undone), ("configuration", by_hand.id, True))
