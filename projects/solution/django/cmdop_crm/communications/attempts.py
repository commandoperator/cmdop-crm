"""Durable one-attempt admission and a one-use private pre-I/O gate.

Trusted internal worker and process manager calls only. Worker IDs and target
observations must come from a qualified host, not a browser or model.
No provider call, dispatch job, or reconciliation is registered here.
A local gate cannot revoke a later external I/O already authorized;
the adapter must minimize that gap and never retry an uncertain effect.
"""
from dataclasses import dataclass, field, replace
from datetime import datetime
from uuid import UUID, uuid4

from django.db import connections, router, transaction
from django.utils import timezone

from .drafts import DraftUnavailable, ReplyTarget, _authority, _current_revision, _selected_review_context
from .intents import IntentUnavailable
from .models import Draft, DraftRevision, Mailbox, ReplySource, ReviewTicket, SendAttempt, SendIntent
from .registry import ALIAS, MailUnavailable, _route, resolve_authority
from .worker_assignment import AssignmentLost, worker_assignment
from .provider_targets import NylasPlan, TargetUnavailable, plan_for, stored_plan
from .effect_admission import EffectUnavailable, dispatch_lease, require_intent_generation


@dataclass(frozen=True, slots=True)
class ClaimReceipt:
    intent_id: UUID
    attempt_id: UUID
    state: str


@dataclass(frozen=True, slots=True)
class PrivateEnvelope:
    """One exact authorized local envelope, not an external-effect receipt."""
    intent_id: UUID
    attempt_id: UUID
    mailbox_id: UUID = field(repr=False)
    incarnation: UUID = field(repr=False)
    binding_generation: int
    provider: str
    physical_ref: str = field(repr=False)
    sender: str = field(repr=False)
    sender_ref: str = field(repr=False)
    to: tuple[str, ...] = field(repr=False)
    cc: tuple[str, ...] = field(repr=False)
    bcc: tuple[str, ...] = field(repr=False)
    subject: str = field(repr=False)
    body: str = field(repr=False)
    payload_sha256: str = field(repr=False)
    dispatch_before: datetime = field(repr=False)
    provider_plan: NylasPlan | None = field(default=None, repr=False)


def _primary():
    # Never return a claim or an envelope before the owning commit.
    if (connections[ALIAS].vendor != "postgresql" or connections[ALIAS].in_atomic_block
            or not connections[ALIAS].get_autocommit()
            or any(router.db_for_write(m) != ALIAS for m in (
                SendAttempt, SendIntent, Draft, DraftRevision, ReviewTicket, ReplySource, Mailbox))):
        raise IntentUnavailable()


def _ids(*values):
    if any(type(value) is not UUID for value in values):
        raise IntentUnavailable()


def _lock(intent_id):
    """All transitions, including recovery, take the existing owner locks.

    An unlocked selector finds the tenant/mailbox/route; exact relationships
    are checked again under that lock. No current user permission implied.
    """
    hint = SendIntent.objects.using(ALIAS).filter(pk=intent_id).values_list(
        "source__mailbox__tenant_id", "source__mailbox_id", "source__route_id",
        "source_id").first()
    if hint is None:
        raise IntentUnavailable()
    try:
        _, box, route = _route(*hint[:3])
    except MailUnavailable:
        raise IntentUnavailable() from None
    source = ReplySource.objects.using(ALIAS).select_for_update().filter(
        pk=hint[3], mailbox=box, route=route).first()
    row = SendIntent.objects.using(ALIAS).select_for_update().filter(
        pk=intent_id, source=source).first() if source is not None else None
    if row is None:
        raise IntentUnavailable()
    return box, row


def _worker_path(row, binding):
    """Select the owner before any cancellation, hold, claim or private payload release."""
    if binding is not None:
        scope = binding.scope
        if (row.pk, row.ticket_id, str(row.actor_id), row.source_id, row.revision_id,
                row.source.mailbox.tenant_id, row.source.route.project_id) != (
                scope.intent_id, scope.ticket_id, scope.actor_id, scope.source_id, scope.revision_id,
                scope.tenant_id, scope.project_id):
            raise IntentUnavailable()
    if row.selected_assignment_id is not None:
        if binding is None:
            raise IntentUnavailable()
        if row.selected_assignment_id != binding.assignment_id:
            raise AssignmentLost()
        return

    # Before migration 0009 the selected ticket stored only a domain-separated
    # hash. Prove its mode while the original local actor context is still current.
    try:
        reviewer = resolve_authority(user_id=row.actor_id, source_id=row.source_id, purpose="review")
    except MailUnavailable:
        if binding is not None:
            raise IntentUnavailable() from None
        return
    digest = ReviewTicket.objects.using(ALIAS).filter(pk=row.ticket_id).values_list(
        "actor_context_sha256", flat=True).first()
    if binding is not None:
        if digest != _selected_review_context(reviewer, binding.assignment_id):
            raise IntentUnavailable()
        # This historical row did not store the UUID. Carry its proven value
        # in memory. Only a successful durable claim will persist the pin.
        row.selected_assignment_id = binding.assignment_id
    elif (replace(reviewer, purpose="send").context_sha256 == row.actor_context_sha256
          and digest != reviewer.context_sha256):
        # A generic worker cannot cancel a healthy historical selected intent.
        raise IntentUnavailable()


def _verify(row, target):
    """Current exact original human send/review and author authority.

    Called only inside the already-held local source/intent transaction.
    The adapter is responsible for the real current target observation.
    """
    if type(target) is not ReplyTarget or target.source_id != row.source_id:
        raise DraftUnavailable()
    sender = _authority(row.actor_id, target, "send")
    reviewer = _authority(row.actor_id, target, "review")
    if (sender.context_sha256 != row.actor_context_sha256
            or sender.source_context_sha256 != row.source_context_sha256
            or sender.send_generation != row.send_generation):
        raise DraftUnavailable()
    revision = _current_revision(reviewer, target, row.revision_id)
    ticket = ReviewTicket.objects.using(ALIAS).select_for_update().filter(
        pk=row.ticket_id, actor_id=row.actor_id, revision=revision).first()
    context = (reviewer.context_sha256 if row.selected_assignment_id is None
               else _selected_review_context(reviewer, row.selected_assignment_id))
    if (ticket is None or ticket.consumed_at != row.created_at
            or not ticket.issued_at <= row.created_at < ticket.expires_at
            or ticket.actor_context_sha256 != context or ticket.effect_generation != row.effect_generation
            or ticket.payload_sha256 != row.payload_sha256
            or revision.payload_sha256 != row.payload_sha256):
        raise DraftUnavailable()
    return sender, revision


def _cancel_before_claim(row, now):
    # This is safe only because no durable attempt exists. Cancellation
    # frees the obligation for a new explicit human confirmation.
    try:
        require_intent_generation(row.effect_generation)
    except EffectUnavailable:
        raise IntentUnavailable() from None
    row.state = SendIntent.State.CANCELED
    row.canceled_at = max(now, row.created_at)
    row.save(using=ALIAS, update_fields=("state", "canceled_at"))


def _hold(row, attempt, reason, now):
    row.state = SendIntent.State.HELD
    attempt.held_at = max(now, attempt.claimed_at, attempt.io_authorized_at or attempt.claimed_at)
    attempt.hold_reason = reason
    attempt.save(using=ALIAS, update_fields=("held_at", "hold_reason"))
    row.save(using=ALIAS, update_fields=("state",))
    return ClaimReceipt(row.pk, attempt.pk, row.state)


def claim(*, intent_id: UUID, worker_id: UUID, target: ReplyTarget) -> ClaimReceipt | None:
    """Commit one exact attempt, return its identity once, never body.

    A stale/expired *unclaimed* intent is safely canceled. Duplicate
    deliveries, including the same worker, do not regain execution rights.
    If a corrupt queued row already has an attempt, refuse without release.
    """
    return _claim(intent_id, worker_id, target, None)


def claim_selected(*, intent_id: UUID, worker_id: UUID, host) -> ClaimReceipt | None:
    _primary()
    try:
        with worker_assignment(host=host, phase="claim", intent_id=intent_id, worker_id=worker_id) as binding:
            with dispatch_lease():
                return _claim(intent_id, worker_id, binding.target, binding)
    except EffectUnavailable:
        raise IntentUnavailable() from None


def _claim(intent_id, worker_id, target, binding):
    _primary()
    _ids(intent_id, worker_id)
    if type(target) is not ReplyTarget:
        raise IntentUnavailable()
    with transaction.atomic(using=ALIAS, durable=True):
        box, row = _lock(intent_id)
        if target.source_id != row.source_id:
            raise IntentUnavailable()
        if row.state != SendIntent.State.QUEUED:
            return None
        _worker_path(row, binding)
        if SendAttempt.objects.using(ALIAS).filter(intent=row).exists():
            raise IntentUnavailable()
        try:
            require_intent_generation(row.effect_generation)
        except EffectUnavailable:
            raise IntentUnavailable() from None
        now = timezone.now()
        if not row.created_at <= now < row.dispatch_before:
            _cancel_before_claim(row, now)
            return None
        try:
            sender, revision = _verify(row, target)
            attempt_id = uuid4()
            plan = plan_for(target.nylas, attempt_id=attempt_id, payload=revision.payload)
            if (box.provider == "nylas") != (plan is not None):
                raise DraftUnavailable()
        except (DraftUnavailable, TargetUnavailable):
            if binding is not None:
                # A contradictory host target cannot cancel a still-unclaimed
                # human obligation. The original deadline and Stop still apply.
                raise IntentUnavailable() from None
            _cancel_before_claim(row, timezone.now())
            return None
        try:
            require_intent_generation(row.effect_generation)
        except EffectUnavailable:
            raise IntentUnavailable() from None
        now = timezone.now()
        if not row.created_at <= now < row.dispatch_before:
            _cancel_before_claim(row, now)
            return None
        attempt = SendAttempt.objects.using(ALIAS).create(
            id=attempt_id, intent=row, worker_id=worker_id, mailbox=box, incarnation=sender.incarnation,
            provider_context=plan.to_json() if plan is not None else None,
            binding_generation=sender.binding_generation, provider=box.provider,
            physical_ref=box.physical_ref, payload_sha256=row.payload_sha256, claimed_at=now,
        )
        row.state = SendIntent.State.CLAIMED
        fields = ["state"]
        if binding is not None:
            fields.append("selected_assignment_id")
        row.save(using=ALIAS, update_fields=fields)
        return ClaimReceipt(row.pk, attempt.pk, row.state)


def _exact_attempt(row, attempt_id, worker_id):
    attempt = SendAttempt.objects.using(ALIAS).select_for_update().filter(
        pk=attempt_id, intent=row, worker_id=worker_id).first()
    if attempt is None:
        raise IntentUnavailable()
    return attempt


def authorize_io(*, intent_id: UUID, attempt_id: UUID, worker_id: UUID,
                 target: ReplyTarget) -> PrivateEnvelope | None:
    """Consume one local I/O gate in a durable transaction.

    Recheck the same current exact source, original authorities, deadline,
    route Stop and immutable envelope. Return exact private payload only
    to the matching original worker, once, after commit. A replay must
    not receive payload. The timestamp is not a provider effect receipt.
    """
    return _authorize_io(intent_id, attempt_id, worker_id, target, None)


def authorize_selected_io(*, intent_id: UUID, attempt_id: UUID, worker_id: UUID, host) -> PrivateEnvelope | None:
    _primary()
    try:
        with worker_assignment(host=host, phase="authorize", intent_id=intent_id,
                               attempt_id=attempt_id, worker_id=worker_id) as binding:
            with dispatch_lease():
                envelope = _authorize_io(intent_id, attempt_id, worker_id, binding.target, binding)
    except AssignmentLost:
        _hold_selected_gate(intent_id, attempt_id, worker_id, SendAttempt.HoldReason.STALE)
        return None
    except EffectUnavailable:
        raise IntentUnavailable() from None
    # Commit or release of either lease may overrun the deadline. A consumed
    # local gate can only be held, never retried or recorded as a transmission.
    if envelope is not None and timezone.now() >= envelope.dispatch_before:
        _hold_selected_gate(intent_id, attempt_id, worker_id, SendAttempt.HoldReason.DEADLINE)
        return None
    return envelope


def _hold_selected_gate(intent_id, attempt_id, worker_id, reason):
    with transaction.atomic(using=ALIAS, durable=True):
        _, row = _lock(intent_id)
        attempt = _exact_attempt(row, attempt_id, worker_id)
        if row.selected_assignment_id is None:
            raise IntentUnavailable()
        if row.state == SendIntent.State.CLAIMED and attempt.held_at is None:
            _hold(row, attempt, reason, timezone.now())


def _authorize_io(intent_id, attempt_id, worker_id, target, binding):
    _primary()
    _ids(intent_id, attempt_id, worker_id)
    if type(target) is not ReplyTarget:
        raise IntentUnavailable()
    with transaction.atomic(using=ALIAS, durable=True):
        box, row = _lock(intent_id)
        if target.source_id != row.source_id:
            raise IntentUnavailable()
        attempt = _exact_attempt(row, attempt_id, worker_id)
        if row.state != SendIntent.State.CLAIMED or attempt.io_authorized_at is not None:
            return None
        _worker_path(row, binding)
        if attempt.held_at is not None:
            raise IntentUnavailable()
        try:
            require_intent_generation(row.effect_generation)
        except EffectUnavailable:
            _hold(row, attempt, SendAttempt.HoldReason.STALE, timezone.now())
            return None
        now = timezone.now()
        if not row.created_at <= attempt.claimed_at <= now < row.dispatch_before:
            _hold(row, attempt, SendAttempt.HoldReason.DEADLINE, now)
            return None
        try:
            sender, revision = _verify(row, target)
            plan = plan_for(target.nylas, attempt_id=attempt.pk, payload=revision.payload)
            if stored_plan(attempt.provider_context, attempt.provider) != plan:
                raise DraftUnavailable()
            if (attempt.mailbox_id != box.pk or attempt.incarnation != sender.incarnation
                    or attempt.binding_generation != sender.binding_generation
                    or attempt.provider != box.provider or attempt.physical_ref != box.physical_ref
                    or attempt.payload_sha256 != row.payload_sha256):
                raise DraftUnavailable()
        except (DraftUnavailable, TargetUnavailable):
            _hold(row, attempt, SendAttempt.HoldReason.STALE, timezone.now())
            return None
        try:
            require_intent_generation(row.effect_generation)
        except EffectUnavailable:
            _hold(row, attempt, SendAttempt.HoldReason.STALE, timezone.now())
            return None
        now = timezone.now()
        if not attempt.claimed_at <= now < row.dispatch_before:
            _hold(row, attempt, SendAttempt.HoldReason.DEADLINE, now)
            return None
        attempt.io_authorized_at = now
        attempt.save(using=ALIAS, update_fields=("io_authorized_at",))
        p = revision.payload
        return PrivateEnvelope(row.pk, attempt.pk, box.pk, attempt.incarnation,
                               attempt.binding_generation, attempt.provider, attempt.physical_ref,
                               p["from"], p["sender_ref"], tuple(p["to"]), tuple(p["cc"]),
                               tuple(p["bcc"]), p["subject"], p["body"], row.payload_sha256,
                               row.dispatch_before, plan)


def hold_verified_loss(*, intent_id: UUID, attempt_id: UUID, worker_id: UUID) -> ClaimReceipt:
    """The trusted process manager has independently verified loss of original worker.

    Does not require the original actor to still be admitted, because this
    is a conservative hold only. No external I/O, new claim, retry or
    release of the source obligation. The worker identity is not a token.
    """
    _primary()
    _ids(intent_id, attempt_id, worker_id)
    with transaction.atomic(using=ALIAS, durable=True):
        _, row = _lock(intent_id)
        attempt = _exact_attempt(row, attempt_id, worker_id)
        if row.state == SendIntent.State.HELD and attempt.held_at is not None:
            return ClaimReceipt(row.pk, attempt.pk, row.state)
        if row.state != SendIntent.State.CLAIMED or attempt.held_at is not None:
            raise IntentUnavailable()
        return _hold(row, attempt, SendAttempt.HoldReason.LOSS, timezone.now())


def hold_unresolved(*, intent_id: UUID, attempt_id: UUID, worker_id: UUID) -> ClaimReceipt:
    """Original trusted worker could not establish a current outcome.

    A conservative hold only, distinct from independently verified loss.
    Never erase an earlier verified provider transmission or a prior hold.
    """
    _primary()
    _ids(intent_id, attempt_id, worker_id)
    with transaction.atomic(using=ALIAS, durable=True):
        _, row = _lock(intent_id)
        attempt = _exact_attempt(row, attempt_id, worker_id)
        if row.state == SendIntent.State.SENT or (
                row.state == SendIntent.State.HELD and attempt.held_at is not None):
            return ClaimReceipt(row.pk, attempt.pk, row.state)
        if row.state not in (SendIntent.State.CLAIMED, SendIntent.State.PENDING_PROVIDER):
            raise IntentUnavailable()
        if attempt.held_at is None:
            return _hold(row, attempt, SendAttempt.HoldReason.UNKNOWN, timezone.now())
        row.state = SendIntent.State.HELD
        row.save(using=ALIAS, update_fields=("state",))
        return ClaimReceipt(row.pk, attempt.pk, row.state)
