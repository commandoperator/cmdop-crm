"""Production reply source: the read on Reply that turns a polled thread into a reply source.

The Sandbox inspector (`nylas_source`) admits only a single fresh message. Production threads are longer, carry Cc and
attachments and Unicode subjects. When the operator presses Reply the host runs one bounded live read of the thread
(the same four GETs, same read-only transport) and applies the production policy :

- The anchor is the latest message of the thread. It must be in the Inbox (not Sent, Drafts, Junk or Trash) and come
  from someone other than the mailbox. A thread whose latest message is ours is not owed a reply (`NotOwed`).
- The reply goes to the anchor's sender only: one From address, Reply-To empty or the same address (a different
  Reply-To is refused, not silently ignored), and the mailbox must be among its To or Cc. No reply-all, no Cc or Bcc.
- Any thread length the bounded read can see whole (one page of at most 20 messages); attachments in the source are
  allowed and never forwarded; any Unicode subject without control characters, "Re: " added once; no age limit.
- The source digest covers every message of the thread (id, date) and the anchor's facts, so a new message, an edit or
  a move changes it, and a later review sees "changed".

`read_production_source` only records the source as complete and not eligible, and only while the route's send switch
is on. Eligibility stays with `inquiry_contacts.admission.admit_reply_source` (person, consent, actor). Nothing is sent
and no provider state is changed here.
"""
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256

import httpx
from asgiref.sync import async_to_sync, sync_to_async
from django.contrib.auth import get_user_model
from django.db import connections, transaction
from pydantic import SecretStr

from cmdop_crm.access.models import Project

from .models import MailGrant, ReplySource
from .nylas import _addresses, _header_map
from .nylas_source import (
    READ_SECONDS, ProductionSource, ProductionThread, SourceEvidence, SourceUnavailable, _address, _need,
    _read_selected_page, reply_subject, subject_text,
)
from .provider_targets import NylasTarget, canonical_digest, opaque, rfc_id
from .registry import ALIAS, MailUnavailable, SourceVersion, _primary, _route, observe_source

MAX_THREAD = 20


class NotOwed(SourceUnavailable):
    """The thread's latest message is ours (or there is nothing to answer): no reply is owed."""


class SwitchOff(SourceUnavailable):
    """The route's send switch is off: production never prepares a reply source."""


@dataclass(frozen=True, slots=True)
class ProductionRead:
    spec: ProductionSource
    evidence: SourceEvidence
    source: SourceVersion


def _row(row, thread, now):
    _need(type(row) is dict and row.get("object") == "message" and opaque(row.get("id"))
          and row.get("grant_id") == thread.grant_id and row.get("thread_id") == thread.thread_id)
    labels = row.get("folders")
    _need(type(labels) is list and all(opaque(label) for label in labels))
    ids = _header_map(row).get("message-id", [])
    _need(len(ids) == 1 and rfc_id(ids[0]))
    date = row.get("date")
    _need(type(date) is int and 0 < date <= int(now.timestamp()))
    return ids[0], date


def production_anchor(page, thread: ProductionThread, folders, now):
    """Project one complete page under the production policy into (source spec, evidence). Raises NotOwed or
    SourceUnavailable; never returns a partial result."""
    _need(type(thread) is ProductionThread)
    rows = page.get("data")
    _need(type(rows) is list and 0 < len(rows) <= MAX_THREAD and page.get("next_cursor") is None)
    facts = [(_row(row, thread, now), row) for row in rows]
    _need(len({row["id"] for _, row in facts}) == len({rfc for (rfc, _), _ in facts}) == len(facts))
    latest = max(date for (_, date), _ in facts)
    newest = [item for item in facts if item[0][1] == latest]
    # Two messages in the same second: the order is unknown, so the anchor is unknown.
    _need(len(newest) == 1)
    (message_id, received), anchor = newest[0]

    mailbox = thread.mailbox_email.casefold()
    sender = _addresses(anchor, "from")
    _need(len(sender) == 1)
    if sender[0]["email"].casefold() == mailbox:
        raise NotOwed()
    peer = sender[0]["email"]
    _need(_address(peer))
    labels = anchor["folders"]
    _need(folders["\\Inbox"] in labels
          and not set(labels).intersection(folders[k] for k in ("\\Sent", "\\Drafts", "\\Junk", "\\Trash")))
    _need(_addresses(anchor, "reply_to") in ([], sender))
    audience = _addresses(anchor, "to") + _addresses(anchor, "cc")
    _need(any(item["email"].casefold() == mailbox for item in audience))
    subject = anchor.get("subject")
    _need(subject_text(subject))
    body = anchor.get("body")
    _need(type(body) is str and 0 < len(body) <= 16000)
    try:
        encoded = body.encode("utf-8")
    except UnicodeError:
        raise SourceUnavailable() from None
    _need(len(encoded) <= 32000)

    spec = ProductionSource(
        binding=thread.binding, tenant_id=thread.tenant_id, project_id=thread.project_id, route_id=thread.route_id,
        region=thread.region, grant_id=thread.grant_id, mailbox_email=thread.mailbox_email, peer_email=peer,
        thread_id=thread.thread_id, parent_id=anchor["id"], subject=subject,
        # Stable across reads and aliases: the anchor's own RFC Message-ID, never a provider alias.
        occurrence_ref="nylas-" + sha256(message_id.encode("ascii")).hexdigest())
    target = NylasTarget(str(thread.binding.mailbox_id), str(thread.binding.incarnation), thread.binding.generation,
                         thread.region, thread.grant_id, thread.thread_id, anchor["id"], message_id,
                         folders["\\Sent"])
    digest = canonical_digest({
        "schema": "crm.nylas.reply-source.v1", "grant": thread.grant_id, "thread": thread.thread_id,
        "parent": anchor["id"], "message_id": message_id, "received": received, "from": peer,
        "to": thread.mailbox_email, "subject": subject, "body_sha256": sha256(encoded).hexdigest(),
        "folders": sorted(labels), "messages": sorted([row["id"], date] for (_, date), row in facts),
    })
    evidence = SourceEvidence(target, digest,
                              target.fingerprint(to=(peer,), cc=(), bcc=(), subject=reply_subject(subject)),
                              now, datetime.fromtimestamp(received, timezone.utc))
    return spec, evidence


def _scope_in_transaction(thread, user_id):
    """Route lock as the registry writers take it; the send switch must be on and the actor may read and prepare."""
    _primary()
    tenant, box, route = _route(thread.tenant_id, thread.binding.mailbox_id, thread.route_id)
    if not route.send_enabled:
        raise SwitchOff()
    _need(tenant.enabled and box.enabled and route.enabled
          and (box.pk, box.incarnation, box.binding_generation, box.provider, box.physical_ref) == (
              thread.binding.mailbox_id, thread.binding.incarnation, thread.binding.generation,
              thread.binding.provider, thread.binding.physical_ref)
          and route.project_id == thread.project_id and route.sender_address == thread.mailbox_email
          and Project.objects.using(ALIAS).filter(pk=route.project_id, tenant=tenant, enabled=True).exists())
    user = get_user_model()._base_manager.using(ALIAS).select_for_update().filter(
        pk=user_id, is_active=True, deleted_at__isnull=True).first()
    _need(user is not None)
    grant = MailGrant.objects.using(ALIAS).select_for_update(of=("self",)).filter(
        route=route, read=True, prepare=True, access__project_id=route.project_id,
        access__membership__tenant=tenant, access__membership__enabled=True,
        access__membership__user_id=user.pk).first()
    _need(grant is not None)
    return (str(user.pk), tenant.policy_generation, route.generation, route.send_generation, grant.pk,
            grant.generation, user.updated_at, user.tokens_valid_after)


def _scope(thread, user_id):
    try:
        with transaction.atomic(using=ALIAS):
            return _scope_in_transaction(thread, user_id)
    except MailUnavailable:
        raise SourceUnavailable() from None


def read_production_source(thread: ProductionThread, *, user_id, key: SecretStr,
                           transport_factory: Callable[[], httpx.AsyncBaseTransport],
                           reserve_read: Callable[[], Awaitable[bool]]) -> ProductionRead:
    """Read the thread on Reply and record its anchor as a complete, not yet eligible source.

    The scope (switch on, route, actor) is checked before the read, before and after every GET, and again at the
    final write; no lock spans the provider I/O. An already admitted source with the same digests is returned as it is;
    any other change records the new facts and leaves the source ineligible until the admission runs again.
    """
    _need(type(thread) is ProductionThread and user_id is not None
          and connections[ALIAS].get_autocommit() and not connections[ALIAS].in_atomic_block)
    initial = _scope(thread, user_id)

    async def current():
        try:
            return await sync_to_async(_scope)(thread, user_id) == initial
        except SourceUnavailable:
            return False

    spec, evidence = async_to_sync(_read_selected_page)(
        thread, key=key, transport_factory=transport_factory, current=current, reserve_read=reserve_read,
        project=production_anchor)
    try:
        with transaction.atomic(using=ALIAS, durable=True):
            _need(_scope_in_transaction(thread, user_id) == initial)
            _need(evidence.observed_at <= datetime.now(timezone.utc)
                  < evidence.observed_at + timedelta(seconds=READ_SECONDS))
            row = ReplySource.objects.using(ALIAS).select_for_update().filter(
                mailbox_id=thread.binding.mailbox_id, occurrence_ref=spec.occurrence_ref).first()
            if row is not None:
                _need(row.route_id == thread.route_id)
                if (row.eligible and row.complete and row.source_sha256 == evidence.source_sha256
                        and row.provider_target_sha256 == evidence.target_sha256):
                    return ProductionRead(spec, evidence, SourceVersion(row.pk, row.generation))
            version = observe_source(
                tenant_id=thread.tenant_id, mailbox_id=thread.binding.mailbox_id, route_id=thread.route_id,
                binding_generation=thread.binding.generation, route_generation=initial[2],
                expected_generation=row.generation if row is not None else 0, occurrence_ref=spec.occurrence_ref,
                source_revision=evidence.source_sha256, source_sha256=evidence.source_sha256,
                complete=True, eligible=False, provider_target_sha256=evidence.target_sha256)
    except MailUnavailable:
        raise SourceUnavailable() from None
    return ProductionRead(spec, evidence, version)
