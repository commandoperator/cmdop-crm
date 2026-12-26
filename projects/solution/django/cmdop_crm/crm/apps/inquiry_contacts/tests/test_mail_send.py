"""The `mail_send` worker over the real review host, drafts, confirmation and ledger.

Disposable PostgreSQL only: effect admission is opened for the test database alone, in a private temporary directory
that disappears with the test. Nylas is a synthetic transport; no request leaves the process.
"""
from datetime import timedelta
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
from django.contrib.auth import get_user_model
from django.db import connection
from django.db.models import F
from django.test import TransactionTestCase, override_settings
from django.urls import clear_url_caches, include, path
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

from cmdop_crm.access.models import Membership, Project, ProjectAccess
from cmdop_crm.communications.drafts import has_send_intent
from cmdop_crm.communications.effect_admission import EffectAdmission
from cmdop_crm.communications.intents import release_lapsed
from cmdop_crm.communications.management.commands.mail_send import tick, worker_setup
from cmdop_crm.communications.models import SendAttempt, SendIntent
from cmdop_crm.communications.registry import configure_send, set_mail_grant
from cmdop_crm.communications.review_host import review_urlpatterns, withdraw_assignment
from cmdop_crm.crm.apps.contacts.channels import normalize
from cmdop_crm.crm.apps.contacts.models import Contact, ContactChannel, ContactProject, ContactRestriction

from .test_admission import PEER
from .test_review_host import ReviewHostFixture, folders, patch_transport, response

urlpatterns = []
SENT_ID = "sent-message-1"


class MailSendTests(ReviewHostFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.route.refresh_from_db()
        configure_send(tenant_id=self.tenant.pk, mailbox_id=self.box.pk, route_id=self.route.pk,
                       expected_generation=self.route.send_generation, enabled=True)
        set_mail_grant(tenant_id=self.tenant.pk, mailbox_id=self.box.pk, route_id=self.route.pk,
                       access_id=self.access.pk, expected_generation=self.grant_generation,
                       read=True, prepare=True, review=True, send=True)
        # The receipt reader is a separate person who may only read receipts.
        self.reader = get_user_model().objects.create_user(email="receipts@example.invalid", password=None)
        membership = Membership.objects.create(tenant=self.tenant, user=self.reader, enabled=True)
        reader_access = ProjectAccess.objects.create(project=self.project, membership=membership)
        set_mail_grant(tenant_id=self.tenant.pk, mailbox_id=self.box.pk, route_id=self.route.pk,
                       access_id=reader_access.pk, expected_generation=0, read=False, prepare=False, review=False,
                       send=False, receipt_read=True)
        self.open_effects()
        self.posts, self.sent, self.send_mode = [], [], "ok"
        self.env = {"CRM_MAILSEND_ENABLED": "1", "CRM_MAILSEND_WORKER_ID": str(self.worker),
                    "CRM_MAILSEND_RECEIPT_READER": str(self.reader.pk)}

    def open_effects(self):
        """Effect admission for this test database only: the stage owner's step, done by the fixture."""
        admission = Path(self.temp.name) / "admission"
        admission.mkdir(mode=0o700)
        lock = admission / "dispatch.lock"
        os.close(os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        info = os.stat(lock)
        target = connection.settings_dict
        with connection.cursor() as cursor:
            cursor.execute("SELECT oid::bigint FROM pg_database WHERE datname=current_database()")
            oid = cursor.fetchone()[0]
        config = EffectAdmission(
            installation=uuid4(), generation=uuid4(), stage="test", database=target["NAME"], database_oid=oid,
            user=target["USER"], host=target["HOST"], port=str(target["PORT"]), recovery_sha256="0" * 63 + "1",
            record_path=admission / "current.json", owner_uid=os.geteuid(), lock_device=info.st_dev,
            lock_inode=info.st_ino)
        record = admission / "current.json"
        record.write_text(json.dumps(config.record()))
        record.chmod(0o600)
        self.enterContext(override_settings(CRM_MAIL_EFFECT_ADMISSION=config, CRM_MAIL_REVIEW_HOST=self.config))
        self.enterContext(patch.dict(os.environ, {"CRM_STAGE": "test"}))

    def nylas(self):
        """The review host's reads, the worker's send POST and its Sent read-back, on one synthetic origin."""
        base = "/v3/grants/" + self.spec.grant_id

        async def handler(request):
            assert request.headers["Authorization"] == "Bearer fixture-only-read-key"
            url = request.url
            if request.method == "POST":
                assert url.path == base + "/messages/send"
                self.posts.append(json.loads(request.content))
                if self.send_mode == "timeout":
                    raise httpx.ReadTimeout("synthetic timeout", request=request)
                self.sent.append(self.posts[-1])
                return response({"data": {"object": "message", "grant_id": self.spec.grant_id,
                                          "thread_id": "thread-1", "id": SENT_ID}})
            if url.path == base:
                return response({"data": {"id": self.spec.grant_id, "provider": "google", "grant_status": "valid",
                                          "blocked": False, "email": "crm@example.invalid",
                                          "updated_at": self.now - 100}})
            if url.path == base + "/folders":
                return response(folders(self.spec.grant_id))
            if url.params.get("in") == "SENT":
                return response({"data": [self.sent_copy(packet) for packet in self.sent], "next_cursor": None})
            return response(self.page)
        return lambda: httpx.MockTransport(handler)

    def sent_copy(self, packet):
        attempt = packet["custom_headers"][0]["value"]
        return {"object": "message", "grant_id": self.spec.grant_id, "thread_id": "thread-1", "id": SENT_ID,
                "folders": ["SENT"], "attachments": [], "reply_to": [],
                "from": packet["from"], "to": packet["to"], "cc": packet["cc"], "bcc": packet["bcc"],
                "subject": packet["subject"], "body": packet["body"],
                "headers": [{"name": "X-CRM-Attempt", "value": attempt},
                            {"name": "Message-ID", "value": "<sent@example.invalid>"},
                            {"name": "In-Reply-To", "value": "<anchor@example.invalid>"},
                            {"name": "References", "value": "<anchor@example.invalid>"}]}

    def confirm(self):
        """A person's draft, reviewed and confirmed over the product routes: one queued intent."""
        global urlpatterns
        self.addCleanup(clear_url_caches)
        receipt = self.draft()
        token = str(AccessToken.for_user(self.user))
        base = f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/inquiries/{self.source_id}/"

        def post(url, body):
            return self.client.post(base + url, data=body, content_type="application/json", HTTP_HOST="localhost",
                                    HTTP_AUTHORIZATION=f"Bearer {token}")
        with override_settings(ROOT_URLCONF=__name__), patch_transport(self.nylas()):
            urlpatterns = [path("apix/crm/", include(review_urlpatterns(self.config)))]
            clear_url_caches()
            review = post("review/", {"revisionId": str(receipt.revision_id), "requestId": str(uuid4())})
            self.assertEqual(review.status_code, 200, review.content)
            confirm = post("confirm/", {"revisionId": str(receipt.revision_id),
                                        "ticketId": review.json()["ticketId"]})
            self.assertEqual(confirm.status_code, 200, confirm.content)
        intent = SendIntent.objects.get(pk=UUID(confirm.json()["intentId"]))
        self.assertEqual(intent.state, SendIntent.State.QUEUED)
        return intent

    def tick(self, env=None):
        return tick(self.env if env is None else env, transport_factory=self.nylas())

    # "Do not contact" said after the reply was opened -------------------------------------------------------------

    def block(self, how="the person"):
        """Somebody with the recipient's address asked not to be contacted, on whichever record that is kept."""
        if how == "the person":
            ContactRestriction.objects.filter(pk=self.restriction.pk).update(blocked=True)
            return
        if how == "a sign that waits for a person":
            ContactRestriction.objects.filter(pk=self.restriction.pk).update(needs_review=True)
            return
        other = Contact.objects.create(tenant=self.tenant, name="Morgan L.")
        project = Project.objects.create(tenant=self.tenant, enabled=True)
        ContactProject.objects.create(tenant=self.tenant, project=project, contact=other)
        value, lookup = normalize("email", PEER.lower() if how == "a record that spells the address in another case" else PEER)
        ContactChannel.objects.create(tenant=self.tenant, project=project, contact=other, kind="email", value=value,
                                      lookup=lookup, source="operator", enabled=how != "a record with the address retired")
        if how == "the record another one was merged into":
            kept = Contact.objects.create(tenant=self.tenant, name="M. Lee")
            Contact.objects.filter(pk=other.pk).update(merged_into=kept)
            other = kept
        ContactRestriction.objects.create(tenant=self.tenant, contact=other, flag="contact", blocked=True)

    def reviewed(self, stop):
        """Draft, review, confirm over HTTP with `block` before the named step: the status of that step."""
        global urlpatterns
        self.addCleanup(clear_url_caches)
        receipt = self.draft()
        base = f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/inquiries/{self.source_id}/"

        def post(url, body):
            return self.client.post(base + url, data=body, content_type="application/json", HTTP_HOST="localhost",
                                    HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}")
        with override_settings(ROOT_URLCONF=__name__), patch_transport(self.nylas()):
            urlpatterns = [path("apix/crm/", include(review_urlpatterns(self.config)))]
            clear_url_caches()
            if stop == "review":
                self.block()
            review = post("review/", {"revisionId": str(receipt.revision_id), "requestId": str(uuid4())})
            if stop == "review":
                return review.status_code
            self.assertEqual(review.status_code, 200, review.content)
            self.block()
            return post("confirm/", {"revisionId": str(receipt.revision_id), "ticketId": review.json()["ticketId"]}).status_code

    def test_a_block_stops_the_review(self):
        self.assertEqual(self.reviewed("review"), 409)

    def test_a_block_after_the_review_stops_the_confirmation(self):
        self.assertEqual(self.reviewed("confirm"), 409)
        self.assertFalse(SendIntent.objects.exists())

    def _confirmed_then(self, how):
        self.confirm()
        self.block(how)
        self.assertEqual(self.tick()["send"], "declined")
        self.assertEqual(self.posts, [])
        self.assertEqual(SendIntent.objects.get().state, SendIntent.State.QUEUED)

    def test_a_block_after_the_confirmation_stops_the_send(self):
        self._confirmed_then("the person")

    def test_a_sign_that_waits_stops_the_send(self):
        self._confirmed_then("a sign that waits for a person")

    def test_a_block_on_another_record_stops_the_send(self):
        self._confirmed_then("another record")

    def test_a_block_on_a_retired_address_stops_the_send(self):
        self._confirmed_then("a record with the address retired")

    def test_a_block_on_the_address_in_another_case_stops_the_send(self):
        self.assertNotEqual(PEER, PEER.lower())
        self._confirmed_then("a record that spells the address in another case")

    def test_a_block_that_moved_with_a_merge_stops_the_send(self):
        self._confirmed_then("the record another one was merged into")

    def test_a_block_while_the_worker_is_at_it_stops_the_send(self):
        from cmdop_crm.communications.review_host import NylasReviewHost
        resolve = NylasReviewHost.resolve_worker
        self.confirm()
        phases = []

        def late(host, scope):
            binding = resolve(host, scope)
            phases.append(scope.phase)
            if scope.phase == "submit":
                self.block()  # after the last live read, before the last look at the assignment
            return binding
        with patch.object(NylasReviewHost, "resolve_worker", late):
            self.assertEqual(self.tick()["send"], "held")
        self.assertEqual(phases[-1], "submit")
        self.assertEqual(self.posts, [])
        # What was held is never sent later, block or no block.
        ContactRestriction.objects.filter(pk=self.restriction.pk).update(blocked=False)
        self.tick()
        self.assertEqual(self.posts, [])

    def test_a_letter_nobody_took_in_time_gives_the_message_back(self):
        intent = self.confirm()
        self.assertFalse(release_lapsed(source_id=self.source_id))  # its time is not over
        SendIntent.objects.filter(pk=intent.pk).update(created_at=F("created_at") - timedelta(minutes=5), dispatch_before=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.tick()["send"], "none")
        self.assertTrue(release_lapsed(source_id=self.source_id))
        self.assertFalse(release_lapsed(source_id=self.source_id))
        self.assertFalse(has_send_intent(self.source_id))
        self.assertEqual((self.tick()["send"], self.posts), ("none", []))

    def test_what_a_worker_took_is_never_given_back(self):
        self.send_mode = "timeout"
        intent = self.confirm()
        self.assertEqual(self.tick()["send"], "held")
        SendIntent.objects.filter(pk=intent.pk).update(created_at=F("created_at") - timedelta(minutes=5), dispatch_before=timezone.now() - timedelta(seconds=1))
        self.assertFalse(release_lapsed(source_id=self.source_id))
        self.assertTrue(has_send_intent(self.source_id))

    def test_a_refused_intent_does_not_keep_the_others_waiting(self):
        from cmdop_crm.communications import send_worker
        for answers, taken, outcome in ((("declined", "pending_provider", "held"), 2, "pending_provider"),
                                        (("declined", "declined", "declined"), 3, "declined"), ((), 0, None)):
            seen = []

            def one(intent, **_):
                seen.append(intent)
                return answers[intent]
            with self.subTest(answers), patch.object(send_worker, "next_intents", lambda: range(len(answers))), patch.object(send_worker, "_send", one):
                self.assertEqual(send_worker.send_next(host=None, identity=None, transport_factory=None), outcome)
                self.assertEqual(len(seen), taken)

    def test_switched_off_or_unconfigured_is_idle_and_reads_nothing(self):
        self.confirm()
        self.requests.clear()
        self.assertEqual(self.tick({}), {"idle": "disabled"})
        self.assertEqual(self.tick({**self.env, "CRM_MAILSEND_ENABLED": "true"}), {"idle": "disabled"})
        self.assertEqual(self.tick({**self.env, "CRM_MAILSEND_WORKER_ID": "not-a-uuid"}), {"idle": "no worker identity"})
        self.assertEqual(self.tick({**self.env, "CRM_MAILSEND_RECEIPT_READER": " "}), {"idle": "no worker identity"})
        with override_settings(CRM_MAIL_REVIEW_HOST=None):
            self.assertEqual(worker_setup(self.env)[1], "no review host")
        self.assertEqual(self.posts, [])
        self.assertEqual(SendIntent.objects.get().state, SendIntent.State.QUEUED)

    def test_no_intent_sends_nothing(self):
        self.assertEqual(self.tick(), {"send": "none", "readback": "none"})
        self.assertEqual(self.posts, [])

    def test_one_confirmed_intent_is_sent_once_and_read_back(self):
        intent = self.confirm()
        self.assertEqual(self.tick(), {"send": "pending_provider", "readback": "sent"})
        self.assertEqual(len(self.posts), 1)
        self.assertEqual([a["email"] for a in self.posts[0]["to"]], [PEER])
        self.assertEqual(self.posts[0]["reply_to_message_id"], "message-1")
        intent.refresh_from_db()
        self.assertEqual(intent.state, SendIntent.State.SENT)
        attempt = SendAttempt.objects.get(intent=intent)
        self.assertEqual((attempt.worker_id, attempt.sent_ref), (self.worker, SENT_ID))
        # A sent intent is never taken again, and its receipt is settled.
        self.assertEqual(self.tick(), {"send": "none", "readback": "none"})
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(SendAttempt.objects.filter(intent=intent).count(), 1)

    def test_a_provider_timeout_stays_unknown_and_is_never_resent(self):
        intent = self.confirm()
        self.send_mode = "timeout"
        report = self.tick()
        self.assertEqual(report["send"], "held")
        intent.refresh_from_db()
        attempt = SendAttempt.objects.get(intent=intent)
        self.assertEqual((intent.state, attempt.hold_reason), (SendIntent.State.HELD, SendAttempt.HoldReason.UNKNOWN))
        # The Sent folder shows nothing: still unknown, never "not sent"; and no second POST, ever.
        self.send_mode = "ok"
        for _ in range(2):
            self.assertEqual(self.tick()["send"], "none")
        self.assertEqual(len(self.posts), 1)
        intent.refresh_from_db()
        self.assertEqual(intent.state, SendIntent.State.HELD)
        self.assertEqual(SendAttempt.objects.filter(intent=intent).count(), 1)

    def test_a_changed_thread_is_stale_and_nothing_is_sent(self):
        intent = self.confirm()
        # The other person wrote again after the review: the reviewed revision no longer answers the thread.
        self.page = self.message_page(self.anchor(id="message-2", date=self.now - 60,
                                                  headers=[{"name": "Message-ID", "value": "<later@example.invalid>"}]))
        self.assertEqual(self.tick()["send"], "declined")
        self.assertEqual(self.posts, [])
        intent.refresh_from_db()
        self.assertNotEqual(intent.state, SendIntent.State.SENT)
        self.assertFalse(SendAttempt.objects.filter(intent=intent, io_authorized_at__isnull=False).exists())

    def test_only_an_authorized_worker_on_a_current_assignment_sends(self):
        intent = self.confirm()
        self.assertEqual(self.tick({**self.env, "CRM_MAILSEND_WORKER_ID": str(uuid4())})["send"], "declined")
        withdraw_assignment(self.config, route_id=self.route.pk)
        self.assertEqual(self.tick()["send"], "declined")
        self.assertEqual(self.posts, [])
        intent.refresh_from_db()
        self.assertEqual(intent.state, SendIntent.State.QUEUED)
