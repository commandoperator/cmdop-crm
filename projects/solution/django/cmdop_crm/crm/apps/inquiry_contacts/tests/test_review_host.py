from contextlib import contextmanager
from datetime import timedelta
import os
from pathlib import Path
import tempfile
from uuid import uuid4

import httpx
import json
from django.db import transaction
from django.test import TransactionTestCase, override_settings
from django.urls import clear_url_caches, include, path
from rest_framework_simplejwt.tokens import AccessToken
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from cmdop_crm.communications.drafts import (
    DraftUnavailable, ReplyTarget, present_selected_review, save_manual_draft, selected_review_authority,
)
from cmdop_crm.communications.nylas_source import SourceEvidence, _folders, _source
from cmdop_crm.communications.models import SendIntent
from cmdop_crm.communications.registry import ALIAS, resolve_authority
from cmdop_crm.communications.worker_assignment import SelectedWorkerBinding, WorkerSelection
from cmdop_crm.communications.review_host import (
    NylasReviewHost, ReviewHostConfig, ReviewHostUnavailable, issue_assignment, mounted_review_urlpatterns,
    register_source, review_urlpatterns, withdraw_assignment,
)

from .test_admission import PEER, AdmissionFixture



class _Stream(httpx.AsyncByteStream):
    def __init__(self, raw):
        self.raw = raw

    async def __aiter__(self):
        yield self.raw


def response(data, status=200):
    # The product transport reads raw chunks, as from a real socket.
    return httpx.Response(status, headers={"content-type": "application/json"},
                          stream=_Stream(json.dumps(data).encode("utf-8")))


def folders(grant_id):
    return {"data": [{"id": label, "grant_id": grant_id, "object": "folder", "attributes": [attr],
                      "system_folder": True}
                     for label, attr in (("INBOX", "\\Inbox"), ("SENT", "\\Sent"), ("DRAFT", "\\Drafts"),
                                         ("SPAM", "\\Junk"), ("TRASH", "\\Trash"))]}

BODY = "Synthetic inquiry body, not customer data."
urlpatterns = []


class ReviewHostFixture(AdmissionFixture):
    """An admitted source, a route assignment for `self.worker` and a synthetic Nylas read transport."""

    def setUp(self):
        self.now = int(timezone.now().timestamp())
        self.worker = uuid4()
        super().setUp()
        self.admit()
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        key = base / "key"
        key.write_text("fixture-only-read-key")
        key.chmod(0o600)
        self.config = ReviewHostConfig(directory=base / "host", owner_uid=os.geteuid(), key_file=key)
        self.assignment = issue_assignment(
            self.config, tenant_id=self.tenant.pk, project_id=self.project.pk, mailbox_id=self.box.pk,
            route_id=self.route.pk, grant_id=self.spec.grant_id, region="us", mailbox_email="crm@example.invalid",
            workers=(self.worker,))
        register_source(self.config, source_id=self.source_id, route_id=self.route.pk, thread_id="thread-1",
                        parent_id="message-1", peer_email=PEER, subject="Viewing times",
                        occurrence_ref=self.spec.occurrence_ref)
        self.requests = []
        self.page = self.message_page()

    def tearDown(self):
        self.temp.cleanup()
        super().tearDown()

    def anchor(self, **changes):
        return {"id": "message-1", "thread_id": "thread-1", "grant_id": self.spec.grant_id, "object": "message",
                "subject": "Viewing times", "body": BODY, "date": self.now - 3600, "folders": ["INBOX"],
                "attachments": [], "cc": [], "bcc": [], "from": [{"email": PEER}],
                "to": [{"email": "crm@example.invalid"}], "reply_to": [],
                "headers": [{"name": "Message-ID", "value": "<anchor@example.invalid>"}], **changes}

    def message_page(self, *rows):
        return {"data": [self.anchor(), *rows]}

    def read(self, *, received=timedelta(hours=1), observed=timedelta(0), subject="Re: Viewing times"):
        # Evidence as the product read computes it from the same synthetic page.
        evidence = _source({"data": [self.anchor()]}, self.spec, _folders(folders(self.spec.grant_id), self.spec), timezone.now(),
                           max_age=None)
        return SourceEvidence(evidence.target, evidence.source_sha256, evidence.target_sha256,
                              timezone.now() - observed, evidence.received_at)

    def transport(self, *, status=200):
        base = "/v3/grants/" + self.spec.grant_id

        async def handler(request):
            assert request.method == "GET" and request.headers["Authorization"] == "Bearer fixture-only-read-key"
            self.requests.append(request.url.path)
            if status != 200:
                return response({}, status)
            if request.url.path == base:
                data = {"data": {"id": self.spec.grant_id, "provider": "google", "grant_status": "valid",
                                 "blocked": False, "email": "crm@example.invalid", "updated_at": self.now - 100}}
            elif request.url.path == base + "/folders":
                data = folders(self.spec.grant_id)
            else:
                data = self.page
            return response(data)
        return lambda: httpx.MockTransport(handler)

    def host(self, **kwargs):
        return NylasReviewHost(self.config, transport_factory=self.transport(**kwargs))

    def initial(self):
        return selected_review_authority(user_id=self.user.pk, tenant_id=self.tenant.pk,
                                         project_id=self.project.pk, source_id=self.source_id)

    def draft(self):
        prepare = resolve_authority(user_id=self.user.pk, source_id=self.source_id, purpose="prepare")
        binding = self.host().resolve(self.initial(), uuid4())
        return save_manual_draft(user_id=self.user.pk, initial=prepare, target=binding.target, expected_number=0,
                                 operation_id=uuid4(), body="Thank you, Tuesday at ten works.")

    def scope(self, worker=None):
        return WorkerSelection("claim", uuid4(), uuid4(), str(self.user.pk), self.tenant.pk, self.project.pk,
                               self.source_id, uuid4(), worker or self.worker, None)



class ReviewHostTests(ReviewHostFixture, TransactionTestCase):
    """The host re-reads the live thread on a synthetic Nylas transport, with the real registry and drafts."""

    def test_resolve_rebuilds_the_target_from_the_live_anchor(self):
        initial = self.initial()
        binding = self.host().resolve(initial, uuid4())
        self.assertEqual(binding.assignment_id, self.assignment)
        self.assertEqual(binding.target.to, (PEER,))
        self.assertEqual(binding.target.subject, "Re: Viewing times")
        self.assertEqual(binding.target.nylas.fingerprint(to=(PEER,), cc=(), bcc=(), subject="Re: Viewing times"),
                         initial.provider_target_sha256)
        self.assertEqual(len(self.requests), 4)
        with binding.hold() as current:
            self.assertIs(current, True)

    def test_a_review_is_presented_under_the_held_assignment(self):
        prepare = resolve_authority(user_id=self.user.pk, source_id=self.source_id, purpose="prepare")
        binding = self.host().resolve(self.initial(), uuid4())
        receipt = save_manual_draft(user_id=self.user.pk, initial=prepare, target=binding.target, expected_number=0,
                                    operation_id=uuid4(), body="Thank you, Tuesday at ten works.")
        initial = self.initial()
        binding = self.host().resolve(initial, receipt.revision_id)
        with binding.hold() as current, transaction.atomic(using=ALIAS, durable=True):
            self.assertIs(current, True)
            review = present_selected_review(
                user_id=self.user.pk, tenant_id=self.tenant.pk, project_id=self.project.pk,
                source_id=self.source_id, initial=initial, target=binding.target, revision_id=receipt.revision_id,
                request_id=uuid4(), assignment_id=binding.assignment_id)
        self.assertEqual(review.target.to, (PEER,))
        self.assertGreater(review.expires_at, timezone.now())

    def test_a_changed_anchor_or_an_answered_thread_is_a_conflict(self):
        self.page = {"data": [self.anchor(body="Edited body.")]}
        with self.assertRaises(DraftUnavailable):
            self.host().resolve(self.initial(), uuid4())
        reply = {"id": "message-2", "thread_id": "thread-1", "grant_id": self.spec.grant_id, "object": "message",
                 "subject": "Re: Viewing times", "body": "Already answered.", "date": self.now - 60,
                 "folders": ["SENT"], "attachments": [], "cc": [], "bcc": [],
                 "from": [{"email": "crm@example.invalid"}], "to": [{"email": PEER}], "reply_to": [],
                 "headers": [{"name": "Message-ID", "value": "<reply@example.invalid>"},
                             {"name": "In-Reply-To", "value": "<anchor@example.invalid>"}]}
        self.page = self.message_page(reply)
        with self.assertRaises(DraftUnavailable):
            self.host().resolve(self.initial(), uuid4())

    def test_an_archived_or_deleted_anchor_is_a_conflict_not_an_outage(self):
        self.page = {"data": [self.anchor(folders=[])]}
        with self.assertRaises(DraftUnavailable):
            self.host().resolve(self.initial(), uuid4())
        self.page = {"data": []}
        with self.assertRaises(DraftUnavailable):
            self.host().resolve(self.initial(), uuid4())

    def test_a_reissue_during_the_read_is_lost_assignment(self):
        config = self.config
        tenant, project, box, route, grant = self.tenant, self.project, self.box, self.route, self.spec.grant_id
        transport = self.transport()

        def factory():
            issue_assignment(config, tenant_id=tenant.pk, project_id=project.pk, mailbox_id=box.pk,
                             route_id=route.pk, grant_id=grant, region="us", mailbox_email="crm@example.invalid")
            return transport()
        with self.assertRaises(PermissionDenied):
            NylasReviewHost(self.config, transport_factory=factory).resolve(self.initial(), uuid4())

    def test_a_provider_outage_is_not_lost_access(self):
        with self.assertRaises(ReviewHostUnavailable):
            self.host(status=500).resolve(self.initial(), uuid4())

    def test_withdrawal_and_reissue_end_earlier_assignments(self):
        binding = self.host().resolve(self.initial(), uuid4())
        issue_assignment(self.config, tenant_id=self.tenant.pk, project_id=self.project.pk, mailbox_id=self.box.pk,
                         route_id=self.route.pk, grant_id=self.spec.grant_id, region="us",
                         mailbox_email="crm@example.invalid")
        with binding.hold() as current:
            self.assertIs(current, False)
        withdraw_assignment(self.config, route_id=self.route.pk)
        before = len(self.requests)
        with self.assertRaises(PermissionDenied):
            self.host().resolve(self.initial(), uuid4())
        self.assertEqual(len(self.requests), before)

    def test_coordinates_come_only_from_private_host_records(self):
        (self.config.directory / "sources" / f"{self.source_id}.json").chmod(0o644)
        with self.assertRaises(PermissionDenied):
            self.host().resolve(self.initial(), uuid4())
        (self.config.directory / "sources" / f"{self.source_id}.json").unlink()
        with self.assertRaises(PermissionDenied):
            self.host().resolve(self.initial(), uuid4())
        self.assertEqual(self.requests, [])

    def test_routes_mount_only_from_the_typed_setting(self):
        from django.test import override_settings
        from django.urls import NoReverseMatch, reverse
        with self.assertRaises(NoReverseMatch):
            reverse("crm-selected-review", kwargs={"tenant_id": uuid4(), "project_id": uuid4(), "source_id": uuid4()})
        self.assertEqual(mounted_review_urlpatterns(), [])
        with override_settings(CRM_MAIL_REVIEW_HOST={"directory": "/tmp"}):
            self.assertEqual(mounted_review_urlpatterns(), [])
        with override_settings(CRM_MAIL_REVIEW_HOST=self.config):
            names = [route.name for route in mounted_review_urlpatterns()]
        self.assertEqual(names, ["crm-selected-draft-save", "crm-selected-review", "crm-selected-confirm",
                                 "crm-selected-receipt"])
        view = review_urlpatterns(self.config)[1].callback
        self.assertIs(type(view.view_initkwargs["host"]), NylasReviewHost)

    def test_worker_host_uses_the_same_assignment_and_an_authorized_worker(self):
        from cmdop_crm.communications.registry import configure_send, set_mail_grant
        self.route.refresh_from_db()
        configure_send(tenant_id=self.tenant.pk, mailbox_id=self.box.pk, route_id=self.route.pk,
                       expected_generation=self.route.send_generation, enabled=True)
        set_mail_grant(tenant_id=self.tenant.pk, mailbox_id=self.box.pk, route_id=self.route.pk,
                       access_id=self.access.pk, expected_generation=self.grant_generation,
                       read=True, prepare=True, review=True, send=True)
        binding = self.host().resolve_worker(self.scope())
        self.assertIs(type(binding), SelectedWorkerBinding)
        self.assertEqual(binding.assignment_id, self.assignment)
        self.assertEqual(binding.target.to, (PEER,))
        with binding.hold() as current:
            self.assertIs(current, True)
        self.assertIsNone(self.host().resolve_worker(self.scope(uuid4())))
        issue_assignment(self.config, tenant_id=self.tenant.pk, project_id=self.project.pk, mailbox_id=self.box.pk,
                         route_id=self.route.pk, grant_id=self.spec.grant_id, region="us",
                         mailbox_email="crm@example.invalid", workers=(self.worker,))
        with binding.hold() as current:
            self.assertIs(current, False)

    def test_review_and_confirmation_over_http_with_the_real_host(self):
        global urlpatterns
        self.addCleanup(clear_url_caches)
        receipt = self.draft()
        token = str(AccessToken.for_user(self.user))
        base = f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/inquiries/{self.source_id}/"
        transport = self.transport()

        def post(url, body):
            return self.client.post(base + url, data=body, content_type="application/json", HTTP_HOST="localhost",
                                    HTTP_AUTHORIZATION=f"Bearer {token}")
        with override_settings(ROOT_URLCONF=__name__), patch_transport(transport):
            urlpatterns = [path("apix/crm/", include(review_urlpatterns(self.config)))]
            clear_url_caches()
            review = post("review/", {"revisionId": str(receipt.revision_id), "requestId": str(uuid4())})
            self.assertEqual(review.status_code, 200, review.content)
            self.assertEqual(review.json()["draft"]["to"], [PEER])
            confirm = post("confirm/", {"revisionId": str(receipt.revision_id), "ticketId": review.json()["ticketId"]})
            # Effect admission is closed in tests: no intent is recorded.
            self.assertNotEqual(confirm.status_code, 200, confirm.content)
            self.assertEqual(SendIntent.objects.filter(source_id=self.source_id).count(), 0)
            withdraw_assignment(self.config, route_id=self.route.pk)
            refused = post("review/", {"revisionId": str(receipt.revision_id), "requestId": str(uuid4())})
            self.assertEqual(refused.status_code, 403, refused.content)

    def test_typed_reply_is_saved_over_http_and_is_what_review_presents(self):
        global urlpatterns
        self.addCleanup(clear_url_caches)
        token = str(AccessToken.for_user(self.user))
        base = f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/inquiries/{self.source_id}/"
        typed = "Thank you, Tuesday at ten works.\n\n- parking at the back\n- call when outside"

        def post(url, body, raw=None):
            return self.client.post(base + url, data=raw if raw is not None else body,
                                    content_type="application/json", HTTP_HOST="localhost",
                                    HTTP_AUTHORIZATION=f"Bearer {token}")

        def save(number, operation, body=typed):
            return post("draft/revisions/", {"operationId": str(operation), "expectedNumber": number, "body": body})
        with override_settings(ROOT_URLCONF=__name__), patch_transport(self.transport()):
            urlpatterns = [path("apix/crm/", include(review_urlpatterns(self.config)))]
            clear_url_caches()
            operation = uuid4()
            first = save(0, operation)
            self.assertEqual(first.status_code, 200, first.content)
            self.assertEqual(first["Cache-Control"], "private, no-store")
            saved = first.json()
            self.assertEqual(saved["sourceId"], str(self.source_id))
            self.assertEqual(saved["draft"]["number"], 1)
            # A retried request (same operation, same text) returns the same revision; a stale base is a conflict.
            self.assertEqual(save(0, operation).json(), saved)
            self.assertEqual(save(0, uuid4()).status_code, 409)
            self.assertEqual(save(0, operation, "Other text.").status_code, 409)
            second = save(1, uuid4(), typed + "\nSee you then.")
            self.assertEqual(second.status_code, 200, second.content)
            self.assertEqual(second.json()["draft"]["number"], 2)
            review = post("review/", {"revisionId": second.json()["draft"]["revisionId"], "requestId": str(uuid4())})
            self.assertEqual(review.status_code, 200, review.content)
            self.assertEqual(review.json()["draft"]["body"], typed + "\nSee you then.")
            self.assertEqual(review.json()["draft"]["to"], [PEER])
            operation = str(uuid4())
            for body in ({"operationId": operation, "expectedNumber": 2},
                         {"operationId": operation, "expectedNumber": 2, "body": "x", "to": [PEER]},
                         {"operationId": operation, "expectedNumber": "2", "body": "x"},
                         {"operationId": operation, "expectedNumber": True, "body": "x"},
                         {"operationId": operation.upper(), "expectedNumber": 2, "body": "x"},
                         {"operationId": operation, "expectedNumber": -1, "body": "x"},
                         {"operationId": operation, "expectedNumber": 2, "body": " \n "},
                         {"operationId": operation, "expectedNumber": 2, "body": "bell\u0007"},
                         {"operationId": operation, "expectedNumber": 2, "body": "x" * 4001}):
                self.assertEqual(post("draft/revisions/", body).status_code, 400, body)
            duplicate = '{"operationId":"%s","expectedNumber":2,"body":"a","body":"b"}' % operation
            self.assertEqual(post("draft/revisions/", None, raw=duplicate).status_code, 400)
            self.assertEqual(post("draft/revisions/", None, raw="x" * (1024 + 12 * 4000 + 1)).status_code, 400)
            withdraw_assignment(self.config, route_id=self.route.pk)
            self.assertEqual(save(2, uuid4()).status_code, 403)
        from cmdop_crm.communications.models import DraftRevision
        self.assertEqual(DraftRevision.objects.filter(draft__source_id=self.source_id).count(), 2)


@contextmanager
def patch_transport(factory):
    from unittest.mock import patch
    original = NylasReviewHost.__init__

    def init(self, config, *, transport_factory=None):
        original(self, config, transport_factory=factory)
    with patch.object(NylasReviewHost, "__init__", init):
        yield
