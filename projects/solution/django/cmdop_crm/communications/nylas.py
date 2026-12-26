"""First Nylas Connect Google-mailbox adapter, offline qualification only.

No default credential or network transport, no registered live account.
The host must independently qualify the actual grant/region, source target,
recipient policy and Sent folder. No Agent Accounts, Microsoft/IMAP, native
drafts, tracking, scheduling, fallback, automatic retry or delivery proof.
"""
from collections.abc import Callable
from datetime import datetime

import httpx

from .attempts import PrivateEnvelope
from .delivery import AdapterBinding, AdapterResult
from .http_transport import BoundedMailHTTP, ExchangeUnavailable
from .provider_targets import (
    ATTEMPT_HEADER, NylasPlan, canonical_digest, nylas_packet, opaque, rfc_id, uuid_text,
)
from .receipts import AttemptIdentity

ORIGINS = {"us": "https://api.us.nylas.com", "eu": "https://api.eu.nylas.com"}


def _identity(e):
    return AttemptIdentity(e.intent_id, e.attempt_id, e.mailbox_id, e.incarnation,
                           e.binding_generation, e.provider, e.physical_ref,
                           e.payload_sha256, e.provider_plan)


def _require(value):
    if not value:
        raise ExchangeUnavailable()


def _header_map(data):
    values = data.get("headers")
    _require(type(values) is list and len(values) <= 200)
    result = {}
    for item in values:
        _require(type(item) is dict and type(item.get("name")) is str
                 and type(item.get("value")) is str)
        name, value = item["name"].lower(), item["value"]
        _require(len(name) <= 200 and len(value) <= 8192)
        result.setdefault(name, []).append(value)
    return result


def _addresses(data, key):
    # The first slice admits exact ordered bare addresses. Names are not
    # part of our reviewed envelope; no address guessing or normalization.
    items = data.get(key)
    _require(type(items) is list and len(items) <= 20)
    result = []
    for item in items:
        _require(type(item) is dict and type(item.get("email")) is str
                 and 0 < len(item["email"]) <= 254
                 and all(32 < ord(ch) < 127 for ch in item["email"]))
        result.append({"email": item["email"]})
    return result


class NylasAdapter:
    def __init__(self, *, binding: AdapterBinding, grant_id: str, region: str,
                 submit_transport: Callable[[], httpx.AsyncBaseTransport],
                 read_transport: Callable[[], httpx.AsyncBaseTransport]):
        _require(type(binding) is AdapterBinding and binding.provider == "nylas"
                 and type(region) is str and region in ORIGINS and uuid_text(grant_id))
        self.binding = binding
        self._grant_id = grant_id
        self._region = region
        self._submit = BoundedMailHTTP(origin=ORIGINS[region], transport_factory=submit_transport)
        self._read = BoundedMailHTTP(origin=ORIGINS[region], transport_factory=read_transport)

    def _plan(self, identity):
        _require(type(identity) is AttemptIdentity and self.binding.matches(identity))
        plan = identity.provider_plan
        _require(type(plan) is NylasPlan)
        target = plan.target
        _require(target.matches(identity.mailbox_id, identity.incarnation, identity.binding_generation)
                 and target.grant_id == self._grant_id and target.region == self._region)
        return plan

    @property
    def _path(self):
        return ("v3", "grants", self._grant_id, "messages")

    async def submit(self, envelope: PrivateEnvelope, *, deadline: datetime) -> AdapterResult:
        identity = _identity(envelope)
        plan = self._plan(identity)
        packet = nylas_packet(plan.target, attempt_id=identity.attempt_id, sender=envelope.sender,
            to=envelope.to, cc=envelope.cc, bcc=envelope.bcc, subject=envelope.subject, body=envelope.body)
        _require(canonical_digest(packet) == plan.packet_sha256)
        response = await self._submit.request(method="POST", segments=(*self._path, "send"),
            deadline=deadline, payload=packet, idempotency_key=identity.attempt_id)
        # Even a success response is acceptance only. Reject queued Agent
        # Accounts (202) and foreign/incomplete grant/thread identities.
        data = response.data.get("data")
        _require(response.status == 200 and type(data) is dict
                 and data.get("object") == "message"
                 and data.get("grant_id") == self._grant_id
                 and data.get("thread_id") == plan.target.thread_id
                 and opaque(data.get("id")))
        return AdapterResult(identity, "accepted", response.evidence_sha256, data["id"])

    async def readback(self, identity: AttemptIdentity, *, deadline: datetime) -> AdapterResult:
        plan = self._plan(identity)
        target = plan.target
        response = await self._read.request(method="GET", segments=self._path, deadline=deadline,
            query=(("fields", "include_headers"), ("thread_id", target.thread_id),
                   ("in", target.sent_folder_id), ("limit", "20")))
        data = response.data
        # No guessed absence, partial page or selection by subject.
        rows = data.get("data")
        _require(response.status == 200 and type(rows) is list and len(rows) <= 20
                 and data.get("next_cursor") is None)
        ids = set()
        candidates = []
        for row in rows:
            _require(type(row) is dict and row.get("object") == "message"
                     and row.get("grant_id") == target.grant_id
                     and row.get("thread_id") == target.thread_id and opaque(row.get("id")))
            _require(row["id"] not in ids)
            ids.add(row["id"])
            folders = row.get("folders")
            _require(type(folders) is list and target.sent_folder_id in folders)
            headers = _header_map(row)
            markers = headers.get(ATTEMPT_HEADER.lower(), [])
            if str(identity.attempt_id) in markers:
                _require(markers == [str(identity.attempt_id)])
                candidates.append((row, headers))
        if not candidates:
            return AdapterResult(identity, "unknown", response.evidence_sha256)
        _require(len(candidates) == 1)
        row, headers = candidates[0]
        message_ids = headers.get("message-id", [])
        refs = headers.get("references", [])
        _require(len(message_ids) == 1 and rfc_id(message_ids[0])
                 and message_ids[0] != target.parent_rfc_id
                 and headers.get("in-reply-to") == [target.parent_rfc_id]
                 and len(refs) == 1 and refs[0].split()
                 and all(rfc_id(ref) for ref in refs[0].split())
                 and refs[0].split()[-1] == target.parent_rfc_id
                 and row["id"] != target.parent_id
                 and row.get("attachments") == [] and row.get("reply_to", []) == []
                 and type(row.get("subject")) is str and type(row.get("body")) is str)
        packet = {key: _addresses(row, key) for key in ("from", "to", "cc", "bcc")}
        packet.update(subject=row["subject"], body=row["body"], reply_to_message_id=target.parent_id,
                       custom_headers=[{"name": ATTEMPT_HEADER, "value": str(identity.attempt_id)}])
        fingerprint = target.fingerprint(
            to=[a["email"] for a in packet["to"]],
            cc=[a["email"] for a in packet["cc"]],
            bcc=[a["email"] for a in packet["bcc"]], subject=packet["subject"])
        _require(fingerprint == plan.target_sha256 and canonical_digest(packet) == plan.packet_sha256)
        return AdapterResult(identity, "transmitted", response.evidence_sha256, row["id"])
