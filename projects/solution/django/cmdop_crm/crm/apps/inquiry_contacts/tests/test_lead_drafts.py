"""Lead drafts kept and copied into the mailbox's Drafts folder."""
import json
from datetime import timedelta
from unittest import SkipTest

from django.apps import apps
from django.test import TestCase
from django.utils import timezone

if not apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts"):
    raise SkipTest("Production mail requires the optional PostgreSQL inbox host.")

import httpx

from cmdop_crm.communications.management.commands.lead_drafts import run_once
from django.contrib.auth import get_user_model
from cmdop_crm.communications.models import ReplySource, ThreadDraft
from cmdop_crm.communications.production_drafts import NotCopied, copy_thread_draft, get_thread_drafts
from cmdop_crm.communications.production_mail import ProviderBusy
from cmdop_crm.crm.apps.sales.drafts import get_lead_drafts
from cmdop_crm.crm.apps.sales.intake_actor import provision_intake_actor
from cmdop_crm.crm.apps.sales.models import Brand, Lead, LeadDraft, LeadSource
from cmdop_crm.crm.apps.sales.tests.test_drafts import FakeWriter

from .test_production_mail import CUTOVER, GRANT, KEY, LATER, OWNER, ProductionMailTests, thread, transport


class LeadDraftsTests(TestCase):
    bind = ProductionMailTests.bind

    def setUp(self):
        from cmdop_crm.access.sales import set_sales_access

        ProductionMailTests.setUp(self)
        self.bind()
        provision_intake_actor(tenant_id=self.tenant.pk, project_id=self.project.pk)
        set_sales_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk, read=True)
        brand = Brand.objects.create(project=self.project, key="quinn", name="Quinn & Associates",
                                     sending_address=OWNER.upper())
        self.source = LeadSource.objects.create(project=self.project, key="listings", name="Listings", brand=brand,
                                                reply_standard="Thank you for your inquiry.")
        self.lead = Lead.objects.create(
            tenant=self.tenant, project=self.project, name="Ann", received_at=timezone.now(), status="new",
            admission="ready", lead_source=self.source, intake_email="ann@example.invalid", form="Villa <Sea>",
            message="Is it free?")
        self.requests = []

    def handler(self, status=200):
        def handle(request):
            self.requests.append(request)
            if status != 200:
                return httpx.Response(status)
            return httpx.Response(200, json={"data": {"id": f"draft-{len(self.requests)}"}})
        return handle

    def run_pass(self, writer=None, status=200, copy=True):
        return run_once(copy=copy, key=KEY, writer=writer or FakeWriter(standard="Line one\n<b>two</b>\nWarm regards,"),
                        transport_factory=transport(self.handler(status)))

    def test_a_ready_lead_is_drafted_once_and_copied_once(self):
        self.assertEqual(self.run_pass(), {"drafted": 1, "threads": 0, "copied": 1, "skipped": 0, "failed": 0})
        self.assertEqual(self.run_pass(), {"drafted": 0, "threads": 0, "copied": 0, "skipped": 0, "failed": 0})
        [request] = self.requests
        self.assertEqual((request.method, request.url.path), ("POST", f"/v3/grants/{GRANT}/drafts"))
        payload = json.loads(request.content)
        self.assertEqual(payload["to"], [{"email": "ann@example.invalid", "name": "Ann"}])
        self.assertEqual(payload["subject"], "Re: Villa <Sea>")
        self.assertEqual(payload["body"], "Line one<br>&lt;b&gt;two&lt;/b&gt;<br>Warm regards,")
        row = LeadDraft.objects.get(lead=self.lead)
        self.assertEqual((row.provider_draft_id, row.basis), ("draft-1", "standard"))
        kept = get_lead_drafts(actor_id=self.user.pk, tenant_id=self.tenant.pk, project_id=self.project.pk,
                               lead_id=self.lead.pk)
        self.assertEqual((kept.in_mailbox, [d.tone for d in kept.drafts]), (True, ["short", "standard", "warm"]))

    def test_a_withheld_standard_is_kept_but_never_copied(self):
        self.assertEqual(self.run_pass(FakeWriter(standard="It costs $900,000.")),
                         {"drafted": 1, "threads": 0, "copied": 0, "skipped": 0, "failed": 0})
        self.assertEqual((self.requests, LeadDraft.objects.get(lead=self.lead).withheld), ([], ["standard"]))

    def test_copy_off_old_leads_and_other_sources_are_left_alone(self):
        Lead.objects.create(tenant=self.tenant, project=self.project, name="Old", status="new", admission="ready",
                            lead_source=self.source, received_at=timezone.now() - timedelta(days=8))
        LeadSource.objects.filter(pk=self.source.pk).update(replies=LeadSource.Replies.NONE)
        self.assertEqual(self.run_pass(copy=False)["drafted"], 0)
        LeadSource.objects.filter(pk=self.source.pk).update(replies=LeadSource.Replies.DRAFT)
        self.assertEqual(self.run_pass(copy=False), {"drafted": 1, "threads": 0, "copied": 0, "skipped": 0, "failed": 0})
        self.assertEqual(self.requests, [])

    def test_a_busy_provider_stops_the_pass_and_the_copy_waits(self):
        with self.assertRaises(ProviderBusy):
            self.run_pass(status=503)
        self.assertEqual(LeadDraft.objects.get(lead=self.lead).provider_draft_id, "")
        self.assertEqual(self.run_pass()["copied"], 1)


class ThreadDraftsTests(TestCase):
    """A thread whose latest message is someone else's gets drafts, and its Standard waits in Drafts as a reply."""
    bind = ProductionMailTests.bind
    poll = ProductionMailTests.poll

    def setUp(self):
        ProductionMailTests.setUp(self)
        self.bind()
        self.requests = []
        self.authors = None
        self.messages = [("m1", LATER, "Ann", "ann@example.invalid", "Is the villa free?")]

    def handler(self, request):
        self.requests.append(request)
        if request.method == "POST":
            return httpx.Response(200, json={"data": {"id": "draft-1"}})
        rows = [{"id": mid, "grant_id": GRANT, "thread_id": "a1", "date": at, "body": body,
                 "from": self.authors if self.authors is not None else [{"name": name, "email": address}]} for mid, at, name, address, body in self.messages]
        return httpx.Response(200, json={"data": rows, "next_cursor": None})

    def run_pass(self, writer=None, copy=True):
        return run_once(copy=copy, key=KEY, writer=writer or FakeWriter(standard="Yes, it is.\nWarm regards,"),
                        transport_factory=transport(self.handler), now=CUTOVER + timedelta(days=1))

    def test_an_owed_thread_is_drafted_once_per_revision_and_copied_as_a_reply(self):
        self.poll([thread("a1", sender=("Ann", "ann@example.invalid"))])
        writer = FakeWriter(standard="Yes, it is.\nWarm regards,")
        self.assertEqual(self.run_pass(writer), {"drafted": 0, "threads": 1, "copied": 1, "skipped": 0, "failed": 0})
        self.assertIn("Is the villa free?", writer.calls[0]["brief"])
        post = [r for r in self.requests if r.method == "POST"]
        payload = json.loads(post[0].content)
        self.assertEqual((payload["reply_to_message_id"], payload["to"][0]["email"], payload["subject"]),
                         ("m1", "ann@example.invalid", "Re: Subject a1"))
        self.assertEqual(self.run_pass()["threads"], 0)
        # A new message from them is a new revision: drafted and copied again.
        self.messages.append(("m2", LATER + 60, "Ann", "ann@example.invalid", "And the 10th?"))
        self.poll([thread("a1", latest=LATER + 60, count=2, sender=("Ann", "ann@example.invalid"))])
        self.assertEqual(self.run_pass()["threads"], 1)
        self.assertEqual(ThreadDraft.objects.get().reply_to, "m2")

    def test_replaced_message_with_unchanged_summary_hides_the_previous_draft(self):
        item = {**thread("a1"), "message_ids": ["m1"]}
        self.poll([item])
        self.assertEqual(self.run_pass(copy=False)["threads"], 1)
        source = ReplySource.objects.get(occurrence_ref="a1")
        scope = dict(user_id=self.user.pk, tenant_id=self.tenant.pk, project_id=self.project.pk, source_id=source.pk)
        self.assertIsNotNone(get_thread_drafts(**scope))
        replacement = {**item, "message_ids": ["m2"]}
        self.poll([replacement])
        self.assertIsNone(get_thread_drafts(**scope))
        self.messages = [("m2", LATER, "Ann", "ann@example.invalid", "Is the house free?")]
        self.assertEqual(self.run_pass(copy=False)["threads"], 1)
        self.assertEqual(ThreadDraft.objects.get().reply_to, "m2")
        self.poll([replacement])
        self.assertEqual(self.run_pass(copy=False)["threads"], 0)
        self.assertTrue(all(request.method == "GET" for request in self.requests))

    def test_live_author_and_time_must_agree_with_the_inbox_before_writing(self):
        self.poll([thread("a1")])
        writer = FakeWriter()
        for authors in ([], [{"email": "bob@example.invalid"}],
                        [{"email": "ann@example.invalid"}, {"email": "bob@example.invalid"}]):
            self.authors = authors
            self.assertEqual(self.run_pass(writer)["skipped"], 1)
        self.authors = None
        self.messages.append(("m2", LATER + 1, "Ann", "ann@example.invalid", "New question"))
        self.assertEqual(self.run_pass(writer)["skipped"], 1)
        self.messages.append(("m3", LATER + 1, "Ann", "ann@example.invalid", "Same second"))
        self.poll([thread("a1", latest=LATER + 1, count=3)])
        self.assertEqual(self.run_pass(writer)["skipped"], 1)
        self.assertEqual(writer.calls, [])
        self.assertFalse(ThreadDraft.objects.exists())
        self.assertTrue(all(r.method == "GET" for r in self.requests))

    def test_poll_during_writing_discards_the_stale_result(self):
        self.poll([thread("a1")])

        def writer(*args, **kwargs):
            self.poll([thread("a1", latest=LATER + 1, sender=("Bob", "bob@example.invalid"))])
            return FakeWriter()(*args, **kwargs)

        self.assertEqual(self.run_pass(writer)["skipped"], 1)
        self.assertFalse(ThreadDraft.objects.exists())
        self.assertTrue(all(r.method == "GET" for r in self.requests))

    def test_a_pending_copy_is_never_readdressed_by_a_later_poll(self):
        self.poll([thread("a1")])
        self.assertEqual(self.run_pass(copy=False)["threads"], 1)
        row = ThreadDraft.objects.get()
        scope = dict(user_id=self.user.pk, tenant_id=self.tenant.pk, project_id=self.project.pk, source_id=row.source_id)
        # A sender correction can leave the provider IDs and timestamp unchanged.
        self.poll([thread("a1", sender=("Bob", "bob@example.invalid"))])
        self.assertIsNone(get_thread_drafts(**scope))
        self.assertEqual(self.run_pass()["copied"], 0)
        self.poll([thread("a1", latest=LATER + 1, sender=("Owner", OWNER))])
        self.assertEqual(self.run_pass()["copied"], 0)
        self.assertTrue(all(r.method == "GET" for r in self.requests))
        self.messages.append(("m2", LATER + 2, "Bob", "bob@example.invalid", "My question"))
        self.poll([thread("a1", latest=LATER + 2, count=2, sender=("Bob", "bob@example.invalid"))])
        self.assertEqual(self.run_pass()["copied"], 1)
        posts = [json.loads(r.content) for r in self.requests if r.method == "POST"]
        self.assertEqual([(p["reply_to_message_id"], p["to"][0]["email"]) for p in posts], [("m2", "bob@example.invalid")])

    def test_legacy_pending_draft_has_no_proven_recipient(self):
        self.poll([thread("a1")])
        self.assertEqual(self.run_pass(copy=False)["threads"], 1)
        row = ThreadDraft.objects.get()
        ThreadDraft.objects.update(context_sha256="")
        self.assertIsNone(get_thread_drafts(user_id=self.user.pk, tenant_id=self.tenant.pk,
                                            project_id=self.project.pk, source_id=row.source_id))
        with self.assertRaises(NotCopied):
            copy_thread_draft(thread_draft_id=row.pk, key=KEY, transport_factory=transport(self.handler))
        self.assertEqual(self.run_pass()["threads"], 0)
        self.assertTrue(all(r.method == "GET" for r in self.requests))

    def test_incomplete_source_and_stale_route_hold_the_copy(self):
        self.poll([thread("a1")])
        self.assertEqual(self.run_pass(copy=False)["threads"], 1)
        row = ThreadDraft.objects.get()
        for updates in (dict(complete=False), dict(complete=True, route_generation=row.source.route_generation + 1)):
            ReplySource.objects.filter(pk=row.source_id).update(**updates)
            with self.assertRaises(NotCopied):
                copy_thread_draft(thread_draft_id=row.pk, key=KEY, transport_factory=transport(self.handler))
        self.assertTrue(all(r.method == "GET" for r in self.requests))

    def test_our_own_last_message_owes_nothing(self):
        self.poll([thread("a1", sender=("Owner", OWNER))])
        self.assertEqual(self.run_pass(), {"drafted": 0, "threads": 0, "copied": 0, "skipped": 0, "failed": 0})
        self.assertEqual([r for r in self.requests if r.method == "POST"], [])

    def test_the_reader_sees_the_drafts_only_with_access_to_the_thread(self):
        self.poll([thread("a1", sender=("Ann", "ann@example.invalid"))])
        self.run_pass(copy=False)
        source = ReplySource.objects.get(occurrence_ref="a1")
        kept = get_thread_drafts(user_id=self.user.pk, tenant_id=self.tenant.pk, project_id=self.project.pk,
                                 source_id=source.pk)
        self.assertEqual(([d.body for d in kept.drafts][1], kept.in_mailbox), ("Yes, it is.\nWarm regards,", False))
        stranger = get_user_model().objects.create_user(email="stranger@example.invalid", password=None)
        with self.assertRaises(Exception):
            get_thread_drafts(user_id=stranger.pk, tenant_id=self.tenant.pk, project_id=self.project.pk,
                              source_id=source.pk)
