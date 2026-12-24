"""Live read-only view of one production Inbox thread (the sandbox reader stays for the probes).

The body is never stored. HTML is rendered to plain text only: scripts, styles, forms, frames and images are
dropped, so nothing remote is fetched and the sender cannot see that the mail was opened. Attachments are a
count, and with the thread's source id also a list of files to open on demand (production_files). At most 20 messages and 16,000 characters each, with an honest "truncated". A 429 or timeout is
"busy" (try again later); nothing is retried here.
"""
import html
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser

from pydantic import SecretStr

from .production_files import list_files
from .production_mail import (ProviderBusy, message_sender, parse_physical_ref, provider_get, tls_transport,
                              valid_mail_text)
from .provider_targets import opaque
from .registry import MailUnavailable

MAX_MESSAGES = 20
MAX_BODY = 16000
# Ignore void elements such as embed and img without waiting for a closing tag.
_HEAD_CONTENT = frozenset({"base", "link", "meta", "noscript", "script", "style", "template", "title"})
_DROPPED = frozenset({"script", "style", "head", "title", "iframe", "object", "form", "select",
                      "textarea", "button", "noscript", "template", "svg", "canvas", "video", "audio"})
_BREAKS = frozenset({"br", "p", "div", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "table",
                     "ul", "ol", "pre", "hr"})
_SPACES = re.compile(r"[ \t ]+")
_LINES = re.compile(r"\n{3,}")


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skipped, self.href = [], [], None

    def handle_starttag(self, tag, attrs):
        # HTML can omit </head> and <body> before the first body element.
        if self.skipped == ["head"] and tag not in _HEAD_CONTENT:
            self.skipped.pop()
        if tag in _DROPPED:
            self.skipped.append(tag)
        elif self.skipped:
            return
        elif tag in _BREAKS:
            self.parts.append("\n")
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            self.href = href if href.startswith(("https://", "http://", "mailto:")) else None
            self.anchor_start = len(self.parts)

    def handle_startendtag(self, tag, attrs):
        if not self.skipped and tag in _BREAKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.skipped:
            if tag == self.skipped[-1]:
                self.skipped.pop()
            return
        if tag in _BREAKS:
            self.parts.append("\n")
        elif tag == "a" and self.href:
            text = "".join(self.parts[getattr(self, "anchor_start", len(self.parts)):]).strip()
            if text and text != self.href:
                self.parts.append(f" ({self.href})")
            self.href = None

    def handle_data(self, data):
        # Text may also start the body directly after the head metadata.
        if self.skipped == ["head"] and data.strip():
            self.skipped.pop()
        if not self.skipped:
            self.parts.append(data)


def plain_text(body: str) -> str:
    """Render an e-mail body as plain text. Never returns markup."""
    if type(body) is not str:
        return ""
    if "<" in body and ">" in body:
        parser = _Text()
        parser.feed(body)
        parser.close()
        text = "".join(parser.parts)
    else:
        text = html.unescape(body)
    text = "\n".join(_SPACES.sub(" ", line).strip() for line in text.replace("\r\n", "\n").split("\n"))
    # Anything that still looks like a tag is shown as text, never as markup.
    return _LINES.sub("\n\n", text).strip().replace("<", "‹").replace(">", "›")


@dataclass(frozen=True, slots=True)
class ThreadRead:
    state: str  # ready | busy | unavailable
    messages: tuple = ()
    truncated: bool = False


def _message(row, grant_id, thread_id, source_id=None):
    if (type(row) is not dict or row.get("grant_id") != grant_id or row.get("thread_id") != thread_id
            or not opaque(row.get("id")) or type(row.get("date")) is not int):
        raise MailUnavailable()
    name, address = message_sender(row)
    # A provider snippet is only a preview, even if this page contains every message.
    # Reject non-text values before they can look like absent content.
    content = row.get("body")
    preview = content is None or content == ""
    if preview:
        content = row.get("snippet")
    if content is None:
        content = ""
    if not valid_mail_text(content):
        raise MailUnavailable()
    body = plain_text(content)
    attachments = row.get("attachments") if type(row.get("attachments")) is list else []
    return {
        "id": row["id"],  # the provider's message id, for a draft that replies to it; not serialized
        "authorName": name or None,
        "author": address or None,
        "receivedAt": datetime.fromtimestamp(row["date"], timezone.utc).isoformat(),
        "body": body[:MAX_BODY],
        "bodyTruncated": (preview and bool(content)) or len(body) > MAX_BODY,
        "attachments": min(len(attachments), 100),
        "files": list_files(row, source_id) if source_id is not None else [],
    }


async def read_thread(*, physical_ref: str, thread_id: str, key: SecretStr, transport_factory=tls_transport,
                      source_id=None):
    """Up to 20 messages of one thread, oldest first."""
    try:
        region, grant_id = parse_physical_ref(physical_ref)
        if not opaque(thread_id):
            raise MailUnavailable()
        data = await provider_get(region=region, path=f"/v3/grants/{grant_id}/messages",
                                  query={"thread_id": thread_id, "limit": str(MAX_MESSAGES)},
                                  key=key, transport_factory=transport_factory)
        rows = data.get("data")
        if type(rows) is not list or not rows or len(rows) > MAX_MESSAGES:
            raise MailUnavailable()
        messages = sorted((_message(r, grant_id, thread_id, source_id) for r in rows), key=lambda m: m["receivedAt"])
        # Repeated IDs can disagree about the body or sender. Never pick a copy for a reply.
        if len({message["id"] for message in messages}) != len(messages):
            raise MailUnavailable()
        return ThreadRead("ready", tuple(messages), bool(data.get("next_cursor")))
    except ProviderBusy:
        return ThreadRead("busy")
    except (MailUnavailable, ValueError, OverflowError):
        return ThreadRead("unavailable")
