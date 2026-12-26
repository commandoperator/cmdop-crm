"""Production mail: read-only binding, Inbox poller, summaries and the live thread read."""
import json
import os
from datetime import datetime, timedelta, timezone
from functools import partial
from unittest import SkipTest
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
from asgiref.sync import async_to_sync, sync_to_async
from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from pydantic import SecretStr
from rest_framework_simplejwt.tokens import AccessToken

if not apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts"):
    raise SkipTest("Production mail requires the optional PostgreSQL inbox host.")

from cmdop_crm.access.models import Membership, Project, ProjectAccess, Tenant
from cmdop_crm.crm.apps.inquiry_contacts.workspace import list_workspace_inbox_threads, sender_tag
from cmdop_crm.communications import production_mail
from cmdop_crm.communications.management.commands import mail_poll
from cmdop_crm.communications.management.commands.mail_poll import poll_once
from cmdop_crm.communications.models import Mailbox, MailGrant, MailRoute, ReplySource, ThreadSummary
from cmdop_crm.communications.production_mail import ProviderBusy, bind_owner_mailbox, polled_mailboxes
from cmdop_crm.communications.production_thread import plain_text
from cmdop_crm.communications.registry import (
    MailUnavailable, configure_binding, configure_send, configure_sender, set_mail_grant,
)

GRANT = "00001111-1111-4222-8333-444455556666"
OWNER = "owner@example.invalid"
KEY = SecretStr("test-key-not-real")
CUTOVER = datetime(2026, 12, 14, tzinfo=timezone.utc)
LATER = int((CUTOVER + timedelta(hours=2)).timestamp())


def thread(tid, *, latest=LATER, folders=("INBOX",), sender=("Ann", "ann@example.invalid"), count=1):
    return {"id": tid, "grant_id": GRANT, "object": "thread", "subject": f"Subject {tid}", "snippet": "Hello\nthere",
            "folders": list(folders), "message_ids": [f"m{tid}{i}" for i in range(count)], "unread": True,
            "latest_message_received_date": latest,
            "latest_draft_or_message": {"object": "message", "from": [{"name": sender[0], "email": sender[1]}]}}


def transport(handler):
    return lambda: httpx.MockTransport(handler)


class InterruptedBody(httpx.AsyncByteStream):
    def __init__(self, close_error=False):
        self.started = self.closed = False
        self.close_error = close_error

    async def __aiter__(self):
        self.started = True
        yield b"private fragment"
        raise httpx.ReadTimeout("private detail")

    async def aclose(self):
        self.closed = True
        if self.close_error:
            raise httpx.CloseError("private detail")


class ProductionMailTests(TestCase):
    def setUp(self):
        # Cursor tests must not wait for the real pause. The pacing test sets its own.
        self.enterContext(patch.object(production_mail, "PAGE_PAUSE_SECONDS", 0))
        self.user = get_user_model().objects.create_user(email=OWNER, password=None)
        self.tenant = Tenant.objects.create(enabled=True)
        self.project = Project.objects.create(tenant=self.tenant, enabled=True, display_name="Reforms")
        self.member = Membership.objects.create(tenant=self.tenant, user=self.user, enabled=True)
        self.access = ProjectAccess.objects.create(membership=self.member, project=self.project, directory_read=True)

    def bind(self):
        return bind_owner_mailbox(owner_user_id=self.user.pk, grant_id=GRANT, mailbox_email=OWNER, region="us")

    def poll(self, threads, status=200):
        requests = []

        def handler(request):
            requests.append(request)
            if status != 200:
                return httpx.Response(status)
            return httpx.Response(200, json={"data": threads, "next_cursor": None})

        counts = poll_once(key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))
        return counts, requests

    def test_binding_is_read_only_and_idempotent(self):
        self.assertTrue(self.bind())
        self.assertFalse(self.bind())
        self.assertEqual((Mailbox.objects.count(), MailRoute.objects.count(), MailGrant.objects.count()), (1, 1, 1))
        grant = MailGrant.objects.get()
        self.assertEqual((grant.read, grant.prepare, grant.review, grant.send, grant.receipt_read),
                         (True, False, False, False, False))
        route = MailRoute.objects.get()
        self.assertEqual((route.enabled, route.send_enabled, route.project_id), (True, False, self.project.pk))

    def test_binding_refuses_an_owner_without_exactly_one_project(self):
        Project.objects.filter(pk=self.project.pk).update(enabled=False)
        with self.assertRaises(Exception):
            self.bind()
        self.assertEqual(Mailbox.objects.count(), 0)

    def test_a_letter_to_an_address_named_by_itself_is_kept_whatever_gmail_calls_it(self):
        bind_owner_mailbox(owner_user_id=self.user.pk, grant_id=GRANT, mailbox_email=OWNER, region="us",
                           aliases={"team@one.example": "One", "@two.example": "Two"})

        def to(tid, address, *folders, name="to"):
            made = thread(tid, folders=("INBOX", *folders))
            made["latest_draft_or_message"][name] = [{"name": "", "email": address}]
            return made

        answered = {**thread("a4", folders=("INBOX", "CATEGORY_UPDATES"), sender=("One", "team@one.example")), "participants": [{"email": "team@one.example"}]}
        with self.assertLogs("crm.mailpoll", "INFO") as logs:
            counts, _ = self.poll([
                to("a1", "Team@One.example", "CATEGORY_UPDATES"), to("a2", "team@one.example", "CATEGORY_PROMOTIONS", name="cc"), answered,
                to("b1", "any@two.example", "CATEGORY_UPDATES"), to("b2", OWNER, "CATEGORY_UPDATES"),
                to("b3", "team@one.example", "CATEGORY_UPDATES", "SPAM"), to("b4", "team@one.example", "TRASH"),
                {**thread("b5", folders=("INBOX", "CATEGORY_UPDATES")), "participants": "team@one.example", "latest_draft_or_message": None}])
        said = next(line for line in logs.output if "inbox sorting" in line)
        self.assertTrue(said.endswith("inbox sorting: left out other=2 updates=3; kept for a named address promotions=1 updates=2"), said)
        self.assertEqual((counts["new"], counts["skipped"], counts["failed_mailboxes"]), (3, 5, 0))
        self.assertEqual(set(ThreadSummary.objects.values_list("source__occurrence_ref", flat=True)), {"a1", "a2", "a4"})

    def test_poll_records_inbox_threads_and_leaves_categories_out(self):
        self.bind()
        threads = [thread("a1"), thread("b2", folders=("INBOX", "CATEGORY_PROMOTIONS")),
                   thread("c3", folders=("SENT",)), thread("d4", latest=int(CUTOVER.timestamp()) - 60),
                   thread("e5", folders=("INBOX", "TRASH"))]
        counts, requests = self.poll(threads)
        self.assertEqual((counts["new"], counts["skipped"]), (1, 4))
        self.assertEqual(len(requests), 1)
        query = dict(requests[0].url.params)
        self.assertEqual((requests[0].method, requests[0].url.host, query["in"]), ("GET", "api.us.nylas.com", "INBOX"))
        self.assertEqual(query["latest_message_after"], str(int(CUTOVER.timestamp())))
        self.assertEqual(requests[0].url.path, f"/v3/grants/{GRANT}/threads")
        source = ReplySource.objects.get()
        self.assertEqual((source.occurrence_ref, source.complete, source.eligible), ("a1", True, False))
        summary = ThreadSummary.objects.get()
        self.assertEqual((summary.sender_email, summary.subject, summary.snippet, summary.message_count),
                         ("ann@example.invalid", "Subject a1", "Hello there", 1))
        again, _ = self.poll(threads)
        self.assertEqual((again["new"], again["updated"], again["same"]), (0, 0, 1))
        newer, _ = self.poll([thread("a1", latest=LATER + 60, count=2)])
        self.assertEqual(newer["updated"], 1)
        self.assertEqual(ThreadSummary.objects.get().message_count, 2)
        self.assertEqual(ReplySource.objects.get().generation, 2)

    def test_core_inbox_keeps_incoming_replies_without_the_optional_deal_app(self):
        self.bind()
        with patch.object(production_mail, "apps") as registry, patch.object(production_mail, "_reply_to_deals") as effects:
            registry.is_installed.return_value = False
            result, _ = self.poll([thread("core")])
            replay, _ = self.poll([thread("core")])
            update, _ = self.poll([thread("core", latest=LATER + 60, count=2)])
            registry.is_installed.assert_called_with("cmdop_crm.crm.apps.sales")
            effects.assert_not_called()
        self.assertEqual((result["new"], replay["same"], update["updated"]), (1, 1, 1))
        self.assertEqual((ReplySource.objects.get().generation, ThreadSummary.objects.get().message_count), (2, 2))

    def test_the_poll_never_makes_a_reply_source_even_with_send_on(self):
        self.bind()
        box, route = Mailbox.objects.get(), MailRoute.objects.get()
        configure_send(tenant_id=self.tenant.pk, mailbox_id=box.pk, route_id=route.pk,
                       expected_generation=route.send_generation, enabled=True)
        self.poll([thread("a1"), thread("b2")])
        self.poll([thread("a1", latest=LATER + 60, count=2)])
        self.assertEqual(ReplySource.objects.count(), 2)
        self.assertFalse(any(ReplySource.objects.values_list("eligible", flat=True)))

    def test_provider_busy_raises_for_backoff_and_records_nothing(self):
        self.bind()
        for status in (429, 503):
            with self.assertRaises(ProviderBusy) as caught:
                self.poll([thread("a1")], status=status)
            self.assertEqual(caught.exception.reason, str(status))
        self.assertEqual(ReplySource.objects.count(), 0)

    def test_pages_are_small_and_wait_only_before_the_next_page(self):
        self.bind()
        events = []

        def handler(request):
            events.append(("read", request.url.params["limit"]))
            return httpx.Response(200, json={"data": [thread(f"p{len(events)}")],
                                             "next_cursor": f"cursor-{len(events)}"})

        async def pause(seconds):
            events.append(("pause", seconds))

        with (patch.object(production_mail, "PAGE_PAUSE_SECONDS", 30), patch.object(production_mail, "MAX_PAGES", 3),
              patch.object(production_mail.asyncio, "sleep", pause)):
            counts = poll_once(key=KEY, since=CUTOVER, pages=3, transport_factory=transport(handler))
        self.assertEqual(events, [("read", "20"), ("pause", 30), ("read", "20"), ("pause", 30), ("read", "20")])
        self.assertEqual((counts["pages"], counts["new"]), (3, 3))

    def test_a_pass_reads_on_while_new_threads_appear_and_then_returns_to_its_window(self):
        self.bind()
        rows = [thread(f"t{n}", latest=LATER - n) for n in range(300)]
        reads = []

        def handler(request):
            start = int(request.url.params.get("page_token", 0))
            reads.append(start)
            end = start + production_mail.PAGE_SIZE
            return httpx.Response(200, json={"data": rows[start:end], "next_cursor": str(end) if end < len(rows) else None})

        def poll():
            reads.clear()
            return poll_once(key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))

        # A long outage: everything is new, and the pass stops at the ceiling.
        self.assertEqual((poll()["new"], len(reads)), (200, 10))
        # Nothing new: only the usual window.
        self.assertEqual((poll()["new"], len(reads)), (0, 2))
        # 45 threads arrived: the third page brings the last of them.
        rows[:0] = [thread(f"n{n}", latest=LATER + 100 - n) for n in range(45)]
        self.assertEqual((poll()["new"], len(reads)), (45, 4))

    def test_older_pages_and_a_search_over_all_mail(self):
        self.bind()
        rows = [thread(f"t{n:03}", latest=LATER + n // 2, sender=("Ann Lee", "ann@example.invalid") if n % 50 else ("Zoë Hart", "zoe@example.org")) for n in range(230)]
        for row in rows:
            row["subject"] = "Offer 100% " + row["id"]
            row["snippet"] = "Plans for the river_side flat"
        for n in range(0, 230, 20):
            self.poll(rows[n:n + 20])
        scope = dict(user_id=self.user.pk, tenant_id=self.tenant.pk, project_id=self.project.pk)

        def read(**more):
            page = list_workspace_inbox_threads(**scope, **more)
            return [t["subject"][-4:] for t in page["threads"]], page["truncated"], page["threads"][-1]["sourceId"] if page["threads"] else None
        first, more, last = read()
        second, rest, _ = read(after=UUID(last))
        self.assertEqual((len(first), more, len(second), rest), (200, True, 30, False))
        self.assertEqual(len({*first, *second}), 230)
        for search, count in (("zoë", 5), ("ZOE@example.org river_side", 5), ("t007", 1), ("100%", 200), ("ann zoë", 0), ("river-side", 0), ("  ", 200)):
            with self.subTest(search=search):
                self.assertEqual(len(read(search=search)[0]), count)
        found, more, last = read(search="ann")
        self.assertEqual((len(found), more, len(read(search="ann", after=UUID(last))[0])), (200, True, 25))
        for bad in ({"after": uuid4()}, {"search": "x" * 201}, {"search": "a " * 9}, {"search": "a\x00"}, {"after": "x"}):
            with self.assertRaises(ValueError):
                list_workspace_inbox_threads(**scope, **bad)

    def leaving(self, shown, mailbox, more=None):
        """Poll a mailbox whose Inbox list shows `shown` and which answers about one conversation from `mailbox`: folders, a status or None."""
        absent, asked = {}, []

        def handler(request):
            tail = request.url.path.rsplit("/threads", 1)[1].strip("/")
            if not tail:
                at = int(dict(request.url.params).get("page_token", 0))
                rows = shown[at:at + 20]
                return httpx.Response(200, json={"data": rows, "next_cursor": str(at + 20) if more or at + 20 < len(shown) else None})
            asked.append(tail)
            said = mailbox.get(tail, ["ARCHIVE"])
            if type(said) is int:
                return httpx.Response(said)
            return httpx.Response(200, json={"data": said if type(said) is dict else {"id": tail, "grant_id": GRANT, "folders": said}})

        def poll(pages=5):
            asked.clear()
            with patch.object(production_mail, "PAGE_PAUSE_SECONDS", 0):
                poll_once(key=KEY, since=CUTOVER, pages=pages, transport_factory=transport(handler), absent=absent)
            return {s.source.occurrence_ref for s in ThreadSummary.objects.select_related("source") if s.in_inbox}
        return poll, asked

    def test_a_conversation_archived_in_the_mailbox_leaves_on_its_own_word_and_comes_back(self):
        self.bind()
        shown, more, everything = [thread("a1"), thread("b2"), thread("c3")], [], {"a1", "b2", "c3"}
        poll, asked = self.leaving(shown, {}, more)
        self.assertEqual(poll(), everything)
        del shown[1]
        self.assertEqual((poll(), asked), (everything, []), "one read can miss it")
        self.assertEqual((poll(), asked), ({"a1", "c3"}, ["b2"]))
        self.assertEqual(ThreadSummary.objects.count(), 3, "nothing is deleted")
        self.assertEqual((poll(), asked), ({"a1", "c3"}, []), "asked once")
        shown.append(thread("b2"))
        self.assertEqual(poll(), everything, "back in the Inbox, even without a new message")
        # A read that stopped at its page limit, or failed, says nothing about what it did not show.
        del shown[1:]
        more.append(True)
        for _ in range(3):
            self.assertEqual((poll(1), asked), (everything, []))
        more.clear()
        shown.append({"grant_id": GRANT, "id": "broken", "folders": ["INBOX"]})
        for _ in range(3):
            with self.assertRaises(MailUnavailable):
                poll()
        self.assertEqual((ThreadSummary.objects.filter(in_inbox=True).count(), asked), (3, []))
        # A row the CRM leaves out is still in the Inbox.
        shown[1:] = [{**thread("b2"), "folders": ["INBOX", "CATEGORY_UPDATES"]}]
        poll()
        self.assertEqual((poll(), asked), ({"a1", "b2"}, ["c3"]))

    def test_a_long_backlog_leaves_a_few_per_pass_and_an_empty_inbox_counts(self):
        self.bind()
        shown = [thread(f"t{n}") for n in range(25)]
        poll, asked = self.leaving(shown, {})
        self.assertEqual(len(poll()), 25)
        shown.clear()
        self.assertEqual([len(poll()) for _ in range(7)], [25, 20, 15, 10, 5, 0, 0])
        self.assertEqual(asked, [])

    def test_a_wrong_list_takes_nothing_away(self):
        self.bind()
        names = ["inside", "gone404", "refused", "other-id", "other-grant", "no-folders", "odd"]
        self.enterContext(patch.object(production_mail, "ASK_PER_PASS", 10))
        shown = [thread(n) for n in names]
        poll, asked = self.leaving(shown, {"inside": ["INBOX", "UNREAD"], "gone404": 404, "refused": 401, "other-id": {"id": "x", "grant_id": GRANT, "folders": ["A"]},
                                           "other-grant": {"id": "other-grant", "grant_id": str(uuid4()), "folders": ["A"]},
                                           "no-folders": [], "odd": {"id": "odd", "grant_id": GRANT, "folders": "ARCHIVE"}})
        everything = poll()
        shown.clear()
        poll()
        with self.assertLogs("crm.mailpoll", "INFO") as said:
            self.assertEqual((poll(), len(asked)), (everything, 7))
        self.assertTrue(any("mailpoll inbox list incomplete: 1 conversations" in line for line in said.output), said.output)
        self.assertTrue(any("left=0 still=1 unclear=6" in line for line in said.output), said.output)
        self.assertEqual((poll(), asked), (everything, []), "not asked again for some hours")
        with patch.object(production_mail.time, "monotonic", return_value=production_mail.time.monotonic() + production_mail.ASK_AGAIN_SECONDS + 1):
            self.assertEqual((poll(), len(asked)), (everything, 7))

    def test_a_conversation_deleted_for_good_is_not_asked_about_for_ever(self):
        self.bind()
        shown = [thread("a1")]
        poll, asked = self.leaving(shown, {"a1": 404})
        poll()
        shown.clear()
        times, now = 0, production_mail.time.monotonic()
        with self.assertLogs("crm.mailpoll", "INFO") as said:
            for n in range(15):
                with patch.object(production_mail.time, "monotonic", return_value=now + n * (production_mail.ASK_AGAIN_SECONDS + 1)):
                    self.assertEqual(poll(), {"a1"})
                times += len(asked)
        self.assertEqual((times, sum("not asked about any more" in line for line in said.output)), (8, 1))

    def test_a_busy_mailbox_is_asked_later_and_an_old_conversation_not_at_all(self):
        self.bind()
        shown, mailbox = [thread("a1"), thread("b2")], {"b2": 429}
        poll, asked = self.leaving(shown, mailbox)
        poll()
        # The provider leaves out what is older than `since`: not asked for is not absent.
        ThreadSummary.objects.filter(source__occurrence_ref="a1").update(latest_message_at=CUTOVER - timedelta(days=1))
        shown.clear()
        poll()
        with self.assertRaises(ProviderBusy):
            poll()
        self.assertEqual((ThreadSummary.objects.filter(in_inbox=True).count(), asked), (2, ["b2"]))
        del mailbox["b2"]
        self.assertEqual(poll(), {"a1"})

    def test_failed_second_page_keeps_new_mail_and_retry_does_not_duplicate_it(self):
        self.bind()
        cursors = []

        def handler(request):
            cursor = request.url.params.get("page_token")
            cursors.append(cursor)
            if cursor is None:
                return httpx.Response(200, json={"data": [thread("a1")], "next_cursor": "cursor-2"})
            if len(cursors) == 2:
                return httpx.Response(503)
            return httpx.Response(200, json={"data": [thread("b2")]})

        with self.assertLogs(production_mail.log, level="WARNING") as logged:
            with self.assertRaises(ProviderBusy) as caught:
                poll_once(key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))
        self.assertEqual(caught.exception.reason, "503")
        self.assertEqual([item.getMessage() for item in logged.records], ["mailpoll inbox page=2 failed (503)"])
        first = ReplySource.objects.get()
        self.assertFalse(first.eligible)
        self.assertEqual(ThreadSummary.objects.get().source_id, first.pk)

        counts = poll_once(key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))
        self.assertEqual(cursors, [None, "cursor-2", None, "cursor-2"])
        self.assertEqual((counts["new"], counts["same"], counts["updated"]), (1, 1, 0))
        self.assertEqual(ReplySource.objects.get(pk=first.pk).generation, first.generation)
        self.assertEqual(ThreadSummary.objects.count(), 2)

    def test_overlapping_pages_and_retry_keep_the_newest_thread_in_either_order(self):
        self.bind()
        first = thread("first", latest=LATER + 60, count=2, sender=("New", "new@example.invalid"))
        second = thread("second", latest=LATER + 60, count=2, sender=("New", "new@example.invalid"))
        pages = [
            [first, thread("second")],
            [thread("first"), second],
        ]
        calls = []

        def handler(request):
            cursor = request.url.params.get("page_token")
            calls.append(cursor)
            if cursor is None:
                return httpx.Response(200, json={"data": pages[0], "next_cursor": "next"})
            if len(calls) == 2:
                return httpx.Response(503)
            return httpx.Response(200, json={"data": pages[1]})

        run = partial(poll_once, key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))
        with self.assertRaises(ProviderBusy):
            run()
        latest = ReplySource.objects.get(occurrence_ref="first")
        result = run()
        self.assertEqual(calls, [None, "next", None, "next"])
        self.assertEqual(ThreadSummary.objects.count(), 2)
        for row in ThreadSummary.objects.all():
            self.assertEqual((row.latest_message_at.timestamp(), row.message_count, row.sender_name),
                             (LATER + 60, 2, "New"))
        self.assertEqual(ReplySource.objects.get(occurrence_ref="second").generation, 2)
        self.assertEqual((result["updated"], result["same"], result["older"]), (1, 2, 1))
        self.assertEqual(ReplySource.objects.get(pk=latest.pk).source_sha256, latest.source_sha256)
        self.assertEqual(ReplySource.objects.get(pk=latest.pk).generation, latest.generation)
        # The same timestamp still allows flag updates.
        self.assertEqual(self.poll([{**first, "unread": False}])[0]["updated"], 1)
        self.assertFalse(ThreadSummary.objects.get(source=latest).unread)

    def test_same_visible_summary_with_replaced_message_advances_once_after_partial_poll(self):
        self.bind()
        original = thread("replacement", count=2)
        self.poll([original])
        first = ReplySource.objects.get()
        legacy = f"{LATER}:2"
        ReplySource.objects.filter(pk=first.pk).update(source_revision=legacy)
        changed = {**original, "message_ids": ["m0", "replacement-id"]}

        def handler(request):
            if "page_token" in request.url.params:
                return httpx.Response(503)
            return httpx.Response(200, json={"data": [changed], "next_cursor": "next"})

        with self.assertRaises(ProviderBusy):
            poll_once(key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))
        current = ReplySource.objects.get()
        self.assertEqual((current.pk, current.generation, current.eligible), (first.pk, 2, False))
        self.assertNotEqual(current.source_sha256, first.source_sha256)
        self.assertNotEqual(current.source_revision, legacy)
        self.assertNotIn("replacement-id", current.source_revision)
        self.assertEqual(self.poll([changed])[0]["same"], 1)
        self.assertEqual(self.poll([{**changed, "unread": False}])[0]["updated"], 1)
        self.assertEqual(ReplySource.objects.get().generation, 2)
        self.assertEqual(ThreadSummary.objects.count(), 1)

    def test_repeated_message_id_cannot_inflate_a_thread_on_an_overlapping_page(self):
        self.bind()
        original = thread("overlap", count=2)
        damaged = {**original, "message_ids": [*original["message_ids"], original["message_ids"][0]],
                   "unread": False, "snippet": "private duplicate"}
        replies = iter([{"data": [original], "next_cursor": "more"}, {"data": [damaged, thread("other")]}])
        with self.assertLogs(mail_poll.log) as logs, self.assertRaises(MailUnavailable):
            poll_once(key=KEY, since=CUTOVER, pages=2,
                      transport_factory=transport(lambda request: httpx.Response(200, json=next(replies))))
        self.assertIn("inbox page=2 failed (invalid thread)", logs.output[0])
        self.assertIn("threads=3 new=2 updated=0 same=0 skipped=0 not_recorded=1", logs.output[-1])
        self.assertNotIn("private duplicate", " ".join(logs.output))
        saved = ThreadSummary.objects.get(source__occurrence_ref="overlap")
        self.assertEqual((saved.message_count, saved.unread, saved.source.generation), (2, True, 1))
        self.assertEqual(self.poll([original, thread("other")])[0]["same"], 2)

    def test_repeated_id_after_busy_does_not_replace_a_message_or_advance_the_heartbeat(self):
        self.bind()
        original = thread("retry", count=2)
        self.poll([original])
        damaged = {**original, "message_ids": [original["message_ids"][0]] * 2}
        replies = iter([httpx.Response(503), httpx.Response(200, json={"data": [damaged]}),
                        httpx.Response(200, json={"data": [original]})])
        messages = self.verify_two_failures_then_recovery(lambda request: next(replies))
        self.assertIn("not_recorded=1 failed_mailboxes=1", " ".join(messages))
        self.assertIn("threads=1 new=0 updated=0 same=1", messages[-1])
        self.assertEqual(ReplySource.objects.get().generation, 1)

    def test_equal_size_overlap_cannot_reverse_a_replacement_on_retry(self):
        self.bind()
        original = thread("overlap", count=2)
        self.poll([original])
        changed = {**original, "message_ids": ["moverlap0", "replacement"]}
        calls = []

        def handler(request):
            cursor = request.url.params.get("page_token")
            calls.append(cursor)
            if cursor is None:
                return httpx.Response(200, json={"data": [changed], "next_cursor": "next"})
            if len(calls) == 2:
                return httpx.Response(503)
            # The older snapshot has exactly the same timestamp, count and text.
            return httpx.Response(200, json={"data": [original]})

        run = partial(poll_once, key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))
        with self.assertRaises(ProviderBusy):
            run()
        accepted = ReplySource.objects.get()
        self.assertEqual(accepted.generation, 2)
        for _ in range(2):
            counts = run()
            current = ReplySource.objects.get()
            self.assertEqual((current.generation, current.source_sha256),
                             (accepted.generation, accepted.source_sha256))
            self.assertEqual((counts["same"], counts["older"], counts["updated"]), (1, 1, 0))
        self.assertEqual(calls, [None, "next"] * 3)
        self.assertEqual(ThreadSummary.objects.count(), 1)
        # The next independent pass can replace the same number of messages again.
        self.assertEqual(self.poll([original])[0]["updated"], 1)
        self.assertEqual(ReplySource.objects.get().generation, 3)

    def test_identical_inbox_keeps_legacy_revision_and_separate_reply_read(self):
        self.bind()
        item = thread("stable")
        self.poll([item])
        source = ReplySource.objects.get()
        legacy = f"{LATER}:1"
        ReplySource.objects.filter(pk=source.pk).update(source_revision=legacy)
        self.assertEqual(self.poll([item])[0]["same"], 1)
        self.poll([{**item, "unread": False}])
        source.refresh_from_db()
        self.assertEqual((source.generation, source.source_revision), (1, legacy))
        # A separate live read uses a different digest for the same visible summary.
        anchor = "a" * 64
        ReplySource.objects.filter(pk=source.pk).update(source_revision=anchor, source_sha256=anchor)
        self.assertEqual(self.poll([{**item, "unread": False}])[0]["same"], 1)
        source.refresh_from_db()
        self.assertEqual((source.generation, source.source_revision, source.source_sha256), (1, anchor, anchor))

    def test_a_draft_in_the_mailbox_does_not_erase_who_wrote(self):
        self.bind()
        item = thread("answered")
        draft = {"object": "draft", "id": "d1", "from": [{"name": "Me", "email": "owner@example.invalid"}]}
        self.poll([item])
        begun = {**item, "latest_draft_or_message": draft, "snippet": "Dear Ann, not finished"}
        self.assertEqual(self.poll([begun])[0]["same"], 1)
        row = ThreadSummary.objects.get()
        self.assertEqual((row.sender_name, row.sender_email, row.snippet), ("Ann", "ann@example.invalid", "Hello there"))
        # Reading it under the draft is kept, and the sender with it.
        self.poll([{**begun, "unread": False}])
        row.refresh_from_db()
        self.assertEqual((row.sender_name, row.unread), ("Ann", False))
        # Another message under the draft: nobody says who wrote it, so nobody is named until the draft is gone.
        newer = thread("answered", latest=LATER + 60, count=2, sender=("Bob", "bob@example.invalid"))
        self.poll([{**newer, "latest_draft_or_message": draft}])
        row.refresh_from_db()
        self.assertEqual((row.sender_email, row.message_count), ("", 2))
        self.poll([newer])
        row.refresh_from_db()
        self.assertEqual(row.sender_email, "bob@example.invalid")

    def test_same_second_overlaps_keep_the_fuller_row_without_pinning_old_counts_forever(self):
        self.bind()
        smaller = thread("same")
        larger = thread("same", count=2, sender=("New", "new@example.invalid"))
        other = thread("other")

        def handler(request):
            if "page_token" not in request.url.params:
                return httpx.Response(200, json={"data": [larger, other], "next_cursor": "next"})
            return httpx.Response(200, json={"data": [smaller, thread("other", count=2), {**larger, "unread": False}]})

        counts = poll_once(key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))
        row = ThreadSummary.objects.get(source__occurrence_ref="same")
        self.assertEqual((row.message_count, row.sender_name, row.unread, row.source.generation), (2, "New", False, 1))
        self.assertEqual((counts["new"], counts["older"], counts["updated"]), (2, 1, 2))
        self.assertEqual(ThreadSummary.objects.get(source__occurrence_ref="other").message_count, 2)
        # A later poll can observe a real deletion, even when the latest received second did not change.
        self.assertEqual(self.poll([smaller])[0]["updated"], 1)
        row.refresh_from_db()
        self.assertEqual(row.message_count, 1)

    def test_old_poll_cannot_repopulate_text_after_reconnect_or_route_replacement(self):
        self.bind()
        self.poll([thread("previous")])
        old, = polled_mailboxes()
        current = Mailbox.objects.get()
        configure_binding(tenant_id=self.tenant.pk, mailbox_id=current.pk, expected_generation=current.binding_generation,
                          enabled=True, replace_connection=True)
        self.assertFalse(ThreadSummary.objects.exists())
        with self.assertRaises(MailUnavailable):
            production_mail.record_thread(old, production_mail.thread_facts(thread("previous"), old, CUTOVER))
        self.assertFalse(ThreadSummary.objects.exists())
        reconnected, = polled_mailboxes()
        route = MailRoute.objects.get()
        configure_sender(tenant_id=self.tenant.pk, mailbox_id=current.pk, route_id=route.pk,
                         expected_generation=route.generation, enabled=True, sender_ref=GRANT,
                         sender_address="changed@example.invalid")
        with self.assertRaises(MailUnavailable):
            production_mail.record_thread(reconnected, production_mail.thread_facts(thread("old"), reconnected, CUTOVER))
        self.assertFalse(ThreadSummary.objects.exists())
        self.assertEqual(self.poll([thread("fresh")])[0]["new"], 1)

    def test_disabled_waiting_mailbox_is_not_requested_and_next_organization_still_polls(self):
        from cmdop_crm.access.services import provision_organization

        self.bind()
        boxes = polled_mailboxes()
        for name in ("Waiting", "Last"):
            tenant, _ = provision_organization(name=name, owner_user_id=self.user.pk, projects=[name])
            production_mail.bind_organization_mailbox(
                member_user_id=self.user.pk, project_id=Project.objects.get(tenant_id=tenant).pk,
                grant_id=str(uuid4()), mailbox_email=f"{name.lower()}@example.invalid", region="us")
            boxes.append(next(box for box in polled_mailboxes() if box.tenant_id == tenant))
        first, waiting, last = boxes
        seen = []

        async def handler(request):
            grant = request.url.path.split("/")[3]
            seen.append(grant)
            if grant == first.grant_id:
                await sync_to_async(configure_binding)(
                    tenant_id=waiting.tenant_id, mailbox_id=waiting.mailbox_id,
                    expected_generation=waiting.binding_generation, enabled=False)
            return httpx.Response(200, json={"data": [{**thread("shared-id"), "grant_id": grant}]})

        with patch.object(mail_poll, "poll_routes", return_value=(boxes, 0)):
            waits, logs = self._run_scheduled_polls(handler, lambda n: n == 1)
        self.assertEqual(seen, [first.grant_id, last.grant_id])
        self.assertEqual(waits, [(600, 0)])
        self.assertEqual(set(ThreadSummary.objects.values_list("mailbox_id", flat=True)),
                         {first.mailbox_id, last.mailbox_id})
        self.assertIn("inbox page=1 failed (route changed)", logs)
        self.assertIn("mailboxes=3 pages=2 threads=2", logs)
        self.assertIn("failed_mailboxes=1", logs)
        self.assertNotIn(waiting.grant_id, logs)

    def test_collecting_pages_also_rechecks_the_route_before_using_a_cursor(self):
        self.bind()
        box, = polled_mailboxes()
        seen = []

        async def handler(request):
            seen.append(request.url.params.get("page_token"))
            await sync_to_async(configure_sender)(
                tenant_id=box.tenant_id, mailbox_id=box.mailbox_id, route_id=box.route_id,
                expected_generation=box.route_generation, enabled=False, sender_ref="", sender_address="")
            return httpx.Response(200, json={"data": [], "next_cursor": "private-cursor"})

        with self.assertRaises(MailUnavailable):
            async_to_sync(production_mail.list_inbox_threads)(
                box, key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))
        self.assertEqual(seen, [None])

    def test_replaced_connection_between_pages_does_not_send_the_saved_cursor(self):
        self.bind()
        box, = polled_mailboxes()
        record_page = mail_poll._record_page
        seen = []

        def replace_after_page(*args):
            record_page(*args)
            configure_binding(tenant_id=box.tenant_id, mailbox_id=box.mailbox_id,
                              expected_generation=box.binding_generation, enabled=True, replace_connection=True)

        def handler(request):
            seen.append(request.url.params.get("page_token"))
            return httpx.Response(200, json={"data": [thread("first")], "next_cursor": "private-cursor"})

        with patch.object(mail_poll, "_record_page", replace_after_page):
            waits, logs = self._run_scheduled_polls(handler, lambda n: n == 1)
        self.assertEqual(seen, [None])
        self.assertEqual(waits, [(600, 0)])
        self.assertFalse(ThreadSummary.objects.exists())
        self.assertIn("inbox page=2 failed (route changed)", logs)
        self.assertIn("mailboxes=1 pages=1 threads=1", logs)
        self.assertNotIn("private-cursor", logs)
        self.assertNotIn(GRANT, logs)

    def test_route_change_during_a_read_rejects_even_an_empty_page_before_following_a_cursor(self):
        self.bind()
        box, = polled_mailboxes()
        requests = []

        async def handler(request):
            requests.append(request)
            await sync_to_async(configure_sender)(
                tenant_id=box.tenant_id, mailbox_id=box.mailbox_id, route_id=box.route_id,
                expected_generation=box.route_generation, enabled=True, sender_ref=GRANT,
                sender_address="changed@example.invalid")
            return httpx.Response(200, json={"data": [], "next_cursor": "private-token"})

        with self.assertRaises(MailUnavailable):
            poll_once(key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))
        self.assertEqual(len(requests), 1)
        self.assertFalse(ReplySource.objects.exists())

    def test_active_poll_needs_a_route_but_allows_a_genuinely_empty_inbox(self):
        env = {"CRM_MAILPOLL_CUTOVER": CUTOVER.isoformat(), "CRM_MAILPOLL_ENABLED": "1",
               "CRM_MAILPOLL_INTERVAL": "300", "CRM_MAILPOLL_PAGES": "2"}
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json={"data": []})

        run = partial(poll_once, transport_factory=transport(handler))
        with (patch.dict(os.environ, env), patch.object(mail_poll, "poll_once", run),
              patch.object(mail_poll, "read_key", return_value=KEY), patch.object(mail_poll, "HEARTBEAT") as beat):
            with self.assertRaisesMessage(CommandError, "Inbox poll incomplete"):
                mail_poll.Command().handle(once=True)
            self.assertFalse(requests)
            beat.write_text.assert_not_called()
            self.bind()
            mail_poll.Command().handle(once=True)
            self.assertEqual(len(requests), 1)
            beat.write_text.assert_called_once()

    def test_empty_page_with_a_cursor_continues_and_records_transport_failures(self):
        self.bind()

        def handler(request):
            if "page_token" not in request.url.params:
                return httpx.Response(200, json={"data": [], "next_cursor": "private-token"})
            if error:
                raise error("private-url", request=request)
            return httpx.Response(200, json={"data": [thread("ok")]})

        run = partial(poll_once, key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))
        for error, reason in ((httpx.ReadTimeout, "timeout"), (httpx.ConnectError, "network")):
            with self.assertLogs(mail_poll.log) as logs, self.assertRaises(ProviderBusy) as caught:
                run()
            self.assertEqual(caught.exception.reason, reason)
            self.assertIn(f"page=2 failed ({reason})", logs.output[0])
            self.assertNotIn("private", " ".join(logs.output))
            self.assertFalse(ReplySource.objects.exists())
        error = None
        result = run()
        self.assertEqual((result["pages"], result["threads"], result["new"]), (2, 1, 1))

    def test_malformed_route_does_not_hide_a_good_mailbox_or_report_a_healthy_pass(self):
        self.bind()
        other_grant = str(uuid4())
        bind_owner_mailbox(owner_user_id=self.user.pk, grant_id=other_grant,
                           mailbox_email="other@example.invalid", region="us")
        Mailbox.objects.filter(physical_ref=production_mail.physical_ref("us", other_grant)).update(
            physical_ref="private-invalid")
        requests = []

        def handler(request):
            requests.append(request.url.path)
            return httpx.Response(200, json={"data": [thread("ok")]})

        with self.assertLogs(mail_poll.log) as logs, self.assertRaises(MailUnavailable):
            poll_once(key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))
        self.assertEqual(requests, [f"/v3/grants/{GRANT}/threads"])
        self.assertEqual(ThreadSummary.objects.count(), 1)
        self.assertIn("failed_mailboxes=1", logs.output[-1])
        self.assertIn("invalid_routes=1 deferred_routes=0", logs.output[-1])
        for sensitive in ("private", GRANT, other_grant, OWNER):
            self.assertNotIn(sensitive, " ".join(logs.output))

    def test_failed_grant_does_not_starve_another_mailbox_but_rate_limit_stops_the_pass(self):
        self.bind()
        other_grant = str(uuid4())
        bind_owner_mailbox(owner_user_id=self.user.pk, grant_id=other_grant,
                           mailbox_email="other@example.invalid", region="us")
        boxes = sorted(polled_mailboxes(), key=lambda box: box.grant_id != GRANT)
        seen = []

        def handler(request):
            grant = request.url.path.split("/")[3]
            seen.append(grant)
            if grant == GRANT:
                return httpx.Response(status)
            return httpx.Response(200, json={"data": [{**thread("a1"), "grant_id": other_grant}]})

        with patch.object(mail_poll, "poll_routes", return_value=(boxes, 0)):
            status = 429
            with self.assertRaises(ProviderBusy) as limited:
                poll_once(key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))
            self.assertEqual(limited.exception.reason, "429")
            self.assertEqual(seen, [GRANT])
            self.assertFalse(ReplySource.objects.exists())
            for status, error in ((503, ProviderBusy), (403, MailUnavailable)):
                seen.clear()
                with self.assertRaises(error):
                    poll_once(key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))
                self.assertEqual(seen, [GRANT, other_grant])
                self.assertEqual(ReplySource.objects.get().mailbox_id, boxes[1].mailbox_id)
                self.assertEqual(ThreadSummary.objects.get().mailbox_id, boxes[1].mailbox_id)

    def _run_scheduled_polls(self, handler, stop_after):
        env = {"CRM_MAILPOLL_CUTOVER": CUTOVER.isoformat(), "CRM_MAILPOLL_ENABLED": "1",
               "CRM_MAILPOLL_INTERVAL": "300", "CRM_MAILPOLL_PAGES": "2"}
        run = partial(poll_once, transport_factory=transport(handler))
        waits = []
        with (patch.dict(os.environ, env), patch.object(mail_poll, "poll_once", run),
              patch.object(mail_poll, "read_key", return_value=KEY), patch.object(mail_poll, "time") as clock,
              patch.object(mail_poll, "HEARTBEAT") as beat, self.assertLogs(mail_poll.log) as logs):
            def wait(delay):
                waits.append((delay, beat.write_text.call_count))
                if stop_after(len(waits)):
                    raise StopIteration

            clock.sleep.side_effect = wait
            with self.assertRaises(StopIteration):
                mail_poll.Command().handle()
        return waits, " ".join(logs.output)

    def test_scheduled_retry_after_page_two_limit_reaches_another_organization(self):
        from cmdop_crm.access.services import provision_organization

        self.bind()
        tenant, _ = provision_organization(name="Second", owner_user_id=self.user.pk, projects=["Support"])
        production_mail.bind_organization_mailbox(
            member_user_id=self.user.pk, project_id=Project.objects.get(tenant_id=tenant).pk,
            grant_id=str(uuid4()), mailbox_email="second@example.invalid", region="us")
        boxes = sorted(polled_mailboxes(), key=lambda box: box.route_id)
        first, other = [box.grant_id for box in boxes]
        self.assertNotEqual(boxes[0].tenant_id, boxes[1].tenant_id)
        passes = [[]]
        persisted = []

        def handler(request):
            grant = request.url.path.split("/")[3]
            cursor = request.url.params.get("page_token")
            passes[-1].append((grant, cursor))
            if cursor:
                return httpx.Response(429 if len(passes) < 3 else 200, json={"data": []})
            data = {"data": [{**thread("same-id"), "grant_id": grant}]}
            if grant == first:
                data["next_cursor"] = "private-cursor"
            return httpx.Response(200, json=data)

        def stop(number):
            persisted.append(ThreadSummary.objects.count())
            if number == 3:
                return True
            passes.append([])

        with patch.object(mail_poll, "poll_routes", return_value=(boxes, 0)):
            waits, logs = self._run_scheduled_polls(handler, stop)
        limited = [(first, None), (first, "private-cursor")]
        self.assertEqual(passes, [limited, [(other, None), *limited], [*limited, (other, None)]])
        self.assertEqual(waits, [(600, 0), (1200, 0), (300, 1)])
        self.assertEqual(persisted, [1, 2, 2])
        self.assertEqual(logs.count("deferred_routes="), 2)
        self.assertIn("mailpoll partial mailboxes=1 pages=1", logs)
        self.assertIn("mailpoll partial mailboxes=2 pages=2", logs)
        self.assertLess(logs.index("invalid_routes=0 deferred_routes=1"),
                        logs.index("invalid_routes=0 deferred_routes=0"))
        self.assertEqual(set(ReplySource.objects.values_list("mailbox_id", "generation")),
                         {(box.mailbox_id, 1) for box in boxes})
        for private in (first, other, "private-cursor", "same-id", "example.invalid"):
            self.assertNotIn(private, logs)

    def test_invalid_route_and_rate_limit_leave_distinct_retry_counts(self):
        self.bind()
        for name in ("second", "third", "invalid"):
            bind_owner_mailbox(owner_user_id=self.user.pk, grant_id=str(uuid4()),
                               mailbox_email=f"{name}@example.invalid", region="us")
        invalid = MailRoute.objects.get(sender_address="invalid@example.invalid")
        Mailbox.objects.filter(pk=invalid.mailbox_id).update(physical_ref="invalid")
        calls = []

        def handler(request):
            calls.append(request.url.path)
            if "page_token" in request.url.params:
                return httpx.Response(429)
            grant = request.url.path.split("/")[3]
            return httpx.Response(200, json={"data": [{**thread("saved"), "grant_id": grant}],
                                             "next_cursor": "private"})

        waits, logs = self._run_scheduled_polls(handler, lambda n: n == 1)
        self.assertEqual(waits, [(600, 0)])
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])
        self.assertEqual(ThreadSummary.objects.count(), 1)
        self.assertIn("mailpoll partial mailboxes=2 pages=1 threads=1 new=1 updated=0 same=0 skipped=0 "
                      "not_recorded=0 failed_mailboxes=2 older=0 invalid_routes=1 deferred_routes=2", logs)
        self.assertIn("provider busy (429), next try in 600s", logs)

    def test_one_success_per_pass_does_not_starve_the_second_mailbox(self):
        self.bind()
        bind_owner_mailbox(owner_user_id=self.user.pk, grant_id=str(uuid4()),
                           mailbox_email="second@example.invalid", region="us")
        boxes = sorted(polled_mailboxes(), key=lambda box: box.route_id)
        seen = []

        def handler(request):
            grant = request.url.path.split("/")[3]
            seen.append(grant)
            if len(seen) % 2 == 0:
                return httpx.Response(429)
            return httpx.Response(200, json={"data": [{**thread("t1"), "grant_id": grant}]})

        with patch.object(mail_poll, "poll_routes", return_value=(boxes, 0)):
            waits, _ = self._run_scheduled_polls(handler, lambda n: n == 2)
        self.assertEqual(seen, [box.grant_id for box in boxes + boxes[::-1]])
        self.assertEqual(waits, [(600, 0), (1200, 0)])
        self.assertEqual(ThreadSummary.objects.count(), 2)

    def test_repeated_first_page_rate_limits_rotate_over_current_routes_only(self):
        self.bind()
        for name in ("second", "third"):
            bind_owner_mailbox(owner_user_id=self.user.pk, grant_id=str(uuid4()),
                               mailbox_email=f"{name}@example.invalid", region="us")
        a, b, c = sorted(polled_mailboxes(), key=lambda box: box.route_id)
        snapshots = [([a, b, c], 0), ([c, a, b], 0), ([a, c], 0), ([c, a], 0)]
        seen = []

        def handler(request):
            seen.append(request.url.path.split("/")[3])
            return httpx.Response(429)

        with patch.object(mail_poll, "poll_routes", side_effect=snapshots):
            waits, logs = self._run_scheduled_polls(handler, lambda n: n == len(snapshots))
        self.assertEqual(logs.count("invalid_routes=0 deferred_routes=2"), 2)
        self.assertEqual(logs.count("invalid_routes=0 deferred_routes=1"), 2)
        self.assertEqual(seen, [a.grant_id, b.grant_id, c.grant_id, a.grant_id])
        self.assertEqual(waits, [(600, 0), (1200, 0), (1800, 0), (1800, 0)])
        self.assertFalse(ReplySource.objects.exists())

    def test_rate_limit_on_page_two_stops_both_mailboxes_without_reading_the_error_body(self):
        self.bind()
        other = str(uuid4())
        bind_owner_mailbox(owner_user_id=self.user.pk, grant_id=other,
                           mailbox_email="other@example.invalid", region="us")
        boxes = sorted(polled_mailboxes(), key=lambda box: box.grant_id != GRANT)
        calls = []

        def handler(request):
            grant = request.url.path.split("/")[3]
            calls.append(grant)
            if grant == other:
                return httpx.Response(200, json={"data": []})
            if "page_token" not in request.url.params:
                return httpx.Response(200, json={"data": [thread("saved")], "next_cursor": "private-cursor"})
            return httpx.Response(429, stream=body)

        with patch.object(mail_poll, "poll_routes", return_value=(boxes, 0)):
            for close_error in (False, True):
                calls.clear()
                body = InterruptedBody(close_error)
                with self.assertLogs(mail_poll.log) as logs, self.assertRaises(ProviderBusy) as caught:
                    poll_once(key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))
                self.assertEqual(calls, [GRANT, GRANT])
                self.assertEqual(caught.exception.reason, "429")
                self.assertTrue(body.closed)
                self.assertFalse(body.started)
                self.assertIn("page=2 failed (429)", logs.output[0])
                self.assertNotIn("private", " ".join(logs.output))
                self.assertEqual(ReplySource.objects.get().generation, 1)
                self.assertEqual(ThreadSummary.objects.count(), 1)

    def test_close_failures_preserve_a_timeout_but_fail_a_completed_read(self):
        class Disconnect(httpx.MockTransport):
            async def aclose(self):
                raise httpx.CloseError("private transport failure")

        self.bind()
        body = InterruptedBody(close_error=True)
        for response, reason in ((httpx.Response(200, stream=body), "timeout"),
                                 (httpx.Response(200, json={"data": []}), "network")):
            with self.subTest(reason=reason), self.assertLogs(mail_poll.log) as logs, self.assertRaises(ProviderBusy) as caught:
                poll_once(key=KEY, since=CUTOVER, pages=1, transport_factory=lambda: Disconnect(lambda _: response))
            self.assertEqual(caught.exception.reason, reason)
            self.assertIn(f"page=1 failed ({reason})", logs.output[0])
            self.assertNotIn("private", " ".join(logs.output))
        self.assertTrue(body.closed)
        self.assertFalse(ReplySource.objects.exists())

    def test_status_survives_an_unreadable_error_body_but_a_200_still_requires_the_body(self):
        self.bind()
        for status, error, reason in ((503, ProviderBusy, "503"), (403, MailUnavailable, "response"),
                                      (200, ProviderBusy, "timeout")):
            body = InterruptedBody()
            with self.subTest(status=status), self.assertLogs(mail_poll.log) as logs, self.assertRaises(error):
                poll_once(key=KEY, since=CUTOVER, pages=1, transport_factory=transport(
                    lambda request: httpx.Response(status, stream=body)))
            self.assertEqual(body.started, status == 200)
            self.assertTrue(body.closed)
            self.assertIn(f"page=1 failed ({reason})", logs.output[0])
            self.assertNotIn("private", " ".join(logs.output))
        self.assertFalse(ReplySource.objects.exists())

    def test_unreadable_nested_response_is_an_incomplete_pass_and_the_next_poll_can_recover(self):
        self.bind()
        content = b'{"data":' + b'[' * 10000 + b']' * 10000 + b'}'
        with self.assertLogs(mail_poll.log) as logs, self.assertRaises(MailUnavailable):
            poll_once(key=KEY, since=CUTOVER, pages=1, transport_factory=transport(
                lambda request: httpx.Response(200, content=content)))
        self.assertIn("page=1 failed (response)", logs.output[0])
        self.assertFalse(ReplySource.objects.exists())
        self.assertEqual(self.poll([thread("back")])[0]["new"], 1)

    def test_invalid_or_cyclic_pagination_never_counts_as_exhausted(self):
        self.bind()
        for tokens in ([False], [0], [[]], [{}], [""], [" "], ["private\ncursor"], ["private", "private"],
                       ["private", "opaque", "private"]):
            requests = []

            def handler(request):
                requests.append(request.url.params.get("page_token"))
                return httpx.Response(200, json={"data": [thread("ok")], "next_cursor": tokens[len(requests) - 1]})

            with self.subTest(tokens=tokens), self.assertLogs(production_mail.log, level="WARNING") as logs:
                with self.assertRaises(MailUnavailable):
                    poll_once(key=KEY, since=CUTOVER, pages=len(tokens), transport_factory=transport(handler))
                self.assertEqual(requests, [None, *tokens[:-1]])
                self.assertIn(f"page={len(tokens)} failed", logs.output[0])
                self.assertNotIn("private", logs.output[0])
        self.assertEqual(ThreadSummary.objects.count(), 1)
        self.assertFalse(ReplySource.objects.get().eligible)

    def test_cursor_rejected_by_http_client_cannot_abort_the_worker_or_expose_the_url(self):
        self.bind()

        def handler(request):
            if "page_token" not in request.url.params:
                return httpx.Response(200, json={"data": [thread("ok")], "next_cursor": "private-token"})
            raise httpx.InvalidURL(str(request.url))

        with self.assertLogs(mail_poll.log) as logs, self.assertRaises(MailUnavailable):
            poll_once(key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))
        self.assertEqual(logs.records[0].getMessage(), "mailpoll inbox page=2 failed (invalid URL)")
        self.assertNotIn("private-token", " ".join(logs.output))
        self.assertNotIn(GRANT, " ".join(logs.output))
        self.assertEqual(ThreadSummary.objects.count(), 1)

    def test_valid_continuation_at_the_limit_is_reported_without_an_extra_request(self):
        self.bind()
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json={"data": [thread("ok")], "next_cursor": "private-token"})

        with patch.object(production_mail, "MAX_PAGES", 1), self.assertLogs(mail_poll.log, level="INFO") as logs:
            counts = poll_once(key=KEY, since=CUTOVER, pages=1, transport_factory=transport(handler))
        self.assertEqual(len(requests), 1)
        self.assertEqual([row.getMessage() for row in logs.records], ["mailpoll inbox page_limit=1 more=true"])
        self.assertEqual((counts["new"], counts["pages"], counts["failed_mailboxes"]), (1, 1, 0))

    def test_bad_page_shape_never_looks_like_an_empty_or_complete_poll(self):
        self.bind()
        for rows in (None, {"private": "text"}, [thread("ok")] * (production_mail.PAGE_SIZE + 1)):
            with self.assertLogs(mail_poll.log) as logs, self.assertRaises(MailUnavailable):
                self.poll(rows)
            self.assertEqual(logs.records[0].getMessage(), "mailpoll inbox page=1 failed (rows)")
            self.assertIn("mailpoll partial mailboxes=1 pages=0 threads=0", logs.output[-1])
        self.assertFalse(ReplySource.objects.exists())

    def verify_two_failures_then_recovery(self, handler):
        run = partial(poll_once, transport_factory=transport(handler))
        env = {"CRM_MAILPOLL_CUTOVER": CUTOVER.isoformat(), "CRM_MAILPOLL_ENABLED": "1",
               "CRM_MAILPOLL_INTERVAL": "300", "CRM_MAILPOLL_PAGES": "2"}
        with (patch.dict(os.environ, env), patch.object(mail_poll, "poll_once", run),
              patch.object(mail_poll, "read_key", return_value=KEY), patch.object(mail_poll, "time") as clock,
              patch.object(mail_poll, "HEARTBEAT") as beat, self.assertLogs(mail_poll.log, level="INFO") as logs):
            ticks = []

            def sleep(delay):
                ticks.append((delay, beat.write_text.call_count))
                if len(ticks) == 3:
                    raise StopIteration

            clock.sleep.side_effect = sleep
            clock.time.return_value = 100
            with self.assertRaises(StopIteration):
                mail_poll.Command().handle()
        self.assertEqual(ticks, [(600, 0), (1200, 0), (300, 1)])
        beat.write_text.assert_called_once_with("100")
        return [record.getMessage() for record in logs.records]

    def test_two_hundred_with_another_grant_cannot_recover_a_partial_poll(self):
        self.bind()
        other = str(uuid4())
        private = thread("private")
        private["grant_id"] = other
        # In order: failed second page, wrong grant on retry, then the real second page.
        replies = iter([httpx.Response(503), httpx.Response(200, json={"data": [private]}),
                        httpx.Response(200, json={"data": [thread("second")]})])

        def handler(request):
            if "page_token" in request.url.params:
                return next(replies)
            return httpx.Response(200, json={"data": [thread("first")], "next_cursor": "private-token"})

        messages = self.verify_two_failures_then_recovery(handler)
        self.assertIn("mailpoll inbox page=2 failed (wrong grant)", messages)
        self.assertIn("mailpoll ok mailboxes=1 pages=2 threads=2 new=1 updated=0 same=1", messages[-1])
        for sensitive in ("private", GRANT, other, OWNER, "Subject", "example.invalid", KEY.get_secret_value()):
            self.assertNotIn(sensitive, " ".join(messages))
        self.assertEqual(set(ReplySource.objects.values_list("occurrence_ref", "generation")),
                         {("first", 1), ("second", 1)})
        self.assertEqual(ThreadSummary.objects.count(), 2)

    def test_nested_sender_must_belong_to_the_expected_mailbox_and_thread(self):
        self.bind()
        other = str(uuid4())
        message = thread("checked")
        nested = message["latest_draft_or_message"]
        nested.update(grant_id=GRANT, thread_id=message["id"], id=message["message_ids"][0])
        self.poll([message])
        for change, reason in (({"grant_id": other}, "wrong grant"), ({"thread_id": "foreign"}, "invalid thread"),
                               ({"id": "foreign-message"}, "invalid thread")):
            conflicting = {**nested, **change, "from": [{"email": "foreign@example.invalid"}]}
            with self.subTest(field=next(iter(change))):
                with self.assertLogs(mail_poll.log) as logs, self.assertRaises(MailUnavailable):
                    self.poll([{**message, "latest_draft_or_message": conflicting}])
                self.assertIn(f"mailpoll inbox page=1 failed ({reason})", [r.getMessage() for r in logs.records])
                self.assertNotIn(other, " ".join(logs.output))
                self.assertNotIn("foreign", " ".join(logs.output))
                self.assertEqual(ThreadSummary.objects.get().sender_email, "ann@example.invalid")
                self.assertEqual(ReplySource.objects.get().generation, 1)

    def test_filtered_only_page_and_draft_do_not_cause_a_false_failure(self):
        self.bind()
        original = thread("current")
        draft = {**original, "latest_draft_or_message": {
            "object": "draft", "id": "draft-id", "thread_id": "current", "grant_id": GRANT,
        }}
        excluded = [thread("earlier", latest=int(CUTOVER.timestamp()) - 1),
                    thread("other", folders=["SENT"]), thread("social", folders=["INBOX", "CATEGORY_SOCIAL"])]
        counts, _ = self.poll(excluded)
        self.assertEqual((counts["skipped"], counts["not_recorded"], counts["failed_mailboxes"]), (3, 0, 0))
        self.assertFalse(ThreadSummary.objects.exists())
        counts, _ = self.poll([draft])
        self.assertEqual((counts["new"], counts["not_recorded"]), (1, 0))

    def test_only_unreadable_rows_cannot_complete_an_empty_inbox(self):
        self.bind()
        for invalid in (None, {}, {**thread("private"), "object": "message"},
                        {**thread("private"), "message_ids": []},
                        {**thread("private"), "folders": None}, {**thread("private"), "id": "invalid id"},
                        thread("private", latest=10**30), thread("private", latest=True)):
            with self.subTest(row=type(invalid)), self.assertLogs(mail_poll.log) as logs, self.assertRaises(MailUnavailable):
                self.poll([invalid])
            self.assertIn("mailpoll inbox page=1 failed (invalid thread)", [r.getMessage() for r in logs.records])
            self.assertIn("skipped=0 not_recorded=1 failed_mailboxes=1", logs.output[-1])
            self.assertNotIn("private", " ".join(logs.output))
        self.assertFalse(ReplySource.objects.exists())
        self.assertFalse(ThreadSummary.objects.exists())

    def test_malformed_rows_do_not_prevent_recording_the_other_threads(self):
        self.bind()
        with self.assertLogs(mail_poll.log) as logs, self.assertRaises(MailUnavailable):
            self.poll([thread("broken", folders=["INBOX", {}]), thread("invalid", latest=10**30), thread("ok")])
        self.assertIn("new=1 updated=0 same=0 skipped=0 not_recorded=2 failed_mailboxes=1", logs.output[-1])
        self.assertEqual(ReplySource.objects.get().occurrence_ref, "ok")
        counts, _ = self.poll([thread("broken"), thread("invalid"), thread("ok")])
        self.assertEqual((counts["same"], counts["new"]), (1, 2))
        self.assertEqual(ThreadSummary.objects.count(), 3)

    def test_damaged_summary_does_not_replace_saved_mail_or_mark_it_read(self):
        self.bind()
        self.poll([thread("saved")])
        original = ThreadSummary.objects.values().get()
        for broken in ({"unread": "false"}, {"unread": 1}, {"subject": ["private"]}, {"snippet": {}}):
            with self.subTest(field=next(iter(broken))), self.assertLogs(mail_poll.log) as logs:
                with self.assertRaises(MailUnavailable):
                    self.poll([{**thread("saved", latest=LATER + 1), **broken}])
                self.assertIn("not_recorded=1 failed_mailboxes=1", logs.output[-1])
                self.assertEqual(ThreadSummary.objects.values().get(), original)
                self.assertEqual(ReplySource.objects.get().generation, 1)
        counts, _ = self.poll([{**thread("saved", latest=LATER + 1), "subject": None, "snippet": "", "unread": False}])
        self.assertEqual(counts["updated"], 1)
        self.assertEqual(ThreadSummary.objects.values_list("subject", "snippet", "unread").get(), ("", "", False))

    def test_damaged_text_after_busy_response_keeps_other_rows_and_retries(self):
        self.bind()
        # Broken UTF-16 can arrive escaped in otherwise valid JSON. Use the wire representation.
        damaged = [{**thread("lost"), "snippet": "private\ud800"},
                   thread("badname", sender=("private\udc00", "ann@example.invalid")), thread("ok")]
        repaired = [{**thread("lost"), "snippet": "Ready \U0001f600"}, thread("badname"), thread("ok")]
        replies = iter([httpx.Response(503), httpx.Response(200, content=json.dumps({"data": damaged})),
                        httpx.Response(200, content=json.dumps({"data": repaired}))])
        messages = self.verify_two_failures_then_recovery(lambda request: next(replies))
        self.assertIn("mailpoll inbox page=1 failed (invalid thread)", messages)
        self.assertIn("new=1 updated=0 same=0 skipped=0 not_recorded=2 failed_mailboxes=1", " ".join(messages))
        self.assertIn("threads=3 new=2 updated=0 same=1", messages[-1])
        self.assertNotIn("private", " ".join(messages))
        self.assertEqual(ThreadSummary.objects.get(source__occurrence_ref="lost").snippet, "Ready \U0001f600")
        self.assertEqual(list(ReplySource.objects.values_list("generation", flat=True)), [1, 1, 1])

    def test_mixed_grants_keep_own_rows_and_skip_the_untrusted_cursor(self):
        self.bind()
        other = str(uuid4())
        bind_owner_mailbox(owner_user_id=self.user.pk, grant_id=other,
                           mailbox_email="other@example.invalid", region="us")
        boxes = sorted(polled_mailboxes(), key=lambda box: box.grant_id != GRANT)
        seen = []

        def handler(request):
            grant = request.url.path.split("/")[3]
            seen.append(grant)
            self.assertNotIn("page_token", request.url.params)
            if grant == GRANT:
                return httpx.Response(200, json={"data": [{**thread("foreign"), "grant_id": other}, thread("own")],
                                                 "next_cursor": "private-token"})
            return httpx.Response(200, json={"data": [{**thread("other"), "grant_id": other}]})

        with (patch.object(mail_poll, "poll_routes", return_value=(boxes, 0)),
              self.assertLogs(mail_poll.log) as logs, self.assertRaises(MailUnavailable)):
            poll_once(key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))
        self.assertEqual(seen, [GRANT, other])
        self.assertIn("new=2 updated=0 same=0 skipped=0 not_recorded=1 failed_mailboxes=1", logs.output[-1])
        self.assertEqual(dict(ReplySource.objects.values_list("occurrence_ref", "mailbox_id")),
                         {"own": boxes[0].mailbox_id, "other": boxes[1].mailbox_id})

    def test_foreign_grant_invalidates_cursor_before_row_filters(self):
        self.bind()
        other = str(uuid4())
        for row in ({"object": "message", "grant_id": other},
                    {**thread("excluded", folders=["SENT"]), "latest_draft_or_message": {"grant_id": other}}):
            def handler(request):
                self.assertNotIn("page_token", request.url.params)
                return httpx.Response(200, json={"data": [row], "next_cursor": "private-token"})

            with self.assertLogs(mail_poll.log) as logs, self.assertRaises(MailUnavailable):
                poll_once(key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))
            self.assertEqual(logs.records[0].getMessage(), "mailpoll inbox page=1 failed (wrong grant)")
        self.assertFalse(ReplySource.objects.exists())

    def test_invalid_row_keeps_later_pages_and_reports_page_within_its_own_mailbox(self):
        self.bind()
        other = str(uuid4())
        bind_owner_mailbox(owner_user_id=self.user.pk, grant_id=other,
                           mailbox_email="second@example.invalid", region="us")
        boxes = sorted(polled_mailboxes(), key=lambda box: box.grant_id != GRANT)
        seen = []

        def handler(request):
            grant = request.url.path.split("/")[3]
            seen.append(grant)
            if grant == GRANT:
                return httpx.Response(200, json={"data": [thread("own")]})
            if "page_token" not in request.url.params:
                return httpx.Response(200, json={"data": [None], "next_cursor": "next"})
            return httpx.Response(200, json={"data": [{**thread("later"), "grant_id": other}]})

        with (patch.object(mail_poll, "poll_routes", return_value=(boxes, 0)),
              self.assertLogs(mail_poll.log) as logs, self.assertRaises(MailUnavailable)):
            poll_once(key=KEY, since=CUTOVER, pages=2, transport_factory=transport(handler))
        self.assertEqual(seen, [GRANT, other, other])
        self.assertEqual(logs.records[0].getMessage(), "mailpoll inbox page=1 failed (invalid thread)")
        self.assertIn("pages=3 threads=3 new=2 updated=0 same=0 skipped=0 not_recorded=1 failed_mailboxes=1",
                      logs.output[-1])
        self.assertEqual(dict(ReplySource.objects.values_list("occurrence_ref", "mailbox_id")),
                         {"own": boxes[0].mailbox_id, "later": boxes[1].mailbox_id})

    def test_record_failure_is_distinct_from_a_filtered_thread_and_replay_recovers_it(self):
        self.bind()
        original = mail_poll.record_thread
        rows = [thread("missed"), thread("ignored", folders=["SENT"]), thread("ok")]

        def first_attempt(box, facts):
            if facts.thread_id == "missed":
                raise MailUnavailable()
            return original(box, facts)

        with patch.object(mail_poll, "record_thread", side_effect=first_attempt), self.assertLogs(mail_poll.log) as logs:
            with self.assertRaises(MailUnavailable):
                self.poll(rows)
        self.assertIn("skipped=1 not_recorded=1 failed_mailboxes=1", logs.output[-1])
        self.assertEqual(ReplySource.objects.get().occurrence_ref, "ok")
        counts, _ = self.poll(rows)
        self.assertEqual((counts["new"], counts["same"], counts["skipped"]), (1, 1, 1))
        self.assertEqual(ThreadSummary.objects.count(), 2)

    def test_one_shot_status_reports_partial_progress_without_updating_the_heartbeat(self):
        self.bind()

        def handler(request):
            if "page_token" not in request.url.params:
                return httpx.Response(200, json={"data": [thread("ok")], "next_cursor": "private-token"})
            if status == 200:
                return httpx.Response(200, json={"data": [thread("second")]})
            return httpx.Response(status, json={"error": "private-diagnostic"})

        env = {"CRM_MAILPOLL_CUTOVER": CUTOVER.isoformat(), "CRM_MAILPOLL_ENABLED": "1",
               "CRM_MAILPOLL_INTERVAL": "300", "CRM_MAILPOLL_PAGES": "2"}
        run = partial(poll_once, transport_factory=transport(handler))
        with (patch.dict(os.environ, env), patch.object(mail_poll, "poll_once", run),
              patch.object(mail_poll, "read_key", return_value=KEY), patch.object(mail_poll, "HEARTBEAT") as beat):
            for status in (503, 429, 403):
                with self.assertLogs(mail_poll.log) as logs, self.assertRaisesMessage(CommandError, "Inbox poll incomplete"):
                    mail_poll.Command().handle(once=True)
                beat.write_text.assert_not_called()
                summary = logs.records[-1].getMessage()
                self.assertIn("mailpoll partial mailboxes=1 pages=1 threads=1", summary)
                self.assertIn("failed_mailboxes=1", summary)
                for sensitive in ("private", GRANT, OWNER, "Subject", "example.invalid", KEY.get_secret_value()):
                    self.assertNotIn(sensitive, " ".join(logs.output))
            status = 200
            with self.assertLogs(mail_poll.log, level="INFO") as logs:
                mail_poll.Command().handle(once=True)
            beat.write_text.assert_called_once()
            self.assertIn("mailpoll ok mailboxes=1 pages=2 threads=2 new=1 updated=0 same=1", logs.output[-1])
            self.assertEqual(ThreadSummary.objects.count(), 2)

    def test_daemon_backoff_resets_only_on_success_and_idle_does_not_query_mail(self):
        env = {"CRM_MAILPOLL_CUTOVER": CUTOVER.isoformat(), "CRM_MAILPOLL_ENABLED": "1",
               "CRM_MAILPOLL_INTERVAL": "300", "CRM_MAILPOLL_PAGES": "2"}
        outcomes = [ProviderBusy("timeout"), MailUnavailable(), ProviderBusy("503"), ProviderBusy("429"), {"new": 0}]
        with (patch.dict(os.environ, env), patch.object(mail_poll, "poll_once", side_effect=outcomes) as poll,
              patch.object(mail_poll, "read_key", return_value=KEY) as read_key, patch.object(mail_poll, "time") as clock,
              patch.object(mail_poll, "HEARTBEAT") as beat):
            clock.time.return_value = 100
            clock.sleep.side_effect = [None, None, None, None, StopIteration]
            with self.assertRaises(StopIteration):
                mail_poll.Command().handle()
            self.assertEqual([call.args[0] for call in clock.sleep.call_args_list], [600, 1200, 1800, 1800, 300])
            beat.write_text.assert_called_once_with("100")
            os.environ["CRM_MAILPOLL_ENABLED"] = "0"
            clock.time.return_value = 200
            mail_poll.Command().handle(once=True)
            self.assertEqual(poll.call_count, 5)
            self.assertEqual(read_key.call_count, 5)
            beat.write_text.assert_called_with("200")

    def test_disabling_the_binding_or_route_deletes_stored_mail_text(self):
        self.bind()
        self.poll([thread("a1"), thread("b2")])
        box = Mailbox.objects.get()
        route = MailRoute.objects.get()
        configure_sender(tenant_id=self.tenant.pk, mailbox_id=box.pk, route_id=route.pk,
                         expected_generation=route.generation, enabled=False, sender_ref="", sender_address="")
        self.assertEqual(ThreadSummary.objects.count(), 0)
        self.assertEqual(polled_mailboxes(), [])
        self.bind()
        self.poll([thread("a1", latest=LATER + 5)])
        self.assertEqual(ThreadSummary.objects.count(), 1)
        box.refresh_from_db()
        configure_binding(tenant_id=self.tenant.pk, mailbox_id=box.pk, expected_generation=box.binding_generation,
                          enabled=False)
        self.assertEqual(ThreadSummary.objects.count(), 0)

    def request(self, path, user=None):
        token = str(AccessToken.for_user(user or self.user))
        return self.client.get(f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/workspace/inbox/{path}",
                               HTTP_HOST="localhost", HTTP_AUTHORIZATION=f"Bearer {token}")

    def test_thread_list_is_newest_first_and_scoped_to_the_viewer(self):
        self.bind()
        self.poll([thread("a1", latest=LATER), thread("b2", latest=LATER + 600, sender=("", "bob@example.invalid"))])
        response = self.request("threads/")
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual([t["subject"] for t in body["threads"]], ["Subject b2", "Subject a1"])
        self.assertEqual(body["threads"][0]["senderName"], None)
        self.assertFalse(body["truncated"])
        self.assertNotIn("body", body["threads"][0])
        stranger = get_user_model().objects.create_user(email="stranger@example.invalid", password=None)
        self.assertEqual(self.request("threads/", user=stranger).status_code, 403)

    def test_live_thread_is_plain_text_and_busy_is_honest(self):
        self.bind()
        self.poll([thread("a1")])
        source = ReplySource.objects.get()
        html = ('<p>Hi <b>there</b></p><script>alert(1)</script><img src="http://tracker.invalid/p.gif">'
                '<a href="https://example.invalid/x">link</a><style>p{}</style><form><input></form>')
        messages = [{"id": "m1", "grant_id": GRANT, "thread_id": "a1", "date": LATER, "body": html,
                     "from": [{"name": "Ann", "email": "ann@example.invalid"}], "attachments": [{}, {}]}]
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(200, json={"data": messages, "next_cursor": None})

        with override_settings(CRM_NYLAS_API_KEY=KEY), patch.object(production_mail, "tls_transport",
                                                                    transport(handler)):
            response = self.request(f"threads/{source.pk}/")
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["state"], "ready")
        text = body["messages"][0]["body"]
        self.assertIn("Hi there", text)
        self.assertIn("link (https://example.invalid/x)", text)
        for unwanted in ("<", "script", "alert", "tracker.invalid", "img"):
            self.assertNotIn(unwanted, text)
        self.assertEqual(body["messages"][0]["attachments"], 2)
        self.assertEqual(seen[0].url.path, f"/v3/grants/{GRANT}/messages")
        self.assertEqual(dict(seen[0].url.params), {"thread_id": "a1", "limit": "20"})
        with override_settings(CRM_NYLAS_API_KEY=KEY), patch.object(
                production_mail, "tls_transport", transport(lambda request: httpx.Response(429))):
            busy = self.request(f"threads/{source.pk}/").json()
        self.assertEqual((busy["state"], busy["messages"]), ("busy", []))
        with override_settings(CRM_NYLAS_API_KEY=None):
            self.assertEqual(self.request(f"threads/{source.pk}/").json()["state"], "unavailable")

    def test_live_thread_rejects_repeated_ids_but_allows_equal_bodies(self):
        self.bind()
        self.poll([thread("a1", count=2)])
        source = ReplySource.objects.get()
        first = {"id": "ma10", "grant_id": GRANT, "thread_id": "a1", "date": LATER, "body": "Hello"}
        second = {**first, "id": "ma11"}
        rows = iter([[first, first], [first, {**first, "body": "Different"}], [first, second]])
        responses = transport(lambda request: httpx.Response(200, json={"data": next(rows)}))
        with override_settings(CRM_NYLAS_API_KEY=KEY), patch.object(production_mail, "tls_transport", responses):
            for case in ("identical", "conflicting"):
                with self.subTest(case=case):
                    body = self.request(f"threads/{source.pk}/").json()
                    self.assertEqual((body["state"], body["messages"]), ("unavailable", []))
            restored = self.request(f"threads/{source.pk}/").json()
        self.assertEqual(restored["state"], "ready")
        self.assertEqual([message["body"] for message in restored["messages"]], ["Hello", "Hello"])

    def _read_during_change(self, change, status=200):
        self.bind()
        self.poll([thread("a1")])
        source = ReplySource.objects.get()
        calls = []

        async def handler(request):
            calls.append(request.url.path)
            await sync_to_async(change)()
            return httpx.Response(status, json={"data": [
                {"id": "m1", "grant_id": GRANT, "thread_id": "a1", "date": LATER, "body": "Old conversation"}
            ]})

        with override_settings(CRM_NYLAS_API_KEY=KEY), patch.object(
                production_mail, "tls_transport", transport(handler)):
            response = self.request(f"threads/{source.pk}/")
        self.assertEqual(calls, [f"/v3/grants/{GRANT}/messages"])
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertNotIn(b"Old conversation", response.content)
        return response

    def _set_read(self, enabled):
        grant = MailGrant.objects.get()
        set_mail_grant(tenant_id=self.tenant.pk, mailbox_id=grant.route.mailbox_id, route_id=grant.route_id,
                       access_id=self.access.pk, expected_generation=grant.generation,
                       read=enabled, prepare=False, review=False)

    def test_thread_read_rechecks_permission_after_provider_success(self):
        response = self._read_during_change(lambda: self._set_read(False))
        self.assertEqual(response.status_code, 403)

    def test_thread_read_rechecks_permission_even_when_provider_busy(self):
        response = self._read_during_change(lambda: self._set_read(False), status=429)
        self.assertEqual(response.status_code, 403)

    def test_thread_read_respects_replaced_grant_even_if_read_is_restored(self):
        def renew():
            self._set_read(False)
            self._set_read(True)

        response = self._read_during_change(renew)
        self.assertEqual(response.status_code, 403)

    def test_thread_read_discards_result_if_newer_summary_arrives(self):
        def refresh():
            box, = polled_mailboxes()
            facts = production_mail.thread_facts(thread("a1", latest=LATER + 20, count=2), box, CUTOVER)
            production_mail.record_thread(box, facts)

        response = self._read_during_change(refresh)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"sourceId": str(ReplySource.objects.get().pk), "state": "unavailable",
                                           "messages": [], "truncated": False, "mayReply": False})

    def test_thread_read_distinguishes_a_refusal_from_an_interrupted_success(self):
        self.bind()
        self.poll([thread("a1")])
        source = ReplySource.objects.get()
        for status, expected in ((403, "unavailable"), (429, "busy"), (503, "busy"), (200, "busy")):
            body = InterruptedBody()
            with self.subTest(status=status), override_settings(CRM_NYLAS_API_KEY=KEY), patch.object(
                    production_mail, "tls_transport", transport(lambda request: httpx.Response(status, stream=body))):
                response = self.request(f"threads/{source.pk}/")
                self.assertEqual(response.status_code, 200)
                self.assertEqual((response.json()["state"], response.json()["messages"]), (expected, []))
                self.assertNotIn(b"private", response.content)
                self.assertEqual(body.started, status == 200)
                self.assertTrue(body.closed)

    def test_snippet_is_partial_even_in_a_complete_conversation(self):
        self.bind()
        self.poll([thread("a1", count=2)])
        source = ReplySource.objects.get()
        first = {"id": "ma10", "grant_id": GRANT, "thread_id": "a1", "date": LATER - 1, "body": "Hello"}
        second = {**first, "id": "ma11", "date": LATER, "snippet": "Short &amp; sweet"}
        del second["body"]
        stored = ThreadSummary.objects.values().get()

        def read(**changes):
            result = httpx.Response(200, json={"data": [{**second, **changes}, first]})
            with override_settings(CRM_NYLAS_API_KEY=KEY), patch.object(
                    production_mail, "tls_transport", transport(lambda request: result)):
                return self.request(f"threads/{source.pk}/").json()

        for changes in ({}, {"body": None}, {"body": ""}):
            with self.subTest(changes=changes):
                result = read(**changes)
                self.assertEqual((result["state"], result["truncated"]), ("ready", False))
                self.assertEqual([(m["body"], m["bodyTruncated"]) for m in result["messages"]],
                                 [("Hello", False), ("Short & sweet", True)])
        for body, snippet, expected, shortened in (
                ("<p>Complete</p>", "Short", "Complete", False),
                (None, None, "", False),
                ("", "", "", False),
                ("x" * 16000, None, "x" * 16000, False),
                ("x" * 16001, None, "x" * 16000, True)):
            with self.subTest(length=len(body or "")):
                message = read(body=body, snippet=snippet)["messages"][-1]
                self.assertEqual((message["body"], message["bodyTruncated"]), (expected, shortened))
        self.assertEqual(ThreadSummary.objects.values().get(), stored)
        self.assertEqual(ReplySource.objects.get().generation, 1)

    def test_bad_body_types_never_turn_into_a_preview_or_blank_message(self):
        self.bind()
        self.poll([thread("a1")])
        source = ReplySource.objects.get()
        row = {"id": "ma10", "grant_id": GRANT, "thread_id": "a1", "date": LATER}
        for broken in (False, 0, [], {}):
            for fields in ({"body": broken, "snippet": "private"}, {"body": None, "snippet": broken}):
                with self.subTest(fields=fields):
                    response = httpx.Response(200, json={"data": [{**row, **fields}]})
                    with override_settings(CRM_NYLAS_API_KEY=KEY), patch.object(
                            production_mail, "tls_transport", transport(lambda request: response)):
                        result = self.request(f"threads/{source.pk}/").json()
                    self.assertEqual((result["state"], result["messages"]), ("unavailable", []))

    def test_damaged_message_is_unavailable_and_damaged_filename_uses_the_kind(self):
        self.bind()
        self.poll([thread("a1")])
        source = ReplySource.objects.get()
        message = {"id": "m1", "grant_id": GRANT, "thread_id": "a1", "date": LATER, "body": "Hi \U0001f600"}

        def read(**changes):
            response = httpx.Response(200, content=json.dumps({"data": [{**message, **changes}]}))
            with override_settings(CRM_NYLAS_API_KEY=KEY), patch.object(
                    production_mail, "tls_transport", transport(lambda request: response)):
                return self.request(f"threads/{source.pk}/").json()

        for broken in ({"body": "private\ud800"}, {"from": [{"name": "private\udc00"}]}):
            with self.subTest(field=next(iter(broken))):
                body = read(**broken)
                self.assertEqual((body["state"], body["messages"]), ("unavailable", []))
        body = read(**{"from": [{"name": "Ann", "email": "An\x00n@example.invalid"}]})
        self.assertEqual(body["state"], "ready")
        self.assertIsNone(body["messages"][0]["author"])
        self.assertEqual(body["messages"][0]["authorName"], "Ann")
        body = read(attachments=[{"id": "a1", "size": 25, "filename": "private\ud800.txt"}])
        self.assertEqual(body["state"], "ready")
        self.assertEqual(body["messages"][0]["body"], message["body"])
        file, = body["messages"][0]["files"]
        self.assertEqual((file["name"], file["named"]), ("File", False))
        self.assertNotIn("private", str(body))
        self.assertEqual(ThreadSummary.objects.get().snippet, "Hello there")

    def test_visible_message_after_embedded_content(self):
        for body in (
                '<p>Viewing</p><embed src="https://files.invalid/plan"><p>Friday</p>',
                '<p>Viewing</p><embed src="cid:plan"/><p>Friday</p>',
                '<p>Viewing</p><object><embed src="cid:plan">Fallback</object><p>Friday</p>',
                '<p>Viewing</p><form><embed src="cid:plan"></embed>Hidden</form><p>Friday</p>',
                '<head><title>Reminder</title><body><p>Viewing</p><p>Friday</p></body>',
                '<head><style>p { color: red }</style><p>Viewing</p><p>Friday</p>',
                '<head>  <title>Reminder</title>Viewing<br><br>Friday'):
            with self.subTest(body=body):
                self.assertEqual(plain_text(body), "Viewing\n\nFriday")

    def test_dropped_markup_cannot_change_visible_text_or_links(self):
        for hidden in (
                '<form>Start</object>Still hidden</form>',
                '<object>Start<div>Private</div></object>',
                '<form><a href="https://hidden.invalid">Private</form>',
                '<iframe><embed src="cid:frame"><a href="https://hidden.invalid">Private</a></iframe>'):
            with self.subTest(hidden=hidden):
                self.assertEqual(plain_text(f'<a href="https://example.invalid">View{hidden}ing</a>'),
                                 'Viewing (https://example.invalid)')

    def test_plain_text_never_returns_markup(self):
        self.assertEqual(plain_text("5 < 6 &amp; 7"), "5 \u2039 6 & 7")
        self.assertEqual(plain_text("<div>x</div><iframe src='https://x.invalid'>y</iframe>"), "x")


class MailSettingsTests(TestCase):
    """V2 Settings read: the viewer's own mailboxes in the project, no credential, no other member."""
    bind = ProductionMailTests.bind
    request = ProductionMailTests.request

    def setUp(self):
        ProductionMailTests.setUp(self)

    def test_the_viewer_sees_their_mailbox_read_only_and_sending_stopped(self):
        self.bind()
        response = self.request("settings/")
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["mailboxes"], [{"provider": "nylas", "address": OWNER, "read": True,
                                              "send": False, "sending": "stopped"}])
        self.assertEqual(body["viewer"], {"name": None, "email": OWNER})
        self.assertEqual((body["review"], body["automatic"], body["truncated"]), ("always", "off", False))
        self.assertNotIn(GRANT, response.content.decode())

    def test_refused_without_mail_without_people_or_for_a_stranger(self):
        self.assertEqual(self.request("settings/").status_code, 403)
        self.bind()
        stranger = get_user_model().objects.create_user(email="stranger@example.invalid", password=None)
        self.assertEqual(self.request("settings/", user=stranger).status_code, 403)
        ProjectAccess.objects.filter(pk=self.access.pk).update(directory_read=False)
        self.assertEqual(self.request("settings/").status_code, 403)

    def test_a_disabled_route_is_not_listed(self):
        self.bind()
        MailRoute.objects.update(enabled=False)
        self.assertEqual(self.request("settings/").status_code, 403)


class ThreadSenderPeopleTests(TestCase):
    """Phase 2: a thread sender becomes a person in People, on one click."""
    bind = ProductionMailTests.bind
    poll = ProductionMailTests.poll
    request = ProductionMailTests.request

    def setUp(self):
        ProductionMailTests.setUp(self)
        ProjectAccess.objects.filter(pk=self.access.pk).update(directory_create=True, channel_change=True)
        self.bind()
        self.poll([thread("a1", latest=LATER, sender=("Ann Lee", "Ann@Example.INVALID")),
                   thread("b2", latest=LATER + 60, sender=("Ann (other thread)", "Ann@example.invalid")),
                   thread("c3", latest=LATER + 120, sender=("Bob", "bob@example.invalid"))])
        self.sources = {s.occurrence_ref: s.pk for s in ReplySource.objects.all()}

        self.tags = {s.source.occurrence_ref: sender_tag(s.source_id, s.sender_name, s.sender_email)
                     for s in ThreadSummary.objects.select_related("source")}

    def add(self, ref, command=None, user=None, project=None, tag=None):
        token = str(AccessToken.for_user(user or self.user))
        source = self.sources.get(ref, ref)
        return self.client.post(
            f"/apix/crm/tenants/{self.tenant.pk}/projects/{(project or self.project).pk}/workspace/inbox/threads/"
            f"{source}/sender/", {"commandId": str(command or uuid4())}, content_type="application/json",
            HTTP_HOST="localhost", HTTP_AUTHORIZATION=f"Bearer {token}",
            HTTP_IF_MATCH=self.tags.get(ref, self.tags["a1"]) if tag is None else tag)

    def contacts(self):
        from cmdop_crm.crm.apps.contacts.models import ChannelCommand, Contact, ContactChannel, DirectoryCreation
        return (Contact.objects.count(), ContactChannel.objects.count(), DirectoryCreation.objects.count(),
                ChannelCommand.objects.count())

    def listed(self):
        return {t["subject"]: t["contactId"] for t in self.request("threads/").json()["threads"]}

    def test_add_creates_one_person_with_the_stored_name_and_address(self):
        self.assertEqual(set(self.listed().values()), {None})
        command = uuid4()
        response = self.add("a1", command)
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertTrue(body["created"])
        from cmdop_crm.crm.apps.contacts.models import Contact, ContactChannel, ContactProject
        contact = Contact.objects.get()
        self.assertEqual((str(contact.pk), contact.name), (body["contactId"], "Ann Lee"))
        channel = ContactChannel.objects.get()
        self.assertEqual((channel.kind, channel.value, channel.project_id), ("email", "Ann@Example.INVALID",
                                                                            self.project.pk))
        self.assertTrue(ContactProject.objects.filter(contact=contact, project=self.project, enabled=True).exists())
        self.assertEqual(self.contacts(), (1, 1, 1, 1))
        # The same click, a second click and the other thread from the same address (domain case differs) all
        # return the same person; nothing is duplicated.
        for again in (self.add("a1", command), self.add("a1"), self.add("b2")):
            self.assertEqual(again.status_code, 200, again.content)
            self.assertEqual((again.json()["contactId"], again.json()["created"]), (body["contactId"], False))
        self.assertEqual(self.contacts(), (1, 1, 1, 1))
        listed = self.listed()
        self.assertEqual((listed["Subject a1"], listed["Subject b2"], listed["Subject c3"]),
                         (body["contactId"], body["contactId"], None))

    def presence(self, contact, present, user=None):
        token = str(AccessToken.for_user(user or self.user))
        return self.client.post(
            f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/directory/contact/{contact}/presence/",
            {"commandId": str(uuid4()), "present": present}, content_type="application/json",
            HTTP_HOST="localhost", HTTP_AUTHORIZATION=f"Bearer {token}")

    def test_a_sender_added_by_mistake_is_taken_back_and_comes_back_as_the_same_person(self):
        contact = self.add("a1").json()["contactId"]
        self.assertEqual(self.listed()["Subject a1"], contact)
        removed = self.presence(contact, False)
        self.assertEqual((removed.status_code, removed.json()["present"]), (200, False), removed.content)
        self.assertEqual(set(self.listed().values()), {None}, "the sender is a stranger again, on every thread")
        self.assertEqual(self.presence(contact, True).status_code, 200)
        self.assertEqual(self.listed()["Subject b2"], contact)
        self.presence(contact, False)
        again = self.add("b2")
        self.assertEqual((again.status_code, again.json()["contactId"], again.json()["created"]), (200, contact, False))
        self.assertEqual(self.contacts(), (1, 1, 1, 1), "no second person for one address")
        self.assertEqual(self.listed()["Subject a1"], contact)

    def test_without_create_or_channel_grant_nothing_is_written(self):
        for flags in ({"directory_create": False}, {"channel_change": False}):
            ProjectAccess.objects.filter(pk=self.access.pk).update(**{"directory_create": True,
                                                                     "channel_change": True, **flags})
            self.assertEqual(self.add("c3").status_code, 403)
        self.assertEqual(self.contacts(), (0, 0, 0, 0))

    def test_another_project_or_unknown_thread_or_stranger_is_refused(self):
        other = Project.objects.create(tenant=self.tenant, enabled=True, display_name="Other")
        ProjectAccess.objects.create(membership=self.member, project=other, directory_read=True,
                                     directory_create=True, channel_change=True)
        self.assertEqual(self.add("a1", project=other).status_code, 403)
        self.assertEqual(self.add(str(uuid4())).status_code, 403)
        stranger = get_user_model().objects.create_user(email="stranger@example.invalid", password=None)
        self.assertEqual(self.add("a1", user=stranger).status_code, 403)
        self.assertEqual(self.contacts(), (0, 0, 0, 0))

    def test_own_outgoing_message_is_not_an_addable_sender(self):
        self.poll([thread("c3", latest=LATER + 240, sender=("Owner", "OWNER@example.INVALID"))])
        outgoing = next(row for row in self.request("threads/").json()["threads"]
                        if row["sourceId"] == str(self.sources["c3"]))
        self.assertEqual((outgoing["senderName"], outgoing["senderEmail"], outgoing["contactId"]),
                         ("Bob", None, None))
        self.assertEqual(self.add("c3").status_code, 412)
        for address in ("", "OWNER@example.INVALID"):
            response = self.add("c3", tag=sender_tag(self.sources["c3"], "Owner", address))
            self.assertEqual(response.status_code, 409)
        self.assertEqual(self.contacts(), (0, 0, 0, 0))
        self.poll([thread("c3", latest=LATER + 300, sender=("Bob", "bob@example.invalid"))])
        self.assertEqual(self.add("c3").status_code, 200)
        self.assertEqual(self.contacts(), (1, 1, 1, 1))

    def test_own_sender_command_never_creates_a_directory_record(self):
        self.poll([thread("c3", latest=LATER + 240, sender=("Owner", OWNER))])
        self.assertEqual(self.add("c3", tag=sender_tag(self.sources["c3"], "Owner", OWNER)).status_code, 409)
        self.assertEqual(self.contacts(), (0, 0, 0, 0))

    def test_same_address_can_be_inbound_on_another_route(self):
        # Ann writes to the owner's inbox. Her own separately bound route must
        # not suppress that inbound message or claim it as outgoing.
        bind_owner_mailbox(owner_user_id=self.user.pk, grant_id=str(uuid4()),
                           mailbox_email="Ann@example.invalid", region="us")
        response = self.add("a1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.listed()["Subject b2"], response.json()["contactId"])
        self.assertEqual(self.contacts(), (1, 1, 1, 1))

    def test_own_address_already_in_people_keeps_only_prior_inbound_replay(self):
        key = uuid4()
        added = self.add("a1", key).json()
        # Simulate a new sending identity that is also a contact in this project.
        MailRoute.objects.update(sender_address="Ann@example.invalid")
        self.assertIsNone(self.listed()["Subject a1"])
        self.assertIsNone(self.listed()["Subject b2"])
        self.assertEqual(self.add("b2").status_code, 409)
        self.assertEqual(self.add("a1", key).json(), {**added, "created": False})
        self.assertEqual(self.contacts(), (1, 1, 1, 1))

    def test_a_thread_without_sender_address_is_a_conflict(self):
        ThreadSummary.objects.filter(source_id=self.sources["c3"]).update(sender_email="")
        self.assertEqual(self.add("c3", tag=sender_tag(self.sources["c3"], "Bob", "")).status_code, 409)
        self.assertEqual(self.contacts(), (0, 0, 0, 0))

    def test_poll_never_repairs_a_sender_into_another_contacts_address(self):
        self.assertEqual(self.add("a1").status_code, 200)
        existing = self.contacts()
        boundary = "a" * 60 + "@" + "b" * 63 + "." + "c" * 63 + "." + "d" * 60 + ".test"
        self.assertEqual(len(boundary), 254)
        # A transient failure followed by a valid page with a damaged address.
        with self.assertRaises(ProviderBusy):
            self.poll([], status=503)
        for index, address in enumerate(("An\x00n@example.invalid", boundary + "extra", "Ann@example.invalid\r\n")):
            with self.subTest(index=index):
                counts, _ = self.poll([thread("c3", latest=LATER + 180 + index, sender=("Someone", address))])
                self.assertEqual(counts["updated"], 1)
                summary = ThreadSummary.objects.get(source_id=self.sources["c3"])
                self.assertEqual(summary.sender_email, "")
                self.assertIsNone(self.listed()["Subject c3"])
                self.assertEqual(self.add("c3", tag=sender_tag(summary.source_id, "Someone", "")).status_code, 409)
                self.assertEqual(self.contacts(), existing)
        # A genuine boundary-length address must still be usable on the next pass.
        self.poll([thread("c3", latest=LATER + 200, sender=("Someone", boundary))])
        self.assertEqual(ThreadSummary.objects.get(source_id=self.sources["c3"]).sender_email, boundary)
        self.assertEqual(self.add("c3", tag=sender_tag(self.sources["c3"], "Someone", boundary)).status_code, 200)

    def test_thread_participants_never_stand_in_for_the_sender(self):
        ann = {"email": "Ann@example.invalid", "name": "Ann"}
        bob = {"email": "bob@example.invalid", "name": "Bob"}
        known = self.add("a1").json()["contactId"]
        existing = self.contacts()
        with self.assertRaises(ProviderBusy):
            self.poll([], status=503)
        for i, latest in enumerate((None, {"object": "draft", "from": [ann]}, {"object": "message"},
                                    {"object": "message", "from": []}, {"object": "message", "from": [ann, bob]})):
            with self.subTest(i=i):
                item = dict(thread("c3", latest=LATER + 180 + i), participants=[{"email": OWNER}, ann, bob],
                            latest_draft_or_message=latest)
                self.poll([item])
                summary = ThreadSummary.objects.get(source_id=self.sources["c3"])
                self.assertEqual((summary.sender_name, summary.sender_email), ("", ""))
                self.assertIsNone(self.listed()["Subject c3"])
                self.assertEqual(self.add("c3").status_code, 412)
                self.assertEqual(self.add("c3", tag=sender_tag(summary.source_id, "", "")).status_code, 409)
                self.assertEqual(self.contacts(), existing)
        self.poll([dict(thread("c3", latest=LATER + 200, sender=("Ann", ann["email"])), participants=[bob, ann])])
        self.assertEqual(self.listed()["Subject c3"], known)
        self.assertEqual(self.contacts(), existing)

    def test_sender_changed_between_list_and_post(self):
        self.assertEqual(self.listed()["Subject a1"], None)
        self.poll([thread("a1", latest=LATER + 180, sender=("New", "new@example.invalid"))])
        response = self.add("a1")
        self.assertEqual((response.status_code, self.contacts()), (412, (0, 0, 0, 0)))
        self.assertNotIn("new@example", str(response.content))
        self.assertEqual(self.add("a1", tag=sender_tag(self.sources["a1"], "New", "new@example.invalid")).status_code,
                         200)

    def test_sender_name_change_and_another_source_require_a_fresh_selection(self):
        self.assertEqual(self.add("a1", tag=self.tags["b2"]).status_code, 412)
        ThreadSummary.objects.filter(source_id=self.sources["a1"]).update(sender_name="Different name")
        self.assertEqual(self.add("a1").status_code, 412)
        self.assertEqual(self.contacts(), (0, 0, 0, 0))

    def test_replay_after_sender_changed_even_if_new_sender_is_already_known(self):
        key = uuid4()
        original = self.add("a1", key)
        self.assertEqual(original.status_code, 200)
        self.assertEqual(self.add("c3").status_code, 200)
        self.poll([thread("a1", latest=LATER + 180, sender=("Bob", "bob@example.invalid"))])
        replay = self.add("a1", key)
        self.assertEqual((replay.status_code, replay.json()["contactId"], replay.json()["created"]),
                         (200, original.json()["contactId"], False))
        self.assertEqual(self.add("a1").status_code, 412)
        self.assertEqual(self.add("c3", key).status_code, 412)
        updated = sender_tag(self.sources["a1"], "Bob", "bob@example.invalid")
        self.assertEqual(self.add("a1", key, tag=updated).status_code, 412)
        ProjectAccess.objects.filter(pk=self.access.pk).update(channel_change=False)
        self.assertEqual(self.add("a1", key).status_code, 403)
        self.assertEqual(self.contacts(), (2, 2, 2, 2))

    def test_replay_does_not_reveal_a_detached_person_or_reopen_a_retired_channel(self):
        from cmdop_crm.crm.apps.contacts.models import ContactProject, ContactChannel
        key = uuid4()
        self.assertEqual(self.add("a1", key).status_code, 200)
        ContactProject.objects.update(enabled=False)
        self.assertEqual(self.add("a1", key).status_code, 403)
        ContactProject.objects.update(enabled=True)
        ContactChannel.objects.update(enabled=False)
        self.assertEqual(self.add("a1", key).status_code, 412)
        self.assertEqual(self.contacts(), (1, 1, 1, 1))

    def test_sender_snapshot_matches_the_web_utf8_fixture(self):
        self.assertEqual(sender_tag("33333333-3333-4333-8333-333333333333", "Renée 王", "person@example.org"),
                         '"4053046c97045d0d588868163e2afc9d7b1c4e4dfa0867ab7b89b6572cfdd4f1"')

    def test_sender_precondition_is_a_single_strong_tag(self):
        for tag in ("", "*", "W/" + self.tags["a1"], self.tags["a1"] + ", " + self.tags["b2"]):
            self.assertEqual(self.add("a1", tag=tag).status_code, 412)
        self.assertEqual(self.contacts(), (0, 0, 0, 0))

    def test_request_body_is_exactly_one_command_key(self):
        token = str(AccessToken.for_user(self.user))
        url = (f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/workspace/inbox/threads/"
               f"{self.sources['a1']}/sender/")
        missing = self.client.post(url, {"commandId": str(uuid4())}, content_type="application/json",
                                   HTTP_HOST="localhost", HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(missing.status_code, 412)
        for payload in ({}, {"commandId": "not-a-uuid"}, {"commandId": str(uuid4()), "senderEmail": "extra"}):
            response = self.client.post(url, payload, content_type="application/json", HTTP_HOST="localhost",
                                        HTTP_AUTHORIZATION=f"Bearer {token}")
            self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get(url, HTTP_HOST="localhost",
                                         HTTP_AUTHORIZATION=f"Bearer {token}").status_code, 405)
        self.assertEqual(self.contacts(), (0, 0, 0, 0))


@override_settings(ROOT_URLCONF="api.rc_urls")
class ProductionRoutesTests(TestCase):
    """The production Web backend mounts api.rc_urls: People reads, the sender add, and no directory writes."""
    bind = ProductionMailTests.bind
    poll = ProductionMailTests.poll

    def setUp(self):
        ProductionMailTests.setUp(self)
        ProjectAccess.objects.filter(pk=self.access.pk).update(directory_create=True, channel_change=True,
                                                               directory_identity_change=True,
                                                               directory_relation_change=True)
        self.bind()
        self.poll([thread("a1", sender=("Ann Lee", "ann@example.invalid"))])
        self.source = ReplySource.objects.get().pk
        self.auth = {"HTTP_HOST": "localhost", "HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(self.user)}"}
        self.base = f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/"

    def test_directory_routes_take_only_their_own_writes_and_the_sender_add_works(self):
        added = self.client.post(self.base + f"workspace/inbox/threads/{self.source}/sender/",
                                 {"commandId": str(uuid4())}, content_type="application/json", **self.auth,
                                 HTTP_IF_MATCH=sender_tag(self.source, "Ann Lee", "ann@example.invalid"))
        self.assertEqual(added.status_code, 200, added.content)
        contact = added.json()["contactId"]
        reads = ["directory-access/", "directory/contact/", f"directory/contact/{contact}/",
                 f"directory/contact/{contact}/affiliations/"]
        for path in reads:
            self.assertEqual(self.client.get(self.base + path, **self.auth).status_code, 200, path)
            # The name can be corrected and a record added by hand; everything else here stays a read.
            own = {f"directory/contact/{contact}/": "put", "directory/contact/": "post"}.get(path)
            for method in {"post", "put", "patch", "delete"} - {own}:
                response = getattr(self.client, method)(self.base + path, {"name": "X", "commandId": str(uuid4())},
                                                        content_type="application/json", **self.auth)
                self.assertEqual(response.status_code, 405, f"{method} {path}")
        for method in ("get", "put", "patch", "delete"):
            response = getattr(self.client, method)(self.base + f"workspace/inbox/threads/{self.source}/sender/",
                                                    **self.auth)
            self.assertEqual(response.status_code, 405, method)
        from cmdop_crm.crm.apps.contacts.models import Contact
        self.assertEqual(list(Contact.objects.values_list("name", flat=True)), ["Ann Lee"])

    def test_a_record_by_hand_a_link_and_a_mark(self):
        def send(method, path, body):
            return getattr(self.client, method)(self.base + "directory/" + path, {"commandId": str(uuid4()), **body}, content_type="application/json", **self.auth)
        person, firm = (send("post", f"{kind}/", {"name": name}).json()["id"] for kind, name in (("contact", "Dakota Reyes"), ("company", "Quill")))
        linked = send("put", f"affiliations/{person}/{firm}/", {"active": True, "expectedVersion": 0})
        self.assertEqual((linked.status_code, linked.json()), (200, {"contactId": person, "companyId": firm, "active": True, "relationVersion": 1}))
        marked = send("post", f"contact/{person}/do-not-contact/", {"blocked": True})
        self.assertEqual((marked.status_code, marked.json()["doNotContact"], marked.json()["mayContactAgain"]), (200, True, True), marked.content)
        for path in (f"affiliations/{person}/{firm}/", f"contact/{person}/do-not-contact/"):
            for method in ("get", "patch", "delete"):
                self.assertEqual(send(method, path, {}).status_code, 405, f"{method} {path}")
        ProjectAccess.objects.filter(pk=self.access.pk).update(directory_create=False, directory_relation_change=False, channel_change=False)
        for answer in (send("post", "contact/", {"name": "No"}), send("put", f"affiliations/{person}/{firm}/", {"active": False, "expectedVersion": 1}),
                       send("post", f"contact/{person}/do-not-contact/", {"blocked": False})):
            self.assertEqual(answer.status_code, 403)

    def test_a_name_an_address_and_a_phone_are_corrected_and_taken_back(self):
        added = self.client.post(self.base + f"workspace/inbox/threads/{self.source}/sender/", {"commandId": str(uuid4())},
                                 content_type="application/json", **self.auth,
                                 HTTP_IF_MATCH=sender_tag(self.source, "Ann Lee", "ann@example.invalid"))
        card = self.base + f"directory/contact/{added.json()['contactId']}/"

        def send(method, path, body):
            return getattr(self.client, method)(card + path, {"commandId": str(uuid4()), **body}, content_type="application/json", **self.auth)
        version = self.client.get(card, **self.auth).json()["version"]
        named = send("put", "", {"expectedVersion": version, "name": "Ann B. Lee"})
        self.assertEqual((named.status_code, named.json()["name"]), (200, "Ann B. Lee"), named.content)
        self.assertEqual(send("put", "", {"expectedVersion": version, "name": "Late"}).status_code, 409)
        phone = send("post", "channels/", {"kind": "phone", "value": "+1 555 010 0199"})
        self.assertEqual(phone.status_code, 200, phone.content)
        self.assertTrue(phone.json()["mayChange"])
        mail = next(i for i in phone.json()["items"] if i["kind"] == "email")
        self.assertEqual(send("post", "channels/", {"kind": "email", "value": "ANN@EXAMPLE.invalid".replace("ANN", "ann")}).status_code, 409)
        self.assertEqual(send("post", "channels/", {"kind": "email", "value": "nothing"}).status_code, 400)
        gone = send("post", f"channels/{mail['id']}/retire/", {"expectedRevision": mail["revision"]})
        self.assertEqual([i["kind"] for i in gone.json()["items"]], ["phone"])
        back = send("post", "channels/", {"kind": "email", "value": mail["value"]})
        self.assertEqual({i["value"] for i in back.json()["items"]}, {"ann@example.invalid", "+1 555 010 0199"})
        ProjectAccess.objects.filter(pk=self.access.pk).update(channel_change=False, directory_identity_change=False)
        self.assertFalse(self.client.get(card + "channels/", **self.auth).json()["mayChange"])
        for answer in (send("put", "", {"expectedVersion": 2, "name": "No"}), send("post", "channels/", {"kind": "phone", "value": "+15550100198"})):
            self.assertEqual(answer.status_code, 403)


@override_settings(ROOT_URLCONF="api.rc_urls")
class ProductionDeskTests(TestCase):
    """Production accepted UI F2: polled conversations are the accepted desk's mail rows."""
    bind = ProductionMailTests.bind
    poll = ProductionMailTests.poll

    def setUp(self):
        ProductionMailTests.setUp(self)
        ProjectAccess.objects.filter(pk=self.access.pk).update(directory_create=True, channel_change=True)
        self.bind()
        self.poll([thread("a1", latest=LATER, sender=("Ann Lee", "ann@example.invalid")),
                   thread("b2", latest=LATER + 60, sender=("Owner", "OWNER@example.INVALID")),
                   thread("c3", latest=LATER + 120, sender=("", "bob@example.invalid"))])
        self.sources = {s.occurrence_ref: str(s.pk) for s in ReplySource.objects.all()}
        self.auth = {"HTTP_HOST": "localhost", "HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(self.user)}"}
        self.url = f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/workspace/obligations/"

    def read(self, **extra):
        response = self.client.get(self.url, **{**self.auth, **extra})
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_newest_message_decides_reply_or_waiting_and_names_the_sender(self):
        body = self.read()
        mail = {s["id"]: s for s in body["sources"]}["mail"]
        self.assertEqual((mail["kinds"], mail["coverage"], mail["truncated"]), (["reply", "waiting"], "complete", False))
        items = {i["id"]: i for i in body["items"]}
        a1, b2, c3 = (items[f"mail:{self.sources[k]}"] for k in ("a1", "b2", "c3"))
        self.assertEqual((a1["kind"], a1["contactName"], a1["contactId"]), ("reply", "Ann Lee", None))
        self.assertEqual(a1["dueOn"], str(datetime.fromtimestamp(LATER, timezone.utc).date()))
        self.assertEqual((b2["kind"], b2["dueOn"]), ("waiting", None))
        self.assertEqual((c3["kind"], c3["contactName"]), ("reply", "bob@example.invalid"))
        self.assertNotIn("Subject a1", json_text(body))

    def test_waiting_names_whom_we_wrote_to_and_not_ourselves(self):
        listed = lambda: {t["sourceId"]: t for t in self.client.get(self.url.replace("obligations/", "inbox/threads/"), **self.auth).json()["threads"]}  # noqa: E731
        named = lambda ref: ({i["id"][5:]: i for i in self.read()["items"]}[self.sources[ref]]["contactName"], listed()[self.sources[ref]]["senderName"])  # noqa: E731
        ours = ("Owner", "owner@example.invalid")
        # Ann wrote, we answered: the row stays Ann's, also after a second letter of ours.
        for count in (2, 3):
            self.poll([thread("a1", latest=LATER + count, sender=ours, count=count)])
            self.assertEqual(named("a1"), ("Ann Lee", "Ann Lee"))
        self.assertIsNone(listed()[self.sources["a1"]]["senderEmail"])
        found = self.client.post(self.url.replace("obligations/", "inbox/threads/search/"), {"search": "ann lee", "after": None}, content_type="application/json", **self.auth)
        self.assertEqual([t["sourceId"] for t in found.json()["threads"]], [self.sources["a1"]])
        # Known only from our own letter: its recipient.
        first = thread("b2", latest=LATER + 90, sender=ours, count=2)
        first["latest_draft_or_message"]["to"] = [{"name": "", "email": "cleo@example.invalid"}]
        self.poll([first])
        self.assertEqual(named("b2"), ("cleo@example.invalid", "cleo@example.invalid"))
        # They answer: the row is theirs as a sender again.
        self.poll([thread("a1", latest=LATER + 200, sender=("Ann Lee", "ann@example.invalid"), count=4)])
        self.assertEqual((named("a1")[0], ThreadSummary.objects.get(source_id=self.sources["a1"]).party_email), ("Ann Lee", ""))

    def done(self, ref, value=True, seen=LATER, **extra):
        return self.client.post(self.url.replace("obligations/", f"inbox/threads/{self.sources[ref]}/done/"),
                                {"done": value, "seen": datetime.fromtimestamp(seen, timezone.utc).isoformat(), **extra},
                                content_type="application/json", **self.auth)

    def queues(self):
        listed = self.client.get(self.url.replace("obligations/", "inbox/threads/"), **self.auth).json()["threads"]
        owed = {i["id"][5:]: i["kind"] for i in self.read()["items"]}
        words = {t["sourceId"]: t["queue"] for t in listed}
        self.assertEqual(owed, {k: v for k, v in words.items() if v in ("reply", "waiting")}, "both reads agree")
        return {ref: words[pk] for ref, pk in self.sources.items() if pk in words}

    def test_done_empties_the_queue_until_a_newer_message(self):
        self.assertEqual(self.queues(), {"a1": "reply", "b2": "waiting", "c3": "reply"})
        for _ in range(2):
            answer = self.done("a1")
            self.assertEqual((answer.status_code, answer.json()), (200, {"sourceId": self.sources["a1"], "done": True}), answer.content)
        self.done("b2", seen=LATER + 60)
        self.assertEqual(self.queues(), {"a1": "done", "b2": "done", "c3": "reply"})
        self.assertFalse(self.done("a1", False).json()["done"])
        self.assertEqual(self.queues()["a1"], "reply", "brought back")
        self.done("a1")
        self.poll([thread("a1", latest=LATER + 300, sender=("Ann Lee", "ann@example.invalid"))])
        self.assertEqual(self.queues()["a1"], "reply", "she wrote again")
        self.assertFalse(self.done("a1").json()["done"], "done about the message seen, not about the new one")
        self.assertEqual(self.queues()["a1"], "reply")

    def snooze(self, ref, day, seen=LATER, **extra):
        return self.client.post(self.url.replace("obligations/", f"inbox/threads/{self.sources[ref]}/snooze/"),
                                {"day": str(day), "seen": datetime.fromtimestamp(seen, timezone.utc).isoformat(), **extra},
                                content_type="application/json", **self.auth)

    def test_a_snoozed_conversation_comes_back_on_its_day_or_with_a_newer_message(self):
        from django.utils.timezone import localdate
        from cmdop_crm.crm.apps.inquiry_contacts.models import ThreadDone
        today = localdate()
        day = today + timedelta(days=3)
        wake = lambda ref: {t["sourceId"]: t["wakeOn"] for t in self.client.get(self.url.replace("obligations/", "inbox/threads/"), **self.auth).json()["threads"]}[self.sources[ref]]  # noqa: E731
        newest = {ref: int(ThreadSummary.objects.get(source_id=pk).latest_message_at.timestamp()) for ref, pk in self.sources.items()}
        for ref in ("a1", "c3"):
            answer = self.snooze(ref, day, seen=newest[ref])
            self.assertEqual((answer.status_code, answer.json()), (200, {"sourceId": self.sources[ref], "wakeOn": str(day)}), answer.content)
        self.assertEqual(self.queues(), {"a1": "snoozed", "b2": "waiting", "c3": "snoozed"})
        self.assertEqual(wake("a1"), str(day))
        with patch("cmdop_crm.crm.apps.inquiry_contacts.workspace.timezone.localdate", return_value=day):
            self.assertEqual(self.queues(), {"a1": "reply", "b2": "waiting", "c3": "reply"}, "its day has come")
            self.assertEqual({i["id"][5:] for i in self.read()["items"][:2]}, {self.sources["a1"], self.sources["c3"]}, "and it stands first")
            self.done("c3", seen=newest["c3"])
            self.assertEqual((self.queues()["c3"], wake("c3")), ("done", None), "an act ends the reminder")
        self.poll([thread("a1", latest=LATER + 300, sender=("Ann Lee", "ann@example.invalid"))])
        self.assertEqual((self.queues()["a1"], wake("a1")), ("reply", None), "she wrote again")
        self.assertEqual(self.snooze("a1", day).json()["wakeOn"], None, "put off about the message seen, not about the new one")
        self.snooze("b2", day, seen=LATER + 60)
        self.done("b2", False, seen=LATER + 60)
        self.assertEqual((self.queues()["b2"], wake("b2")), ("waiting", None), "brought back sooner")
        before = list(ThreadDone.objects.values("source_id", "until", "wake_on"))
        for bad in (self.snooze("b2", today), self.snooze("b2", today + timedelta(days=733)), self.snooze("b2", "soon"),
                    self.snooze("b2", day, done=True), self.snooze("b2", day, seen=LATER + 9000)):
            self.assertEqual(bad.status_code, 400)
        MailGrant.objects.update(read=False)
        self.assertEqual(self.snooze("b2", day).status_code, 403)
        self.assertEqual(list(ThreadDone.objects.values("source_id", "until", "wake_on")), before)

    def test_a_conversation_archived_in_the_mailbox_is_in_no_queue(self):
        ThreadSummary.objects.filter(source_id__in=[self.sources["a1"], self.sources["b2"]]).update(in_inbox=False)
        self.assertEqual(self.queues(), {"a1": "archived", "b2": "archived", "c3": "reply"})
        self.poll([thread("a1", latest=LATER + 400, sender=("Ann Lee", "ann@example.invalid"))])
        self.assertEqual(self.queues()["a1"], "reply", "she wrote again")

    def mute(self, ref, value=True, sure=True, **more):
        return self.client.post(self.url.replace("obligations/", f"inbox/threads/{self.sources[ref]}/mute/"), {"muted": value, "sure": sure, **more},
                                content_type="application/json", **self.auth)

    def test_a_muted_sender_needs_no_answer_until_taken_back(self):
        settings_url = self.url.replace("obligations/", "inbox/settings/")
        for _ in range(2):
            answer = self.mute("a1")
            self.assertEqual((answer.status_code, answer.json()), (200, {"sourceId": self.sources["a1"], "muted": True}), answer.content)
        self.poll([thread("d4", latest=LATER + 300, sender=("Ann", "ANN@example.invalid"))])
        self.sources = {s.occurrence_ref: str(s.pk) for s in ReplySource.objects.all()}
        self.assertEqual(self.queues(), {"a1": "muted", "b2": "waiting", "c3": "reply", "d4": "muted"}, "later mail too")
        [row] = self.client.get(settings_url, **self.auth).json()["muted"]
        self.assertEqual(row["address"], "ann@example.invalid")
        back = self.url.replace("obligations/", f"inbox/muted/{row['id']}/")
        send = partial(self.client.post, content_type="application/json", **self.auth)
        self.assertEqual(send(back, {"muted": True}).status_code, 400)
        self.assertEqual(send(back.replace(row["id"], str(uuid4())), {"muted": False}).status_code, 403)
        self.assertEqual(send(back, {"muted": False}).json(), {"id": row["id"], "muted": False})
        self.assertEqual(self.queues()["d4"], "reply")
        self.assertEqual(self.client.get(settings_url, **self.auth).json()["muted"], [])
        for bad in (self.mute("a1", "yes"), self.mute("a1", address="x@example.invalid"), self.mute("b2")):
            self.assertEqual(bad.status_code, 400, "b2 is the mailbox's own")
        from cmdop_crm.crm.apps.inquiry_contacts.models import MutedSender
        from cmdop_crm.crm.erasure import _forget_mutes
        self.mute("c3")
        _forget_mutes(self.tenant.pk, {"ann@example.invalid"})
        self.assertEqual(list(MutedSender.objects.values_list("address", flat=True)), ["bob@example.invalid"], "an erased person's address goes")
        MailGrant.objects.update(read=False)
        self.assertEqual(self.mute("a1").status_code, 403)

    def test_muting_somebody_who_matters_asks_once(self):
        row = ThreadSummary.objects.filter(source_id=self.sources["c3"])
        reasons = {}
        for name, address in (("own domain", "bob@example.invalid"), ("a form", "robot@other.example"), ("nobody", "offers@other.example")):
            row.update(sender_email=address)
            answer = self.mute("c3", sure=False)
            reasons[name] = answer.json().get("reason") if answer.status_code == 422 else answer.status_code
        self.assertEqual(reasons, {"own domain": "shared", "a form": "shared", "nobody": 200})
        self.assertEqual(self.mute("c3", sure=False).status_code, 200, "already muted")
        self.client.post(self.url.replace("obligations/", f"inbox/threads/{self.sources['a1']}/sender/"), {"commandId": str(uuid4())}, content_type="application/json",
                         **self.auth, HTTP_IF_MATCH=sender_tag(self.sources["a1"], "Ann Lee", "ann@example.invalid"))
        asked = self.mute("a1", sure=False)
        self.assertEqual((asked.status_code, asked.json()["reason"]), (422, "person"))
        self.assertEqual(self.queues()["a1"], "reply")
        self.assertEqual(self.mute("a1").status_code, 200)
        if apps.is_installed("cmdop_crm.crm.apps.sales"):
            row.update(sender_email="client@other.example")
            apps.get_model("crm_sales", "Lead").objects.create(tenant=self.tenant, project=self.project, received_at=datetime.now(timezone.utc), status="new",
                                                               intake_email="Client@Other.example")
            self.assertEqual(self.mute("c3", sure=False).json()["reason"], "lead")

    def test_search_words_stand_in_the_body(self):
        threads = self.url.replace("obligations/", "inbox/threads/")
        send = partial(self.client.post, threads + "search/", content_type="application/json", **self.auth)
        self.assertEqual([t["sourceId"] for t in send({"search": "ann", "after": None}).json()["threads"]], [self.sources["a1"]])
        for bad in ({"search": "ann"}, {"search": "", "after": None}, {"search": "ann", "after": "x"}, {"search": "ann", "after": None, "limit": 1},
                    {"search": "ann", "after": str(uuid4())}):
            self.assertEqual(send(bad).status_code, 400, bad)
        self.assertEqual(self.client.get(threads + "?search=ann", **self.auth).status_code, 400)

    def test_done_is_refused_for_strangers_wrong_fields_and_a_message_nobody_saw(self):
        for answer in (self.done("a1", "yes"), self.done("a1", note="x"), self.done("a1", seen=LATER + 9999)):
            self.assertEqual(answer.status_code, 400)
        stranger = get_user_model().objects.create_user(email="stranger@example.invalid", password=None)
        self.auth["HTTP_AUTHORIZATION"] = f"Bearer {AccessToken.for_user(stranger)}"
        self.assertEqual(self.done("a1").status_code, 403)

    def test_automatic_mail_waits_for_nobody_unless_the_sender_is_in_people(self):
        self.poll([thread("d4", latest=LATER + 200, sender=("Shop", "no-reply@shop.example"))])
        self.sources = {s.occurrence_ref: str(s.pk) for s in ReplySource.objects.all()}
        self.assertEqual(self.queues()["d4"], "automatic")
        added = self.client.post(self.url.replace("obligations/", f"inbox/threads/{self.sources['d4']}/sender/"), {"commandId": str(uuid4())},
                                 content_type="application/json", **self.auth,
                                 HTTP_IF_MATCH=sender_tag(self.sources["d4"], "Shop", "no-reply@shop.example"))
        self.assertEqual(added.status_code, 200, added.content)
        self.assertEqual(self.queues()["d4"], "reply")

    def test_the_person_is_the_people_match_after_add_to_people(self):
        added = self.client.post(
            f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/workspace/inbox/threads/"
            f"{self.sources['a1']}/sender/", {"commandId": str(uuid4())}, content_type="application/json", **self.auth,
            HTTP_IF_MATCH=sender_tag(self.sources["a1"], "Ann Lee", "ann@example.invalid"))
        self.assertEqual(added.status_code, 200, added.content)
        items = {i["id"]: i for i in self.read()["items"]}
        self.assertEqual(items[f"mail:{self.sources['a1']}"]["contactId"], added.json()["contactId"])

    def test_refused_without_mail_and_for_strangers_and_queries(self):
        stranger = get_user_model().objects.create_user(email="stranger@example.invalid", password=None)
        self.assertEqual(self.client.get(self.url, HTTP_HOST="localhost",
                                         HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(stranger)}").status_code, 403)
        self.assertEqual(self.client.get(self.url + "?today=2026-12-01", **self.auth).status_code, 400)
        for method in ("post", "put", "patch", "delete"):
            self.assertEqual(getattr(self.client, method)(self.url, **self.auth).status_code, 405, method)


def json_text(value):
    import json
    return json.dumps(value)
