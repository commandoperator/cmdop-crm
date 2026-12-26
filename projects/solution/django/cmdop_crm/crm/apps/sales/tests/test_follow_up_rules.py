"""Follow-up rules as data: the pure rule, then the engine around it."""
from datetime import date, timedelta
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from cmdop_crm.crm.apps.sales import followups

BANDS = [[60, 21], [30, 60], [1, 90]]
D = date(2027, 1, 4)


class RuleTests(SimpleTestCase):
    def due(self, **changes):
        fields = dict(since=D, days=[3, 7, 20], every=60, step=0, open_stage=True) | changes
        return followups.next_follow_up(**fields)

    def test_the_stage_rule_steps_then_repeats_or_stops(self):
        self.assertEqual([self.due(step=n) for n in range(5)],
                         [D + timedelta(days=g) for g in (3, 7, 20, 60, 60)])
        self.assertIsNone(self.due(step=3, every=None))
        self.assertIsNone(self.due(days=[], every=None))

    def test_bands_cap_the_gap_and_three_unanswered_drop_one(self):
        self.assertEqual(self.due(step=3, bands=BANDS, probability=70), D + timedelta(days=21))
        self.assertEqual(self.due(step=3, bands=BANDS, probability=70, unanswered=3), D + timedelta(days=60))
        self.assertEqual(self.due(step=3, bands=BANDS, probability=70, unanswered=9), D + timedelta(days=60))
        self.assertEqual(self.due(step=3, every=None, bands=BANDS, probability=40, unanswered=6),
                         D + timedelta(days=90))
        self.assertEqual(self.due(step=0, bands=BANDS, probability=70), D + timedelta(days=3))
        # No probability, a probability under every band, or a closed stage: the band says nothing.
        self.assertIsNone(self.due(every=None, step=3, bands=BANDS))
        self.assertIsNone(self.due(every=None, step=3, bands=[[60, 21]], probability=10))
        self.assertIsNone(self.due(every=None, step=3, bands=BANDS, probability=70, open_stage=False))

    def test_a_pause_wins_over_an_earlier_rule(self):
        self.assertEqual(self.due(hold_until=D + timedelta(days=40)), D + timedelta(days=40))
        self.assertEqual(self.due(hold_until=D + timedelta(days=1)), D + timedelta(days=3))

    def test_bad_rules_are_refused(self):
        for days, every in (([-1], None), ([3], 0), ("3", None), ([3.5], None), ([1] * 25, None)):
            with self.subTest(days=days, every=every), self.assertRaises(ValueError):
                followups.validate_rule(days, every)
        for bands in ([[30, 60], [60, 21]], [[60, 21], [60, 30]], [[101, 5]], [[60]], "x"):
            with self.subTest(bands=bands), self.assertRaises(ValueError):
                followups.validate_bands(bands)


    def test_dated_touches_after_closing(self):
        dates = [{"key": "referral_ask", "after": 90}, {"key": "anniversary", "after": 365, "every": 365}]
        closed = date(2027, 3, 1)
        self.assertEqual(followups.next_date(closed_on=closed, dates=dates, since=closed),
                         (closed + timedelta(days=90), "referral_ask"))
        self.assertEqual(followups.next_date(closed_on=closed, dates=dates, since=closed + timedelta(days=90)),
                         (closed + timedelta(days=365), "anniversary"))
        # The anniversary comes back every year; the referral ask once.
        self.assertEqual(followups.next_date(closed_on=closed, dates=dates, since=closed + timedelta(days=365)),
                         (closed + timedelta(days=730), "anniversary"))
        self.assertIsNone(followups.next_date(closed_on=closed, dates=dates[:1], since=closed + timedelta(days=90)))
        for bad in ([{"key": "Bad key", "after": 1}], [{"key": "a", "after": 0}], [{"key": "a", "after": 1, "x": 1}],
                    [{"key": "a", "after": 1}, {"key": "a", "after": 2}], [{"key": "a", "after": 1, "every": 0}],
                    "x", [{"key": f"k{i}", "after": 1} for i in range(6)]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                followups.validate_dates(bad)


if apps.is_installed("cmdop_crm.crm.apps.sales"):
    from cmdop_crm.crm.apps.contacts.models import ContactRestriction
    from cmdop_crm.crm.apps.sales.models import Deal, Pipeline, Stage, StageChange
    from cmdop_crm.crm.apps.sales.reads import list_follow_ups
    from cmdop_crm.crm.apps.sales.services import configure_pipelines, record_contact, record_mail_contact

    from .test_services import SalesServiceFixture

    RULED = {"key": "ruled", "name": "Ruled", "follow_up_bands": [[60, 21], [1, 90]], "stages": [
        {"key": "first", "name": "First", "follow_up_days": [3, 7], "follow_up_every": 30},
        {"key": "calendar", "name": "Calendar"},
        {"key": "won", "name": "Won", "outcome": "won", "follow_up_days": [30]},
        {"key": "lost", "name": "Lost", "outcome": "lost"}]}

    class FollowUpEngineTests(SalesServiceFixture, TestCase):
        def setUp(self):
            super().setUp()
            self.sales(self.project, change=True, final=True)
            configure_pipelines(tenant_id=self.tenant.pk, project_id=self.project.pk, pipelines=[RULED])
            lead, _ = self.intake("a")
            self.deal_id = self.convert(lead, pipeline_key="ruled").deal_id

        def deal(self):
            return Deal.objects.get(pk=self.deal_id)

        def contact(self, direction, on):
            return record_contact(**self.scope, deal_id=self.deal_id, direction=direction, on=on,
                                  expected_version=self.deal().version, command_id=uuid4())

        def test_contact_walks_the_rule_and_bands_cap_it(self):
            self.contact("sent", D)
            self.assertEqual(self.deal().next_follow_up_on, D + timedelta(days=7))
            self.contact("sent", D)
            self.assertEqual(self.deal().next_follow_up_on, D + timedelta(days=30))
            Deal.objects.filter(pk=self.deal_id).update(close_probability=70)
            self.contact("sent", D)  # three unanswered now: 70 drops from 21 days to the 90-day band
            self.assertEqual((self.deal().unanswered_follow_ups, self.deal().next_follow_up_on),
                             (3, D + timedelta(days=30)))
            self.contact("received", D)
            self.assertEqual((self.deal().follow_up_step, self.deal().unanswered_follow_ups,
                              self.deal().next_follow_up_on), (0, 0, D + timedelta(days=3)))

        def test_a_move_restarts_the_rule_and_a_ruled_closed_stage_stays_listed(self):
            today = timezone.localdate()
            Deal.objects.filter(pk=self.deal_id).update(close_probability=70, follow_up_step=2)
            self.move(self.deal_id, "calendar", self.deal().version)
            self.assertEqual((self.deal().follow_up_step, self.deal().next_follow_up_on),
                             (0, today + timedelta(days=21)))
            self.move(self.deal_id, "won", self.deal().version, confirm_final=True)
            self.assertEqual(self.deal().next_follow_up_on, today + timedelta(days=30))
            self.assertIn(self.deal_id, [f.deal_id for f in list_follow_ups(**self.scope).items])
            self.move(self.deal_id, "lost", self.deal().version, confirm_final=True)
            self.assertIsNone(self.deal().next_follow_up_on)

        def test_a_pipeline_without_rules_keeps_the_operators_day(self):
            lead, _ = self.intake("b")
            plain = self.convert(lead).deal_id
            self.move(plain, Stage.objects.filter(pipeline__key="buyers", pipeline__project=self.project,
                                                  outcome="open").order_by("position")[1].key,
                      Deal.objects.get(pk=plain).version)
            self.assertEqual(Deal.objects.get(pk=plain).next_follow_up_on, date(2026, 12, 11))

        def test_do_not_contact_takes_the_deal_off_the_list(self):
            self.assertIn(self.deal_id, [f.deal_id for f in list_follow_ups(**self.scope).items])
            ContactRestriction.objects.create(tenant=self.tenant, contact_id=self.person.contact_id,
                                              flag=ContactRestriction.Flag.FOLLOW_UP, source_position=1, source_blocked=True, revision=1,
                                              blocked=True)
            self.assertNotIn(self.deal_id, [f.deal_id for f in list_follow_ups(**self.scope).items])

        def test_rules_configure_once_and_the_owners_edits_survive(self):
            first = Stage.objects.get(pipeline__project=self.project, pipeline__key="ruled", key="first")
            self.assertEqual((first.follow_up_days, first.follow_up_every), ([3, 7], 30))
            self.assertEqual(first.pipeline.follow_up_bands, RULED["follow_up_bands"])
            Stage.objects.filter(pk=first.pk).update(follow_up_days=[2], follow_up_every=None)
            configure_pipelines(tenant_id=self.tenant.pk, project_id=self.project.pk, pipelines=[RULED])
            first.refresh_from_db()
            self.assertEqual((first.follow_up_days, first.follow_up_every), ([2], None))

    DATED = {"key": "dated", "name": "Dated", "stages": [
        {"key": "open", "name": "Open"},
        {"key": "closed", "name": "Closed", "outcome": "won", "follow_up_days": [1, 29], "follow_up_every": 90,
         "follow_up_dates": [{"key": "referral_ask", "after": 45}, {"key": "anniversary", "after": 365, "every": 365}]}]}

    class DatedTouchTests(SalesServiceFixture, TestCase):
        """After Closed, the referral ask and the anniversary come on their own days, with their reason."""

        def setUp(self):
            super().setUp()
            self.sales(self.project, change=True, final=True)
            configure_pipelines(tenant_id=self.tenant.pk, project_id=self.project.pk, pipelines=[DATED])
            lead, _ = self.intake("a")
            self.deal_id = self.convert(lead, pipeline_key="dated").deal_id

        def deal(self):
            return Deal.objects.get(pk=self.deal_id)

        def test_the_dated_touches_join_the_gap_rule_with_their_reason(self):
            today = timezone.localdate()
            self.move(self.deal_id, "closed", self.deal().version, confirm_final=True)
            self.assertEqual((self.deal().next_follow_up_on, self.deal().next_follow_up_reason),
                             (today + timedelta(days=1), ""))
            on = today + timedelta(days=30)
            record_contact(**self.scope, deal_id=self.deal_id, direction="sent", on=on,
                           expected_version=self.deal().version, command_id=uuid4())
            record_contact(**self.scope, deal_id=self.deal_id, direction="sent", on=on,
                           expected_version=self.deal().version, command_id=uuid4())
            # The gap rule says day 120; the referral ask on day 45 comes first, and says why.
            self.assertEqual((self.deal().next_follow_up_on, self.deal().next_follow_up_reason),
                             (today + timedelta(days=45), "referral_ask"))
            [row] = [f for f in list_follow_ups(**self.scope).items if f.deal_id == self.deal_id]
            self.assertEqual(row.reason, "referral_ask")
            record_contact(**self.scope, deal_id=self.deal_id, direction="sent", on=today + timedelta(days=360),
                           expected_version=self.deal().version, command_id=uuid4())
            self.assertEqual((self.deal().next_follow_up_on, self.deal().next_follow_up_reason),
                             (today + timedelta(days=365), "anniversary"))

    MAILED = {"key": "mailed", "name": "Mailed", "stages": [
        {"key": "new", "name": "New", "follow_up_days": [0], "after_sent": "contacted", "after_reply": "talking"},
        {"key": "contacted", "name": "Contacted", "follow_up_days": [3, 7], "after_reply": "talking"},
        {"key": "talking", "name": "In conversation", "follow_up_days": [3, 7], "after_sent": "mine"},
        {"key": "mine", "name": "Mine", "owner_only": True},
        {"key": "won", "name": "Won", "outcome": "won"}]}

    class MailContactTests(SalesServiceFixture, TestCase):
        """A sent reply moves a new deal to Contacted; their answer moves it to In conversation."""

        def setUp(self):
            super().setUp()
            self.sales(self.project, change=True, final=True)
            configure_pipelines(tenant_id=self.tenant.pk, project_id=self.project.pk, pipelines=[MAILED])
            lead, _ = self.intake("a")
            self.deal_id = self.convert(lead, pipeline_key="mailed").deal_id

        def deal(self):
            return Deal.objects.select_related("stage").get(pk=self.deal_id)

        def mail(self, direction, key, on=D, contact=None):
            return record_mail_contact(**self.scope, contact_id=(contact or self.person).contact_id,
                                       direction=direction, on=on, message_key=key)

        def test_sent_then_reply_moves_the_deal_and_sets_the_rule(self):
            [state] = self.mail("sent", "<m1@x>")
            self.assertEqual((state.stage, state.next_follow_up_on), ("contacted", D + timedelta(days=3)))
            self.assertEqual(StageChange.objects.filter(deal_id=self.deal_id).latest("id").evidence,
                             "A one-to-one reply was sent.")
            self.mail("sent", "<m2@x>")  # a follow-up in Contacted: the next step of its rule
            self.assertEqual((self.deal().stage.key, self.deal().unanswered_follow_ups, self.deal().next_follow_up_on),
                             ("contacted", 2, D + timedelta(days=7)))
            [state] = self.mail("received", "<m3@x>", on=D + timedelta(days=5))
            self.assertEqual((state.stage, state.next_follow_up_on), ("talking", D + timedelta(days=8)))
            self.assertEqual((self.deal().follow_up_step, self.deal().unanswered_follow_ups), (0, 0))

        def test_once_per_message_and_never_into_an_owner_stage(self):
            self.mail("sent", "<m1@x>")
            version = self.deal().version
            self.mail("sent", "<m1@x>")
            self.assertEqual(self.deal().version, version)
            self.mail("received", "<m2@x>")
            self.mail("sent", "<m3@x>")  # In conversation names an owner-only stage: it stays put
            self.assertEqual(self.deal().stage.key, "talking")

        def test_closed_deals_and_other_people_are_left_alone(self):
            self.assertEqual(self.mail("sent", "<m1@x>", contact=self.elsewhere), [])
            self.move(self.deal_id, "won", self.deal().version, confirm_final=True)
            self.assertEqual(self.mail("received", "<m2@x>"), [])
            with self.assertRaises(ValueError):
                self.mail("forwarded", "<m3@x>")
