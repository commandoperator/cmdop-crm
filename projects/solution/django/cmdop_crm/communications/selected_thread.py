"""Read the complete bounded Nylas Sandbox conversation selected by the authenticated host."""
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import partial
from hmac import compare_digest
from html import escape, unescape
from typing import TypedDict
from unicodedata import category

import httpx
from pydantic import SecretStr

from .nylas import _addresses, _header_map
from .nylas_source import SandboxSource, _need, _read_selected_page, _source
from .provider_targets import opaque, rfc_id
from .registry import SHA


class ThreadMessage(TypedDict):
    author: str
    receivedAt: str
    body: str


@dataclass(frozen=True, slots=True, repr=False)
class _Message:
    provider_id: str
    rfc_id: str
    parent: str | None
    references: tuple[str, ...]
    received: int
    author: str
    body: str


def _text(value):
    # The CRM sender uses this exact reversible encoding for its plain-text messages.
    _need(type(value) is str and 0 < len(value) <= 16000 and len(value.encode("utf-8")) <= 32000)
    if value.startswith("<pre>") and value.endswith("</pre>"):
        payload = value[5:-6]
        text = unescape(payload)
        _need(escape(text, quote=False) == payload)
    else:
        _need("<" not in value and ">" not in value and unescape(value) == value)
        text = value
    _need(text.strip() and all(ch in "\r\n\t" or not category(ch).startswith("C") for ch in text))
    return text


def _message(row, spec, folders, now):
    _need(type(row) is dict and row.get("object") == "message" and opaque(row.get("id"))
          and row.get("grant_id") == spec.grant_id and row.get("thread_id") == spec.thread_id
          and row.get("attachments") == [] and row.get("cc") == [] and row.get("bcc") == [])
    labels = row.get("folders")
    _need(type(labels) is list and all(opaque(label) for label in labels))
    sender = _addresses(row, "from")
    recipient = _addresses(row, "to")
    peer, mailbox = [{"email": spec.peer_email}], [{"email": spec.mailbox_email}]
    if sender == peer and recipient == mailbox:
        expected_folder = folders["\\Inbox"]
    else:
        _need(sender == mailbox and recipient == peer)
        expected_folder = folders["\\Sent"]
    _need(set(labels).intersection(folders.values()) == {expected_folder}
          and _addresses(row, "reply_to") in ([], sender))
    headers = _header_map(row)
    ids = headers.get("message-id", [])
    _need(len(ids) == 1 and rfc_id(ids[0]))
    parents = headers.get("in-reply-to", [])
    refs = headers.get("references", [])
    if row["id"] == spec.parent_id:
        _need(not parents and not refs)
    else:
        _need(len(parents) == 1 and rfc_id(parents[0]))
    _need(len(refs) <= 1)
    references = tuple(refs[0].split()) if refs else ()
    _need(not refs or (references and all(rfc_id(ref) for ref in references)))
    received = row.get("date")
    _need(type(received) is int and 0 < received <= int(now.timestamp()))
    return _Message(row["id"], ids[0], parents[0] if parents else None, references,
                    received, sender[0]["email"], _text(row.get("body")))


def _thread(page, spec, folders, now, *, source_sha256, target_sha256):
    rows = page.get("data")
    _need(type(rows) is list and 0 < len(rows) <= 20 and page.get("next_cursor") is None)
    anchors = [row for row in rows if type(row) is dict and row.get("id") == spec.parent_id]
    # The registered anchor can age between reads. The live body and target must still match it.
    evidence = _source({"data": anchors}, spec, folders, now, max_age=None)
    _need(compare_digest(evidence.source_sha256, source_sha256)
          and compare_digest(evidence.target_sha256, target_sha256))

    messages = [_message(row, spec, folders, now) for row in rows]
    by_rfc = {msg.rfc_id: msg for msg in messages}
    _need(len(by_rfc) == len(messages) == len({msg.provider_id for msg in messages}))
    ordered = []
    for msg in messages:
        # A reply must lead back to the selected anchor through this same complete page.
        lineage = []
        item = msg
        while item.parent is not None:
            _need(item.parent in by_rfc and item.parent not in lineage)
            parent = by_rfc[item.parent]
            _need(parent.received <= item.received)
            lineage.append(item.parent)
            item = parent
        _need(item.provider_id == spec.parent_id)
        if msg.references:
            _need(msg.references == tuple(reversed(lineage)))
        # The provider date has second resolution. Preserve ancestry on ties.
        ordered.append((msg.received, len(lineage), msg.provider_id, msg))
    return tuple(ThreadMessage(author=msg.author, body=msg.body,
                               receivedAt=datetime.fromtimestamp(msg.received, timezone.utc)
                                                  .isoformat().replace("+00:00", "Z"))
                 for _, _, _, msg in sorted(ordered))


async def read_selected_thread(spec: SandboxSource, *, source_sha256: str, target_sha256: str,
                               key: SecretStr, transport_factory: Callable[[], httpx.AsyncBaseTransport],
                               current: Callable[[], Awaitable[bool]],
                               reserve_read: Callable[[], Awaitable[bool]]) -> tuple[ThreadMessage, ...]:
    """Return one complete page for a host-authorized mailbox/thread or raise SourceUnavailable."""
    _need(all(type(value) is str and SHA.fullmatch(value) for value in (source_sha256, target_sha256)))
    project = partial(_thread, source_sha256=source_sha256, target_sha256=target_sha256)
    return await _read_selected_page(spec, key=key, transport_factory=transport_factory,
                                     current=current, reserve_read=reserve_read, project=project)
