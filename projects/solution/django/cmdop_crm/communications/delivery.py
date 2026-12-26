"""Single-attempt adapter composition over the existing CRM ledger.

No provider selection, actual worker registration or live account. The
trusted host supplies a qualified adapter with exact physical binding,
verified current source target and independent receipt-reader identity.
An adapter may not create a new attempt, draft, ticket or send permission.
"""
import asyncio
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from typing import Protocol
from uuid import UUID

from asgiref.sync import async_to_sync
from django.db import transaction
from django.utils import timezone as db_timezone

from .attempts import (
    PrivateEnvelope, authorize_io, authorize_selected_io, claim, claim_selected, hold_unresolved,
    _primary as attempt_primary, _lock, _exact_attempt, _verify, _worker_path,
)
from .models import SendIntent
from .registry import ALIAS
from .provider_targets import TargetUnavailable, plan_for, stored_plan
from .drafts import DraftUnavailable
from .drafts import ReplyTarget
from .http_transport import ExchangeUnavailable
from .intents import IntentUnavailable
from .worker_assignment import worker_assignment
from .effect_admission import EffectUnavailable, dispatch_lease, require_intent_generation
from .receipts import (
    AttemptIdentity, ObservedProof, ObservationReceipt, ReceiptUnavailable,
    begin_observation, record_observation, _current as current_receipt_scope,
)


@dataclass(frozen=True, slots=True)
class AdapterBinding:
    mailbox_id: UUID = field(repr=False)
    incarnation: UUID = field(repr=False)
    generation: int
    provider: str
    physical_ref: str = field(repr=False)

    def matches(self, identity):
        return (self.mailbox_id, self.incarnation, self.generation, self.provider, self.physical_ref) == (
            identity.mailbox_id, identity.incarnation, identity.binding_generation,
            identity.provider, identity.physical_ref)


@dataclass(frozen=True, slots=True)
class AdapterResult:
    identity: AttemptIdentity = field(repr=False)
    outcome: str
    evidence_sha256: str = field(repr=False)
    provider_ref: str = field(default="", repr=False)


class MailAdapter(Protocol):
    binding: AdapterBinding

    async def submit(self, envelope: PrivateEnvelope, *, deadline: datetime) -> AdapterResult: ...
    async def readback(self, identity: AttemptIdentity, *, deadline: datetime) -> AdapterResult: ...


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    intent_id: UUID
    attempt_id: UUID
    state: str
    conflict: bool = False


def _binding(adapter, identity):
    if type(adapter.binding) is not AdapterBinding or not adapter.binding.matches(identity):
        raise ReceiptUnavailable()


def _publish(admission, result, *, submit=False):
    if (type(result) is not AdapterResult or result.identity != admission.scope.identity
            or (submit and result.outcome not in ("accepted", "unknown"))):
        raise ReceiptUnavailable()
    return record_observation(admission=admission, proof=ObservedProof(
        admission.observation_id, result.identity, result.outcome,
        result.evidence_sha256, result.provider_ref))


async def _bounded_call(operation, value, *, deadline):
    remaining = (deadline - datetime.now(timezone.utc)).total_seconds()
    if remaining <= 0:
        raise ExchangeUnavailable()
    try:
        async with asyncio.timeout(remaining):
            result = await operation(value, deadline=deadline)
            if datetime.now(timezone.utc) >= deadline:
                raise ExchangeUnavailable()
            return result
    except TimeoutError:
        raise ExchangeUnavailable() from None


def _final_preflight(envelope, worker_id, target, admission, binding=None):
    """Recheck both current authorities immediately before the one POST.

    No new envelope or gate is issued. No DB lock crosses external I/O.
    A Stop after this final check still cannot be atomic with remote I/O.
    """
    attempt_primary()
    with transaction.atomic(using=ALIAS, durable=True):
        box, row = _lock(envelope.intent_id)
        attempt = _exact_attempt(row, envelope.attempt_id, worker_id)
        if (row.state != SendIntent.State.CLAIMED or attempt.io_authorized_at is None
                or attempt.held_at is not None or attempt.receipt_conflict
                or attempt.accepted_at is not None or attempt.transmitted_at is not None):
            raise IntentUnavailable()
        _worker_path(row, binding)
        _, _, scope = current_receipt_scope(admission.scope.observer_id, row.pk, attempt.pk)
        if scope != admission.scope:
            raise ReceiptUnavailable()
        try:
            sender, revision = _verify(row, target)
            plan = plan_for(target.nylas, attempt_id=attempt.pk, payload=revision.payload)
            if stored_plan(attempt.provider_context, attempt.provider) != plan:
                raise DraftUnavailable()
        except (DraftUnavailable, TargetUnavailable):
            raise IntentUnavailable() from None
        p = revision.payload
        expected = PrivateEnvelope(row.pk, attempt.pk, box.pk, sender.incarnation,
            sender.binding_generation, box.provider, box.physical_ref, p["from"],
            p["sender_ref"], tuple(p["to"]), tuple(p["cc"]), tuple(p["bcc"]),
            p["subject"], p["body"], row.payload_sha256, row.dispatch_before, plan)
        try:
            require_intent_generation(row.effect_generation)
        except EffectUnavailable:
            raise IntentUnavailable() from None
        now = db_timezone.now()
        if (envelope != expected
                or not attempt.io_authorized_at <= now < row.dispatch_before
                or not admission.issued_at <= now < admission.expires_at):
            raise IntentUnavailable()


def execute_once(*, intent_id: UUID, worker_id: UUID, target: ReplyTarget,
                 receipt_reader_id, adapter: MailAdapter) -> DeliveryResult | None:
    """The trusted worker path: one claim, one gate, at most one submit.

    No POST without matching original binding and current independent
    receipt admission. A failed/ambiguous call, bad response or revoked
    receipt publication holds original work. A repeat never invokes POST.
    """
    try:
        with dispatch_lease():
            return _execute_admitted(intent_id=intent_id, worker_id=worker_id,
                target=target, receipt_reader_id=receipt_reader_id, adapter=adapter)
    except EffectUnavailable:
        raise IntentUnavailable() from None


def execute_selected_once(*, intent_id: UUID, worker_id: UUID, host,
                          receipt_reader_id, adapter: MailAdapter) -> DeliveryResult | None:
    """The selected worker qualifies the original assignment afresh at each effect boundary."""
    if host is None:
        raise IntentUnavailable()
    try:
        with dispatch_lease():
            return _execute_admitted(intent_id=intent_id, worker_id=worker_id, target=None,
                                     receipt_reader_id=receipt_reader_id, adapter=adapter, host=host)
    except EffectUnavailable:
        raise IntentUnavailable() from None


def _execute_admitted(*, intent_id, worker_id, target, receipt_reader_id, adapter, host=None):
    if host is None:
        taken = claim(intent_id=intent_id, worker_id=worker_id, target=target)
    else:
        taken = claim_selected(intent_id=intent_id, worker_id=worker_id, host=host)
    if taken is None:
        return None

    def hold():
        held = hold_unresolved(intent_id=intent_id, attempt_id=taken.attempt_id, worker_id=worker_id)
        return DeliveryResult(intent_id, taken.attempt_id, held.state)

    try:
        # Before consuming the private payload gate, check the trusted
        # adapter binding and the separate receipt reader's authority.
        before = begin_observation(user_id=receipt_reader_id, intent_id=intent_id, attempt_id=taken.attempt_id)
        _binding(adapter, before.scope.identity)
        if host is None:
            envelope = authorize_io(intent_id=intent_id, attempt_id=taken.attempt_id,
                                    worker_id=worker_id, target=target)
        else:
            envelope = authorize_selected_io(intent_id=intent_id, attempt_id=taken.attempt_id,
                                             worker_id=worker_id, host=host)
        if envelope is None:
            return hold()
        admission = begin_observation(user_id=receipt_reader_id, intent_id=intent_id, attempt_id=taken.attempt_id)
        _binding(adapter, admission.scope.identity)
        identity = admission.scope.identity
        if AttemptIdentity(envelope.intent_id, envelope.attempt_id, envelope.mailbox_id,
                           envelope.incarnation, envelope.binding_generation,
                           envelope.provider, envelope.physical_ref,
                           envelope.payload_sha256, envelope.provider_plan) != identity:
            raise ReceiptUnavailable()
        deadline = min(envelope.dispatch_before, admission.expires_at)
        assignment = (nullcontext(None) if host is None else
                      worker_assignment(host=host, phase="submit", intent_id=intent_id,
                                        attempt_id=taken.attempt_id, worker_id=worker_id))
        with assignment as binding:
            # The durable DB preflight finishes before the adapter starts. The
            # independent selected assignment remains pinned during its bounded I/O.
            current_target = target if binding is None else binding.target
            _final_preflight(envelope, worker_id, current_target, admission, binding)
            _binding(adapter, admission.scope.identity)
            result = async_to_sync(_bounded_call)(adapter.submit, envelope, deadline=deadline)
        receipt = _publish(admission, result, submit=True)
        return DeliveryResult(intent_id, taken.attempt_id, receipt.state, receipt.conflict)
    except (ExchangeUnavailable, ReceiptUnavailable, IntentUnavailable):
        return hold()
    # Unexpected programming/DB/process failures propagate. The durable
    # attempt remains claimed and cannot be retried; verified worker-loss
    # reconciliation is the owner's responsibility.


def reconcile_once(*, user_id, intent_id: UUID, attempt_id: UUID,
                   adapter: MailAdapter) -> ObservationReceipt:
    """Independent read only: no claim, private envelope, or submit call."""
    admission = begin_observation(user_id=user_id, intent_id=intent_id, attempt_id=attempt_id)
    _binding(adapter, admission.scope.identity)
    try:
        result = async_to_sync(_bounded_call)(adapter.readback, admission.scope.identity,
                                                deadline=admission.expires_at)
    except ExchangeUnavailable:
        # A transport failure is unknown, never a no-effect proof.
        result = AdapterResult(admission.scope.identity, "unknown",
                               sha256(b"crm.mail.readback.unavailable.v1").hexdigest())
    return _publish(admission, result)
