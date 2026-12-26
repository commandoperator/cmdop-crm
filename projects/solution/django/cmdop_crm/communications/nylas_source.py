"""Restricted first Nylas Sandbox source inspection, never sending.

Trusted host configuration, not a browser/model schema. Inspect one
explicit Google grant and one selected new test thread. Source facts can
be recorded only as ineligible for reply; a separate qualified recipient,
consent and freshness policy must admit actual preparation. No mailbox
enumeration, external mutation, provider enrollment or production reader.
"""
import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from unicodedata import category
from uuid import UUID

import httpx
from asgiref.sync import async_to_sync, sync_to_async
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import connections, transaction
from pydantic import SecretStr

from cmdop_crm.access.models import Project

from .delivery import AdapterBinding
from .http_transport import BoundedMailHTTP, ExchangeUnavailable
from .models import MailGrant, ReplySource
from .nylas import ORIGINS, _addresses, _header_map
from .registry import ALIAS, MailUnavailable, SourceVersion, _primary, _route, observe_source
from .provider_targets import NylasTarget, canonical_digest, opaque, rfc_id, uuid_text

READ_SECONDS = 12
MAX_TEST_MESSAGE_AGE = timedelta(days=1)


class SourceUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("Nylas source unavailable.")


def _need(value):
    if not value:
        raise SourceUnavailable()


def _address(value):
    # Strict first-slice bare ASCII addresses, no alias guessing.
    if not (type(value) is str and 0 < len(value) <= 254
            and all(32 < ord(ch) < 127 and ch not in '<>,;:"()[]' for ch in value)):
        return False
    try:
        validate_email(value)
    except ValidationError:
        return False
    return True


@dataclass(frozen=True, slots=True)
class SandboxSource:
    binding: AdapterBinding = field(repr=False)
    tenant_id: UUID = field(repr=False)
    project_id: UUID = field(repr=False)
    route_id: UUID = field(repr=False)
    region: str
    grant_id: str = field(repr=False)
    mailbox_email: str = field(repr=False)
    peer_email: str = field(repr=False)
    thread_id: str = field(repr=False)
    parent_id: str = field(repr=False)
    subject: str = field(repr=False)
    # Host supplies a stable verified occurrence identity, not a new key
    # automatically minted from changing provider/grant aliases.
    occurrence_ref: str = field(repr=False)

    def __post_init__(self):
        _need(type(self.binding) is AdapterBinding and self.binding.provider == "nylas")
        _need(all(type(x) is UUID for x in (self.tenant_id, self.project_id, self.route_id,
                                           self.binding.mailbox_id, self.binding.incarnation)))
        _need(type(self.binding.generation) is int and self.binding.generation > 0
              and type(self.binding.physical_ref) is str and 0 < len(self.binding.physical_ref) <= 200)
        _need(type(self.region) is str and self.region in ORIGINS and uuid_text(self.grant_id))
        _need(_address(self.mailbox_email) and _address(self.peer_email)
              and self.mailbox_email.casefold() != self.peer_email.casefold())
        _need(all(opaque(x) for x in (self.thread_id, self.parent_id, self.occurrence_ref)))
        _need(type(self.subject) is str and 0 < len(self.subject) <= 240
              and all(32 <= ord(ch) < 127 for ch in self.subject))


def subject_text(value):
    """Production rule : any Unicode subject without control characters, bounded."""
    return (type(value) is str and 0 < len(value) <= 240 and value.strip() == value
            and all(not category(ch).startswith("C") for ch in value))


def reply_subject(subject):
    """"Re: " added once: a subject that already starts with "Re:" (any case) is kept as it is."""
    return subject if subject[:3].casefold() == "re:" else "Re: " + subject


@dataclass(frozen=True, slots=True)
class ProductionThread:
    """The host-known coordinates of one polled thread; the anchor, peer and subject come from the live read."""
    binding: AdapterBinding = field(repr=False)
    tenant_id: UUID = field(repr=False)
    project_id: UUID = field(repr=False)
    route_id: UUID = field(repr=False)
    region: str
    grant_id: str = field(repr=False)
    mailbox_email: str = field(repr=False)
    thread_id: str = field(repr=False)

    def __post_init__(self):
        _need(type(self.binding) is AdapterBinding and self.binding.provider == "nylas")
        _need(all(type(x) is UUID for x in (self.tenant_id, self.project_id, self.route_id,
                                           self.binding.mailbox_id, self.binding.incarnation)))
        _need(type(self.binding.generation) is int and self.binding.generation > 0
              and type(self.binding.physical_ref) is str and 0 < len(self.binding.physical_ref) <= 200)
        _need(type(self.region) is str and self.region in ORIGINS and uuid_text(self.grant_id))
        _need(_address(self.mailbox_email) and opaque(self.thread_id))


@dataclass(frozen=True, slots=True)
class ProductionSource:
    """One admitted production anchor (the latest incoming message of a thread), as the Sandbox source but with the
    production subject rule. Built only by `production_source.read_production_source`."""
    binding: AdapterBinding = field(repr=False)
    tenant_id: UUID = field(repr=False)
    project_id: UUID = field(repr=False)
    route_id: UUID = field(repr=False)
    region: str
    grant_id: str = field(repr=False)
    mailbox_email: str = field(repr=False)
    peer_email: str = field(repr=False)
    thread_id: str = field(repr=False)
    parent_id: str = field(repr=False)
    subject: str = field(repr=False)
    occurrence_ref: str = field(repr=False)

    def __post_init__(self):
        _need(type(self.binding) is AdapterBinding and self.binding.provider == "nylas")
        _need(all(type(x) is UUID for x in (self.tenant_id, self.project_id, self.route_id,
                                           self.binding.mailbox_id, self.binding.incarnation)))
        _need(type(self.region) is str and self.region in ORIGINS and uuid_text(self.grant_id))
        _need(_address(self.mailbox_email) and _address(self.peer_email)
              and self.mailbox_email.casefold() != self.peer_email.casefold())
        _need(all(opaque(x) for x in (self.thread_id, self.parent_id, self.occurrence_ref)))
        _need(subject_text(self.subject))


@dataclass(frozen=True, slots=True)
class SourceEvidence:
    target: NylasTarget = field(repr=False)
    source_sha256: str = field(repr=False)
    target_sha256: str = field(repr=False)
    observed_at: datetime
    # When the anchor arrived, for the reply-admission freshness rule.
    received_at: datetime


def _allowed_request(spec, request):
    """Check exact host, grant, method and query before attaching key."""
    origin = httpx.URL(ORIGINS[spec.region])
    url = request.url
    if (request.method != "GET" or url.scheme != origin.scheme
            or url.host != origin.host or url.port != origin.port
            or url.userinfo or url.fragment or request.content != b""):
        return False
    base = "/v3/grants/" + spec.grant_id
    expected = {
        base: (),
        base + "/folders": (("limit", "50"),),
        base + "/messages": (("fields", "include_basic_headers"),
                             ("thread_id", spec.thread_id), ("limit", "20")),
    }
    query = tuple(url.params.multi_items())
    return (url.path in expected and url.raw_path.split(b"?", 1)[0] == url.path.encode("ascii")
            and sorted(query) == sorted(expected[url.path])
            and request.headers.get("host") == origin.host
            and "authorization" not in request.headers and "cookie" not in request.headers
            and "proxy-authorization" not in request.headers)


class _ReadOnlyTransport(httpx.AsyncBaseTransport):
    """A per-request grant-bound key wrapper; no other outbound operations."""

    def __init__(self, spec, key, inner):
        self._spec = spec
        self._key = key
        self._inner = inner

    async def handle_async_request(self, request):
        if not _allowed_request(self._spec, request):
            raise ExchangeUnavailable()
        request.headers["Authorization"] = "Bearer " + self._key.get_secret_value()
        try:
            return await self._inner.handle_async_request(request)
        finally:
            # The credential is not retained in returned request/exception
            # objects. The underlying transport must itself be trusted.
            request.headers.pop("Authorization", None)

    async def aclose(self):
        await self._inner.aclose()


def sandbox_tls_transport():
    """Explicit trusted runtime factory, never called during import/tests."""
    return httpx.AsyncHTTPTransport(verify=True, trust_env=False, retries=0)


def _read_http(spec, key, transport_factory):
    _need(type(spec) in (SandboxSource, ProductionThread) and isinstance(key, SecretStr) and callable(transport_factory))
    value = key.get_secret_value()
    _need(0 < len(value) <= 4096 and all(32 < ord(c) < 127 for c in value))
    def factory():
        inner = transport_factory()
        if not isinstance(inner, httpx.AsyncBaseTransport):
            raise ExchangeUnavailable()
        return _ReadOnlyTransport(spec, key, inner)
    return BoundedMailHTTP(origin=ORIGINS[spec.region], transport_factory=factory)


def _grant(data, spec):
    row = data.get("data")
    _need(type(row) is dict and row.get("id") == spec.grant_id
          and row.get("provider") == "google" and row.get("grant_status") == "valid"
          and row.get("blocked") is False and row.get("email") == spec.mailbox_email)
    # Provider timestamp is an observation, not a guaranteed monotonic epoch.
    _need(type(row.get("updated_at")) is int and row["updated_at"] > 0)
    return row["updated_at"]


def _folders(data, spec):
    rows = data.get("data")
    _need(type(rows) is list and len(rows) <= 50 and data.get("next_cursor") is None)
    system = {}
    ids = set()
    for row in rows:
        _need(type(row) is dict and row.get("grant_id") == spec.grant_id
              and row.get("object") == "folder" and opaque(row.get("id"))
              and type(row.get("attributes")) is list
              and all(type(a) is str for a in row["attributes"]))
        _need(row["id"] not in ids)
        ids.add(row["id"])
        for attr in ("\\Inbox", "\\Sent", "\\Drafts", "\\Junk", "\\Trash"):
            if attr in row["attributes"]:
                _need(row.get("system_folder") is True and attr not in system)
                system[attr] = row["id"]
    _need(set(system) == {"\\Inbox", "\\Sent", "\\Drafts", "\\Junk", "\\Trash"}
          and len(set(system.values())) == 5)
    return system


def _source(data, spec, folders, now, *, max_age=MAX_TEST_MESSAGE_AGE):
    # First Sandbox proof deliberately permits a single newly received
    # message. A longer/partial/answered conversation is not an empty or
    # eligible result; full source coverage is a later policy.
    rows = data.get("data")
    _need(type(rows) is list and len(rows) == 1 and data.get("next_cursor") is None)
    row = rows[0]
    _need(type(row) is dict and row.get("object") == "message"
          and row.get("id") == spec.parent_id and row.get("thread_id") == spec.thread_id
          and row.get("grant_id") == spec.grant_id and row.get("subject") == spec.subject
          and row.get("attachments") == [] and row.get("cc") == [] and row.get("bcc") == [])
    labels = row.get("folders")
    _need(type(labels) is list and all(opaque(x) for x in labels)
          and folders["\\Inbox"] in labels
          and not set(labels).intersection(folders[k] for k in ("\\Sent", "\\Drafts", "\\Junk", "\\Trash")))
    sender = [{"email": spec.peer_email}]
    _need(_addresses(row, "from") == sender and _addresses(row, "to") == [{"email": spec.mailbox_email}]
          and _addresses(row, "reply_to") in ([], sender))
    headers = _header_map(row)
    ids = headers.get("message-id", [])
    _need(len(ids) == 1 and rfc_id(ids[0]) and not headers.get("in-reply-to")
          and not headers.get("references"))
    timestamp = row.get("date")
    _need(type(timestamp) is int and 0 < timestamp <= int(now.timestamp()))
    if max_age is not None:
        _need(int(now.timestamp()) - timestamp <= int(max_age.total_seconds()))
    body = row.get("body")
    _need(type(body) is str and 0 < len(body) <= 16000)
    try:
        encoded = body.encode("utf-8")
    except UnicodeError:
        raise SourceUnavailable() from None
    _need(len(encoded) <= 32000)
    target = NylasTarget(str(spec.binding.mailbox_id), str(spec.binding.incarnation),
        spec.binding.generation, spec.region, spec.grant_id, spec.thread_id,
        spec.parent_id, ids[0], folders["\\Sent"])
    subject = "Re: " + spec.subject
    return SourceEvidence(target, canonical_digest({
        "schema": "crm.nylas.single-source.v1", "grant": spec.grant_id, "thread": spec.thread_id,
        "parent": spec.parent_id, "message_id": ids[0], "received": timestamp,
        "from": spec.peer_email, "to": spec.mailbox_email, "subject": spec.subject,
        "body_sha256": sha256(encoded).hexdigest(), "folders": sorted(labels),
    }), target.fingerprint(to=(spec.peer_email,), cc=(), bcc=(), subject=subject), now,
        datetime.fromtimestamp(timestamp, timezone.utc))


async def _read_selected_page(spec, *, key, transport_factory, current, reserve_read, project):
    """Run the same restricted physical reads for evidence and selected-thread display."""
    http = _read_http(spec, key, transport_factory)
    deadline = datetime.now(timezone.utc) + timedelta(seconds=READ_SECONDS)

    async def get(*segments, query=()):
        _need(await current() is True)
        _need(await reserve_read() is True)
        _need(await current() is True)
        response = await http.request(method="GET", segments=("v3", "grants", spec.grant_id, *segments),
                                      deadline=deadline, query=query)
        _need(response.status == 200 and await current() is True)
        return response.data

    try:
        async with asyncio.timeout(READ_SECONDS):
            initial = _grant(await get(), spec)
            folders = _folders(await get("folders", query=(("limit", "50"),)), spec)
            raw = await get("messages", query=(("fields", "include_basic_headers"),
                ("thread_id", spec.thread_id), ("limit", "20")))
            result = project(raw, spec, folders, datetime.now(timezone.utc))
            _need(_grant(await get(), spec) == initial)
            _need(await current() is True and datetime.now(timezone.utc) < deadline)
            return result
    except (TimeoutError, ExchangeUnavailable, ValueError, UnicodeError):
        raise SourceUnavailable() from None


async def inspect_source(spec: SandboxSource, *, key: SecretStr,
                         transport_factory: Callable[[], httpx.AsyncBaseTransport],
                         current: Callable[[], Awaitable[bool]],
                         reserve_read: Callable[[], Awaitable[bool]]) -> SourceEvidence:
    """Four bounded GETs, current check and reservation per physical read.

    Grant and folder/source observations are separate external snapshots;
    repeated grant check detects observed changes, not all ABA. The host
    must establish grant-to-physical-mailbox and whole-thread read scope,
    supply real quota admission, and recheck current authority at publish.
    """
    return await _read_selected_page(spec, key=key, transport_factory=transport_factory,
                                     current=current, reserve_read=reserve_read, project=_source)


@dataclass(frozen=True, slots=True)
class _InspectionScope:
    actor_id: str = field(repr=False)
    tenant_generation: int
    route_generation: int
    send_generation: int
    grant_id: int
    grant_generation: int
    account_updated_at: datetime = field(repr=False)
    tokens_valid_after: datetime | None = field(repr=False)
    source_id: UUID | None = field(repr=False)
    source_generation: int


def _scope_in_transaction(spec, user_id, expected_generation):
    """The same tenant/mailbox/route lock as registry writers.

    This is a read-only Sandbox diagnostic route, not new source-read
    authority for an arbitrary thread in a shared customer mailbox.
    """
    _primary()
    tenant, box, route = _route(spec.tenant_id, spec.binding.mailbox_id, spec.route_id)
    _need(tenant.enabled and box.enabled and route.enabled and not route.send_enabled
          and (box.pk, box.incarnation, box.binding_generation, box.provider, box.physical_ref) == (
              spec.binding.mailbox_id, spec.binding.incarnation, spec.binding.generation,
              spec.binding.provider, spec.binding.physical_ref)
          and route.project_id == spec.project_id and route.sender_address == spec.mailbox_email
          and Project.objects.using(ALIAS).filter(pk=route.project_id, tenant=tenant, enabled=True).exists())
    user = get_user_model()._base_manager.using(ALIAS).select_for_update().filter(
        pk=user_id, is_active=True, deleted_at__isnull=True).first()
    _need(user is not None)
    grant = MailGrant.objects.using(ALIAS).select_for_update(of=("self",)).filter(
        route=route, read=True, access__project_id=route.project_id,
        access__membership__tenant=tenant, access__membership__enabled=True,
        access__membership__user_id=user.pk).first()
    _need(grant is not None)
    source = ReplySource.objects.using(ALIAS).select_for_update().filter(
        mailbox=box, occurrence_ref=spec.occurrence_ref).first()
    if source is None:
        _need(expected_generation == 0)
    else:
        # Never take ownership of a live eligible source using the
        # diagnostic path. Incomplete rechecks remain non-sendable.
        _need(source.route_id == route.pk and not source.eligible
              and source.generation == expected_generation)
    return _InspectionScope(str(user.pk), tenant.policy_generation, route.generation,
                            route.send_generation, grant.pk, grant.generation,
                            user.updated_at, user.tokens_valid_after,
                            source.pk if source else None, expected_generation)


def _scope(spec, user_id, expected_generation):
    try:
        with transaction.atomic(using=ALIAS):
            return _scope_in_transaction(spec, user_id, expected_generation)
    except MailUnavailable:
        raise SourceUnavailable() from None


def inspect_and_record(spec: SandboxSource, *, user_id, expected_generation: int,
                       key: SecretStr,
                       transport_factory: Callable[[], httpx.AsyncBaseTransport],
                       reserve_read: Callable[[], Awaitable[bool]]) -> SourceVersion:
    """Read and record only an explicitly selected synthetic Sandbox source.

    Trusted host supplies independently admitted Sandbox-only mailbox/grant
    and whole-thread read scope, current authenticated user and a physical
    read budget. The local registry independently checks current access
    before/after each GET and at the final CAS. No lock spans external I/O.
    The returned source is deliberately ineligible for draft/send; never
    infer consent or production identity from the grant response alone.
    """
    _need(type(spec) is SandboxSource and user_id is not None
          and type(expected_generation) is int and expected_generation >= 0
          and connections[ALIAS].get_autocommit() and not connections[ALIAS].in_atomic_block)
    initial = _scope(spec, user_id, expected_generation)

    async def current():
        try:
            return await sync_to_async(_scope)(spec, user_id, expected_generation) == initial
        except SourceUnavailable:
            return False

    def publish(evidence):
        with transaction.atomic(using=ALIAS, durable=True):
            _need(_scope_in_transaction(spec, user_id, expected_generation) == initial)
            if evidence is None:
                if initial.source_id is None:
                    return None
                # Preserve the previous complete provenance, but no
                # longer represent a complete current diagnostic read.
                return observe_source(tenant_id=spec.tenant_id, mailbox_id=spec.binding.mailbox_id,
                    route_id=spec.route_id, binding_generation=spec.binding.generation,
                    route_generation=initial.route_generation, expected_generation=expected_generation,
                    occurrence_ref=spec.occurrence_ref, source_revision="incomplete",
                    source_sha256="0"*64, complete=False, eligible=False)
            _need(evidence.observed_at <= datetime.now(timezone.utc)
                  < evidence.observed_at + timedelta(seconds=READ_SECONDS))
            return observe_source(tenant_id=spec.tenant_id, mailbox_id=spec.binding.mailbox_id,
                route_id=spec.route_id, binding_generation=spec.binding.generation,
                route_generation=initial.route_generation, expected_generation=expected_generation,
                occurrence_ref=spec.occurrence_ref, source_revision=evidence.source_sha256,
                source_sha256=evidence.source_sha256, complete=True, eligible=False,
                provider_target_sha256=evidence.target_sha256)

    try:
        evidence = async_to_sync(inspect_source)(spec, key=key, transport_factory=transport_factory,
                                                current=current, reserve_read=reserve_read)
    except SourceUnavailable:
        # Only the same still-current read scope can hold its own prior
        # diagnostic projection. A late/revoked read cannot change it.
        try:
            publish(None)
        except (SourceUnavailable, MailUnavailable):
            pass
        raise
    try:
        return publish(evidence)
    except MailUnavailable:
        raise SourceUnavailable() from None
