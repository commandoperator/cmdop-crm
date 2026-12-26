"""Deal follow-ups as the desk's `followup` source: open deals with a day, earliest first, scoped."""
from datetime import date
from unittest import SkipTest

from django.apps import apps
from django.test import TestCase

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.sales.models import DealParticipant
from cmdop_crm.crm.apps.sales.reads import FOLLOW_UP_LIMIT, list_follow_ups

from .test_services import SalesServiceFixture


class FollowUpReadTests(SalesServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.closed = self.buyers.stages.create(key="closed", name="Closed", outcome="won", weight=100, position=9)
        self.late = self.deal(name="Dakota Reyes · plot", stage=self.viewing, next_follow_up_on=date(2026, 12, 3))
        self.soon = self.deal(name="Riley Hart · home", next_follow_up_on=date(2026, 12, 11))
        self.deal(name="Blair Sutton · villa")  # no day: not a follow-up
        self.deal(name="Jamie Cole · villa", stage=self.closed, next_follow_up_on=date(2026, 12, 1))  # won: owes nothing
        DealParticipant.objects.create(project=self.project, deal=self.late, contact_binding=self.person, role="referrer")
        DealParticipant.objects.create(project=self.project, deal=self.late, contact_binding=self.person, role="client")

    def read(self, **scope):
        return list_follow_ups(**(self.scope | scope))

    def test_open_deals_with_a_day_earliest_first_with_their_client(self):
        page = self.read()
        self.assertFalse(page.truncated)
        self.assertEqual([(i.deal_id, i.due_on, i.stage) for i in page.items],
                         [(self.late.pk, date(2026, 12, 3), "viewing"), (self.soon.pk, date(2026, 12, 11), "new")])
        first, second = page.items
        self.assertEqual((first.contact_id, first.contact_name, first.pipeline, first.version),
                         (self.person.contact_id, "Dakota Reyes", "buyers", 1))
        self.assertEqual((second.contact_id, second.contact_name), (None, None))

    def test_an_inactive_client_is_not_named(self):
        DealParticipant.objects.filter(deal=self.late).update(active=False)
        self.assertEqual(self.read().items[0].contact_id, None)

    def test_a_cap_sets_truncated(self):
        page = self.read(limit=1)
        self.assertEqual(([i.deal_id for i in page.items], page.truncated), ([self.late.pk], True))
        for limit in (0, FOLLOW_UP_LIMIT + 1, "1", True):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                self.read(limit=limit)

    def test_only_the_sales_grant_of_this_project_reads(self):
        with self.assertRaises(AccessUnavailable):
            self.read(project_id=self.sibling.pk)
        self.sales(self.project, read=False)
        with self.assertRaises(AccessUnavailable):
            self.read()
