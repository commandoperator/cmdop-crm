"""The production read on Reply, on a synthetic Nylas transport with the real registry and admission."""
from datetime import datetime, timezone as dt_timezone
from hashlib import sha256
from uuid import uuid4

import httpx
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone
from pydantic import SecretStr

from cmdop_crm.access.directory import set_directory_access
from cmdop_crm.access.models import Membership, Project, Tenant
from cmdop_crm.communications.delivery import AdapterBinding
from cmdop_crm.communications.models import Mailbox, MailGrant, MailRoute, ReplySource
from cmdop_crm.communications.nylas_source import ProductionThread, SourceUnavailable, _folders, reply_subject
from cmdop_crm.communications.production_source import NotOwed, SwitchOff, production_anchor, read_production_source
from cmdop_crm.communications.registry import configure_send, set_mail_grant
from cmdop_crm.crm.apps.contacts.channels import normalize
from cmdop_crm.crm.apps.contacts.models import Contact, ContactChannel, ContactProject, ContactRestriction
from cmdop_crm.crm.apps.inquiry_contacts.admission import admit_reply_source
from cmdop_crm.crm.apps.inquiry_contacts.services import bind_inquiry_contact

from .test_review_host import folders, response

MAILBOX = "crm@example.invalid"
PEER = "Peer@Example.invalid"
GRANT = str(uuid4())
NOW = int(timezone.now().timestamp())


def thread_spec(box=None, tenant=None, project=None, route=None):
    if box is None:
        return ProductionThread(
            binding=AdapterBinding(uuid4(), uuid4(), 1, "nylas", "physical-1"), tenant_id=uuid4(),
            project_id=uuid4(), route_id=uuid4(), region="us", grant_id=GRANT, mailbox_email=MAILBOX,
            thread_id="thread-1")
    return ProductionThread(
        binding=AdapterBinding(box.pk, box.incarnation, box.binding_generation, "nylas", box.physical_ref),
        tenant_id=tenant.pk, project_id=project.pk, route_id=route.pk, region="us", grant_id=GRANT,
        mailbox_email=MAILBOX, thread_id="thread-1")


def message(n, *, sender=PEER, to=(MAILBOX,), date=None, folder="INBOX", **changes):
    """Synthetic message n of thread-1; never customer data."""
    row = {"id": f"message-{n}", "thread_id": "thread-1", "grant_id": GRANT, "object": "message",
           "subject": "Viewing times", "body": f"Synthetic message {n}.", "date": date or NOW - 3600 + n * 60,
           "folders": [folder], "attachments": [], "cc": [], "bcc": [], "from": [{"email": sender}],
           "to": [{"email": address} for address in to], "reply_to": [],
           "headers": [{"name": "Message-ID", "value": f"<m{n}@example.invalid>"}]}
    row.update(changes)
    return row


def ours(n, **changes):
    return message(n, sender=MAILBOX, to=(PEER,), folder="SENT", **changes)


def project(page, spec=None):
    spec = spec or thread_spec()
    return production_anchor(page, spec, _folders(folders(GRANT), spec), timezone.now())


class ProductionPolicyTests(SimpleTestCase):
    """The production policy on one page: the anchor is the latest incoming message; refusals are total."""

    def test_the_anchor_is_the_latest_incoming_message_of_a_long_thread(self):
        page = {"data": [message(1), ours(2), message(3, cc=[{"email": "colleague@example.invalid"}],
                                                       attachments=[{"id": "file-1"}], subject="Re: Просмотр в четверг")]}
        spec, evidence = project(page)
        self.assertEqual((spec.parent_id, spec.peer_email), ("message-3", PEER))
        self.assertEqual(spec.occurrence_ref, "nylas-" + sha256(b"<m3@example.invalid>").hexdigest())
        # The reply goes to the sender only, and "Re: " is not doubled.
        self.assertEqual(reply_subject(spec.subject), "Re: Просмотр в четверг")
        self.assertEqual(evidence.target_sha256, evidence.target.fingerprint(
            to=(PEER,), cc=(), bcc=(), subject="Re: Просмотр в четверг"))
        self.assertEqual(evidence.received_at, datetime.fromtimestamp(NOW - 3600 + 180, dt_timezone.utc))

    def test_re_is_added_once(self):
        self.assertEqual(reply_subject("Viewing"), "Re: Viewing")
        self.assertEqual(reply_subject("RE: Viewing"), "RE: Viewing")

    def test_a_thread_whose_latest_message_is_ours_is_not_owed(self):
        with self.assertRaises(NotOwed):
            project({"data": [message(1), ours(2)]})

    def test_any_new_message_changes_the_source(self):
        _, before = project({"data": [message(1), ours(2), message(3)]})
        _, edited = project({"data": [message(1), ours(2), message(3, body="Edited.")]})
        spec, later = project({"data": [message(1), ours(2), message(3), message(4)]})
        self.assertNotEqual(before.source_sha256, edited.source_sha256)
        self.assertEqual(spec.parent_id, "message-4")
        self.assertNotEqual(before.target_sha256, later.target_sha256)

    def test_policy_refusals(self):
        cases = {
            "a different Reply-To": [message(1, reply_to=[{"email": "elsewhere@example.invalid"}])],
            "the anchor is in Junk": [message(1, folder="SPAM")],
            "the anchor left the Inbox": [message(1, folders=[])],
            "the mailbox is not a recipient": [message(1, to=("other@example.invalid",))],
            "two senders": [message(1, **{"from": [{"email": PEER}, {"email": "b@example.invalid"}]})],
            "two newest in the same second": [message(1, date=NOW - 60), message(2, date=NOW - 60)],
            "a control character in the subject": [message(1, subject="Viewing\u0007")],
            "an empty body": [message(1, body="")],
            "a message of another thread": [message(1, thread_id="thread-2")],
            "a date in the future": [message(1, date=NOW + 3600)],
            "no Message-ID": [message(1, headers=[])],
        }
        for name, rows in cases.items():
            with self.subTest(name), self.assertRaises(SourceUnavailable):
                project({"data": rows})
        with self.assertRaises(SourceUnavailable):
            project({"data": [message(1)], "next_cursor": "more"})
        with self.assertRaises(SourceUnavailable):
            project({"data": [message(n) for n in range(1, 22)]})


class ProductionReadTests(TransactionTestCase):
    """read_production_source: switch on, scope checked around every GET, recorded complete and not eligible."""

    def setUp(self):
        self.tenant = Tenant.objects.create(enabled=True)
        self.project = Project.objects.create(tenant=self.tenant, enabled=True)
        self.user = get_user_model().objects.create_user(email="operator@example.invalid", password=None)
        Membership.objects.create(tenant=self.tenant, user=self.user, enabled=True)
        self.access = set_directory_access(tenant_id=self.tenant.pk, project_id=self.project.pk,
                                           user_id=self.user.pk, read=True, create=False)
        self.box = Mailbox.objects.create(tenant=self.tenant, provider="nylas", physical_ref=str(uuid4()),
                                          enabled=True)
        self.route = MailRoute.objects.create(mailbox=self.box, project=self.project, enabled=True,
                                              sender_ref="crm-ref", sender_address=MAILBOX)
        grant = MailGrant.objects.create(route=self.route, access=self.access, read=True)
        set_mail_grant(tenant_id=self.tenant.pk, mailbox_id=self.box.pk, route_id=self.route.pk,
                       access_id=self.access.pk, expected_generation=grant.generation,
                       read=True, prepare=True, review=True)
        self.thread = thread_spec(self.box, self.tenant, self.project, self.route)
        self.page = {"data": [message(1), ours(2), message(3)]}
        self.requests = []

    def switch(self, enabled):
        route = MailRoute.objects.get(pk=self.route.pk)
        configure_send(tenant_id=self.tenant.pk, mailbox_id=self.box.pk, route_id=self.route.pk,
                       expected_generation=route.send_generation, enabled=enabled)

    def transport(self):
        base = "/v3/grants/" + GRANT

        async def handler(request):
            assert request.method == "GET"
            self.requests.append(request.url.path)
            if request.url.path == base:
                data = {"data": {"id": GRANT, "provider": "google", "grant_status": "valid", "blocked": False,
                                 "email": MAILBOX, "updated_at": NOW - 100}}
            elif request.url.path == base + "/folders":
                data = folders(GRANT)
            else:
                data = self.page
            return response(data)
        return lambda: httpx.MockTransport(handler)

    def read(self, user_id=None):
        async def reserve():
            return True
        return read_production_source(self.thread, user_id=user_id or self.user.pk,
                                      key=SecretStr("fixture-only-read-key"), transport_factory=self.transport(),
                                      reserve_read=reserve)

    def consent(self, source_id, generation):
        contact = Contact.objects.create(tenant=self.tenant, name="Morgan Lee")
        binding = ContactProject.objects.create(tenant=self.tenant, project=self.project, contact=contact)
        bind_inquiry_contact(tenant_id=self.tenant.pk, project_id=self.project.pk, source_id=source_id,
                             expected_source_generation=generation, contact_binding_id=binding.pk,
                             expected_contact_id=contact.pk)
        value, lookup = normalize("email", PEER)
        ContactChannel.objects.create(tenant=self.tenant, project=self.project, contact=contact, kind="email",
                                      value=value, lookup=lookup, source="operator")
        ContactRestriction.objects.create(tenant=self.tenant, contact=contact, flag="contact",
                                          source_blocked=False, blocked=False)

    def test_switch_off_reads_nothing_and_records_nothing(self):
        with self.assertRaises(SwitchOff):
            self.read()
        self.assertEqual(self.requests, [])
        self.assertFalse(ReplySource.objects.exists())

    def test_switch_on_records_a_complete_source_that_admission_then_makes_eligible(self):
        self.switch(True)
        read = self.read()
        row = ReplySource.objects.get(pk=read.source.source_id)
        self.assertTrue(row.complete)
        self.assertFalse(row.eligible)
        self.assertEqual(row.occurrence_ref, read.spec.occurrence_ref)
        self.assertEqual(len(self.requests), 4)
        self.consent(read.source.source_id, read.source.generation)
        admitted = admit_reply_source(user_id=self.user.pk, spec=read.spec, evidence=read.evidence,
                                      expected_generation=ReplySource.objects.get(pk=row.pk).generation)
        self.assertTrue(ReplySource.objects.get(pk=row.pk).eligible)
        # A second Reply on the unchanged thread keeps the admitted source as it is.
        again = self.read()
        self.assertEqual(again.source, admitted.source)
        self.assertTrue(ReplySource.objects.get(pk=row.pk).eligible)

    def test_a_changed_anchor_takes_eligibility_away(self):
        self.switch(True)
        read = self.read()
        self.consent(read.source.source_id, read.source.generation)
        admit_reply_source(user_id=self.user.pk, spec=read.spec, evidence=read.evidence,
                           expected_generation=ReplySource.objects.get(pk=read.source.source_id).generation)
        self.page = {"data": [message(1), ours(2), message(3, body="Edited after admission.")]}
        changed = self.read()
        self.assertEqual(changed.source.source_id, read.source.source_id)
        self.assertFalse(ReplySource.objects.get(pk=read.source.source_id).eligible)

    def test_an_answered_thread_is_not_owed(self):
        self.switch(True)
        self.page = {"data": [message(1), ours(2)]}
        with self.assertRaises(NotOwed):
            self.read()
        self.assertFalse(ReplySource.objects.exists())

    def test_an_actor_without_prepare_is_refused(self):
        self.switch(True)
        other = get_user_model().objects.create_user(email="reader@example.invalid", password=None)
        with self.assertRaises(SourceUnavailable):
            self.read(user_id=other.pk)
        self.assertEqual(self.requests, [])

    def test_switching_off_during_the_read_records_nothing(self):
        self.switch(True)
        original = self.transport()

        def factory():
            inner = original()
            switched = []

            class Off(httpx.AsyncBaseTransport):
                async def handle_async_request(this, request):
                    if request.url.path.endswith("/messages") and not switched:
                        switched.append(True)
                        from asgiref.sync import sync_to_async
                        await sync_to_async(self.switch)(False)
                    return await inner.handle_async_request(request)
            return Off()
        async def reserve():
            return True
        with self.assertRaises(SourceUnavailable):
            read_production_source(self.thread, user_id=self.user.pk, key=SecretStr("fixture-only-read-key"),
                                   transport_factory=factory, reserve_read=reserve)
        self.assertFalse(ReplySource.objects.exists())


class ProductionReviewHostTests(TransactionTestCase):
    """Review and confirmation re-read a production source under the production policy."""

    setUp_read = ProductionReadTests.setUp
    switch = ProductionReadTests.switch
    transport = ProductionReadTests.transport
    read = ProductionReadTests.read
    consent = ProductionReadTests.consent

    def setUp(self):
        import os
        import tempfile
        from pathlib import Path
        from cmdop_crm.communications.review_host import ReviewHostConfig, issue_assignment, register_production_source
        self.setUp_read()
        self.switch(True)
        self.production = self.admit()
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        key = base / "key"
        key.write_text("fixture-only-read-key")
        key.chmod(0o600)
        self.config = ReviewHostConfig(directory=base / "host", owner_uid=os.geteuid(), key_file=key)
        issue_assignment(self.config, tenant_id=self.tenant.pk, project_id=self.project.pk, mailbox_id=self.box.pk,
                         route_id=self.route.pk, grant_id=GRANT, region="us", mailbox_email=MAILBOX)
        register_production_source(self.config, self.production, source_id=self.production.source.source_id)
        self.requests = []

    def tearDown(self):
        self.temp.cleanup()
        super().tearDown()

    def admit(self):
        read = self.read()
        self.consent(read.source.source_id, read.source.generation)
        admit_reply_source(user_id=self.user.pk, spec=read.spec, evidence=read.evidence,
                           expected_generation=ReplySource.objects.get(pk=read.source.source_id).generation)
        return read

    def resolve(self):
        from cmdop_crm.communications.drafts import selected_review_authority
        from cmdop_crm.communications.review_host import NylasReviewHost
        initial = selected_review_authority(user_id=self.user.pk, tenant_id=self.tenant.pk,
                                            project_id=self.project.pk, source_id=self.production.source.source_id)
        return initial, NylasReviewHost(self.config, transport_factory=self.transport()).resolve(initial, uuid4())

    def test_review_rebuilds_the_target_from_the_latest_incoming_message(self):
        initial, binding = self.resolve()
        self.assertEqual(binding.target.to, (PEER,))
        self.assertEqual(binding.target.subject, "Re: Viewing times")
        self.assertEqual(binding.target.nylas.fingerprint(to=(PEER,), cc=(), bcc=(), subject="Re: Viewing times"),
                         initial.provider_target_sha256)
        self.assertEqual(binding.target.nylas.parent_id, "message-3")
        self.assertEqual(len(self.requests), 4)
        with binding.hold() as current:
            self.assertIs(current, True)

    def test_any_change_in_the_thread_makes_the_draft_stale(self):
        from cmdop_crm.communications.drafts import DraftUnavailable
        for page in ({"data": [message(1), ours(2), message(3), message(4)]},
                     {"data": [message(1), ours(2), message(3), ours(4)]},
                     {"data": [message(1), ours(2), message(3, folders=["TRASH"])]},
                     {"data": [message(1), ours(2), message(3, body="Edited after admission.")]},
                     {"data": [message(1), message(3)]},
                     {"data": []}):
            self.page = page
            with self.assertRaises(DraftUnavailable):
                self.resolve()

    def test_a_provider_outage_is_unavailable_not_a_conflict(self):
        from cmdop_crm.communications.review_host import ReviewHostUnavailable
        self.transport = lambda: (lambda: httpx.MockTransport(lambda request: response({}, 503)))
        with self.assertRaises(ReviewHostUnavailable):
            self.resolve()

    def test_a_source_registered_as_sandbox_is_not_read_as_production(self):
        from rest_framework.exceptions import PermissionDenied
        from cmdop_crm.communications.drafts import DraftUnavailable
        from cmdop_crm.communications.review_host import ReviewHostUnavailable, register_source
        spec = self.production.spec
        register_source(self.config, source_id=self.production.source.source_id, route_id=self.route.pk,
                        thread_id=spec.thread_id, parent_id=spec.parent_id, peer_email=spec.peer_email,
                        subject=spec.subject, occurrence_ref=spec.occurrence_ref)
        with self.assertRaises((DraftUnavailable, PermissionDenied, ReviewHostUnavailable)):
            self.resolve()
        with self.assertRaises(ValueError):
            register_source(self.config, source_id=uuid4(), route_id=self.route.pk, thread_id="t", parent_id="p",
                            peer_email=PEER, subject="s", occurrence_ref="o", policy="other")


class ReviewHostFileTests(SimpleTestCase):
    """Production settings mount the review routes only from a protected host file."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.key = self.base / "key"
        self.key.write_text("fixture-only-read-key")
        self.file = self.base / "host.json"

    def tearDown(self):
        self.temp.cleanup()

    def write(self, data, mode=0o600):
        import json
        self.file.write_text(json.dumps(data))
        self.file.chmod(mode)

    def load(self):
        from cmdop_crm.communications.review_host_config import review_host_from_file
        return review_host_from_file(self.file, key_file=self.key)

    def test_absent_file_or_key_mounts_nothing(self):
        self.assertIsNone(self.load())
        self.write({"directory": "/srv/host", "owner_uid": 1000})
        self.key.unlink()
        self.assertIsNone(self.load())

    def test_a_protected_file_gives_the_typed_setting(self):
        from pathlib import Path
        from cmdop_crm.communications.review_host_config import ReviewHostConfig
        self.write({"directory": "/srv/host", "owner_uid": 1000})
        config = self.load()
        self.assertIs(type(config), ReviewHostConfig)
        self.assertEqual((config.directory, config.owner_uid, config.key_file), (Path("/srv/host"), 1000, self.key))

    def test_an_open_or_malformed_file_refuses_to_start(self):
        for data, mode in (({"directory": "/srv/host", "owner_uid": 1000}, 0o640),
                           ({"directory": "relative", "owner_uid": 1000}, 0o600),
                           ({"directory": "/srv/host", "owner_uid": "1000"}, 0o600),
                           ({"directory": "/srv/host", "owner_uid": 1000, "key": "x"}, 0o600)):
            self.write(data, mode)
            with self.assertRaises(ValueError):
                self.load()
        link = self.base / "link.json"
        self.write({"directory": "/srv/host", "owner_uid": 1000})
        link.symlink_to(self.file)
        from cmdop_crm.communications.review_host_config import review_host_from_file
        with self.assertRaises(OSError):
            review_host_from_file(link, key_file=self.key)
