"""Production mail: the owner's read-only mailbox binding and the Inbox poller.

Read only. The poller reads a bounded number of Inbox pages since the cutover, records each thread as a
never-eligible ReplySource (a reply needs its own admission read) and keeps a ThreadSummary
(sender, subject, snippet) for the Inbox list. Message bodies are not stored; production_thread reads them live.
Logs carry counts and thread-id hash prefixes only.
"""
import asyncio
import logging
import math
import re
import time
import unicodedata
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import partial
from hashlib import sha256
from urllib.parse import quote
from uuid import UUID

import httpx
from asgiref.sync import async_to_sync, sync_to_async
from django.apps import apps
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from pydantic import SecretStr

from cmdop_crm.access.models import Membership, ProjectAccess

from .models import Mailbox, MailGrant, MailRoute, ReplySource, ThreadSummary
from .nylas import ORIGINS
from .own_addresses import arrived_at, clean_aliases, is_own
from .provider_targets import canonical_digest, opaque, uuid_text
from .registry import (
    ALIAS, MailUnavailable, configure_binding, configure_sender, observe_source, register_mailbox, register_route,
    set_mail_grant,
)

# The worker configures only the crm.mailpoll logger at INFO.
log = logging.getLogger("crm.mailpoll.inbox")

PROVIDER = "nylas"
REQUEST_SECONDS = 10
# Google gives one mailbox a quota per minute: 6,000 units for Google projects since May 2026, where a full
# thread read costs 120. If a page reads every thread in full, 50 threads spend that whole minute and page two
# gets 429. 20 threads every 30 seconds stay at 4,800, with room for a conversation opened in the Inbox.
PAGE_SIZE = 20
PAGE_PAUSE_SECONDS = 30
# A pass reads `pages` pages. While the last one still brings a thread the CRM does not have, it reads on up to here,
# so mail that came during an outage is not left behind the window.
MAX_PAGES = 10
# Gmail categories that are not read: only the primary Inbox is.
# Gmail's own sorting. A letter it calls an update or a promotion is left out, unless it went to an address of ours that is named by itself.
SORTED_AWAY = frozenset({"CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "CATEGORY_UPDATES", "CATEGORY_FORUMS"})
SKIPPED_FOLDERS = frozenset({"SPAM", "TRASH", "DRAFT"})
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SURROGATE = re.compile(r"[\ud800-\udfff]")


def physical_ref(region: str, grant_id: str) -> str:
    if region not in ORIGINS or not uuid_text(grant_id):
        raise MailUnavailable()
    return f"{PROVIDER}:{region}:{grant_id}"


def parse_physical_ref(value: str) -> tuple[str, str]:
    provider, _, rest = value.partition(":")
    region, _, grant_id = rest.partition(":")
    if provider != PROVIDER or region not in ORIGINS or not uuid_text(grant_id):
        raise MailUnavailable()
    return region, grant_id


def _owner_access(owner_user_id):
    memberships = list(Membership.objects.using(ALIAS).filter(user_id=owner_user_id, enabled=True,
                                                              tenant__enabled=True)[:2])
    if len(memberships) != 1:
        raise MailUnavailable()
    accesses = list(ProjectAccess.objects.using(ALIAS).filter(
        membership=memberships[0], project__enabled=True, project__tenant_id=memberships[0].tenant_id)[:2])
    if len(accesses) != 1:
        raise MailUnavailable()
    return memberships[0].tenant_id, accesses[0]


def bind_owner_mailbox(*, owner_user_id, grant_id: str, mailbox_email: str, region: str, aliases: dict | None = None) -> bool:
    """Idempotent trusted step: one read-only route from the owner's mailbox to the owner's only project.

    Returns True when anything was created or turned on. Never grants prepare, review, send or receipt reads.
    """
    validate_email(mailbox_email)
    with transaction.atomic(using=ALIAS):
        tenant_id, access = _owner_access(owner_user_id)
        return _bind_read_only(tenant_id, access, grant_id, mailbox_email, region, aliases)


def bind_organization_mailbox(*, member_user_id, project_id, grant_id: str, mailbox_email: str, region: str, aliases: dict | None = None) -> bool:
    """Idempotent trusted step for a deployment with several organizations: one read-only route from a mailbox to
    one project, for one member of that project's organization. The organization comes from the project, never from
    the caller; a mailbox already registered in another organization is refused, so one inbox never feeds two.
    """
    validate_email(mailbox_email)
    with transaction.atomic(using=ALIAS):
        access = (ProjectAccess.objects.using(ALIAS).select_related("membership", "project")
                  .filter(membership__user_id=member_user_id, membership__enabled=True,
                          membership__tenant__enabled=True, project_id=project_id, project__enabled=True).first())
        if access is None or access.project.tenant_id != access.membership.tenant_id:
            raise MailUnavailable()
        return _bind_read_only(access.project.tenant_id, access, grant_id, mailbox_email, region, aliases)


def _bind_read_only(tenant_id, access, grant_id, mailbox_email, region, aliases=None):
    # Without `aliases` those a mailbox already has stay as they are.
    aliases = None if aliases is None else clean_aliases(aliases)
    ref = physical_ref(region, grant_id)
    changed = not Mailbox.objects.using(ALIAS).filter(tenant_id=tenant_id, provider=PROVIDER,
                                                      physical_ref=ref, enabled=True).exists()
    binding = register_mailbox(tenant_id=tenant_id, provider=PROVIDER, physical_ref=ref)
    if not binding.enabled:
        binding = configure_binding(tenant_id=tenant_id, mailbox_id=binding.mailbox_id,
                                    expected_generation=binding.generation, enabled=True)
    route = register_route(tenant_id=tenant_id, mailbox_id=binding.mailbox_id, project_id=access.project_id)
    row = MailRoute.objects.using(ALIAS).get(pk=route.route_id)
    if (row.enabled, row.sender_ref, row.sender_address) != (True, grant_id, mailbox_email):
        changed = True
        configure_sender(tenant_id=tenant_id, mailbox_id=binding.mailbox_id, route_id=route.route_id,
                         expected_generation=route.generation, enabled=True,
                         sender_ref=grant_id, sender_address=mailbox_email)
    if aliases is not None and row.aliases != aliases:
        changed = True
        MailRoute.objects.using(ALIAS).filter(pk=row.pk).update(aliases=aliases)
    grant = MailGrant.objects.using(ALIAS).filter(route_id=route.route_id, access=access).first()
    wanted = (True, False, False, False, False)
    if grant is None or (grant.read, grant.prepare, grant.review, grant.send, grant.receipt_read) != wanted:
        changed = True
        set_mail_grant(tenant_id=tenant_id, mailbox_id=binding.mailbox_id, route_id=route.route_id,
                       access_id=access.pk, expected_generation=0 if grant is None else grant.generation,
                       read=True, prepare=False, review=False, send=False, receipt_read=False)
    return changed


def name_mailbox(*, region: str, grant_id: str, aliases: dict) -> bool:
    """Trusted step: the other addresses of a mailbox that is already bound, and nothing else about it. True when that changed something."""
    wanted = clean_aliases(aliases)
    with transaction.atomic(using=ALIAS):
        route = MailRoute.objects.using(ALIAS).get(mailbox__provider=PROVIDER, mailbox__physical_ref=physical_ref(region, grant_id))
        return route.aliases != wanted and bool(MailRoute.objects.using(ALIAS).filter(pk=route.pk).update(aliases=wanted))


class ProviderBusy(Exception):
    """429, 5xx or no answer in time: the caller backs off; nothing is retried in a loop here.

    `reason` says which, for the log: "429", "503" and the like, "timeout" or "network"; never the key or the URL."""

    def __init__(self, reason="unknown"):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class PolledMailbox:
    tenant_id: UUID
    mailbox_id: UUID
    route_id: UUID
    region: str
    grant_id: str
    mailbox_email: str
    binding_generation: int
    route_generation: int
    aliases: dict = field(default_factory=dict)


def _active_routes():
    return MailRoute.objects.using(ALIAS).filter(
        enabled=True, mailbox__enabled=True, mailbox__provider=PROVIDER, mailbox__tenant__enabled=True,
        project__enabled=True)


def poll_routes() -> tuple[list[PolledMailbox], int]:
    """Take a snapshot before the network read. Count bad routes without exposing their values."""
    boxes, invalid = [], 0
    for route in _active_routes().select_related("mailbox", "project").only(
            "mailbox__tenant_id", "mailbox__physical_ref", "mailbox__binding_generation", "sender_address",
            "aliases", "generation", "project__tenant_id"):
        mailbox = route.mailbox
        try:
            region, grant_id = parse_physical_ref(mailbox.physical_ref)
            if route.project.tenant_id != mailbox.tenant_id:
                raise MailUnavailable()
        except MailUnavailable:
            invalid += 1
            continue
        boxes.append(PolledMailbox(mailbox.tenant_id, mailbox.pk, route.pk, region, grant_id, route.sender_address,
                                   mailbox.binding_generation, route.generation, route.aliases))
    return boxes, invalid


def polled_mailboxes() -> list[PolledMailbox]:
    boxes, invalid = poll_routes()
    if invalid:
        raise MailUnavailable()
    return boxes


def require_poll_route(box: PolledMailbox):
    """Even an empty or entirely unchanged page must still belong to the original connection."""
    if not _active_routes().filter(
            pk=box.route_id, generation=box.route_generation, project__tenant_id=box.tenant_id,
            mailbox_id=box.mailbox_id, mailbox__tenant_id=box.tenant_id,
            mailbox__binding_generation=box.binding_generation,
            mailbox__physical_ref=physical_ref(box.region, box.grant_id)).exists():
        raise MailUnavailable()


def tls_transport():
    return httpx.AsyncHTTPTransport(verify=True, trust_env=False, retries=0)


@asynccontextmanager
async def _closing_http(resource):
    """Only report a close failure if the operation itself succeeded."""
    try:
        yield resource
    except BaseException:
        with suppress(httpx.HTTPError):
            await resource.aclose()
        raise
    else:
        await resource.aclose()


async def provider_get(*, region: str, path: str, query: dict, key: SecretStr, transport_factory=tls_transport):
    """One bounded GET to the Nylas origin of the mailbox's region; the key never leaves this request."""
    if region not in ORIGINS or not path.startswith("/v3/grants/"):
        raise MailUnavailable()
    headers = {"Authorization": "Bearer " + key.get_secret_value(), "Accept": "application/json"}
    response = None
    try:
        client = httpx.AsyncClient(base_url=ORIGINS[region], transport=transport_factory(),
                                   timeout=REQUEST_SECONDS, follow_redirects=False)
        async with _closing_http(client):
            request = client.build_request("GET", path, params=query, headers=headers)
            async with _closing_http(await client.send(request, stream=True)) as response:
                if response.status_code == 200:
                    await response.aread()
    except httpx.HTTPError as exc:
        # A known refusal is final even if closing the stream fails. In particular,
        # never turn a shared 429 into a per-mailbox transport failure.
        if response is None or response.status_code == 200:
            raise ProviderBusy("timeout" if isinstance(exc, httpx.TimeoutException) else "network") from None
    if response.status_code == 429 or response.status_code >= 500:
        raise ProviderBusy(str(response.status_code))
    if response.status_code != 200:
        raise MailUnavailable()
    try:
        data = response.json()
    except (ValueError, RecursionError):
        raise MailUnavailable() from None
    if type(data) is not dict:
        raise MailUnavailable()
    return data


async def list_inbox_threads(box: PolledMailbox, *, key: SecretStr, since: datetime, pages: int,
                             transport_factory=tls_transport, on_page=None, on_end=None) -> list[dict]:
    """Collect the bounded read, or pass each validated page to the synchronous poller as it arrives.

    A later failure still propagates for backoff. The next pass starts at the newest page again.
    `on_page` returns true when the page held a thread that was not stored yet. `on_end` is called only when the provider
    said there is nothing more, so every thread of the Inbox was seen.
    """
    threads, cursor = [], None
    seen = set()
    page = 0
    while page < pages:
        page += 1
        if page > 1:
            await asyncio.sleep(PAGE_PAUSE_SECONDS)
        query = {"in": "INBOX", "latest_message_after": str(int(since.timestamp())), "limit": str(PAGE_SIZE)}
        if cursor:
            query["page_token"] = cursor
        # A scheduled pass snapshots every mailbox up front. The route can change
        # while an earlier mailbox is read, or during the pause after the previous page.
        # Keep the response and write checks too. Never hold a DB lock over HTTP.
        try:
            await sync_to_async(require_poll_route)(box)
        except MailUnavailable:
            log.warning("mailpoll inbox page=%d failed (route changed)", page)
            raise
        try:
            data = await provider_get(region=box.region, path=f"/v3/grants/{box.grant_id}/threads", query=query,
                                      key=key, transport_factory=transport_factory)
        except ProviderBusy as exc:
            log.warning("mailpoll inbox page=%d failed (%s)", page, exc.reason)
            raise
        except httpx.InvalidURL:
            # A provider cursor can exceed the HTTP client's URL bound.
            log.warning("mailpoll inbox page=%d failed (invalid URL)", page)
            raise MailUnavailable() from None
        except MailUnavailable:
            log.warning("mailpoll inbox page=%d failed (response)", page)
            raise
        rows = data.get("data")
        if type(rows) is not list or len(rows) > PAGE_SIZE:
            log.warning("mailpoll inbox page=%d failed (rows)", page)
            raise MailUnavailable()
        if on_page is None:
            threads.extend(rows)
        elif await sync_to_async(on_page)(rows) and page == pages < MAX_PAGES:
            pages += 1
        # A valid page is durable even if the provider cannot tell us where to continue.
        cursor = data.get("next_cursor")
        if cursor is None:
            break
        if type(cursor) is not str or not cursor.strip() or not cursor.isprintable():
            log.warning("mailpoll inbox page=%d failed (invalid cursor)", page)
            raise MailUnavailable()
        if cursor in seen:
            log.warning("mailpoll inbox page=%d failed (repeated cursor)", page)
            raise MailUnavailable()
        seen.add(cursor)
        if page == pages:
            # This is the configured bounded poll, not a claim that the Inbox was exhausted.
            log.info("mailpoll inbox page_limit=%d more=true", page)
    if cursor is None and on_end is not None:
        await sync_to_async(on_end)()
    return threads


def valid_mail_text(value) -> bool:
    """Escaped unpaired surrogates decode from JSON but cannot reach PostgreSQL or the UTF-8 response."""
    return type(value) is str and not _SURROGATE.search(value)


def _clean(value, limit):
    if value is None:
        return ""
    if not valid_mail_text(value):
        raise MailUnavailable()
    value = _CONTROL.sub("", unicodedata.normalize("NFC", value)).replace("\r", " ").replace("\n", " ").strip()
    return value[:limit]


def _email(value):
    if value is None:
        return ""
    if not valid_mail_text(value):
        raise MailUnavailable()
    # This address is an identity in People. Never remove controls or truncate it to fit.
    value = unicodedata.normalize("NFC", value).strip(" ")
    if len(value) > 254 or not value.isprintable():
        return ""
    try:
        validate_email(value)
    except ValidationError:
        return ""
    return value


def _first_recipient(message):
    people = message.get("to")
    if type(people) is not list or not people or type(people[0]) is not dict:
        return "", ""
    return _clean(people[0].get("name"), 200), _email(people[0].get("email"))


def _recipients(message):
    """Every readable address of To and Cc, in their order. Only our own aliases are looked for among them; nobody else's is kept."""
    people = [person for name in ("to", "cc") if type(message.get(name)) is list for person in message[name][:100]]
    return tuple(address for person in people if type(person) is dict and (address := _email(person.get("email"))))


def _to_a_named_address(thread, box) -> bool:
    """Whether an exact alias of the mailbox (not a whole domain) takes part in this conversation, so also after our own answer."""
    named = {alias for alias in box.aliases if not alias.startswith("@")}
    newest = thread.get("latest_draft_or_message")
    groups = [thread.get("participants"), *((newest.get(name) for name in ("from", "to", "cc")) if type(newest) is dict else ())]
    return bool(named) and any(type(person) is dict and type(person.get("email")) is str and person["email"].strip().lower() in named
                               for people in groups if type(people) is list for person in people[:100])


def message_sender(message):
    """Thread participants include recipients and previous authors. Only one explicit From identifies a sender."""
    people = message.get("from")
    if type(people) is not list or len(people) != 1 or type(people[0]) is not dict:
        return "", ""
    return _clean(people[0].get("name"), 200), _email(people[0].get("email"))


@dataclass(frozen=True, slots=True)
class ThreadFacts:
    thread_id: str
    message_ids: tuple[str, ...]
    latest: int
    sender_name: str
    sender_email: str
    subject: str
    snippet: str
    unread: bool
    to_name: str = ""  # the first person the newest message went to
    to_email: str = ""
    drafted: bool = False  # the newest item is an unsent draft, so the provider named no sender and may show the draft's words
    sent_to: tuple[str, ...] = ()  # everyone in To and Cc of the newest message


class WrongGrant(MailUnavailable):
    """A response row explicitly belongs to a different mailbox."""


def thread_facts(thread, box: PolledMailbox, since: datetime) -> ThreadFacts | None:
    """Return None only for intentional exclusions. An unreadable row leaves the poll incomplete."""
    if type(thread) is not dict:
        raise MailUnavailable()
    # An explicit grant conflict invalidates the cursor even on a malformed
    # or filtered row. Check it before deciding whether to keep the thread.
    embedded = thread.get("latest_draft_or_message")
    if "grant_id" in thread and thread["grant_id"] != box.grant_id:
        raise WrongGrant()
    if isinstance(embedded, dict) and "grant_id" in embedded and embedded["grant_id"] != box.grant_id:
        raise WrongGrant()
    if "grant_id" not in thread or thread.get("object", "thread") != "thread":
        raise MailUnavailable()
    folders = thread.get("folders")
    if type(folders) is not list or not all(type(f) is str for f in folders):
        raise MailUnavailable()
    if "INBOX" not in folders or SKIPPED_FOLDERS.intersection(folders):
        return None
    if SORTED_AWAY.intersection(folders) and not _to_a_named_address(thread, box):
        return None
    latest = thread.get("latest_message_received_date")
    if type(latest) is not int:
        raise MailUnavailable()
    try:
        datetime.fromtimestamp(latest, timezone.utc)
    except (ValueError, OverflowError, OSError):
        raise MailUnavailable() from None
    if latest < int(since.timestamp()):
        return None
    ids = thread.get("message_ids")
    if (not opaque(thread.get("id")) or type(ids) is not list or not 1 <= len(ids) <= 1000
            or not all(opaque(i) for i in ids) or len(set(ids)) != len(ids)):
        raise MailUnavailable()
    # An optional embedded message can supply the sender. Its identifiers, when
    # present, must agree with this thread. A draft has its own separate ID.
    if isinstance(embedded, dict):
        if "thread_id" in embedded and embedded["thread_id"] != thread["id"]:
            raise MailUnavailable()
        if embedded.get("object") == "message" and "id" in embedded and embedded["id"] not in ids:
            raise MailUnavailable()
    unread = thread.get("unread", False)
    if type(unread) is not bool:
        raise MailUnavailable()
    name, email, to, sent_to = "", "", ("", ""), ()
    if isinstance(embedded, dict) and embedded.get("object") == "message":
        name, email = message_sender(embedded)
        to, sent_to = _first_recipient(embedded), _recipients(embedded)
    return ThreadFacts(thread["id"], tuple(ids), latest, name, email, _clean(thread.get("subject"), 240),
                       _clean(thread.get("snippet"), 200), unread, *to, isinstance(embedded, dict) and embedded.get("object") == "draft", sent_to)


# One pass asks the mailbox about at most this many conversations, after the usual pause. With two pages that is 5,400 units in a minute, and leaves
# room for a conversation somebody opens at the same moment.
ASK_PER_PASS = 5
# One that did not turn out to have left is asked about again after this long.
ASK_AGAIN_SECONDS = 6 * 3600
# After this many answers that say nothing (two days; a conversation deleted for good answers 404 for ever) it is left to the reader's "Done".
ASK_AT_MOST = 8


@dataclass(slots=True)
class Absence:
    """What the complete reads of one mailbox did not show, kept by the poller between its passes."""
    before: frozenset = frozenset()
    not_until: dict = field(default_factory=dict)
    unclear: dict = field(default_factory=dict)


def absent_threads(box: PolledMailbox, seen: set[str], known: Absence, since: datetime) -> list[tuple]:
    """Stored conversations two complete reads of the Inbox in a row did not show, the newest first: the ones to ask about.

    One read can miss a conversation that moves up while the pages are read. The provider applies `since`, so a conversation older
    than it was not asked for and is not absent.
    """
    require_poll_route(box)
    rows = ThreadSummary.objects.using(ALIAS).filter(mailbox_id=box.mailbox_id, source__route_id=box.route_id, in_inbox=True,
                                                     latest_message_at__gte=since).order_by("-latest_message_at", "pk")
    absent = [(pk, thread) for pk, thread in rows.values_list("pk", "source__occurrence_ref") if thread not in seen]
    before, known.before = known.before, frozenset(pk for pk, _ in absent)
    known.not_until = {pk: at for pk, at in known.not_until.items() if pk in known.before}
    known.unclear = {pk: times for pk, times in known.unclear.items() if pk in known.before}
    now = time.monotonic()
    return [(pk, thread) for pk, thread in absent if pk in before and known.not_until.get(pk, 0) <= now][:ASK_PER_PASS]


async def in_mailbox_inbox(box: PolledMailbox, thread_id: str, *, key: SecretStr, transport_factory=tls_transport) -> bool | None:
    """What the mailbox itself says about one conversation: whether it is in the Inbox. None: it gave no clear answer."""
    try:
        data = await provider_get(region=box.region, path=f"/v3/grants/{box.grant_id}/threads/{quote(thread_id, safe='')}", query={}, key=key,
                                  transport_factory=transport_factory)
    except ProviderBusy:
        raise
    except MailUnavailable:
        return None
    thread = data.get("data")
    if type(thread) is not dict or thread.get("id") != thread_id or thread.get("grant_id") != box.grant_id:
        return None
    folders = thread.get("folders")
    return "INBOX" in folders if type(folders) is list and folders and all(type(f) is str for f in folders) else None


def leave_inbox(box: PolledMailbox, key: SecretStr, seen: set[str], known: Absence, since: datetime, transport_factory=tls_transport) -> dict:
    """Take conversations out of the queues that the owner archived or deleted in the mailbox. Returns counts.

    A list that does not show a conversation is only a hint: it can be cut short, or read another folder. Each one leaves on the
    mailbox's own word about it, a few per pass, so an empty or wrong list takes nothing away. Nothing is deleted: it stays in All mail,
    and `record_thread` puts it back when the Inbox shows it again.
    """
    counts = {"left": 0, "still": 0, "unclear": 0}
    asked = absent_threads(box, seen, known, since)
    if not asked:
        return counts

    async def answers():
        await asyncio.sleep(PAGE_PAUSE_SECONDS)
        for pk, thread_id in asked:
            yield pk, await in_mailbox_inbox(box, thread_id, key=key, transport_factory=transport_factory)

    async def collect():
        return [found async for found in answers()]
    found = async_to_sync(collect)()
    # The connection may have changed while the mailbox answered.
    require_poll_route(box)
    gone = [pk for pk, inside in found if inside is False]
    counts["left"] = ThreadSummary.objects.using(ALIAS).filter(pk__in=gone).update(in_inbox=False)
    for pk, inside in found:
        if inside is not False:
            counts["still" if inside else "unclear"] += 1
            known.not_until[pk] = time.monotonic() + ASK_AGAIN_SECONDS
            known.unclear[pk] = 0 if inside else known.unclear.get(pk, 0) + 1
            if known.unclear[pk] == ASK_AT_MOST:
                known.not_until[pk] = math.inf
                log.info("a conversation absent from the inbox list is not asked about any more: no clear answer %d times", ASK_AT_MOST)
    return counts


def thread_hash(thread_id: str) -> str:
    return sha256(thread_id.encode()).hexdigest()[:12]


def _reply_to_deals(box: PolledMailbox, route_row, facts: ThreadFacts, latest_at) -> None:
    """Their reply moves and reschedules their open deals. Sales trouble never stops the poll:
    a savepoint keeps the thread recorded and the reason is logged without the address."""
    from cmdop_crm.crm.apps.sales.intake_actor import record_reply
    key = f"{facts.thread_id}:{facts.message_ids[-1] if facts.message_ids else facts.latest}"
    try:
        with transaction.atomic(using=ALIAS):
            record_reply(tenant_id=box.tenant_id, project_id=route_row.project_id, sender_email=facts.sender_email,
                         on=latest_at.date(), message_key=key)
    except Exception as error:  # noqa: BLE001 - logged and skipped; the next revision tries again
        log.warning("mailpoll reply-to-deals skipped thread=%s: %s", thread_hash(facts.thread_id),
                    type(error).__name__)


def _party(box: PolledMailbox, facts: ThreadFacts, current) -> dict:
    """Whom our newest message waits for: the one who wrote before it, or else its first recipient. Empty when it is not ours."""
    own = partial(is_own, account=box.mailbox_email, aliases=box.aliases)
    if not own(facts.sender_email):
        return dict(party_name="", party_email="")
    if current is not None and current.sender_email and not own(current.sender_email):
        return dict(party_name=current.sender_name, party_email=current.sender_email)
    if current is not None and current.party_email:
        return dict(party_name=current.party_name, party_email=current.party_email)
    return dict(party_name="", party_email="") if own(facts.to_email) else dict(party_name=facts.to_name, party_email=facts.to_email)


def _alias(box: PolledMailbox, facts: ThreadFacts, current) -> str:
    """Which alias the conversation came to. A letter that names none (a copy, a hidden recipient) or is ours keeps what was known."""
    known = current.alias if current is not None else ""
    if is_own(facts.sender_email, box.mailbox_email, box.aliases):
        return known or arrived_at((facts.sender_email,), box.aliases)
    return arrived_at(facts.sent_to, box.aliases) or known


def record_thread(box: PolledMailbox, facts: ThreadFacts) -> str:
    """Keep the newest observation when provider pages overlap, including on a later retry."""
    latest_at = datetime.fromtimestamp(facts.latest, timezone.utc)
    summary = dict(sender_name=facts.sender_name, sender_email=facts.sender_email, subject=facts.subject,
                   snippet=facts.snippet, latest_message_at=latest_at, message_count=len(facts.message_ids),
                   unread=facts.unread, in_inbox=True)
    with transaction.atomic(using=ALIAS):
        source = ReplySource.objects.using(ALIAS).filter(mailbox_id=box.mailbox_id,
                                                         occurrence_ref=facts.thread_id).first()
        current = ThreadSummary.objects.using(ALIAS).filter(source=source).first() if source else None
        if source is not None and source.route_id != box.route_id:
            raise MailUnavailable()
        if current is not None and latest_at < current.latest_message_at:
            return "older"
        if facts.drafted and current is not None and (latest_at, len(facts.message_ids)) == (current.latest_message_at, current.message_count):
            # An answer begun in the mailbox: the messages are the same, so who wrote last and what they said is too.
            summary.update(sender_name=current.sender_name, sender_email=current.sender_email, snippet=current.snippet,
                           party_name=current.party_name, party_email=current.party_email, alias=current.alias)
        else:
            summary.update(_party(box, facts, current), alias=_alias(box, facts, current))
        same_summary = current is not None and all(getattr(current, k) == v for k, v in summary.items())
        # A separate live reply read owns its own evidence. Its digest covers more than the Inbox list.
        if same_summary and source.source_revision == source.source_sha256:
            return "same"
        digest = canonical_digest({"schema": "crm.nylas.inbox-thread.v1", "grant": box.grant_id,
                                   "thread": facts.thread_id, "messages": list(facts.message_ids),
                                   "latest": facts.latest})
        # A message can be replaced within the same second without changing the count or the snippet.
        # Preserve legacy timestamp:count revisions for unchanged messages, including flag-only updates.
        same_messages = source is not None and source.source_sha256 == digest
        if same_summary and same_messages:
            return "same"
        revision = source.source_revision if same_messages else f"inbox:{digest}"
        # observe_source rechecks the original generations under the registry locks.
        route_row = MailRoute.objects.using(ALIAS).filter(pk=box.route_id, generation=box.route_generation).first()
        if route_row is None:
            raise MailUnavailable()
        version = observe_source(
            tenant_id=box.tenant_id, mailbox_id=box.mailbox_id, route_id=box.route_id,
            binding_generation=box.binding_generation, route_generation=box.route_generation,
            expected_generation=source.generation if source else 0, occurrence_ref=facts.thread_id,
            source_revision=revision, source_sha256=digest,
            provider_target_sha256=canonical_digest({"schema": "crm.nylas.inbox-target.v1",
                                                     "grant": box.grant_id, "thread": facts.thread_id}),
            # Never eligible from the poll, even with send on: a reply needs its own live admission read whose
            # fingerprints the review host checks; the poll's thread digest is not that.
            complete=True, eligible=False)
        if same_summary:
            # Invalidate the old draft without re-emitting a reply for an unchanged summary.
            return "updated"
        ThreadSummary.objects.using(ALIAS).update_or_create(
            source_id=version.source_id, defaults={"mailbox_id": box.mailbox_id, **summary})
        ours = is_own(facts.sender_email, route_row.sender_address, route_row.aliases)
        # The core Inbox runs without the optional deal and event models.
        if facts.sender_email and not ours and apps.is_installed("cmdop_crm.crm.apps.sales"):
            # A reply came in: once per thread revision, with no text; readers of this route see it.
            from cmdop_crm.crm.apps.sales.events import emit
            emit(project_id=route_row.project_id, kind="reply_received", ref=version.source_id,
                 dedupe=f"{version.source_id}:{facts.latest}", at=latest_at, route_id=route_row.pk)
            _reply_to_deals(box, route_row, facts, latest_at)
        return "updated" if source else "new"
