"""Files clients send by mail (conversation-files F1–F3): listed with the live thread read, opened on demand.

Nothing is stored: a file is streamed from the provider when it is opened. The browser never sees
a provider id it could change: each listed file carries a `ref` signed over its thread, message, attachment and size.
Opening a file is two steps, so the file is served from a separate cookieless origin:

1. the signed-in page asks for a link (`issue_link`): Django checks the reader's mail grant for the thread now and signs
   a one-use token for 60 seconds;
2. the files origin redeems it (`redeem_link`) with its service secret; Django checks the grant again, streams the
   bytes and writes its own headers. Nothing of the provider's headers reaches the browser.

What a real read showed: the list gives `id`, `content_type`, `size`, `is_inline` and not always a
name; the download answers 200 directly, gzip-encoded, so the cap counts decoded bytes and never trusts
`Content-Length`; the name arrives only in the download's `Content-Disposition`.
"""
import re
import secrets
import unicodedata
from dataclasses import dataclass
from urllib.parse import quote
from uuid import UUID

import httpx
from django.core import signing
from django.core.cache import cache

from .nylas import ORIGINS
from .production_mail import parse_physical_ref, valid_mail_text
from .provider_targets import opaque
from .registry import MailUnavailable

MAX_FILES = 100
FILE_CAP = 25 * 1024 * 1024
LINK_SECONDS = 60
READ_SECONDS = 30
_REF_SALT = "crm.mail.file-ref.v1"
_LINK_SALT = "crm.mail.file-link.v1"
_NAME = 120
_CONTROLS = re.compile(r"[\x00-\x1f\x7f​-‏‪-‮⁦-⁩]")
_KINDS = {
    "png": ("image/png", "Image"), "jpeg": ("image/jpeg", "Image"), "gif": ("image/gif", "Image"),
    "webp": ("image/webp", "Image"), "pdf": ("application/pdf", "PDF file"),
}
_DECLARED = (("image/", "Image"), ("application/pdf", "PDF file"), ("text/html", "HTML file"),
             ("text/", "Text file"), ("application/zip", "Archive"), ("audio/", "Audio"), ("video/", "Video"))


class FileGone(Exception):
    """The provider no longer has this file (a stale ref)."""


class FileBusy(Exception):
    """429, 5xx or a timeout: try again later."""


class FileTooLarge(Exception):
    pass


def clean_name(name) -> str:
    """A file name safe to show and to send in a header: no controls, no path, no direction marks, bounded."""
    if not valid_mail_text(name):
        return ""
    name = unicodedata.normalize("NFC", _CONTROLS.sub("", name)).replace("\\", "/").rsplit("/", 1)[-1].strip(" .")
    return name[:_NAME].strip()


def kind_label(content_type) -> str:
    declared = content_type.split(";", 1)[0].strip().lower() if type(content_type) is str else ""
    return next((label for prefix, label in _DECLARED if declared.startswith(prefix)), "File")


def make_ref(source_id: UUID, message_id: str, attachment_id: str, size: int, name: str = "") -> str:
    return signing.dumps({"s": str(source_id), "m": message_id, "a": attachment_id, "z": size, "n": name},
                         salt=_REF_SALT, compress=True)


@dataclass(frozen=True, slots=True)
class FileRef:
    source_id: UUID
    message_id: str
    attachment_id: str
    size: int
    name: str = ""


def read_ref(ref, source_id: UUID) -> FileRef:
    """The ref's file, bound to this thread. A ref from another thread or a changed ref is refused."""
    if type(ref) is not str or not 0 < len(ref) <= 1024:
        raise MailUnavailable()
    try:
        data = signing.loads(ref, salt=_REF_SALT)
    except signing.BadSignature:
        raise MailUnavailable() from None
    if (type(data) is not dict or data.get("s") != str(source_id) or not opaque(data.get("m"))
            or not opaque(data.get("a")) or type(data.get("z")) is not int or data["z"] < 0):
        raise MailUnavailable()
    name = data.get("n", "")
    return FileRef(source_id, data["m"], data["a"], data["z"], clean_name(name) if type(name) is str else "")


def list_files(row: dict, source_id: UUID) -> list:
    """The message's files as the reader may open them. Inline parts (signature logos, `cid:` images) are left out."""
    items = row.get("attachments") if type(row.get("attachments")) is list else []
    files = []
    for item in items[:MAX_FILES]:
        if (type(item) is not dict or item.get("is_inline") is True or item.get("content_id")
                or not opaque(item.get("id")) or type(item.get("size")) is not int or item["size"] < 0):
            continue
        name = clean_name(item.get("filename"))
        files.append({"ref": make_ref(source_id, row["id"], item["id"], item["size"], name),
                      "name": name or kind_label(item.get("content_type")), "named": bool(name),
                      "size": item["size"], "kind": kind_label(item.get("content_type")),
                      "tooLarge": item["size"] > FILE_CAP})
    return files


# The link -----------------------------------------------------------------------------------------------------------

def issue_link(*, origin: str, tenant_id: UUID, project_id: UUID, source_id: UUID, user_id, ref: str) -> str:
    """A one-use link on the files origin, valid for LINK_SECONDS. The caller has just checked the reader's grant."""
    read_ref(ref, source_id)
    token = signing.dumps({"t": str(tenant_id), "p": str(project_id), "s": str(source_id), "u": str(user_id),
                           "r": ref, "n": secrets.token_urlsafe(16)}, salt=_LINK_SALT, compress=True)
    return f"{origin.rstrip('/')}/f/{token}"


@dataclass(frozen=True, slots=True)
class Redeemed:
    tenant_id: UUID
    project_id: UUID
    source_id: UUID
    user_id: str
    file: FileRef


def redeem_link(token) -> Redeemed:
    """Once, within LINK_SECONDS. A second use, an old or a changed token is refused alike."""
    if type(token) is not str or not 0 < len(token) <= 2048:
        raise MailUnavailable()
    try:
        data = signing.loads(token, salt=_LINK_SALT, max_age=LINK_SECONDS)
        tenant_id, project_id, source_id = UUID(data["t"]), UUID(data["p"]), UUID(data["s"])
        nonce, user_id, ref = data["n"], data["u"], data["r"]
    except (signing.BadSignature, KeyError, TypeError, ValueError):
        raise MailUnavailable() from None
    if type(nonce) is not str or type(user_id) is not str:
        raise MailUnavailable()
    file = read_ref(ref, source_id)
    if not cache.add("crm:mail-file-link:" + nonce, 1, LINK_SECONDS * 2):
        raise MailUnavailable()
    return Redeemed(tenant_id, project_id, source_id, user_id, file)


# The bytes ----------------------------------------------------------------------------------------------------------

def sniff(head: bytes) -> str | None:
    """A kind the browser may show in place, from the bytes themselves; None means download."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head.startswith(b"%PDF-"):
        return "pdf"
    return None


def _disposition_name(header: str) -> str:
    match = re.search(r'filename="?([^";]+)"?', header or "")
    return clean_name(match.group(1)) if match else ""


def sync_tls_transport():
    return httpx.HTTPTransport(verify=True, trust_env=False, retries=0)


@dataclass
class OpenFile:
    kind: str | None
    content_type: str
    name: str
    chunks: object  # iterator of bytes, the first chunk included; closes the provider read when done


def open_file(*, physical_ref: str, file: FileRef, key, transport_factory=sync_tls_transport) -> OpenFile:
    """Start one bounded provider read. The decoded bytes are counted and cut at FILE_CAP mid-stream."""
    if file.size > FILE_CAP:
        raise FileTooLarge()
    region, grant_id = parse_physical_ref(physical_ref)
    client = httpx.Client(base_url=ORIGINS[region], transport=transport_factory(), follow_redirects=False,
                          timeout=httpx.Timeout(READ_SECONDS, connect=10))
    try:
        response = client.send(client.build_request(
            "GET", f"/v3/grants/{grant_id}/attachments/{file.attachment_id}/download",
            params={"message_id": file.message_id},
            headers={"Authorization": "Bearer " + key.get_secret_value(), "Accept": "*/*"}), stream=True)
    except httpx.HTTPError:
        client.close()
        raise FileBusy() from None
    status = response.status_code
    if status != 200:
        response.close()
        client.close()
        if status == 404:
            raise FileGone()
        if status == 429 or status >= 500:
            raise FileBusy()
        raise MailUnavailable()  # a redirect included: the provider path does not redirect
    stream = response.iter_bytes()
    try:
        first = next(stream, b"")
    except httpx.HTTPError:
        response.close()
        client.close()
        raise FileBusy() from None
    name = _disposition_name(response.headers.get("content-disposition", ""))

    def chunks():
        total = 0
        try:
            for chunk in _chain(first, stream):
                total += len(chunk)
                if total > FILE_CAP:
                    return  # cut: the browser sees a short file, never more than the cap
                yield chunk
        except httpx.HTTPError:
            return
        finally:
            response.close()
            client.close()

    kind = sniff(first[:16])
    content_type = _KINDS[kind][0] if kind else "application/octet-stream"
    return OpenFile(kind, content_type, name, chunks())


def _chain(first, rest):
    if first:
        yield first
    yield from rest


def response_headers(opened: OpenFile, fallback_name: str) -> dict:
    """Our headers only. Images show in place, sandboxed; a PDF shows in place unsandboxed (the browsers' viewers
    refuse a sandboxed document) on the separate files origin; everything else downloads, HTML and SVG included."""
    name = opened.name or fallback_name or "file"
    ascii_name = name.encode("ascii", "ignore").decode().replace('"', "") or "file"
    inline = opened.kind is not None
    headers = {
        "Content-Type": opened.content_type,
        "Content-Disposition": f"{'inline' if inline else 'attachment'}; filename=\"{ascii_name}\"; "
                               f"filename*=UTF-8''{_quote(name)}",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
        "Referrer-Policy": "no-referrer",
    }
    if opened.kind != "pdf":
        headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return headers


def _quote(value: str) -> str:
    return quote(value, safe="")
