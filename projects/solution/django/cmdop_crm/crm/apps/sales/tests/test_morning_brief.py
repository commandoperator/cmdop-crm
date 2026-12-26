"""The morning brief and its two new sales reads."""
from datetime import date, timedelta
from unittest import SkipTest

from django.apps import apps
from django.test import TestCase

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.sales.models import Deal
from cmdop_crm.crm.apps.sales.reads import list_new_leads, list_review_deals
from cmdop_crm.crm.apps.sales.services import configure_lead_sources
from cmdop_crm.crm.brief import SECTIONS, read_morning_brief

from .test_services import RECEIVED, SalesServiceFixture

WEDNESDAY, FRIDAY, MONDAY = date(2026, 12, 9), date(2026, 12, 11), date(2026, 12, 14)


class MorningBriefTests(SalesServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        configure_lead_sources(tenant_id=self.tenant.pk, project_id=self.project.pk, brands=[], sources=[
            {"key": "portal", "name": "Portal", "sender": "arrived"}])

    def brief(self, today):
        return {s.key: s for s in read_morning_brief(**self.scope, today=today).sections}

    def test_new_leads_since_yesterday_without_the_held_ones(self):
        old, _ = self.intake("old", source="portal", received_at=RECEIVED - timedelta(days=3))
        new, _ = self.intake("new", source="portal")
        later, _ = self.intake("later", source="portal", email="b@example.invalid",
                               received_at=RECEIVED + timedelta(hours=2))
        held, _ = self.intake("held", source="somewhere")
        rows, truncated = list_new_leads(**self.scope, since=WEDNESDAY - timedelta(days=1))
        self.assertEqual(([r.id for r in rows], truncated), ([new, later], False))
        brief = self.brief(WEDNESDAY)
        self.assertEqual([r.id for r in brief["new_leads"].items], [new, later])
        self.assertEqual([h.card.id for h in brief["held"].items], [held])
        self.assertNotIn(old, [r.id for r in brief["new_leads"].items])

    def test_follow_ups_split_into_today_and_gone_quiet_and_the_review_is_on_mondays(self):
        lead, _ = self.intake("a")
        deal_id = self.convert(lead).deal_id  # follow-up on Friday 11 December
        friday = self.brief(FRIDAY)
        self.assertEqual(([i.deal_id for i in friday["follow_ups_today"].items], friday["gone_quiet"].items),
                         ([deal_id], []))
        self.assertEqual((friday["review"].available, friday["review"].items), (True, []))
        monday = self.brief(MONDAY)
        self.assertEqual((monday["follow_ups_today"].items, [i.deal_id for i in monday["gone_quiet"].items]),
                         ([], [deal_id]))
        self.assertEqual([d.deal_id for d in monday["review"].items], [deal_id])
        Deal.objects.filter(pk=deal_id).update(close_probability=70)
        self.assertEqual(self.brief(MONDAY)["review"].items, [])
        self.assertEqual(list_review_deals(**self.scope, below=80)[0][0].close_probability, 70)

    def test_sections_without_a_source_say_so_and_no_grant_refuses(self):
        brief = read_morning_brief(**self.scope, today=WEDNESDAY)
        self.assertEqual([s.key for s in brief.sections], list(SECTIONS))
        self.assertFalse(self.brief(WEDNESDAY)["calls_today"].available)
        self.sales(self.project, read=False)
        for read in (lambda: list_new_leads(**self.scope, since=WEDNESDAY), lambda: list_review_deals(**self.scope)):
            with self.assertRaises(AccessUnavailable):
                read()
        # No section left to read: the brief refuses rather than show zeros, as the desk does.
        with self.assertRaises(AccessUnavailable):
            self.brief(WEDNESDAY)
        with self.assertRaises(ValueError):
            read_morning_brief(**self.scope, today="2026-12-09")
