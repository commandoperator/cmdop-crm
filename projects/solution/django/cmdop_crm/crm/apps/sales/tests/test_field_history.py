"""Field history, undo, and no deletes."""
import re
from datetime import date
from pathlib import Path
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.test import TestCase

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.services import VersionConflict
from cmdop_crm.crm.apps.sales.models import Deal, FieldChange, Lead
from cmdop_crm.crm.apps.sales.reads import list_field_changes
from cmdop_crm.crm.apps.sales.services import set_deal_fields, set_next_follow_up, undo_field_change

from .test_services import SalesServiceFixture

APPS = Path(__file__).resolve().parents[4]  # the top-level apps folder


class FieldHistoryTests(SalesServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        lead, _ = self.intake("a")
        self.deal_id = self.convert(lead).deal_id

    def version(self):
        return Deal.objects.get(pk=self.deal_id).version

    def edit(self, **values):
        return set_deal_fields(**self.scope, deal_id=self.deal_id, values=values, expected_version=self.version(),
                               command_id=uuid4())

    def undo(self, change, version=None):
        return undo_field_change(**self.scope, change_id=change.pk,
                                 expected_version=version if version is not None else self.version(),
                                 command_id=uuid4())

    def history(self):
        return list_field_changes(**self.scope, deal_id=self.deal_id)[0]

    def test_an_edit_records_who_what_and_from_what_and_undo_restores_it(self):
        self.edit(close_probability=40, probability_reason="Asked for the data room")
        row = self.history()[0]
        self.assertEqual((row.actor_id, row.changes), (self.user.pk, {
            "close_probability": [None, 40], "probability_reason": ["", "Asked for the data room"]}))
        self.undo(FieldChange.objects.get(pk=row.id))
        deal = Deal.objects.get(pk=self.deal_id)
        self.assertEqual((deal.close_probability, deal.probability_reason), (None, ""))
        latest, first = self.history()[:2]
        self.assertEqual((latest.reverses_id, first.undone), (row.id, True))
        with self.assertRaises(VersionConflict):  # once only
            self.undo(FieldChange.objects.get(pk=row.id))

    def test_a_later_change_must_be_undone_first(self):
        self.edit(area="North Bay")
        first = FieldChange.objects.filter(deal_id=self.deal_id).latest("id")
        self.edit(area="Old Town")
        second = FieldChange.objects.filter(deal_id=self.deal_id).latest("id")
        with self.assertRaises(VersionConflict):
            self.undo(first)
        self.undo(second)
        self.undo(first)
        self.assertEqual(Deal.objects.get(pk=self.deal_id).area, "")

    def test_every_writer_leaves_history_and_the_stage_keeps_its_own_undo(self):
        set_next_follow_up(**self.scope, deal_id=self.deal_id, on=date(2027, 1, 5), expected_version=self.version(),
                           command_id=uuid4())
        follow_up = FieldChange.objects.filter(deal_id=self.deal_id).latest("id")
        self.assertEqual(follow_up.changes, {"next_follow_up_on": ["2026-12-11", "2027-01-05"]})
        self.undo(follow_up)
        self.assertEqual(Deal.objects.get(pk=self.deal_id).next_follow_up_on, date(2026, 12, 11))
        self.move(self.deal_id, "viewing", self.version())
        moved = FieldChange.objects.filter(deal_id=self.deal_id).latest("id")
        self.assertIn("stage", moved.changes)
        with self.assertRaises(ValueError):
            self.undo(moved)

    def test_lead_status_history_and_undo(self):
        lead_id, _ = self.intake("b")
        self.status(lead_id, "spam", 1)
        change = FieldChange.objects.get(lead_id=lead_id)
        self.assertEqual(change.changes, {"status": ["new", "spam"]})
        self.undo(change, version=2)
        self.assertEqual(Lead.objects.get(pk=lead_id).status, "new")
        self.assertEqual(len(list_field_changes(**self.scope, lead_id=lead_id)[0]), 2)

    def test_next_step_is_the_owners_and_other_fields_are_refused(self):
        with self.assertRaises(AccessUnavailable):
            self.edit(next_step="Send the villa pack")
        self.sales(self.project, change=True, final=True)
        self.edit(next_step="Send the villa pack")
        for values in ({"stage": "offer"}, {"next_follow_up_on": date(2027, 1, 1)}, {"close_probability": 0}, {}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.edit(**values)
        with self.assertRaises(AccessUnavailable):
            list_field_changes(**(self.scope | {"project_id": self.sibling.pk}), deal_id=self.deal_id)

    def test_business_records_are_never_deleted(self):
        # The bin is a state (spam, lost, a retired channel, a switched-off binding), never a delete.
        for module in ("crm/apps/sales", "crm/apps/contacts", "crm/apps/inquiry_contacts", "access"):
            paths = list((APPS / module).glob("*.py"))
            self.assertGreater(len(paths), 3, module)  # a wrong folder must fail, not pass on nothing
            for path in paths:
                with self.subTest(path=path.name):
                    self.assertIsNone(re.search(r"\.delete\(", path.read_text()), path)
