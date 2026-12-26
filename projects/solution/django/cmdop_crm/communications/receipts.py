"""Independent exact-attempt evidence publication, not a mail adapter.

The authenticated internal receipt reader obtains bounded read admission
before external read, then supplies verified, normalized evidence. No body
or new send authority. Same original live binding only in this first slice;
historical access after replacement is deliberately not inferred. No proof
of no-effect or recipient delivery is accepted by this service.
"""
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
import json
from typing import Literal
from uuid import UUID, uuid4

from django.contrib.auth import get_user_model
from django.db import connections, router, transaction, IntegrityError
from django.utils import timezone

from cmdop_crm.access.models import Project, Tenant
from .attempts import _lock
from .intents import IntentUnavailable
from .models import (
    DraftRevision, MailGrant, MailRoute, ProviderObservation, ReplySource,
    ReviewTicket, SendAttempt, SendIntent,
)
from .registry import ACCOUNT_FIELDS, ALIAS, SHA, _primary as registry_primary, MailUnavailable
from .provider_targets import NylasPlan, TargetUnavailable, stored_plan

MAX_READ_SECONDS = 20  # Provisional bound; no actual external reader here.
Outcome = Literal["unknown", "accepted", "transmitted"]
LIVE_ATTEMPT_STATES = (
    SendIntent.State.CLAIMED, SendIntent.State.PENDING_PROVIDER,
    SendIntent.State.HELD, SendIntent.State.SENT,
)


class ReceiptUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("Mail receipt unavailable.")


def _digest(value):
    def encode(obj):
        if isinstance(obj, UUID):
            return str(obj)
        if isinstance(obj, datetime):
            return obj.isoformat()
        raise TypeError("Unsupported receipt context value")
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=True, default=encode).encode("ascii")).hexdigest()


@dataclass(frozen=True, slots=True)
class AttemptIdentity:
    intent_id: UUID
    attempt_id: UUID
    mailbox_id: UUID = field(repr=False)
    incarnation: UUID = field(repr=False)
    binding_generation: int
    provider: str
    physical_ref: str = field(repr=False)
    payload_sha256: str = field(repr=False)
    provider_plan: NylasPlan | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class ReceiptScope:
    """Private current authorization snapshot for the exact original attempt."""
    identity: AttemptIdentity = field(repr=False)
    observer_id: str = field(repr=False)
    tenant_id: UUID = field(repr=False)
    project_id: UUID = field(repr=False)
    route_id: UUID = field(repr=False)
    tenant_generation: int
    grant_generation: int
    account_updated_at: datetime = field(repr=False)
    tokens_valid_after: datetime | None = field(repr=False)
    io_authorized_at: datetime | None = field(repr=False)

    @property
    def fingerprint(self):
        value = asdict(self)
        # Keep the exact pre-provider-plan generic fingerprint stable.
        if self.identity.provider_plan is None:
            value["identity"].pop("provider_plan")
        return _digest(value)


@dataclass(frozen=True, slots=True)
class ReadAdmission:
    observation_id: UUID
    scope: ReceiptScope = field(repr=False)
    issued_at: datetime = field(repr=False)
    expires_at: datetime = field(repr=False)


@dataclass(frozen=True, slots=True)
class ObservedProof:
    """Adapter-normalized, verified evidence, never a user request schema.

    Complete accepted/transmitted observations require exact binding,
    attempt and reviewed payload correlation. A missing or partial read
    must normalize to unknown, never to rejection or transmission.
    """
    observation_id: UUID
    identity: AttemptIdentity = field(repr=False)
    outcome: Outcome
    evidence_sha256: str = field(repr=False)
    provider_ref: str = field(default="", repr=False)

    def __post_init__(self):
        if (type(self.observation_id) is not UUID or type(self.identity) is not AttemptIdentity
                or type(self.outcome) is not str or self.outcome not in ("unknown", "accepted", "transmitted")
                or type(self.evidence_sha256) is not str or not SHA.fullmatch(self.evidence_sha256)
                or type(self.provider_ref) is not str or len(self.provider_ref) > 200
                or any(not 32 < ord(ch) < 127 for ch in self.provider_ref)
                or (self.outcome == "unknown" and self.provider_ref)
                or (self.outcome == "transmitted" and not self.provider_ref)):
            raise ReceiptUnavailable()

    @property
    def fingerprint(self):
        value = asdict(self)
        # Keep the exact pre-provider-plan generic fingerprint stable.
        if self.identity.provider_plan is None:
            value["identity"].pop("provider_plan")
        return _digest(value)


@dataclass(frozen=True, slots=True)
class ObservationReceipt:
    observation_id: UUID
    intent_id: UUID
    state: str
    conflict: bool


def _primary():
    if (connections[ALIAS].in_atomic_block or not connections[ALIAS].get_autocommit()
            or any(router.db_for_write(m) != ALIAS for m in (
                SendIntent, SendAttempt, ProviderObservation, DraftRevision, ReviewTicket))):
        raise ReceiptUnavailable()
    try:
        registry_primary()
    except MailUnavailable:
        raise ReceiptUnavailable() from None


def _current(user_id, intent_id, attempt_id):
    if user_id is None or any(type(x) is not UUID for x in (intent_id, attempt_id)):
        raise ReceiptUnavailable()
    try:
        box, row = _lock(intent_id)
    except IntentUnavailable:
        raise ReceiptUnavailable() from None
    attempt = SendAttempt.objects.using(ALIAS).select_for_update().filter(
        pk=attempt_id, intent=row).first()
    if (attempt is None or row.state not in LIVE_ATTEMPT_STATES
            or not box.enabled or attempt.mailbox_id != box.pk
            or (attempt.provider, attempt.physical_ref, attempt.incarnation,
                attempt.binding_generation, attempt.payload_sha256) != (
                box.provider, box.physical_ref, box.incarnation, box.binding_generation,
                row.payload_sha256)):
        raise ReceiptUnavailable()
    # Validate the durable original identity without exposing draft text or
    # requiring the original author/approver to retain send permission.
    revision = DraftRevision.objects.using(ALIAS).filter(pk=row.revision_id,
        draft__source_id=row.source_id, payload_sha256=row.payload_sha256).exists()
    ticket = ReviewTicket.objects.using(ALIAS).filter(
        pk=row.ticket_id, revision_id=row.revision_id, actor_id=row.actor_id,
        consumed_at=row.created_at, payload_sha256=row.payload_sha256).exists()
    if (not revision or not ticket
            or (row.state == SendIntent.State.SENT) != bool(attempt.sent_ref)
            or (row.state == SendIntent.State.PENDING_PROVIDER and attempt.accepted_at is None)):
        raise ReceiptUnavailable()
    source = ReplySource.objects.using(ALIAS).filter(pk=row.source_id, mailbox=box).first()
    route = MailRoute.objects.using(ALIAS).filter(pk=source.route_id, mailbox=box,
                                                 project__tenant_id=box.tenant_id).first() if source else None
    tenant = Tenant.objects.using(ALIAS).defer("display_name").filter(pk=box.tenant_id, enabled=True).first()
    if (route is None or tenant is None
            or not Project.objects.using(ALIAS).filter(pk=route.project_id, tenant=tenant, enabled=True).exists()):
        raise ReceiptUnavailable()
    user = get_user_model()._base_manager.using(ALIAS).select_for_update().filter(
        pk=user_id, is_active=True, deleted_at__isnull=True).only(*ACCOUNT_FIELDS).first()
    if user is None:
        raise ReceiptUnavailable()
    grant = MailGrant.objects.using(ALIAS).select_for_update(of=("self",)).filter(
        route=route, receipt_read=True,
        access__project_id=route.project_id, access__membership__tenant=tenant,
        access__membership__enabled=True, access__membership__user_id=user.pk,
    ).first()
    if grant is None:
        raise ReceiptUnavailable()
    try:
        plan = stored_plan(attempt.provider_context, attempt.provider)
        if plan is not None and (
                not plan.target.matches(box.pk, box.incarnation, box.binding_generation)
                or not DraftRevision.objects.using(ALIAS).filter(
                    pk=row.revision_id, payload__provider_target_sha256=plan.target_sha256).exists()):
            raise TargetUnavailable()
    except TargetUnavailable:
        raise ReceiptUnavailable() from None
    identity = AttemptIdentity(row.pk, attempt.pk, box.pk, attempt.incarnation,
                               attempt.binding_generation, attempt.provider,
                               attempt.physical_ref, attempt.payload_sha256, plan)
    return row, attempt, ReceiptScope(identity, str(user.pk), tenant.pk, route.project_id,
                                     route.pk, tenant.policy_generation, grant.generation,
                                     user.updated_at, user.tokens_valid_after, attempt.io_authorized_at)


def begin_observation(*, user_id, intent_id: UUID, attempt_id: UUID) -> ReadAdmission:
    """Check current independent receipt access before a bounded read."""
    _primary()
    with transaction.atomic(using=ALIAS, durable=True):
        _, _, scope = _current(user_id, intent_id, attempt_id)
        now = timezone.now()
        return ReadAdmission(uuid4(), scope, now, now + timedelta(seconds=MAX_READ_SECONDS))


def _hold(row, attempt, now, reason):
    # Confirmed transmission is historical fact, not downgraded by a
    # missing/conflicting later read. Preserve the first hold reason.
    if row.state == SendIntent.State.SENT:
        return
    if attempt.held_at is None:
        attempt.held_at = max(now, attempt.claimed_at, attempt.io_authorized_at or attempt.claimed_at)
        attempt.hold_reason = reason
    row.state = SendIntent.State.HELD


def _conflict(row, attempt, now):
    attempt.receipt_conflict = True
    _hold(row, attempt, now, SendAttempt.HoldReason.CONFLICT)


def record_observation(*, admission: ReadAdmission, proof: ObservedProof) -> ObservationReceipt:
    """Publish independently verified evidence under a second current check.

    Exact replay returns current minimal state, never refreshes read/send
    admission. Cross-attempt sent-object conflicts preserve original owner
    and permanently hold competing work pending explicit qualified repair.
    """
    _primary()
    if (type(admission) is not ReadAdmission or type(admission.scope) is not ReceiptScope
            or type(proof) is not ObservedProof or proof.observation_id != admission.observation_id
            or proof.identity != admission.scope.identity):
        raise ReceiptUnavailable()
    scope = admission.scope
    with transaction.atomic(using=ALIAS, durable=True):
        row, attempt, current = _current(scope.observer_id, scope.identity.intent_id, scope.identity.attempt_id)
        if current != scope:
            raise ReceiptUnavailable()
        prior = ProviderObservation.objects.using(ALIAS).filter(pk=proof.observation_id).first()
        if prior is not None:
            if (prior.attempt_id != attempt.pk or str(prior.observer_id) != current.observer_id
                    or prior.authority_sha256 != current.fingerprint
                    or prior.proof_sha256 != proof.fingerprint):
                raise ReceiptUnavailable()
            return ObservationReceipt(prior.pk, row.pk, row.state, attempt.receipt_conflict)
        now = timezone.now()
        if (not admission.issued_at <= now < admission.expires_at
                or admission.expires_at-admission.issued_at != timedelta(seconds=MAX_READ_SECONDS)
                or now < attempt.claimed_at
                or (proof.outcome != "unknown" and (attempt.io_authorized_at is None
                                                     or now < attempt.io_authorized_at))):
            raise ReceiptUnavailable()
        # No provider signal can reopen an attempt already held on a
        # contradictory receipt. A sent fact itself is never overwritten.
        if proof.outcome == "unknown":
            _hold(row, attempt, now, SendAttempt.HoldReason.UNKNOWN)
        elif proof.outcome == "accepted":
            if (attempt.queue_ref and proof.provider_ref and attempt.queue_ref != proof.provider_ref
                    or attempt.provider == "nylas" and attempt.sent_ref
                    and attempt.sent_ref != proof.provider_ref):
                _conflict(row, attempt, now)
            elif not attempt.receipt_conflict:
                attempt.accepted_at = attempt.accepted_at or now
                attempt.queue_ref = attempt.queue_ref or proof.provider_ref
                if row.state != SendIntent.State.SENT:
                    row.state = SendIntent.State.PENDING_PROVIDER
        elif attempt.provider == "nylas" and attempt.queue_ref and attempt.queue_ref != proof.provider_ref:
            _conflict(row, attempt, now)
        elif attempt.sent_ref:
            if attempt.sent_ref != proof.provider_ref:
                _conflict(row, attempt, now)
        elif not attempt.receipt_conflict:
            # SQL uniqueness, not check-then-act, owns the transmitted object.
            # Keep all other constraints/error conditions fail closed.
            try:
                with transaction.atomic(using=ALIAS):
                    attempt.sent_ref = proof.provider_ref
                    attempt.transmitted_at = now
                    attempt.save(using=ALIAS, update_fields=("sent_ref", "transmitted_at"))
            except IntegrityError as error:
                cause = error.__cause__
                if getattr(getattr(cause, "diag", None), "constraint_name", None) != "crm_mail_sent_object_one_owner":
                    raise
                attempt.sent_ref = ""
                attempt.transmitted_at = None
                _conflict(row, attempt, now)
            else:
                row.state = SendIntent.State.SENT
        attempt.save(using=ALIAS, update_fields=("accepted_at", "queue_ref", "held_at",
                                                 "hold_reason", "receipt_conflict"))
        row.save(using=ALIAS, update_fields=("state",))
        event = ProviderObservation.objects.using(ALIAS).create(
            id=proof.observation_id, attempt=attempt, observer_id=current.observer_id,
            authority_sha256=current.fingerprint, proof_sha256=proof.fingerprint,
            evidence_sha256=proof.evidence_sha256, outcome=proof.outcome,
            provider_ref=proof.provider_ref, conflict=attempt.receipt_conflict, recorded_at=now,
        )
        return ObservationReceipt(event.pk, row.pk, row.state, attempt.receipt_conflict)
