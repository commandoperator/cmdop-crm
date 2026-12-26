"""Single local send-intent/outbox owner, no external dispatch.

The trusted authenticated human host calls confirmation. A queued record
is only an intent, not proof of transmission. No provider, job scheduler,
automatic retry or live route is registered by this source slice.
The adjacent attempts service owns one durable worker claim and I/O gate.
"""
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from django.db import connections, router, transaction
from django.utils import timezone

from .drafts import (
    DraftUnavailable, ReplyTarget, _authority, _current_revision,
    has_send_intent, _id, _selected_authority, _selected_review_context, _sha, _verify_target,
)
from .models import Draft, DraftRevision, ReplySource, ReviewTicket, SendAttempt, SendIntent
from .effect_admission import EffectUnavailable, dispatch_lease, require_effect_generation, require_intent_generation
from .registry import ALIAS, MailUnavailable, ReplyAuthority, _route, configure_send, resolve_authority

MAX_DISPATCH_SECONDS = 120  # provisional, subject to production policy


class IntentUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("Send intent unavailable.")


@dataclass(frozen=True, slots=True)
class IntentReceipt:
    intent_id: UUID
    state: str


def _primary():
    if (connections[ALIAS].vendor != "postgresql"
            or any(router.db_for_write(m) != ALIAS for m in (SendIntent, ReviewTicket, Draft, DraftRevision, SendAttempt))):
        raise IntentUnavailable()


def _receipt(row):
    return IntentReceipt(row.pk, row.state)


def _current_send(user_id, target):
    try:
        return _authority(user_id, target, "send")
    except DraftUnavailable:
        raise IntentUnavailable() from None


def confirm_send(*, user_id, target: ReplyTarget, revision_id: UUID,
                 ticket_id: UUID, displayed_payload_sha256: str) -> IntentReceipt:
    """Atomic explicit human confirmation and one durable outbox row.

    A same-current-authority replay of an already consumed exact ticket
    returns its original receipt, never a fresh intent. No recipient,
    body or source authority comes from the ticket id or model output.
    """
    _primary()
    try:
        _id(ticket_id)
        _id(revision_id)
        _sha(displayed_payload_sha256)
    except DraftUnavailable:
        raise IntentUnavailable() from None
    with transaction.atomic(using=ALIAS):
        sender = _current_send(user_id, target)
        try:
            reviewer = _authority(user_id, target, "review")
            revision = _current_revision(reviewer, target, revision_id)
        except DraftUnavailable:
            raise IntentUnavailable() from None
        receipt, _ = _confirm_locked(sender, revision, ticket_id, reviewer.context_sha256,
                                     displayed_payload_sha256)
        return receipt


def _confirm_locked(sender, revision, ticket_id, review_context, payload_sha256, *, leases=None, assignment_id=None):
    """Shared single-outbox transition. The caller holds the source, actor and revision locks."""
    ticket = ReviewTicket.objects.using(ALIAS).select_for_update().filter(
        pk=ticket_id, actor_id=sender.actor_id, revision=revision).first()
    if (ticket is None or ticket.actor_context_sha256 != review_context
            or ticket.payload_sha256 != revision.payload_sha256 or payload_sha256 != revision.payload_sha256):
        raise IntentUnavailable()
    if ticket.consumed_at is not None:
        # Replay only observes this exact existing obligation, never renewing dispatch admission.
        prior = SendIntent.objects.using(ALIAS).select_for_update().filter(ticket=ticket).first()
        if (prior is None or prior.source_id != sender.source_id
                or prior.revision_id != revision.pk or str(prior.actor_id) != sender.actor_id
                or prior.actor_context_sha256 != sender.context_sha256
                or prior.source_context_sha256 != sender.source_context_sha256
                or prior.payload_sha256 != payload_sha256 or prior.send_generation != sender.send_generation
                or prior.selected_assignment_id not in (None, assignment_id)
                or prior.created_at != ticket.consumed_at or prior.effect_generation != ticket.effect_generation
                or not ticket.issued_at <= prior.created_at < ticket.expires_at):
            raise IntentUnavailable()
        return _receipt(prior), None
    if has_send_intent(sender.source_id):
        raise IntentUnavailable()
    try:
        if leases is not None:
            # Acquired only for a new effect, held outside the actual primary commit.
            leases.enter_context(dispatch_lease())
        epoch = require_intent_generation(ticket.effect_generation)
    except EffectUnavailable:
        raise IntentUnavailable() from None
    now = timezone.now()
    if not ticket.issued_at <= now < ticket.expires_at:
        raise IntentUnavailable()
    intent = SendIntent.objects.using(ALIAS).create(
        source_id=sender.source_id, ticket=ticket, revision=revision, actor_id=sender.actor_id,
        actor_context_sha256=sender.context_sha256, source_context_sha256=sender.source_context_sha256,
        payload_sha256=revision.payload_sha256, send_generation=sender.send_generation,
        effect_generation=epoch, selected_assignment_id=assignment_id,
        created_at=now, dispatch_before=now + timedelta(seconds=MAX_DISPATCH_SECONDS),
    )
    ticket.consumed_at = now
    ticket.save(using=ALIAS, update_fields=("consumed_at",))
    return _receipt(intent), ticket


def selected_send_authority(*, user_id, tenant_id: UUID, project_id: UUID,
                            source_id: UUID) -> ReplyAuthority:
    return _selected_authority(user_id=user_id, tenant_id=tenant_id, project_id=project_id,
                               source_id=source_id, purpose="send")


def confirm_selected_send(*, user_id, tenant_id: UUID, project_id: UUID, source_id: UUID,
                          initial: ReplyAuthority, target: ReplyTarget, revision_id: UUID,
                          ticket_id: UUID, assignment_id: UUID,
                          validate_session: Callable[[], Callable[[], object]]) -> IntentReceipt:
    """Confirm under the host's held assignment. Own the primary commit and any new-effect lease."""
    _primary()
    db = connections[ALIAS]
    if db.in_atomic_block or not db.get_autocommit() or not callable(validate_session):
        raise IntentUnavailable()
    with ExitStack() as leases, transaction.atomic(using=ALIAS, durable=True):
        sender = selected_send_authority(user_id=user_id, tenant_id=tenant_id,
                                         project_id=project_id, source_id=source_id)
        if type(initial) is not ReplyAuthority or sender != initial:
            raise MailUnavailable()
        reviewer = resolve_authority(user_id=user_id, source_id=source_id, purpose="review")
        try:
            _id(ticket_id)
            if not reviewer.provider_target_sha256:
                raise DraftUnavailable()
            _verify_target(reviewer, target)
            revision = _current_revision(reviewer, target, revision_id)
            context = _selected_review_context(reviewer, assignment_id)
        except DraftUnavailable:
            raise IntentUnavailable() from None
        receipt, fresh = _confirm_locked(sender, revision, ticket_id, context, revision.payload_sha256,
                                         leases=leases, assignment_id=assignment_id)
        # Revocation or expiry while waiting for DB locks rolls back both the insert and consumption.
        validate_token = validate_session()
        if fresh is not None:
            try:
                require_intent_generation(fresh.effect_generation)
            except EffectUnavailable:
                raise IntentUnavailable() from None
        # The final deployment read can outlive the native token. Recheck its signed
        # validity after the last database read, while the actor row is still locked.
        validate_token()
        if fresh is not None and not fresh.issued_at <= timezone.now() < fresh.expires_at:
            raise IntentUnavailable()
        return receipt


def release_lapsed(*, source_id: UUID) -> bool:
    """Give back a source whose confirmed letter nobody took before its deadline. True when there was one.

    Past `dispatch_before` no worker can claim it (`attempts` asks the same row under the same lock), so nothing was sent and
    nothing will be. An intent with an attempt, whatever became of it, is never released here.
    """
    _primary()
    with transaction.atomic(using=ALIAS):
        # The order of every writer: tenant, mailbox, route, then the source's own rows.
        hint = ReplySource.objects.using(ALIAS).filter(pk=source_id).values_list("mailbox__tenant_id", "mailbox_id", "route_id").first()
        if hint is None:
            return False
        _route(*hint)
        row = SendIntent.objects.using(ALIAS).select_for_update().filter(
            source_id=source_id, state=SendIntent.State.QUEUED, dispatch_before__lte=timezone.now()).first()
        if row is None or SendAttempt.objects.using(ALIAS).filter(intent=row).exists():
            return False
        row.state, row.canceled_at = SendIntent.State.CANCELED, timezone.now()
        row.save(using=ALIAS, update_fields=("state", "canceled_at"))
        return True


def cancel_unclaimed(*, user_id, target: ReplyTarget, intent_id: UUID) -> IntentReceipt:
    """Current human review authority may cancel its own unclaimed intent.

    No claimed/held/sent intent is cleared by cancellation; no retry or
    new permission follows from the receipt. Route-wide trusted Stop is
    separate and can revoke sends even after actor access disappears.
    """
    _primary()
    try:
        _id(intent_id)
    except DraftUnavailable:
        raise IntentUnavailable() from None
    with transaction.atomic(using=ALIAS):
        try:
            reviewer = _authority(user_id, target, "review")
        except DraftUnavailable:
            raise IntentUnavailable() from None
        row = SendIntent.objects.using(ALIAS).select_for_update().filter(
            pk=intent_id, source_id=reviewer.source_id, actor_id=user_id).first()
        if row is None:
            raise IntentUnavailable()
        if row.state == SendIntent.State.CANCELED:
            return _receipt(row)
        if (row.state != SendIntent.State.QUEUED
                or SendAttempt.objects.using(ALIAS).filter(intent=row).exists()):
            raise IntentUnavailable()
        try:
            require_intent_generation(row.effect_generation)
        except EffectUnavailable:
            raise IntentUnavailable() from None
        row.state = SendIntent.State.CANCELED
        row.canceled_at = timezone.now()
        row.save(using=ALIAS, update_fields=("state", "canceled_at"))
        return _receipt(row)


def stop_route(*, tenant_id, mailbox_id, route_id, expected_generation: int) -> int:
    """Trusted operator Stop: revoke and cancel only provably queued work.

    Same tenant/mailbox/route lock as confirmation. No provider call or
    claimed/held/sent cancellation. Re-enable is explicit configure_send,
    and cannot renew any previous ticket or queued intent.
    """
    _primary()
    with transaction.atomic(using=ALIAS):
        try:
            generation = configure_send(tenant_id=tenant_id, mailbox_id=mailbox_id,
                route_id=route_id, expected_generation=expected_generation, enabled=False)
        except MailUnavailable:
            raise IntentUnavailable() from None
        # Resolve exact route again under the already-held owner locks.
        _, _, route = _route(tenant_id, mailbox_id, route_id)
        _cancel_current_unclaimed(route, mailbox_id)
        return generation


def _cancel_current_unclaimed(route, mailbox_id):
    """Called only under the owning tenant/mailbox/route transaction.

    Missing attempt on a superseded or closed deployment epoch is not
    evidence of no effect. Preserve such rows for independent recovery.
    """
    try:
        epoch = require_effect_generation()
    except EffectUnavailable:
        return 0
    return SendIntent.objects.using(ALIAS).filter(
        source__route=route, source__mailbox_id=mailbox_id, state=SendIntent.State.QUEUED,
        attempt__isnull=True, effect_generation=epoch,
    ).update(state=SendIntent.State.CANCELED, canceled_at=timezone.now())
