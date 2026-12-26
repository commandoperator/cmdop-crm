"""Replies owed in the desk's obligations read: only a sent reply clears one; doubt is incomplete."""
from datetime import timedelta
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.test import TestCase
from django.utils import timezone

if not apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts"):
    raise SkipTest("Replies owed require the registered inbox host.")

from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.communications.models import Draft, DraftRevision, ReplySource, ReviewTicket, SendIntent
from cmdop_crm.crm.apps.contacts.models import Contact, ContactProject
from cmdop_crm.crm.apps.inquiry_contacts.models import InquiryContact
from cmdop_crm.crm.apps.inquiry_contacts.workspace import list_reply_obligations
from cmdop_crm.crm.obligations import read_obligations
from .test_workspace import InboxFixture


class ReplyObligationTests(InboxFixture, TestCase):
    def source(self, **overrides):
        route = self.route
        values = {"id": uuid4(), "route": route, "mailbox_id": route.mailbox_id, "occurrence_ref": str(uuid4()),
                  "source_revision": "provider-private", "source_sha256": "a" * 64, "complete": True, "eligible": True,
                  "binding_generation": route.mailbox.binding_generation, "route_generation": route.generation}
        return ReplySource.objects.create(**{**values, **overrides})

    def intent(self, source, state):
        now = timezone.now()
        draft = Draft.objects.create(source=source)
        revision = DraftRevision.objects.create(draft=draft, number=1, operation_id=uuid4(), author=self.user,
                                                author_context_sha256="b" * 64, payload_sha256="c" * 64, payload={})
        ticket = ReviewTicket.objects.create(request_id=uuid4(), revision=revision, actor=self.user,
                                             actor_context_sha256="b" * 64, payload_sha256="c" * 64,
                                             issued_at=now, expires_at=now + timedelta(minutes=5))
        return SendIntent.objects.create(source=source, ticket=ticket, revision=revision, actor=self.user,
                                         actor_context_sha256="b" * 64, source_context_sha256="d" * 64,
                                         payload_sha256="c" * 64, send_generation=1, state=state, created_at=now,
                                         dispatch_before=now + timedelta(minutes=5),
                                         canceled_at=now if state == "canceled" else None)

    def read(self, **changes):
        return list_reply_obligations(user_id=self.user.pk, tenant_id=self.tenant.pk, project_id=self.project.pk,
                                      **changes)

    def test_only_a_sent_reply_clears_the_obligation(self):
        owed, queued, canceled, sent = (self.source() for _ in range(4))
        self.intent(queued, "queued")
        self.intent(canceled, "canceled")
        self.intent(sent, "sent")
        page = self.read()
        self.assertEqual(sorted(r.source_id for r in page.items), sorted([owed.pk, queued.pk, canceled.pk]))
        self.assertEqual((page.truncated, page.undecided), (False, False))

    def test_a_source_that_cannot_be_decided_makes_the_source_incomplete(self):
        owed = self.source()
        for doubt in ({"eligible": False}, {"complete": False, "eligible": False},
                      {"route_generation": self.route.generation + 1}):
            with self.subTest(doubt=doubt):
                ReplySource.objects.exclude(pk=owed.pk).delete()
                self.source(**doubt)
                page = self.read()
                self.assertEqual(([r.source_id for r in page.items], page.undecided), ([owed.pk], True))

    def link(self, source, name="Morgan Lee", **changes):
        contact = Contact.objects.create(tenant=self.tenant, name=name)
        binding = ContactProject.objects.create(tenant=self.tenant, project=self.project, contact=contact)
        values = dict(source=source, tenant=self.tenant, project=self.project, route=self.route,
                      mailbox_id=self.route.mailbox_id, contact_binding=binding, contact_id=contact.pk,
                      mailbox_incarnation=self.route.mailbox.incarnation, binding_generation=source.binding_generation,
                      route_generation=source.route_generation) | changes
        InquiryContact.objects.create(**values)
        return contact

    def test_a_current_link_names_the_contact_and_a_cap_truncates(self):
        linked, other, old = self.source(), self.source(), self.source()
        contact = self.link(linked)
        self.link(old, name="Blair Sutton", enabled=False)
        rows = {r.source_id: (r.contact_id, r.contact_name) for r in self.read().items}
        self.assertEqual(rows, {linked.pk: (contact.pk, "Morgan Lee"), other.pk: (None, None), old.pk: (None, None)})
        page = self.read(limit=2)
        self.assertEqual((len(page.items), page.truncated), (2, True))
        for limit in (0, 201, "1"):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                self.read(limit=limit)

    def test_mail_answers_beside_unread_sources_and_nothing_read_is_refused(self):
        self.source()
        result = read_obligations(actor_id=self.user.pk, tenant_id=self.tenant.pk, project_id=self.project.pk,
                                  today=timezone.localdate())
        coverage = {s.id: s.coverage for s in result.sources}
        self.assertEqual(coverage["mail"], "complete")
        self.assertEqual(coverage["tasks"], "unavailable")
        self.assertEqual([i.kind for i in result.items if i.source_id == "mail"], ["reply"])
        # With no mail grant and no sales grant nothing can be read: one refusal, never an empty desk.
        self.mail_read(False)
        with self.assertRaises(AccessUnavailable):
            read_obligations(actor_id=self.user.pk, tenant_id=self.tenant.pk, project_id=self.project.pk,
                             today=timezone.localdate())
