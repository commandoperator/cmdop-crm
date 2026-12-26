"""Exact unsent draft and human Review presentation boundary.

The authenticated host supplies actor identity and a server-verified target
from the qualified mail source adapter, never a model-selected envelope.
No public API, provider, approved/send state, or implicit model permission.
All supported writes reuse the source registry's primary transaction order.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
import json
from uuid import UUID

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import OperationalError, connections, router, transaction
from django.utils import timezone

from .models import Draft, DraftRevision, ReplySource, ReviewTicket, SendIntent
from .provider_targets import NylasTarget
from .effect_admission import EffectUnavailable, require_effect_generation
from .registry import ALIAS, SHA, MailUnavailable, ReplyAuthority, resolve_authority

MAX_BODY_CHARS = 4000
MAX_BODY_BYTES = 16000
MAX_RECIPIENTS = 20
# Provisional first-slice bound, not a selected production send policy.
MAX_REVIEW_SECONDS = 60


class DraftUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("Draft or review unavailable.")


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=True, allow_nan=False).encode("ascii")).hexdigest()


def _id(value):
    if type(value) is not UUID:
        raise DraftUnavailable()
    return value


def _number(value, *, zero=False):
    if type(value) is not int or value < (0 if zero else 1):
        raise DraftUnavailable()
    return value


def _sha(value):
    if type(value) is not str or not SHA.fullmatch(value):
        raise DraftUnavailable()
    return value


def _body(value):
    if type(value) is not str or not value.strip() or len(value) > MAX_BODY_CHARS:
        raise DraftUnavailable()
    try:
        if len(value.encode("utf-8")) > MAX_BODY_BYTES:
            raise DraftUnavailable()
    except UnicodeError:
        raise DraftUnavailable() from None
    if any(ord(ch) < 32 and ch not in "\t\n\r" or ord(ch) == 127 for ch in value):
        raise DraftUnavailable()
    return value


@dataclass(frozen=True, slots=True)
class ReplyTarget:
    """Trusted host's current verified reply target; not a request schema."""
    source_id: UUID = field(repr=False)
    source_context_sha256: str = field(repr=False)
    to: tuple[str, ...] = field(repr=False)
    cc: tuple[str, ...] = field(repr=False)
    bcc: tuple[str, ...] = field(repr=False)
    subject: str = field(repr=False)
    nylas: NylasTarget | None = field(default=None, repr=False)

    def __post_init__(self):
        _id(self.source_id)
        _sha(self.source_context_sha256)
        if self.nylas is not None and type(self.nylas) is not NylasTarget:
            raise DraftUnavailable()
        if (any(type(group) is not tuple for group in (self.to, self.cc, self.bcc))
                or not self.to or sum(map(len, (self.to, self.cc, self.bcc))) > MAX_RECIPIENTS):
            raise DraftUnavailable()
        addresses = (*self.to, *self.cc, *self.bcc)
        for address in addresses:
            if (type(address) is not str or not 0 < len(address) <= 254
                    or any(not 32 < ord(ch) < 127 for ch in address)):
                raise DraftUnavailable()
            try:
                validate_email(address)
            except ValidationError:
                raise DraftUnavailable() from None
        if len(set(address.casefold() for address in addresses)) != len(addresses):
            raise DraftUnavailable()
        if (type(self.subject) is not str or len(self.subject) > 500
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in self.subject)):
            raise DraftUnavailable()
        try:
            self.subject.encode("utf-8")
        except UnicodeError:
            raise DraftUnavailable() from None


@dataclass(frozen=True, slots=True)
class DraftReceipt:
    draft_id: UUID
    revision_id: UUID
    number: int
    payload_sha256: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class ReviewPresentation:
    ticket_id: UUID
    receipt: DraftReceipt
    expires_at: datetime
    target: ReplyTarget = field(repr=False)
    sender: str = field(repr=False)
    body: str = field(repr=False)


def _primary():
    if (connections[ALIAS].vendor != "postgresql"
            or any(router.db_for_write(m) != ALIAS for m in (Draft, DraftRevision, ReviewTicket))):
        raise DraftUnavailable()


def _authority(user_id, target, purpose):
    if type(target) is not ReplyTarget or user_id is None:
        raise DraftUnavailable()
    try:
        current = resolve_authority(user_id=user_id, source_id=target.source_id, purpose=purpose)
    except MailUnavailable:
        raise DraftUnavailable() from None
    _verify_target(current, target)
    return current


def _verify_target(current, target):
    if (type(target) is not ReplyTarget or target.source_id != current.source_id
            or target.source_context_sha256 != current.source_context_sha256):
        raise DraftUnavailable()
    fingerprint = ""
    if target.nylas is not None:
        if not target.nylas.matches(current.mailbox_id, current.incarnation, current.binding_generation):
            raise DraftUnavailable()
        fingerprint = target.nylas.fingerprint(to=target.to, cc=target.cc, bcc=target.bcc, subject=target.subject)
    if fingerprint != current.provider_target_sha256:
        raise DraftUnavailable()


def _payload(authority, target, draft_id, number, body):
    result = {
        "schema": "crm.mail.plain-reply.v1",
        "draft_id": str(draft_id), "revision": number,
        "source_id": str(authority.source_id),
        "source_context_sha256": authority.source_context_sha256,
        "sender_ref": authority.sender_ref, "from": authority.sender_address,
        "to": list(target.to), "cc": list(target.cc), "bcc": list(target.bcc),
        "subject": target.subject, "body": _body(body),
    }
    if authority.provider_target_sha256:
        result["provider_target_sha256"] = authority.provider_target_sha256
    return result


def _receipt(row):
    return DraftReceipt(row.draft_id, row.pk, row.number, row.payload_sha256)


def _lock_draft(source_id):
    return Draft.objects.using(ALIAS).select_for_update().filter(source_id=source_id).first()


def save_manual_draft(*, user_id, initial: ReplyAuthority, target: ReplyTarget,
                      expected_number: int, operation_id: UUID, body: str) -> DraftReceipt:
    """Trusted human edit; append a revision under current exact source facts.

    Model proposals have a separate existing L2/L4 admission requirement and
    must not use this manual entry as a shortcut.
    """
    _primary()
    _id(operation_id)
    _number(expected_number, zero=True)
    _body(body)
    if type(initial) is not ReplyAuthority or initial.purpose != "prepare":
        raise DraftUnavailable()
    with transaction.atomic(using=ALIAS):
        current = _authority(user_id, target, "prepare")
        if current != initial:
            raise DraftUnavailable()
        draft = _lock_draft(current.source_id)
        if draft is None:
            if expected_number:
                raise DraftUnavailable()
            draft = Draft.objects.using(ALIAS).create(source_id=current.source_id)
        prior = DraftRevision.objects.using(ALIAS).filter(draft=draft, operation_id=operation_id).first()
        if prior is not None:
            payload = _payload(current, target, draft.pk, prior.number, body)
            if (expected_number != prior.number - 1 or prior.number != draft.current_number
                    or str(prior.author_id) != current.actor_id
                    or prior.author_context_sha256 != current.context_sha256
                    or prior.payload != payload or prior.payload_sha256 != _digest(payload)):
                raise DraftUnavailable()
            return _receipt(prior)
        if draft.current_number != expected_number:
            raise DraftUnavailable()
        number = expected_number + 1
        payload = _payload(current, target, draft.pk, number, body)
        row = DraftRevision.objects.using(ALIAS).create(
            draft=draft, number=number, operation_id=operation_id, author_id=user_id,
            author_context_sha256=current.context_sha256, payload=payload, payload_sha256=_digest(payload),
        )
        draft.current_number = number
        draft.save(using=ALIAS, update_fields=("current_number",))
        return _receipt(row)


def _locked_revision(source_id, revision_id):
    draft = _lock_draft(source_id)
    if draft is None:
        raise DraftUnavailable()
    rows = DraftRevision.objects.using(ALIAS).select_for_update(of=("self",)).filter(
        draft=draft, number=draft.current_number)
    if revision_id is not None:
        rows = rows.filter(pk=_id(revision_id))
    row = rows.first()
    if row is None or type(row.payload) is not dict:
        raise DraftUnavailable()
    return row


def _verify_revision(reviewer, target, row, author):
    # A revoke/restore of the original author or a source change invalidates this revision.
    if author.context_sha256 != row.author_context_sha256:
        raise DraftUnavailable()
    expected = _payload(reviewer, target, row.draft_id, row.number, row.payload.get("body"))
    if (row.payload != expected or _digest(row.payload) != row.payload_sha256
            or row.payload_sha256 != _digest(expected)):
        raise DraftUnavailable()


def _current_revision(reviewer, target, revision_id):
    row = _locked_revision(reviewer.source_id, _id(revision_id))
    try:
        author = _revision_author(reviewer, row.author_id)
    except MailUnavailable:
        raise DraftUnavailable() from None
    _verify_target(author, target)
    _verify_revision(reviewer, target, row, author)
    return row


def _revision_author(reviewer, author_id):
    if str(author_id) != reviewer.actor_id:
        # Account rows are shared by tenants. Avoid waiting for a second account held by
        # another tenant's reviewer while holding this reviewer's account and tenant lock.
        try:
            with transaction.atomic(using=ALIAS):
                account = get_user_model()._base_manager.using(ALIAS).select_for_update(nowait=True)
                if account.filter(pk=author_id).values_list("pk", flat=True).first() is None:
                    raise DraftUnavailable()
        except OperationalError as exc:
            if getattr(exc.__cause__, "sqlstate", None) == "55P03":  # PostgreSQL lock_not_available
                raise DraftUnavailable() from None
            raise
    return resolve_authority(user_id=author_id, source_id=reviewer.source_id, purpose="prepare")


def _selected_authority(*, user_id, tenant_id, project_id, source_id, purpose) -> ReplyAuthority:
    """Resolve the actor's exact native scope on the primary before contacting the host."""
    try:
        _primary()
    except DraftUnavailable:
        raise MailUnavailable() from None
    if (router.db_for_write(SendIntent) != ALIAS
            or any(type(k) is not UUID for k in (tenant_id, project_id, source_id))):
        raise MailUnavailable()
    with transaction.atomic(using=ALIAS):
        # Reject an unrelated selector before attempting to lock its tenant or mailbox.
        if not ReplySource.objects.using(ALIAS).filter(
                pk=source_id, mailbox__tenant_id=tenant_id, route__project_id=project_id,
                route__project__tenant_id=tenant_id).exists():
            raise MailUnavailable()
        current = resolve_authority(user_id=user_id, source_id=source_id, purpose=purpose)
        if (current.tenant_id, current.project_id) != (tenant_id, project_id):
            raise MailUnavailable()
        return current


def selected_review_authority(*, user_id, tenant_id: UUID, project_id: UUID,
                              source_id: UUID) -> ReplyAuthority:
    return _selected_authority(user_id=user_id, tenant_id=tenant_id, project_id=project_id,
                               source_id=source_id, purpose="review")


def selected_prepare_authority(*, user_id, tenant_id: UUID, project_id: UUID,
                               source_id: UUID) -> ReplyAuthority:
    return _selected_authority(user_id=user_id, tenant_id=tenant_id, project_id=project_id,
                               source_id=source_id, purpose="prepare")


def save_selected_draft(*, user_id, tenant_id: UUID, project_id: UUID, source_id: UUID,
                        initial: ReplyAuthority, target: ReplyTarget, expected_number: int,
                        operation_id: UUID, body: str) -> DraftReceipt:
    """Save the person's typed reply under the host's held assignment and the caller's native-session transaction.

    The same manual entry as `save_manual_draft`, reached from the selected host: the target is the host's live
    re-read, never the request's. A source that already has a send obligation takes no further edits.
    """
    with transaction.atomic(using=ALIAS):
        writer = selected_prepare_authority(user_id=user_id, tenant_id=tenant_id,
                                            project_id=project_id, source_id=source_id)
        if type(initial) is not ReplyAuthority or writer != initial:
            raise MailUnavailable()
        if not writer.provider_target_sha256 or has_send_intent(source_id):
            raise DraftUnavailable()
        return save_manual_draft(user_id=user_id, initial=initial, target=target, expected_number=expected_number,
                                 operation_id=operation_id, body=body)


def _selected_review_context(reviewer, assignment_id):
    # Independent assignment reissue gets a fresh ID even for the same actor and target.
    if not _id(assignment_id).int:
        raise DraftUnavailable()
    return _digest({"schema": "crm.mail.selected-review-authority.v1",
                    "reviewer": reviewer.context_sha256, "assignment": str(assignment_id)})


def has_send_intent(source_id):
    # The send obligation belongs to the source, including intents for an earlier revision.
    return SendIntent.objects.using(ALIAS).filter(source_id=source_id).exclude(
        state=SendIntent.State.CANCELED).exists()


def preview_draft_revision(*, user_id, tenant_id: UUID, project_id: UUID,
                           source_id: UUID, revision_id: UUID | None = None):
    """Read the current local proposal under the same tenant lock as confirmation and dispatch.

    Supplying a revision pins the read. The host's explicit Review operation still verifies the
    current recipient target independently and owns ticket issuance.
    """
    with transaction.atomic(using=ALIAS):
        reviewer = selected_review_authority(user_id=user_id, tenant_id=tenant_id,
                                             project_id=project_id, source_id=source_id)
        unavailable = {"sourceId": str(source_id), "state": "unavailable"}
        if has_send_intent(source_id):
            return unavailable
        try:
            row = _locked_revision(source_id, revision_id)
            payload = row.payload
            if not all(type(payload.get(key)) is list for key in ("to", "cc", "bcc")):
                raise DraftUnavailable()
            # At save time the writer checked this exact envelope against the provider target.
            # Rebuild the local payload using current source, sender and provider fingerprint.
            target = ReplyTarget(source_id, reviewer.source_context_sha256, tuple(payload["to"]),
                                 tuple(payload["cc"]), tuple(payload["bcc"]), payload.get("subject"))
            author = _revision_author(reviewer, row.author_id)
            _verify_revision(reviewer, target, row, author)
        except (DraftUnavailable, MailUnavailable):
            return unavailable
        return {"sourceId": str(source_id), "state": "ready", "draft": {
            "revisionId": str(row.pk), "number": row.number,
            "sender": reviewer.sender_address, "body": payload["body"]}}


def _valid_ticket(ticket, actor_id, context_sha256, row, now):
    return (ticket is not None and str(ticket.actor_id) == actor_id
            and ticket.revision_id == row.pk and ticket.actor_context_sha256 == context_sha256
            and ticket.payload_sha256 == row.payload_sha256 and ticket.consumed_at is None
            and ticket.issued_at <= now < ticket.expires_at)


def _issue_review_ticket(*, reviewer, context_sha256, target, row, request_id, ttl_seconds):
    # resolve_authority holds the actor account row. This serializes request IDs even when
    # the same reviewer concurrently presents sources belonging to different tenants.
    ticket = ReviewTicket.objects.using(ALIAS).select_for_update().filter(
        actor_id=reviewer.actor_id, request_id=_id(request_id)).first()
    if ticket is None:
        # Quarantine permits reading. An intent requires a ticket issued in an admitted epoch.
        try:
            epoch = require_effect_generation()
        except EffectUnavailable:
            epoch = None
        now = timezone.now()
        ticket = ReviewTicket.objects.using(ALIAS).create(
            effect_generation=epoch, actor_id=reviewer.actor_id, request_id=request_id,
            revision=row, actor_context_sha256=context_sha256,
            payload_sha256=row.payload_sha256, issued_at=now,
            expires_at=now + timedelta(seconds=ttl_seconds),
        )
    if (not _valid_ticket(ticket, reviewer.actor_id, context_sha256, row, timezone.now())
            or ticket.expires_at - ticket.issued_at != timedelta(seconds=ttl_seconds)):
        raise DraftUnavailable()
    return ReviewPresentation(ticket.pk, _receipt(row), ticket.expires_at,
                              target, reviewer.sender_address, row.payload["body"])


def present_review(*, user_id, target: ReplyTarget, revision_id: UUID,
                   request_id: UUID, ttl_seconds: int = MAX_REVIEW_SECONDS) -> ReviewPresentation:
    """Explicit human review presentation; no approval or send authority.

    The authenticated host must expose only the exact returned body/envelope,
    not independently reconstruct a displayed payload. Request replay does
    not renew expiry or authorize a different revision.
    """
    _primary()
    _id(request_id)
    if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= MAX_REVIEW_SECONDS:
        raise DraftUnavailable()
    with transaction.atomic(using=ALIAS):
        reviewer = _authority(user_id, target, "review")
        row = _current_revision(reviewer, target, revision_id)
        return _issue_review_ticket(reviewer=reviewer, context_sha256=reviewer.context_sha256,
                                    target=target, row=row, request_id=request_id, ttl_seconds=ttl_seconds)


def present_selected_review(*, user_id, tenant_id: UUID, project_id: UUID, source_id: UUID,
                            initial: ReplyAuthority, target: ReplyTarget, revision_id: UUID,
                            request_id: UUID, assignment_id: UUID) -> ReviewPresentation:
    """Issue under the host's held assignment fence and caller's final native-session transaction."""
    with transaction.atomic(using=ALIAS):
        reviewer = selected_review_authority(user_id=user_id, tenant_id=tenant_id,
                                             project_id=project_id, source_id=source_id)
        if type(initial) is not ReplyAuthority or reviewer != initial:
            raise MailUnavailable()
        # The selected host presentation requires an independently registered provider target.
        if not reviewer.provider_target_sha256:
            raise DraftUnavailable()
        _verify_target(reviewer, target)
        if has_send_intent(source_id):
            raise DraftUnavailable()
        row = _current_revision(reviewer, target, revision_id)
        context_sha256 = _selected_review_context(reviewer, assignment_id)
        return _issue_review_ticket(reviewer=reviewer, context_sha256=context_sha256, target=target,
                                    row=row, request_id=request_id, ttl_seconds=MAX_REVIEW_SECONDS)


def require_confirmation_in_transaction(*, user_id, target: ReplyTarget,
                                        revision_id: UUID, ticket_id: UUID,
                                        displayed_payload_sha256: str) -> ReviewTicket:
    """Check an explicit human confirmation inside the eventual intent txn.

    Returns a locked internal ticket, not an approval receipt. Only the
    future admitted send-intent service may consume it in that SAME
    transaction while checking send authority and persisting the intent.
    There is deliberately no standalone approval/consumption method.
    """
    _primary()
    _id(ticket_id)
    _sha(displayed_payload_sha256)
    if not connections[ALIAS].in_atomic_block:
        raise DraftUnavailable()
    reviewer = _authority(user_id, target, "review")
    row = _current_revision(reviewer, target, revision_id)
    ticket = ReviewTicket.objects.using(ALIAS).select_for_update().filter(
        pk=ticket_id, actor_id=user_id,
    ).first()
    if (displayed_payload_sha256 != row.payload_sha256
            or not _valid_ticket(ticket, reviewer.actor_id, reviewer.context_sha256, row, timezone.now())):
        raise DraftUnavailable()
    return ticket
