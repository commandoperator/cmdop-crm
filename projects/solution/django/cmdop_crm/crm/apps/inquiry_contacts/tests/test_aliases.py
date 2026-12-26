"""A mailbox that receives for several names: which one a person wrote to, and our answers from it."""
from django.apps import apps
from django.test import SimpleTestCase, TestCase

from cmdop_crm.communications.models import MailRoute, ThreadSummary
from cmdop_crm.communications.own_addresses import alias_name, clean_aliases, is_own
from cmdop_crm.communications.production_mail import bind_owner_mailbox, name_mailbox

from .test_production_mail import GRANT, LATER, OWNER, ProductionDeskTests, ProductionMailTests, thread

NAMES = {"Info@One.example": "One", "hello@two.example": "Two"}


def letter(tid, to=(), cc=(), **values):
    row = thread(tid, **values)
    row["latest_draft_or_message"].update(to=[{"name": "", "email": a} for a in to], cc=[{"name": "", "email": a} for a in cc])
    return row


class CleanAliasesTests(SimpleTestCase):
    def test_addresses_are_kept_in_lower_case_and_nothing_odd_is_taken(self):
        self.assertEqual(clean_aliases(NAMES), {"info@one.example": "One", "hello@two.example": "Two"})
        self.assertEqual(clean_aliases({"@One.example": "One"}), {"@one.example": "One"})
        for bad in ([], {"no address": "One"}, {"@": "One"}, {"@one": "One"}, {"*@one.example": ""}, {"a@one.example": ""}, {"a@one.example": "x" * 41}, {"a@one.example": "a\nb"}, {"a@one.example": 1},
                    {"a@one.example": "One", "A@one.example": "Two"}, {f"a{n}@one.example": "One" for n in range(51)}):
            with self.assertRaises(ValueError):
                clean_aliases(bad)

    def test_a_domain_covers_every_name_in_it_and_nothing_below_it(self):
        names = {"@one.example": "One", "press@one.example": "Press"}
        self.assertEqual([alias_name(a, names) for a in ("Any@ONE.example", "press@one.example", "robot@mail.one.example", "a@notone.example", "one.example", "", None)],
                         ["One", "Press", "", "", "", "", ""])
        self.assertTrue(is_own("sales@one.example", "account@box.example", names))
        self.assertFalse(is_own("robot@mail.one.example", "account@box.example", names))


class AliasTests(TestCase):
    poll, done, queues, read = ProductionMailTests.poll, ProductionDeskTests.done, ProductionDeskTests.queues, ProductionDeskTests.read

    def bind(self, aliases=NAMES):
        return bind_owner_mailbox(owner_user_id=self.user.pk, grant_id=GRANT, mailbox_email=OWNER, region="us", aliases=aliases)

    def setUp(self):
        from rest_framework_simplejwt.tokens import AccessToken
        ProductionMailTests.setUp(self)
        self.assertTrue(self.bind())
        self.auth = {"HTTP_HOST": "localhost", "HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(self.user)}"}
        self.url = f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/workspace/obligations/"

    def alias(self, tid):
        return ThreadSummary.objects.get(source__occurrence_ref=tid).alias

    def kinds(self):
        return {i["contactName"]: i["kind"] for i in self.read()["items"]}

    def test_binding_again_changes_nothing_and_without_names_keeps_them(self):
        self.assertFalse(self.bind())
        self.assertFalse(self.bind(None))
        self.assertEqual(MailRoute.objects.get().aliases, clean_aliases(NAMES))
        self.assertTrue(self.bind({}))
        self.assertEqual(MailRoute.objects.get().aliases, {})

    def test_names_change_without_touching_the_connection(self):
        before = MailRoute.objects.values().get()
        self.assertFalse(name_mailbox(region="us", grant_id=GRANT, aliases=NAMES))
        self.assertTrue(name_mailbox(region="us", grant_id=GRANT, aliases={"@one.example": "One"}))
        self.assertEqual(MailRoute.objects.values().get(), {**before, "aliases": {"@one.example": "One"}})
        with self.assertRaises(MailRoute.DoesNotExist):
            name_mailbox(region="us", grant_id="99991111-1111-4222-8333-444455556666", aliases=NAMES)

    def test_the_list_says_which_name_and_follows_a_new_one(self):
        self.poll([letter("a", to=["info@one.example"]), letter("b", to=[OWNER], latest=LATER - 60)])
        listed = lambda: [t["brand"] for t in self.client.get(self.url.replace("obligations/", "inbox/threads/"), **self.auth).json()["threads"]]  # noqa: E731
        self.assertEqual(listed(), ["One", None])
        self.bind({"@one.example": "One again"})
        self.assertEqual(listed(), ["One again", None])
        self.bind({})
        self.assertEqual(listed(), [None, None])

    def test_a_letter_knows_the_name_it_was_written_to(self):
        self.poll([letter("a", to=["INFO@one.example"]), letter("b", to=["else@three.example"], cc=["hello@two.example"]),
                   letter("c", to=[OWNER]), letter("d")])
        self.assertEqual([self.alias(t) for t in "abcd"], ["info@one.example", "hello@two.example", "", ""])

    def test_our_answer_from_an_alias_waits_on_them_and_keeps_the_name(self):
        self.poll([letter("a", to=["info@one.example"], sender=("Ann", "ann@example.invalid"))])
        self.assertEqual(self.kinds(), {"Ann": "reply"})
        self.poll([letter("a", to=["ann@example.invalid"], sender=("We", "info@ONE.example"), latest=LATER + 60, count=2)])
        self.assertEqual((self.kinds(), self.alias("a")), ({"Ann": "waiting"}, "info@one.example"))
        # Their next letter names nobody of ours in To or Cc: still the same conversation.
        self.poll([letter("a", sender=("Ann", "ann@example.invalid"), latest=LATER + 120, count=3)])
        self.assertEqual((self.kinds(), self.alias("a")), ({"Ann": "reply"}, "info@one.example"))
        # One we began ourselves from an alias belongs to that name.
        self.poll([letter("b", to=["cleo@example.invalid"], sender=("We", "hello@two.example"))])
        self.assertEqual((self.kinds()["cleo@example.invalid"], self.alias("b")), ("waiting", "hello@two.example"))

    def test_an_answer_from_an_alias_is_not_their_reply(self):
        if not apps.is_installed("cmdop_crm.crm.apps.sales"):
            self.skipTest("Needs the deal events.")
        from unittest.mock import patch
        with patch("cmdop_crm.crm.apps.sales.events.emit") as emit:
            self.poll([letter("a", to=["ann@example.invalid"], sender=("We", "info@one.example"))])
            emit.assert_not_called()
            self.poll([letter("a", to=["info@one.example"], latest=LATER + 60, count=2)])
            self.assertEqual(emit.call_count, 1)

    def test_a_whole_domain_and_the_robot_that_passes_on_inquiries(self):
        self.bind({"@one.example": "One"})
        self.poll([letter("a", to=["sales@one.example"]), letter("b", to=["we@box.example"], sender=("Form", "robot@mail.one.example"))])
        self.assertEqual((self.alias("a"), self.alias("b"), self.kinds()), ("sales@one.example", "", {"Ann": "reply", "Form": "reply"}))
        self.poll([letter("a", to=["ann@example.invalid"], sender=("We", "team@one.example"), latest=LATER + 60, count=2)])
        self.assertEqual((self.alias("a"), self.kinds()["Ann"]), ("sales@one.example", "waiting"))

    def test_a_mailbox_without_names_stays_as_it_was(self):
        self.bind({})
        rows = [letter("a", to=[OWNER]), letter("b", to=["info@one.example"])]
        self.poll(rows)
        self.assertEqual((self.alias("a"), self.alias("b")), ("", ""))
        again, _ = self.poll(rows)
        self.assertEqual((again["same"], again["updated"]), (2, 0))
