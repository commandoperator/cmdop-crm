from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from cmdop_crm.access.directory import set_directory_access
from cmdop_crm.access.models import Membership, Project, Tenant
from cmdop_crm.communications.delivery import AdapterBinding
from cmdop_crm.communications.models import Mailbox, MailGrant, MailRoute, ReplySource
from cmdop_crm.communications.nylas_source import SandboxSource, SourceEvidence
from cmdop_crm.communications.provider_targets import NylasTarget
from cmdop_crm.communications.registry import MailUnavailable, observe_source, resolve_authority, set_mail_grant
from cmdop_crm.crm.apps.contacts.channels import normalize
from cmdop_crm.crm.apps.contacts.models import Contact, ContactChannel, ContactProject, ContactRestriction
from cmdop_crm.crm.apps.inquiry_contacts.admission import AdmissionRefused, admit_reply_source, withdraw_reply_admission
from cmdop_crm.crm.apps.inquiry_contacts.services import bind_inquiry_contact

PEER = "Peer@Example.invalid"


class AdmissionFixture:
    def setUp(self):
        super().setUp()
        self.tenant = Tenant.objects.create(enabled=True)
        self.project = Project.objects.create(tenant=self.tenant, enabled=True)
        self.user = get_user_model().objects.create_user(email="operator@example.invalid", password=None)
        Membership.objects.create(tenant=self.tenant, user=self.user, enabled=True)
        access = set_directory_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk,
                                      read=True, create=False)
        self.box = Mailbox.objects.create(tenant=self.tenant, provider="nylas", physical_ref=str(uuid4()), enabled=True)
        self.route = MailRoute.objects.create(mailbox=self.box, project=self.project, enabled=True,
                                              sender_ref="crm-ref", sender_address="crm@example.invalid")
        grant = MailGrant.objects.create(route=self.route, access=access, read=True)
        self.grant_generation = set_mail_grant(
            tenant_id=self.tenant.pk, mailbox_id=self.box.pk, route_id=self.route.pk, access_id=access.pk,
            expected_generation=grant.generation, read=True, prepare=True, review=True)
        self.access = access
        self.spec = SandboxSource(
            binding=AdapterBinding(self.box.pk, self.box.incarnation, self.box.binding_generation, "nylas",
                                   self.box.physical_ref),
            tenant_id=self.tenant.pk, project_id=self.project.pk, route_id=self.route.pk, region="us",
            grant_id=str(uuid4()), mailbox_email="crm@example.invalid", peer_email=PEER, thread_id="thread-1",
            parent_id="message-1", subject="Viewing times", occurrence_ref="occurrence-1")
        self.evidence = self.read()
        version = observe_source(
            tenant_id=self.tenant.pk, mailbox_id=self.box.pk, route_id=self.route.pk,
            binding_generation=self.box.binding_generation, route_generation=self.route.generation,
            expected_generation=0, occurrence_ref=self.spec.occurrence_ref,
            source_revision=self.evidence.source_sha256, source_sha256=self.evidence.source_sha256,
            complete=True, eligible=False, provider_target_sha256=self.evidence.target_sha256)
        self.source_id, self.generation = version.source_id, version.generation
        self.contact = Contact.objects.create(tenant=self.tenant, name="Morgan Lee")
        binding = ContactProject.objects.create(tenant=self.tenant, project=self.project, contact=self.contact)
        bind_inquiry_contact(tenant_id=self.tenant.pk, project_id=self.project.pk, source_id=self.source_id,
                             expected_source_generation=self.generation, contact_binding_id=binding.pk,
                             expected_contact_id=self.contact.pk)
        value, lookup = normalize("email", "Peer@example.INVALID")
        self.channel = ContactChannel.objects.create(tenant=self.tenant, project=self.project, contact=self.contact,
                                                     kind="email", value=value, lookup=lookup, source="operator")
        self.restriction = ContactRestriction.objects.create(tenant=self.tenant, contact=self.contact, flag="contact",
                                                             source_blocked=False, blocked=False)

    def read(self, *, received=timedelta(days=1), observed=timedelta(0), subject="Re: Viewing times"):
        now = timezone.now()
        target = NylasTarget(str(self.box.pk), str(self.box.incarnation), self.box.binding_generation, "us",
                             self.spec.grant_id, "thread-1", "message-1", "<anchor@example.invalid>", "SENT")
        return SourceEvidence(target, "b" * 64, target.fingerprint(to=(PEER,), cc=(), bcc=(), subject=subject),
                              now - observed, now - received)

    def admit(self, **kwargs):
        args = dict(user_id=self.user.pk, spec=self.spec, evidence=self.evidence, expected_generation=self.generation)
        args.update(kwargs)
        return admit_reply_source(**args)

    def refused(self, **kwargs):
        with self.assertRaises(AdmissionRefused):
            self.admit(**kwargs)
        self.assertFalse(ReplySource.objects.get(pk=self.source_id).eligible)


class ReplyAdmissionTests(AdmissionFixture, TestCase):
    def test_admits_and_then_a_draft_may_be_prepared(self):
        with self.assertRaises(MailUnavailable):
            resolve_authority(user_id=self.user.pk, source_id=self.source_id, purpose="prepare")
        admission = self.admit()
        row = ReplySource.objects.get(pk=self.source_id)
        self.assertTrue(row.eligible)
        self.assertEqual(admission.source.generation, self.generation + 1)
        authority = resolve_authority(user_id=self.user.pk, source_id=self.source_id, purpose="prepare")
        self.assertEqual(authority.provider_target_sha256, self.evidence.target_sha256)

    def test_withdrawal_ends_admission(self):
        version = self.admit().source
        with self.assertRaises(AdmissionRefused):
            withdraw_reply_admission(user_id=self.user.pk, spec=self.spec, expected_generation=version.generation - 1)
        after = withdraw_reply_admission(user_id=self.user.pk, spec=self.spec, expected_generation=version.generation)
        row = ReplySource.objects.get(pk=self.source_id)
        self.assertFalse(row.eligible)
        self.assertTrue(row.complete)
        self.assertEqual(after.generation, version.generation + 1)
        with self.assertRaises(MailUnavailable):
            resolve_authority(user_id=self.user.pk, source_id=self.source_id, purpose="prepare")
        # Withdrawing twice is refused: nothing is admitted any more.
        with self.assertRaises(AdmissionRefused):
            withdraw_reply_admission(user_id=self.user.pk, spec=self.spec, expected_generation=after.generation)

    def test_consent_must_be_observed_and_not_blocked(self):
        for blocked, review in ((True, False), (None, False), (False, True)):
            with self.subTest(blocked=blocked, review=review):
                ContactRestriction.objects.filter(pk=self.restriction.pk).update(blocked=blocked, needs_review=review)
                self.refused()
        self.restriction.delete()
        self.refused()

    def test_recipient_must_be_an_enabled_email_of_the_linked_contact(self):
        ContactChannel.objects.filter(pk=self.channel.pk).update(enabled=False)
        self.refused()
        ContactChannel.objects.filter(pk=self.channel.pk).update(enabled=True, lookup="someone.else@example.invalid")
        self.refused()

    def test_source_must_be_linked_to_a_contact(self):
        from cmdop_crm.crm.apps.inquiry_contacts.models import InquiryContact
        InquiryContact.objects.filter(source_id=self.source_id).update(enabled=False)
        self.refused()

    def test_freshness_of_the_anchor_and_the_read(self):
        self.refused(evidence=self.read(received=timedelta(days=31)))
        self.refused(evidence=self.read(observed=timedelta(seconds=13)))

    def test_evidence_must_match_the_registered_source(self):
        self.refused(evidence=self.read(subject="Re: Something else"))
        self.refused(expected_generation=self.generation + 1)

    def test_actor_must_be_able_to_prepare_on_the_route(self):
        set_mail_grant(tenant_id=self.tenant.pk, mailbox_id=self.box.pk, route_id=self.route.pk,
                       access_id=self.access.pk, expected_generation=self.grant_generation,
                       read=True, prepare=False, review=True)
        self.refused()
        other = get_user_model().objects.create_user(email="other@example.invalid", password=None)
        self.refused(user_id=other.pk)
