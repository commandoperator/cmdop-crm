"""A polled conversation is opened for a reply, and what hangs on it (draft, review) works from there."""
import json
import os
import tempfile
from datetime import datetime, timezone as dt_timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from django.test import TransactionTestCase, override_settings
from django.urls import clear_url_caches, include, path
from rest_framework_simplejwt.tokens import AccessToken

from cmdop_crm.access.models import Project
from cmdop_crm.communications.effect_admission import EffectUnavailable
from cmdop_crm.communications.models import Mailbox, MailGrant, ReplySource, SendIntent, ThreadSummary
from cmdop_crm.communications.registry import observe_source, selected_thread_scope, set_mail_grant
from cmdop_crm.communications.review_host import NylasReviewHost, ReviewHostConfig, issue_assignment, review_urlpatterns
from cmdop_crm.crm.apps.contacts.channels import normalize
from cmdop_crm.crm.apps.contacts.models import Contact, ContactChannel, ContactProject, ContactRestriction
from cmdop_crm.crm.apps.inquiry_contacts.models import InquiryContact
from cmdop_crm.crm.apps.inquiry_contacts.replying import may_reply
from cmdop_crm.crm.apps.inquiry_contacts.workspace import list_reply_obligations, list_thread_obligations
from cmdop_crm.crm.apps.inquiry_contacts.workspace_api import WorkspaceThreadReplyView

from . import test_production_source as production
from .test_production_source import GRANT, MAILBOX, NOW, PEER, message, ours
from .test_review_host import patch_transport

urlpatterns = []


class OpenReplyTests(TransactionTestCase):
    setUp_read = production.ProductionReadTests.setUp
    switch = production.ProductionReadTests.switch
    transport = production.ProductionReadTests.transport

    def setUp(self):
        global urlpatterns
        self.setUp_read()
        Mailbox.objects.filter(pk=self.box.pk).update(physical_ref=f"nylas:us:{GRANT}")
        self.box.refresh_from_db()
        seen = observe_source(tenant_id=self.tenant.pk, mailbox_id=self.box.pk, route_id=self.route.pk,
                              binding_generation=self.box.binding_generation, route_generation=self.route.generation,
                              expected_generation=0, occurrence_ref="thread-1", source_revision="a" * 64,
                              source_sha256="a" * 64, complete=True, eligible=False, provider_target_sha256="b" * 64)
        self.polled = seen.source_id
        ThreadSummary.objects.create(source_id=self.polled, mailbox=self.box, sender_name="Morgan", sender_email=PEER,
                                     subject="Viewing times", message_count=3,
                                     latest_message_at=datetime.fromtimestamp(NOW - 3420, dt_timezone.utc))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        key = Path(temp.name) / "key"
        key.write_text("fixture-only-read-key")
        key.chmod(0o600)
        self.config = ReviewHostConfig(directory=Path(temp.name) / "host", owner_uid=os.geteuid(), key_file=key)
        self.switch(True)
        self.assign()
        base = "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/workspace/inbox/threads/<uuid:source_id>/reply/"
        with patch_transport(lambda: self.transport()()):
            host = NylasReviewHost(self.config)
            urlpatterns = [path("apix/crm/", include(
                [path(base, WorkspaceThreadReplyView.as_view(host=host)), *review_urlpatterns(self.config)]))]
        settings = override_settings(ROOT_URLCONF=__name__)
        settings.enable()
        self.addCleanup(clear_url_caches)
        self.addCleanup(settings.disable)
        clear_url_caches()
        self.requests.clear()
        opened = patch("cmdop_crm.crm.apps.inquiry_contacts.replying.require_effect_generation")
        self.effects = opened.start()
        self.addCleanup(opened.stop)

    def assign(self, **changes):
        issue_assignment(self.config, **{**dict(
            tenant_id=self.tenant.pk, project_id=self.project.pk, mailbox_id=self.box.pk, route_id=self.route.pk,
            grant_id=GRANT, region="us", mailbox_email=MAILBOX), **changes})

    def person(self, *, blocked=False, project=None):
        contact = Contact.objects.create(tenant=self.tenant, name="Morgan Lee")
        project = project or self.project
        ContactProject.objects.create(tenant=self.tenant, project=project, contact=contact)
        value, lookup = normalize("email", PEER)
        ContactChannel.objects.create(tenant=self.tenant, project=project, contact=contact, kind="email",
                                      value=value, lookup=lookup, source="operator")
        if blocked is not None:
            ContactRestriction.objects.create(tenant=self.tenant, contact=contact, flag="contact", blocked=blocked)
        return contact

    def post(self, where, body, user=None):
        return self.client.post(f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/{where}",
                                data=json.dumps(body), content_type="application/json", HTTP_HOST="localhost",
                                HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(user or self.user)}")

    def open(self, body=None, **more):
        return self.post(f"workspace/inbox/threads/{self.polled}/reply/", {} if body is None else body, **more)

    def refused(self, reason):
        answer = self.open()
        self.assertEqual((answer.status_code, answer.json()), (422, {"reason": reason}))
        self.assertFalse(ReplySource.objects.filter(eligible=True).exists())
        self.assertFalse((self.config.directory / "sources").exists())

    def test_an_opened_conversation_takes_a_draft_and_shows_it_for_review(self):
        contact = self.person()
        opened = self.open()
        self.assertEqual(opened.status_code, 200, opened.content)
        reply = opened.json()["replySourceId"]
        self.assertEqual(opened.json()["sourceId"], str(self.polled))
        self.assertNotEqual(reply, str(self.polled))
        self.assertEqual(InquiryContact.objects.get(source_id=reply).contact_id, contact.pk)
        saved = self.post(f"inquiries/{reply}/draft/revisions/",
                          {"operationId": str(uuid4()), "expectedNumber": 0, "body": "Tuesday at ten works."})
        self.assertEqual(saved.status_code, 200, saved.content)
        review = self.post(f"inquiries/{reply}/review/",
                           {"revisionId": saved.json()["draft"]["revisionId"], "requestId": str(uuid4())})
        self.assertEqual(review.status_code, 200, review.content)
        draft = review.json()["draft"]
        self.assertEqual((draft["sender"], draft["to"], draft["cc"], draft["subject"], draft["body"]),
                         (MAILBOX, [PEER], [], "Re: Viewing times", "Tuesday at ten works."))
        self.assertFalse(SendIntent.objects.exists())

    def test_the_same_message_gives_the_same_reply_and_a_newer_one_another(self):
        self.person()
        first = self.open().json()["replySourceId"]
        self.assertEqual(self.open().json()["replySourceId"], first)
        saved = self.post(f"inquiries/{first}/draft/revisions/", {"operationId": str(uuid4()), "expectedNumber": 0, "body": "Yes."})
        self.assertEqual(saved.status_code, 200)
        self.page = {"data": [message(1), ours(2), message(3), message(4)]}
        stale = self.post(f"inquiries/{first}/review/", {"revisionId": saved.json()["draft"]["revisionId"], "requestId": str(uuid4())})
        self.assertEqual(stale.status_code, 409)
        self.assertNotEqual(self.open().json()["replySourceId"], first)

    def test_one_answer_to_one_message(self):
        self.person()
        reply = self.open().json()["replySourceId"]
        with patch("cmdop_crm.crm.apps.inquiry_contacts.replying.has_send_intent", lambda source_id: str(source_id) == reply):
            self.assertEqual(self.open().json(), {"reason": "on_its_way"})

    def test_the_page_offers_an_answer_only_where_one_can_be_sent(self):
        scope = selected_thread_scope(user_id=self.user.pk, tenant_id=self.tenant.pk, project_id=self.project.pk, source_id=self.polled)
        asked = lambda: may_reply(user_id=self.user.pk, scope=scope)
        with override_settings(CRM_MAIL_REVIEW_HOST=self.config):
            self.assertFalse(asked())  # may prepare and review, not send
            grant = MailGrant.objects.get(route=self.route)
            set_mail_grant(tenant_id=self.tenant.pk, mailbox_id=self.box.pk, route_id=self.route.pk, access_id=self.access.pk,
                           expected_generation=grant.generation, read=True, prepare=True, review=True, send=True)
            self.assertFalse(asked())  # nor without the right to read the receipt
            set_mail_grant(tenant_id=self.tenant.pk, mailbox_id=self.box.pk, route_id=self.route.pk, access_id=self.access.pk,
                           expected_generation=grant.generation + 1, read=True, prepare=True, review=True, send=True, receipt_read=True)
            self.assertTrue(asked())
            self.switch(False)
            self.assertFalse(asked())
            self.switch(True)
        self.assertFalse(asked())  # no review host

    def test_the_conversation_stands_in_the_queue_once(self):
        self.person()
        asked = dict(user_id=self.user.pk, tenant_id=self.tenant.pk, project_id=self.project.pk)
        self.assertEqual(self.open().status_code, 200)
        page = list_reply_obligations(**asked)
        self.assertEqual((page.items, page.undecided), ([], False))
        self.assertEqual(len(list_thread_obligations(**asked)[0]), 1)

    def test_who_may_not_be_written_to(self):
        self.refused("not_in_people")
        contact = self.person(blocked=True)
        flag = ContactRestriction.objects.get(contact=contact)
        self.refused("do_not_contact")
        ContactRestriction.objects.filter(pk=flag.pk).update(blocked=False, needs_review=True)
        self.refused("consent_unknown")

    def test_who_wrote_to_us_gets_an_answer_and_stays_unknown(self):
        for known in ("no flag", "an unknown one"):
            with self.subTest(known):
                contact = self.person(blocked=None)
                if known == "an unknown one":
                    ContactRestriction.objects.create(tenant=self.tenant, contact=contact, flag="contact", blocked=None)
                opened = self.open()
                self.assertEqual(opened.status_code, 200, opened.content)
                self.assertEqual(InquiryContact.objects.get(source_id=opened.json()["replySourceId"]).consent, "they_wrote")
                self.assertFalse(ContactRestriction.objects.filter(contact=contact, blocked=False).exists())
                # The next round is another person with another message.
                InquiryContact.objects.all().delete()
                ReplySource.objects.exclude(pk=self.polled).delete()
                ContactChannel.objects.filter(contact=contact).delete()

    def test_an_observed_consent_is_named_as_such(self):
        self.person()
        self.assertEqual(InquiryContact.objects.get(source_id=self.open().json()["replySourceId"]).consent, "observed")

    def test_a_block_on_a_retired_address_holds(self):
        gone = self.person(blocked=True)
        ContactChannel.objects.filter(contact=gone).update(enabled=False)
        self.person(blocked=None)
        self.refused("do_not_contact")

    def test_a_block_on_another_record_with_the_same_address_holds(self):
        self.person()
        elsewhere = Project.objects.create(tenant=self.tenant, enabled=True)
        self.person(blocked=True, project=elsewhere)
        self.refused("do_not_contact")

    def test_a_block_after_the_opening_refuses_the_next_one(self):
        contact = self.person()
        self.assertEqual(self.open().status_code, 200)
        ContactRestriction.objects.filter(contact=contact).update(blocked=True)
        self.assertEqual(self.open().json(), {"reason": "do_not_contact"})

    def test_an_answered_conversation(self):
        self.person()
        self.page = {"data": [message(1), ours(2)]}
        self.refused("answered")

    def test_off_reads_nothing(self):
        self.person()
        self.switch(False)
        self.refused("off")
        self.switch(True)
        self.assign(mailbox_email="other@example.invalid")
        self.refused("off")
        self.assertEqual(self.requests, [])

    def test_a_closed_admission_is_a_pause_and_reads_nothing(self):
        self.person()
        self.effects.side_effect = EffectUnavailable()
        self.refused("paused")
        self.assertEqual(self.requests, [])

    def test_a_request_names_only_the_conversation(self):
        self.person()
        for body in ({"to": PEER}, {"thread": "thread-2"}, []):
            self.assertEqual(self.open(body).status_code, 400, body)
        self.assertEqual(self.requests, [])

    def test_a_reader_without_the_right_to_prepare(self):
        self.person()
        grant = MailGrant.objects.get(route=self.route)
        set_mail_grant(tenant_id=self.tenant.pk, mailbox_id=self.box.pk, route_id=self.route.pk, access_id=self.access.pk,
                       expected_generation=grant.generation, read=True, prepare=False, review=False)
        self.refused("unavailable")
        self.assertEqual(self.requests, [])
