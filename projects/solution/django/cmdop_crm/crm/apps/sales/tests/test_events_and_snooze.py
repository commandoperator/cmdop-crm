"""Engine events and snoozes on the sales side."""
from datetime import date
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.test import TestCase
from django.utils import timezone

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.access.directory import set_directory_access
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.models import ContactRestriction
from cmdop_crm.crm.apps.sales.events import clear_snooze, emit, emit_due_follow_ups, list_events, snooze_item
from cmdop_crm.crm.apps.sales.models import EngineEvent
from cmdop_crm.crm.brief import read_morning_brief
from cmdop_crm.crm.obligations import read_obligations

from .test_services import SalesServiceFixture

FRIDAY, MONDAY, LATER = date(2026, 12, 11), date(2026, 12, 14), date(2026, 12, 21)


class EventTests(SalesServiceFixture, TestCase):
    def test_a_new_lead_is_one_event_read_from_a_cursor(self):
        lead, _ = self.intake("a")
        self.intake("a")  # a replay is no new event
        events, cursor = list_events(**self.scope)
        self.assertEqual([(e.kind, e.ref) for e in events], [("new_lead", str(lead))])
        self.assertEqual(list_events(**self.scope, after_id=cursor), ([], cursor))
        self.sales(self.project, read=False)
        with self.assertRaises(AccessUnavailable):  # no sales grant and no mail route here
            list_events(**self.scope)

    def test_follow_up_due_once_per_day_and_never_for_a_blocked_client(self):
        lead, _ = self.intake("a")
        deal_id = self.convert(lead).deal_id  # due Friday 11 December
        sweep = lambda day: emit_due_follow_ups(tenant_id=self.tenant.pk, project_id=self.project.pk, today=day)
        self.assertEqual((sweep(date(2026, 12, 10)), sweep(FRIDAY), sweep(FRIDAY), sweep(MONDAY)), (0, 1, 0, 0))
        self.assertEqual(EngineEvent.objects.get(kind="follow_up_due").ref, str(deal_id))
        other, _ = self.intake("b", email="b@example.invalid")
        self.convert(other, follow_up_on=MONDAY)
        ContactRestriction.objects.create(tenant=self.tenant, contact_id=self.person.contact_id, flag="contact",
                                          source_position=1, source_blocked=True, blocked=True, revision=1)
        self.assertEqual(sweep(MONDAY), 0)

    def test_a_reply_is_seen_only_by_readers_of_its_route(self):
        emit(project_id=self.project.pk, kind="reply_received", ref="1", dedupe="1:1", at=timezone.now(),
             route_id=uuid4())
        self.assertEqual(list_events(**self.scope)[0], [])  # no mail route is readable in this profile's fixture


class SnoozeTests(SalesServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        lead, _ = self.intake("a")
        self.deal_id = self.convert(lead).deal_id  # follow-up due Friday
        self.item = f"deals:{self.deal_id}"

    def desk(self, today):
        return read_obligations(**self.scope, today=today)

    def test_a_snoozed_item_leaves_the_lists_and_comes_back_on_top_on_its_day(self):
        lead, _ = self.intake("b", email="b@example.invalid")
        self.convert(lead, follow_up_on=date(2026, 12, 1))  # due earlier: normally above ours
        snooze_item(**self.scope, item=self.item, until=MONDAY)
        self.assertNotIn(self.item, [i.id for i in self.desk(FRIDAY).items])
        monday = self.desk(MONDAY)
        self.assertEqual((monday.items[0].id, monday.woken), (self.item, frozenset({self.item})))
        self.assertTrue(clear_snooze(**self.scope, item=self.item))
        self.assertEqual(self.desk(MONDAY).woken, frozenset())
        self.assertFalse(clear_snooze(**self.scope, item=self.item))

    def test_a_snooze_is_personal_and_a_new_one_replaces_the_old(self):
        snooze_item(**self.scope, item=self.item, until=MONDAY)
        snooze_item(**self.scope, item=self.item, until=LATER)
        self.assertNotIn(self.item, [i.id for i in self.desk(MONDAY).items])
        self.assertIn(self.item, [i.id for i in self.desk(LATER).items])

    def test_leads_in_the_brief_snooze_too_and_bad_input_is_refused(self):
        lead, _ = self.intake("c", email="c@example.invalid")
        snooze_item(**self.scope, item=f"lead:{lead}", until=LATER)
        brief = {s.key: s for s in read_morning_brief(**self.scope, today=date(2026, 12, 9)).sections}
        self.assertNotIn(lead, [r.id for r in brief["new_leads"].items])
        for item, until in (("deal:1", MONDAY), ("lead:x y", MONDAY), (self.item, "2026-12-14")):
            with self.subTest(item=item), self.assertRaises(ValueError):
                snooze_item(**self.scope, item=item, until=until)
        set_directory_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk,
                             read=False, create=False)
        with self.assertRaises(AccessUnavailable):
            snooze_item(**self.scope, item=self.item, until=MONDAY)
