"""Read the scoped local evidence for one exact send intent; no provider or effect admission."""
from datetime import UTC
from uuid import UUID

from django.db import router, transaction
from django.db.models import F

from .models import DraftRevision, ProviderObservation, ReviewTicket, SendAttempt, SendIntent
from .receipts import ObservedProof, ReceiptUnavailable, _current
from .registry import ALIAS, MailUnavailable, _selected_source, registered_source_digest


def _timestamp(instant):
    return instant.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _observed(event, identity):
    """The stored proof binds the event, outcome and provider evidence to this exact attempt."""
    try:
        proof = ObservedProof(event.pk, identity, event.outcome, event.evidence_sha256, event.provider_ref)
    except ReceiptUnavailable:
        raise MailUnavailable() from None
    if proof.fingerprint != event.proof_sha256:
        raise MailUnavailable()
    return {"state": event.outcome, "observedAt": _timestamp(event.recorded_at)}


def _provider_facts(row, attempt, identity):
    events = ProviderObservation.objects.using(ALIAS).filter(attempt=attempt)
    first_conflict = events.filter(conflict=True).order_by("recorded_at", "pk").first()
    if (attempt.receipt_conflict != (first_conflict is not None)
            or (attempt.receipt_conflict and row.state not in (SendIntent.State.HELD, SendIntent.State.SENT))
            or (row.state == SendIntent.State.PENDING_PROVIDER and not attempt.accepted_at)
            or (row.state == SendIntent.State.HELD and not attempt.held_at)
            or (row.state == SendIntent.State.CLAIMED and (attempt.held_at or events.exists()))
            or not row.created_at <= attempt.claimed_at < row.dispatch_before):
        raise MailUnavailable()
    if first_conflict is not None:
        _observed(first_conflict, identity)
    accepted = events.filter(outcome=ProviderObservation.Outcome.ACCEPTED, conflict=False)
    transmitted = events.filter(outcome=ProviderObservation.Outcome.TRANSMITTED, conflict=False)
    if (bool(attempt.accepted_at) != accepted.exists()
            or bool(attempt.transmitted_at) != transmitted.exists()
            or bool(attempt.transmitted_at) != (row.state == SendIntent.State.SENT)):
        raise MailUnavailable()

    if events.filter(recorded_at__lt=attempt.claimed_at).exists():
        raise MailUnavailable()
    if attempt.io_authorized_at is not None:
        if not attempt.claimed_at <= attempt.io_authorized_at < row.dispatch_before:
            raise MailUnavailable()
        if events.exclude(outcome=ProviderObservation.Outcome.UNKNOWN).filter(
                recorded_at__lt=attempt.io_authorized_at).exists():
            raise MailUnavailable()
    elif events.exclude(outcome=ProviderObservation.Outcome.UNKNOWN).exists():
        raise MailUnavailable()

    original_accepted = None
    if attempt.accepted_at:
        if (accepted.filter(recorded_at__lt=attempt.accepted_at).exists()
                or accepted.exclude(provider_ref__in=(attempt.queue_ref, "")).exists()):
            raise MailUnavailable()
        # A provider may accept without a reference and supply its reference on a later observation.
        original = accepted.filter(recorded_at=attempt.accepted_at,
                                   provider_ref__in=(attempt.queue_ref, "")).first()
        if original is None:
            raise MailUnavailable()
        original_accepted = _observed(original, identity)
    if attempt.transmitted_at:
        if (transmitted.filter(recorded_at__lt=attempt.transmitted_at).exists()
                or transmitted.exclude(provider_ref=attempt.sent_ref).exists()):
            raise MailUnavailable()
        original = transmitted.filter(recorded_at=attempt.transmitted_at, provider_ref=attempt.sent_ref).first()
        if original is None:
            raise MailUnavailable()
        return _observed(original, identity)

    unknown = events.filter(outcome=ProviderObservation.Outcome.UNKNOWN).order_by("-recorded_at", "pk").first()
    if unknown is not None:
        unresolved = _observed(unknown, identity)
        # Both pieces of evidence participate in resolving an unknown. The
        # original acceptance supplies the public timestamp, but only a verified
        # subsequent acceptance can supersede the unknown. When times tie the
        # persisted state distinguishes the last committed transition.
        latest = accepted.order_by("-recorded_at", "pk").first()
        if latest is None or latest.recorded_at < unknown.recorded_at or (
                latest.recorded_at == unknown.recorded_at and row.state == SendIntent.State.HELD):
            if row.state != SendIntent.State.HELD:
                raise MailUnavailable()
            return unresolved
        _observed(latest, identity)
    if original_accepted is not None:
        if row.state == SendIntent.State.CLAIMED:
            raise MailUnavailable()
        return original_accepted
    return {"state": "unobserved"}


def _consent(source_id):
    """Why this message might be answered, as the opening kept it; empty for a source linked before that was kept."""
    from cmdop_crm.crm.apps.inquiry_contacts.models import InquiryContact

    return InquiryContact.objects.using(ALIAS).filter(source_id=source_id).values_list("consent", flat=True).first() or "none"


def read_selected_receipt(*, user_id, tenant_id: UUID, project_id: UUID, source_id: UUID, intent_id: UUID):
    if (type(intent_id) is not UUID
            or any(router.db_for_write(model) != ALIAS for model in (
                SendIntent, SendAttempt, DraftRevision, ReviewTicket, ProviderObservation))):
        raise MailUnavailable()
    with transaction.atomic(using=ALIAS):
        # All source, grant and ledger writers take this same tenant lock. The
        # source grant and the independent receipt grant must cover the very same route.
        _, actor, grants, sources = _selected_source(user_id, tenant_id, project_id, source_id)
        sources = sources.filter(route_id__in=grants.filter(receipt_read=True).values("route_id"))
        row = SendIntent.objects.using(ALIAS).filter(
            pk=intent_id, source_id__in=sources.values("pk"), revision__draft__source_id=source_id,
            revision__payload_sha256=F("payload_sha256"), ticket__revision_id=F("revision_id"),
            ticket__actor_id=F("actor_id"), ticket__payload_sha256=F("payload_sha256"),
            ticket__consumed_at=F("created_at"), ticket__issued_at__lte=F("created_at"),
            ticket__expires_at__gt=F("created_at")).values(
                "pk", "state", "created_at", "revision_id", "effect_generation", "ticket__effect_generation",
                "source_context_sha256", "source__provider_target_sha256").first()
        if row is None or row["effect_generation"] != row["ticket__effect_generation"]:
            raise MailUnavailable()
        attempt_id = SendAttempt.objects.using(ALIAS).filter(intent_id=intent_id).values_list("pk", flat=True).first()
        provider = {"state": "unobserved"}
        conflict = False
        if row["state"] in (SendIntent.State.QUEUED, SendIntent.State.CANCELED):
            # There is no separately pinned attempt identity yet. Require the registered
            # provider target from the original revision in the same current mailbox generation.
            target = row["source__provider_target_sha256"]
            context = registered_source_digest(sources)
            if (attempt_id is not None or not target or context != row["source_context_sha256"]
                    or not DraftRevision.objects.using(ALIAS).filter(
                        pk=row["revision_id"], payload__source_context_sha256=context,
                        payload__provider_target_sha256=target).exists()):
                raise MailUnavailable()
        else:
            if attempt_id is None:
                raise MailUnavailable()
            try:
                intent, attempt, scope = _current(actor.pk, intent_id, attempt_id)
            except ReceiptUnavailable:
                raise MailUnavailable() from None
            provider = _provider_facts(intent, attempt, scope.identity)
            conflict = attempt.receipt_conflict
        return {"sourceId": str(source_id), "intentId": str(intent_id), "state": row["state"],
                "recordedAt": _timestamp(row["created_at"]), "provider": provider, "conflict": conflict, "consent": _consent(source_id)}
