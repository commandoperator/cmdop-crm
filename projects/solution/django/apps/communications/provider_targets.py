"""Closed provider-target and outbound-proof contract, no provider I/O.

First slice: Nylas Connect with a verified Google mailbox. The source
adapter/host must independently verify grant identity, thread, parent,
Sent folder, recipient policy and freshness. These are internal facts,
not user parameters, credentials or a permission token.
"""
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from html import escape
import json
import re
from uuid import UUID

_SHA = re.compile(r"[0-9a-f]{64}")
_OPAQUE = re.compile(r"[A-Za-z0-9_-]{1,200}")
_RFC_ID = re.compile(r"<[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+>")
ATTEMPT_HEADER = "X-CRM-Attempt"


class TargetUnavailable(ValueError):
    def __init__(self):
        super().__init__("Provider reply target unavailable.")


def canonical_digest(value):
    try:
        return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                 ensure_ascii=True, allow_nan=False).encode("ascii")).hexdigest()
    except (TypeError, ValueError, RecursionError):
        raise TargetUnavailable() from None


def opaque(value):
    return type(value) is str and bool(_OPAQUE.fullmatch(value))


def rfc_id(value):
    return type(value) is str and len(value) <= 254 and bool(_RFC_ID.fullmatch(value))


def uuid_text(value):
    try:
        return type(value) is str and str(UUID(value)) == value
    except (ValueError, TypeError):
        return False


@dataclass(frozen=True, slots=True)
class NylasTarget:
    mailbox_id: str = field(repr=False)
    incarnation: str = field(repr=False)
    binding_generation: int
    region: str
    grant_id: str = field(repr=False)
    thread_id: str = field(repr=False)
    parent_id: str = field(repr=False)
    parent_rfc_id: str = field(repr=False)
    sent_folder_id: str = field(repr=False)
    native_provider: str = "google"

    def __post_init__(self):
        if (not all(uuid_text(x) for x in (self.mailbox_id, self.incarnation, self.grant_id))
                or type(self.binding_generation) is not int or self.binding_generation < 1
                or self.region not in ("us", "eu") or self.native_provider != "google"
                or not all(opaque(x) for x in (self.thread_id, self.parent_id, self.sent_folder_id))
                or not rfc_id(self.parent_rfc_id)):
            raise TargetUnavailable()

    def matches(self, mailbox_id, incarnation, generation):
        return (self.mailbox_id, self.incarnation, self.binding_generation) == (
            str(mailbox_id), str(incarnation), generation)

    def fingerprint(self, *, to, cc, bcc, subject):
        return canonical_digest({"schema": "crm.nylas.reply-target.v1", "target": asdict(self),
                                 "to": list(to), "cc": list(cc), "bcc": list(bcc), "subject": subject})


def nylas_packet(target: NylasTarget, *, attempt_id: UUID, sender: str,
                 to, cc, bcc, subject: str, body: str):
    """Deterministic escaped plain text; no tracking, schedule, or template."""
    if type(target) is not NylasTarget or type(attempt_id) is not UUID:
        raise TargetUnavailable()
    def emails(values):
        return [{"email": address} for address in values]
    return {"from": emails((sender,)), "to": emails(to), "cc": emails(cc),
            "bcc": emails(bcc), "subject": subject, "body": "<pre>" + escape(body, quote=False) + "</pre>",
            "reply_to_message_id": target.parent_id,
            "custom_headers": [{"name": ATTEMPT_HEADER, "value": str(attempt_id)}]}


@dataclass(frozen=True, slots=True)
class NylasPlan:
    """Original attempt facts and digest, not a second private body store."""
    target: NylasTarget = field(repr=False)
    packet_sha256: str = field(repr=False)
    target_sha256: str = field(repr=False)

    def __post_init__(self):
        if (type(self.target) is not NylasTarget
                or any(type(value) is not str or not _SHA.fullmatch(value)
                       for value in (self.packet_sha256, self.target_sha256))):
            raise TargetUnavailable()

    def to_json(self):
        return {"schema": "crm.nylas.attempt.v1", **asdict(self)}

    @classmethod
    def from_json(cls, value):
        if type(value) is not dict or set(value) != {"schema", "target", "packet_sha256", "target_sha256"} or value["schema"] != "crm.nylas.attempt.v1":
            raise TargetUnavailable()
        try:
            return cls(NylasTarget(**value["target"]), value["packet_sha256"], value["target_sha256"])
        except (TypeError, ValueError):
            raise TargetUnavailable() from None


def plan_for(target, *, attempt_id, payload):
    if target is None:
        return None
    packet = nylas_packet(target, attempt_id=attempt_id, sender=payload["from"],
                         to=payload["to"], cc=payload["cc"], bcc=payload["bcc"],
                         subject=payload["subject"], body=payload["body"])
    fingerprint = target.fingerprint(to=payload["to"], cc=payload["cc"],
                                     bcc=payload["bcc"], subject=payload["subject"])
    if fingerprint != payload.get("provider_target_sha256"):
        raise TargetUnavailable()
    return NylasPlan(target, canonical_digest(packet), fingerprint)


def stored_plan(value, provider):
    if provider == "nylas":
        return NylasPlan.from_json(value)
    if value is not None:
        raise TargetUnavailable()
    return None
