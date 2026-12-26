"""Reply admission (G3): the only way a live Nylas source becomes eligible for a reply.

A Sandbox read records a source as ineligible. A trusted operator runs this command right after a fresh read, with the
read's own evidence. It admits the source only when the recipient, the person, consent and freshness are all proven
under the tenant, mailbox and route locks. The Sandbox inspector refuses to re-read an admitted source, so admission
ends only through `withdraw_reply_admission`; after that a fresh read records the source ineligible again.
"""
from dataclasses import dataclass
from datetime import timedelta

from django.db import router, transaction
from django.db.models import F
from django.utils import timezone

from cmdop_crm.access.models import Tenant
from cmdop_crm.communications.consent import CLEAR, address_state
from cmdop_crm.communications.models import MailGrant, ReplySource
from cmdop_crm.communications.nylas_source import READ_SECONDS, ProductionSource, SandboxSource, SourceEvidence, reply_subject
from cmdop_crm.communications.registry import ALIAS, MailUnavailable, SourceVersion, observe_source
from cmdop_crm.crm.apps.contacts.channels import normalize
from cmdop_crm.crm.apps.contacts.models import ContactChannel, ContactRestriction

from .models import InquiryContact

ADMISSION_DAYS = 30


class AdmissionRefused(MailUnavailable):
    """One neutral refusal: the caller learns nothing about which fact failed."""


@dataclass(frozen=True, slots=True)
class ReplyAdmission:
    source: SourceVersion
    admitted_at: object


def _refuse(condition):
    if not condition:
        raise AdmissionRefused()


def admit_reply_source(*, user_id, spec: SandboxSource | ProductionSource, evidence: SourceEvidence,
                       expected_generation: int) -> ReplyAdmission:
    """Admit one freshly read source for a reply, or refuse.

    - Recipient: the evidence fingerprint binds the anchor's From as the only recipient (the read already requires
      an empty or identical Reply-To and a single received message, so the thread holds no reply yet).
    - Person: the source is linked to a contact in the same project, and that contact holds an enabled email channel
      equal to the recipient.
    - Consent: a Sandbox source needs the contact's "do not contact" flag observed and not blocked, with no pending
      review. A production source answers a message the person themselves wrote: an unknown flag is enough for that one
      reply and the link says so (`they_wrote`). For it a block or a pending review on any
      record with the address refuses, also a retired one (`communications.consent`).
    - Freshness: the read itself is no older than its own time budget; a Sandbox anchor also arrived within 30 days
      (the production policy sets no age limit: its read already requires the anchor to be the thread's latest
      message, still in the Inbox).
    - Production sources (`production_source.read_production_source`) use the production subject rule ("Re: " once).
    - Actor: the caller may read and prepare mail on the source's route.
    """
    _refuse(router.db_for_write(ReplySource) == ALIAS)
    _refuse(type(spec) in (SandboxSource, ProductionSource) and type(evidence) is SourceEvidence and user_id is not None
            and type(expected_generation) is int and expected_generation >= 1)
    now = timezone.now()
    _refuse(evidence.observed_at <= now < evidence.observed_at + timedelta(seconds=READ_SECONDS))
    _refuse(evidence.received_at <= evidence.observed_at)
    if type(spec) is SandboxSource:
        _refuse(now - timedelta(days=ADMISSION_DAYS) <= evidence.received_at)
    subject = "Re: " + spec.subject if type(spec) is SandboxSource else reply_subject(spec.subject)
    try:
        _, lookup = normalize(ContactChannel.Kind.EMAIL, spec.peer_email)
    except ValueError:
        raise AdmissionRefused() from None
    with transaction.atomic(using=ALIAS):
        _refuse(Tenant.objects.using(ALIAS).select_for_update().filter(pk=spec.tenant_id, enabled=True).exists())
        source = ReplySource.objects.using(ALIAS).select_for_update().filter(
            mailbox_id=spec.binding.mailbox_id, route_id=spec.route_id, occurrence_ref=spec.occurrence_ref,
            generation=expected_generation, complete=True,
            source_sha256=evidence.source_sha256, provider_target_sha256=evidence.target_sha256,
            mailbox__tenant_id=spec.tenant_id, mailbox__enabled=True, mailbox__provider="nylas",
            mailbox__incarnation=spec.binding.incarnation, mailbox__binding_generation=spec.binding.generation,
            binding_generation=F("mailbox__binding_generation"), route_generation=F("route__generation"),
            route__project_id=spec.project_id, route__project__tenant_id=spec.tenant_id,
            route__project__enabled=True, route__enabled=True,
        ).values("pk", "route_generation").first()
        _refuse(source is not None)
        _refuse(evidence.target.matches(spec.binding.mailbox_id, spec.binding.incarnation, spec.binding.generation)
                and evidence.target.fingerprint(to=(spec.peer_email,), cc=(), bcc=(), subject=subject)
                == evidence.target_sha256)
        _refuse(MailGrant.objects.using(ALIAS).filter(
            route_id=spec.route_id, read=True, prepare=True, access__project_id=spec.project_id,
            access__membership__user_id=user_id, access__membership__enabled=True,
            access__membership__tenant_id=spec.tenant_id).exists())
        link = InquiryContact.objects.using(ALIAS).filter(
            source_id=source["pk"], enabled=True, tenant_id=spec.tenant_id, project_id=spec.project_id,
            route_id=spec.route_id, mailbox_id=spec.binding.mailbox_id, mailbox_incarnation=spec.binding.incarnation,
            binding_generation=spec.binding.generation, route_generation=source["route_generation"],
            contact_binding__enabled=True,
        ).values("contact_id").first()
        _refuse(link is not None)
        _refuse(ContactChannel.objects.using(ALIAS).filter(
            tenant_id=spec.tenant_id, project_id=spec.project_id, contact_id=link["contact_id"],
            kind=ContactChannel.Kind.EMAIL, enabled=True, lookup=lookup).exists())
        observed = ContactRestriction.objects.using(ALIAS).filter(
            tenant_id=spec.tenant_id, contact_id=link["contact_id"], flag=ContactRestriction.Flag.CONTACT,
            blocked=False, needs_review=False).exists()
        _refuse(observed or type(spec) is ProductionSource)
        if type(spec) is ProductionSource:
            _refuse(address_state(tenant_id=spec.tenant_id, address=spec.peer_email) == CLEAR)
        try:
            version = observe_source(
                tenant_id=spec.tenant_id, mailbox_id=spec.binding.mailbox_id, route_id=spec.route_id,
                binding_generation=spec.binding.generation, route_generation=source["route_generation"],
                expected_generation=expected_generation, occurrence_ref=spec.occurrence_ref,
                source_revision=evidence.source_sha256, source_sha256=evidence.source_sha256,
                complete=True, eligible=True, provider_target_sha256=evidence.target_sha256)
        except MailUnavailable:
            raise AdmissionRefused() from None
        InquiryContact.objects.using(ALIAS).filter(source_id=source["pk"]).update(consent="observed" if observed else "they_wrote")
        return ReplyAdmission(version, now)


def withdraw_reply_admission(*, user_id, spec: SandboxSource | ProductionSource, expected_generation: int) -> SourceVersion:
    """End one admission. The source keeps its recorded facts and becomes ineligible; drafts can no longer be prepared,
    reviewed or confirmed on it until a fresh read and a new admission."""
    _refuse(router.db_for_write(ReplySource) == ALIAS)
    _refuse(type(spec) in (SandboxSource, ProductionSource) and user_id is not None
            and type(expected_generation) is int and expected_generation >= 1)
    with transaction.atomic(using=ALIAS):
        _refuse(Tenant.objects.using(ALIAS).select_for_update().filter(pk=spec.tenant_id, enabled=True).exists())
        source = ReplySource.objects.using(ALIAS).select_for_update().filter(
            mailbox_id=spec.binding.mailbox_id, route_id=spec.route_id, occurrence_ref=spec.occurrence_ref,
            generation=expected_generation, eligible=True, mailbox__tenant_id=spec.tenant_id,
            route__project_id=spec.project_id,
        ).values("source_revision", "source_sha256", "provider_target_sha256", "binding_generation",
                 "route_generation").first()
        _refuse(source is not None)
        _refuse(MailGrant.objects.using(ALIAS).filter(
            route_id=spec.route_id, read=True, prepare=True, access__project_id=spec.project_id,
            access__membership__user_id=user_id, access__membership__enabled=True,
            access__membership__tenant_id=spec.tenant_id).exists())
        try:
            return observe_source(
                tenant_id=spec.tenant_id, mailbox_id=spec.binding.mailbox_id, route_id=spec.route_id,
                binding_generation=source["binding_generation"], route_generation=source["route_generation"],
                expected_generation=expected_generation, occurrence_ref=spec.occurrence_ref,
                source_revision=source["source_revision"], source_sha256=source["source_sha256"],
                complete=True, eligible=False, provider_target_sha256=source["provider_target_sha256"])
        except MailUnavailable:
            raise AdmissionRefused() from None
