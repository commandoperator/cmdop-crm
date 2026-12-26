"""Project selection for the inbox that can open an explicitly linked contact."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
import re
from uuid import UUID, uuid5

from django.apps import apps
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.db.models.functions import Lower
from django.utils import timezone

from cmdop_crm.access.directory import directory_grants, tenant_directory_grants
from cmdop_crm.access.models import Membership
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.communications.own_addresses import alias_name, is_own
from cmdop_crm.communications.registry import (
    ALIAS, MailUnavailable, project_mail_read_grants, project_reply_obligations, project_source_observations,
    tenant_mail_read_grants,
)

from .models import InquiryContact, MutedSender, ThreadDone
from .queue import queue_of


def _add_facts(digest, *facts):
    # List boundaries and full-precision account timestamps are part of the revision.
    digest.update(json.dumps([str(value) for value in facts], separators=(",", ":")).encode("ascii"))
    digest.update(b"\n")


def _workspace_mail_grants(user_id, tenant_id, project_id):
    tenant, actor, mail = project_mail_read_grants(user_id=user_id, tenant_id=tenant_id, project_id=project_id)
    try:
        directory = directory_grants(actor_id=actor.pk, tenant_id=tenant.pk, project_id=project_id)
    except AccessUnavailable:
        raise MailUnavailable() from None
    return tenant, actor, mail.filter(access_id__in=directory.values("pk"))


def read_workspace_inbox_access(*, user_id, tenant_id, project_id):
    """Issue selection metadata. Every individual inquiry still needs its own server-side read."""
    with transaction.atomic(using=ALIAS):
        tenant, actor, admitted = _workspace_mail_grants(user_id, tenant_id, project_id)
        # No source, contact, message or routes list is read into the response. A newly admitted project can be empty.
        grants = admitted.order_by("pk").values_list(
            "pk", "access_id", "generation", "route_id", "route__generation", "route__mailbox_id",
            "route__mailbox__incarnation", "route__mailbox__binding_generation",
        ).iterator(chunk_size=256)
        first = next(grants, None)
        if first is None:
            raise MailUnavailable()
        revision = sha256()
        _add_facts(revision, "inbox-v1", actor.pk, tenant.pk, project_id, tenant.policy_generation,
                   actor.updated_at, actor.tokens_valid_after)
        _add_facts(revision, *first)
        for grant in grants:
            _add_facts(revision, *grant)
        return {"viewerId": str(actor.pk), "tenantId": str(tenant.pk), "projectId": str(project_id),
                "viewId": "inbox", "accessRevision": revision.hexdigest()}



SETTINGS_MAILBOX_LIMIT = 10


SETTINGS_MUTED_LIMIT = 100


def read_workspace_mail_settings(*, user_id, tenant_id, project_id):
    """The viewer's own mail settings in one project: the mailboxes they already read, never a credential.

    Only routes this operator may read in this project are listed (enabled mailbox and route, mail read and directory
    read grants). Other members are not listed: there is no member-read grant yet, so the team is the viewer alone.
    Review before every send is fixed on and automatic sending is fixed off in this product.
    """
    with transaction.atomic(using=ALIAS):
        tenant, actor, grants = _workspace_mail_grants(user_id, tenant_id, project_id)
        rows = list(grants.order_by("route__mailbox_id", "route_id").values(
            "send", "route__send_enabled", "route__sender_address", "route__mailbox__provider",
        )[:SETTINGS_MAILBOX_LIMIT + 1])
        if not rows:
            raise MailUnavailable()
        muted = list(MutedSender.objects.using(ALIAS).filter(tenant_id=tenant.pk, project_id=project_id, muted=True).order_by(
            "-changed_at", "pk").values("id", "address", "changed_at")[:SETTINGS_MUTED_LIMIT + 1])
        name = (actor.get_full_name() if hasattr(actor, "get_full_name") else "") or ""
        return {
            "viewerId": str(actor.pk), "tenantId": str(tenant.pk), "projectId": str(project_id),
            "truncated": len(rows) > SETTINGS_MAILBOX_LIMIT,
            "mailboxes": [{
                "provider": row["route__mailbox__provider"],
                "address": row["route__sender_address"] or None,
                "read": True,
                "send": bool(row["send"] and row["route__send_enabled"]),
                "sending": "open" if row["route__send_enabled"] else "stopped",
            } for row in rows[:SETTINGS_MAILBOX_LIMIT]],
            "viewer": {"name": name.strip()[:200] or None, "email": actor.email or None},
            "review": "always", "automatic": "off",
            "muted": [{"id": str(row["id"]), "address": row["address"], "since": row["changed_at"]} for row in muted[:SETTINGS_MUTED_LIMIT]],
            "mutedTruncated": len(muted) > SETTINGS_MUTED_LIMIT,
        }


INBOX_PAGE_SIZE = 25


def list_workspace_inbox_projects(*, user_id, tenant_id, after=None):
    """Return one current, UUID-ordered page without exposing an inventory outside the selected tenant."""
    if after is not None and type(after) is not UUID:
        raise ValueError("Invalid project cursor.")
    with transaction.atomic(using=ALIAS):
        tenant, actor, mail = tenant_mail_read_grants(user_id=user_id, tenant_id=tenant_id)
        if not Membership.objects.using(ALIAS).filter(tenant=tenant, user=actor, enabled=True).exists():
            raise MailUnavailable()
        try:
            directory = tenant_directory_grants(actor_id=actor.pk, tenant_id=tenant.pk)
        except AccessUnavailable:
            raise MailUnavailable() from None
        # One ProjectAccess per actor/project: every directory-granted project is listed once, and says whether
        # a readable mail route serves it. Additional readable routes do not multiply a project row.
        projects = directory.annotate(mail_connected=Exists(mail.filter(access_id=OuterRef("pk"))))
        if after is not None:
            projects = projects.filter(project_id__gt=after)
        fields = projects.order_by("project_id").values_list("project_id", "project__display_name", "mail_connected")
        rows = list(fields[:INBOX_PAGE_SIZE + 1])
        page = rows[:INBOX_PAGE_SIZE]
        return {
            "tenantId": str(tenant.pk), "viewerId": str(actor.pk),
            "projects": [{"projectId": str(pk), "displayName": (name or "").strip() or None, "mailConnected": mail}
                         for pk, name, mail in page],
            "nextCursor": str(page[-1][0]) if len(rows) > INBOX_PAGE_SIZE else None,
        }


MEMBER_PROJECTS_LIMIT = 200


def list_member_projects(*, user_id, tenant_ids, limit=MEMBER_PROJECTS_LIMIT):
    """`(rows, truncated)`: the projects this person may open in these organizations, by name, and what opens in each.

    For the project switcher. The rows come from the grants the pages check themselves; a row opens nothing by itself.
    """
    found = []
    for tenant_id in tenant_ids:
        with transaction.atomic(using=ALIAS):
            try:
                tenant, actor, mail = tenant_mail_read_grants(user_id=user_id, tenant_id=tenant_id)
                directory = tenant_directory_grants(actor_id=actor.pk, tenant_id=tenant.pk)
            except (MailUnavailable, AccessUnavailable):
                continue
            if not Membership.objects.using(ALIAS).filter(tenant=tenant, user=actor, enabled=True).exists():
                continue
            rows = (directory.annotate(mail_connected=Exists(mail.filter(access_id=OuterRef("pk"))))
                    .order_by("project__display_name", "project_id")
                    .values_list("project_id", "project__display_name", "mail_connected", "sales_read"))
            found += [{"projectId": str(pk), "tenantId": str(tenant.pk), "name": (name or "").strip(), "mail": has_mail, "sales": sales}
                      for pk, name, has_mail, sales in rows[:limit + 1]]
        if len(found) > limit:
            return found[:limit], True
    return found, False


def list_workspace_inbox_inquiries(*, user_id, tenant_id, project_id, after=None):
    """Current registered inbound sources on routes this operator can read in the selected Inbox."""
    if after is not None and type(after) is not UUID:
        raise ValueError("Invalid inquiry cursor.")
    with transaction.atomic(using=ALIAS):
        tenant, actor, grants = _workspace_mail_grants(user_id, tenant_id, project_id)
        if not grants.exists():
            raise MailUnavailable()
        rows = project_source_observations(tenant=tenant, project_id=project_id, grants=grants,
                                           after=after, limit=INBOX_PAGE_SIZE + 1)
        page = rows[:INBOX_PAGE_SIZE]
        return {"tenantId": str(tenant.pk), "projectId": str(project_id), "viewerId": str(actor.pk),
                "inquiries": page, "nextCursor": page[-1]["sourceId"] if len(rows) > INBOX_PAGE_SIZE else None}


REPLY_LIMIT = 200


@dataclass(frozen=True, slots=True)
class OwedReply:
    source_id: UUID
    contact_id: UUID | None
    contact_name: str | None
    revision: int


@dataclass(frozen=True, slots=True)
class OwedReplyPage:
    items: list
    truncated: bool
    undecided: bool


def list_reply_obligations(*, user_id, tenant_id, project_id, limit=REPLY_LIMIT):
    """Replies this operator's readable routes still owe (the desk's `mail` source).

    A contact is named only through a current link: enabled, on an enabled binding, at the source's epochs.
    """
    if type(limit) is not int or not 1 <= limit <= REPLY_LIMIT:
        raise ValueError("Invalid reply page.")
    with transaction.atomic(using=ALIAS):
        tenant, actor, grants = _workspace_mail_grants(user_id, tenant_id, project_id)
        if not grants.exists():
            raise MailUnavailable()
        rows, truncated, undecided = project_reply_obligations(tenant=tenant, project_id=project_id, grants=grants,
                                                               limit=limit)
        links = {}
        for source_id, binding, route, contact_id, name in InquiryContact.objects.using(ALIAS).filter(
                source_id__in=[row[0] for row in rows], tenant_id=tenant.pk, project_id=project_id, enabled=True,
                contact_binding__enabled=True,
        ).values_list("source_id", "binding_generation", "route_generation", "contact_id", "contact_binding__contact__name"):
            links[source_id] = (binding, route, contact_id, name)
        items = []
        for source_id, generation, binding, route in rows:
            link = links.get(source_id)
            current = link is not None and link[:2] == (binding, route)
            items.append(OwedReply(source_id, link[2] if current else None, link[3] if current else None, generation))
        return OwedReplyPage(items, truncated, undecided)


THREAD_PAGE_SIZE = 200


@dataclass(frozen=True, slots=True)
class ThreadObligation:
    source_id: UUID
    kind: str
    contact_id: str | None
    name: str
    due_on: object
    revision: int


def _from_mailbox(row):
    """Match the sending account on this route or one of its aliases, including local-part case variants."""
    return is_own(row["sender_email"], row["source__route__sender_address"], row["source__route__aliases"])


def _named(row, ours):
    """Who a conversation is with: the sender, or after our own message the one it waits for."""
    if ours and row["party_email"]:
        return (row["party_name"] or "").strip() or row["party_email"]
    return (row["sender_name"] or "").strip()


def list_thread_obligations(*, user_id, tenant_id, project_id, today=None):
    """Polled production conversations as desk rows.

    The newest message decides: from anyone but the mailbox itself, the conversation needs a reply (due from the day
    it arrived); from the mailbox, the reply went out and the conversation waits on them. The person is the People
    match of the sender's exact address in this project, or none. Returns (rows, truncated). A finished or archived conversation
    and automatic mail are in neither queue (queue.py).
    """
    from cmdop_crm.communications.models import ThreadSummary

    with transaction.atomic(using=ALIAS):
        tenant, actor, grants = _workspace_mail_grants(user_id, tenant_id, project_id)
        if not grants.exists():
            raise MailUnavailable()
        rows = list(ThreadSummary.objects.using(ALIAS).filter(
            source__mailbox__tenant_id=tenant.pk, source__mailbox__enabled=True, source__route__enabled=True,
            source__route__project_id=project_id, source__route_id__in=grants.values("route_id"),
            in_inbox=True,  # the others are in no queue, and would take the places of older mail that is
        ).order_by("-latest_message_at", "pk").values(
            "source_id", "sender_name", "sender_email", "party_name", "party_email", "subject", "latest_message_at", "in_inbox", "source__generation",
            "source__route__sender_address", "source__route__aliases")[:THREAD_PAGE_SIZE + 1])
        shown = rows[:THREAD_PAGE_SIZE]
        done = _done_until(r["source_id"] for r in shown)
        people = _sender_contacts(dict(actor_id=actor.pk, tenant_id=tenant.pk, project_id=project_id),
                                  [r["sender_email"] for r in shown])
        muted = _muted(tenant.pk, project_id)
        items, today = [], today or timezone.localdate()
        # What was put off until today or earlier stands first, until a person acts on it.
        for r in sorted(shown, key=lambda r: _wake(r, done) is None):
            lookup = _email_lookup(r["sender_email"])
            ours = _from_mailbox(r)
            queue = _queue(r, ours, lookup in people, done, _mute_key(r["sender_email"]) in muted, today)
            if queue not in ("reply", "waiting"):
                continue
            items.append(ThreadObligation(
                r["source_id"], queue, None if ours else people.get(lookup),
                _named(r, ours) or r["sender_email"] or "Unknown sender",
                None if ours else timezone.localdate(r["latest_message_at"]), r["source__generation"]))
        return items, len(rows) > THREAD_PAGE_SIZE


SEARCH_LIMIT, SEARCH_WORDS = 200, 8


def _found(rows, search):
    """Every word stands somewhere in the sender's name or address, the subject or the stored beginning of the text."""
    for word in search.split():
        rows = rows.filter(Q(sender_name__icontains=word) | Q(sender_email__icontains=word) | Q(party_name__icontains=word) | Q(party_email__icontains=word) | Q(subject__icontains=word) | Q(snippet__icontains=word))
    return rows


def list_workspace_inbox_threads(*, user_id, tenant_id, project_id, after=None, search=""):
    """Newest production threads on routes this operator can read: the stored summary, never a body.

    `after` is the last conversation of the page before; `search` narrows all of them, not only a page.
    """
    from cmdop_crm.communications.models import ThreadSummary

    if (after is not None and not isinstance(after, UUID)) or not isinstance(search, str) or len(search) > SEARCH_LIMIT \
            or len(search.split()) > SEARCH_WORDS or "\x00" in search:
        raise ValueError("Invalid page or search.")

    with transaction.atomic(using=ALIAS):
        tenant, actor, grants = _workspace_mail_grants(user_id, tenant_id, project_id)
        if not grants.exists():
            raise MailUnavailable()
        readable = ThreadSummary.objects.using(ALIAS).filter(
            source__mailbox__tenant_id=tenant.pk, source__mailbox__enabled=True, source__route__enabled=True,
            source__route__project_id=project_id, source__route_id__in=grants.values("route_id"),
        )
        page = _found(readable, search)
        if after is not None:
            last = readable.filter(source_id=after).values_list("latest_message_at", flat=True).first()
            if last is None:
                raise ValueError("The page before is not there any more.")
            page = page.filter(Q(latest_message_at__lt=last) | Q(latest_message_at=last, pk__gt=after))
        rows = list(page.order_by("-latest_message_at", "pk").values(
            "source_id", "sender_name", "sender_email", "party_name", "party_email", "subject", "snippet", "latest_message_at",
            "message_count", "unread", "in_inbox", "alias", "source__route__sender_address", "source__route__aliases")[:THREAD_PAGE_SIZE + 1])
        # The summary supplies the candidate address for People, even in All mail
        # without an obligations read. Keep the original author in the stored message.
        shown = rows[:THREAD_PAGE_SIZE]
        for row in shown:
            row["ours"] = _from_mailbox(row)
            if row["ours"]:
                row["sender_email"] = None
        people = _sender_contacts(dict(actor_id=actor.pk, tenant_id=tenant.pk, project_id=project_id),
                                  [r["sender_email"] for r in shown])
        done, muted = _done_until(r["source_id"] for r in shown), _muted(tenant.pk, project_id)
        today = timezone.localdate()
        return {"tenantId": str(tenant.pk), "projectId": str(project_id), "viewerId": str(actor.pk),
                "truncated": len(rows) > THREAD_PAGE_SIZE,
                "threads": [{"sourceId": str(r["source_id"]), "senderName": (_named(r, True) if r["ours"] else r["sender_name"]) or None,
                             "senderEmail": r["sender_email"] or None, "subject": r["subject"],
                             "snippet": r["snippet"], "latestMessageAt": r["latest_message_at"],
                             "messageCount": r["message_count"], "unread": r["unread"],
                             "contactId": people.get(_email_lookup(r["sender_email"])),
                             "queue": _queue(r, r["ours"], _email_lookup(r["sender_email"]) in people, done,
                                             _mute_key(r["sender_email"]) in muted, today),
                             "wakeOn": _wake(r, done), "brand": alias_name(r["alias"], r["source__route__aliases"]) or None}
                            for r in shown]}


def _done_until(source_ids):
    """{conversation: (up to which message, the day it comes back or None)}"""
    return {pk: (until, wake_on) for pk, until, wake_on in ThreadDone.objects.using(ALIAS).filter(
        source_id__in=list(source_ids), until__isnull=False).values_list("source_id", "until", "wake_on")}


def _wake(row, done):
    """The day this conversation was put off to, also after that day; None once a newer message came."""
    until, wake_on = done.get(row["source_id"], (None, None))
    return wake_on if until is not None and row["latest_message_at"] <= until else None


def _mute_key(address):
    """People keeps the case before the @, since two mailboxes may differ by it. A sender who writes it both ways is one sender."""
    lookup = _email_lookup(address)
    return lookup and lookup.lower()


def _muted(tenant_id, project_id):
    return set(MutedSender.objects.using(ALIAS).filter(tenant_id=tenant_id, project_id=project_id, muted=True).values_list("lookup", flat=True))


def _queue(row, ours, known, done, muted, today):
    done_until, wake_on = done.get(row["source_id"], (None, None))
    return queue_of(muted=muted, ours=ours, known=known, sender_email=row["sender_email"], subject=row["subject"],
                    latest_at=row["latest_message_at"], in_inbox=row["in_inbox"], done_until=done_until, wake_on=wake_on, today=today)


SNOOZE_DAYS = 732


def snooze_thread(*, user_id, tenant_id, project_id, source_id, day, seen):
    """Put a conversation off until a later day: it leaves its queue and comes back on that day, or earlier with a newer message.

    Bringing it back sooner is `set_thread_done` with done=False.
    """
    today = timezone.localdate()
    if type(day) is not date or not today < day <= today + timedelta(days=SNOOZE_DAYS):
        raise ValueError("A later day within two years is required.")
    result = set_thread_done(user_id=user_id, tenant_id=tenant_id, project_id=project_id, source_id=source_id, done=True, seen=seen, wake_on=day)
    return {"sourceId": result["sourceId"], "wakeOn": day if result["done"] else None}


def set_thread_done(*, user_id, tenant_id, project_id, source_id, done, seen, wake_on=None):
    """Finish a conversation up to the newest message the person saw, or bring it back. Asking twice changes nothing.

    `seen` is that message's time from the list. A message that came meanwhile is newer, so the conversation stays in its queue.
    Who may read the conversation here may say it is done; nothing reaches the mailbox.
    """
    from cmdop_crm.communications.models import ThreadSummary

    if not isinstance(source_id, UUID) or type(done) is not bool or not isinstance(seen, datetime) or seen.tzinfo is None:
        raise ValueError("A thread, a state and the time of the newest message seen are required.")
    with transaction.atomic(using=ALIAS):
        tenant, actor, grants = _workspace_mail_grants(user_id, tenant_id, project_id)
        latest = ThreadSummary.objects.using(ALIAS).filter(
            source_id=source_id, source__mailbox__tenant_id=tenant.pk, source__mailbox__enabled=True,
            source__route__enabled=True, source__route__project_id=project_id,
            source__route_id__in=grants.values("route_id")).values_list("latest_message_at", flat=True).first()
        if latest is None:
            raise MailUnavailable()
        if seen > latest:
            raise ValueError("No such message was listed.")
        # The tenant lock held since _workspace_mail_grants makes this one writer at a time.
        ThreadDone.objects.using(ALIAS).update_or_create(source_id=source_id, defaults={"until": seen if done else None, "wake_on": wake_on, "actor_id": actor.pk})
        return {"sourceId": str(source_id), "done": done and seen >= latest}


class MuteUnsure(Exception):
    """Muting would silence somebody who matters; the argument says who: `person`, `lead` or `shared`."""


# Addresses behind which stand many people: a form, a robot that passes on inquiries, a desk.
SHARED = re.compile(r"^(?:robot|bot|info|hello|hi|contact|contacts|office|mail|sales|support|help|admin|team|forms?|leads?|inquir(?:y|ies)|enquir(?:y|ies)|website|web|site)(?:[-+._].*)?$")


def _mute_doubt(row, scope, lookup):
    if _sender_contacts(scope, [row["sender_email"]]):
        return "person"
    if apps.is_installed("cmdop_crm.crm.apps.sales") and apps.get_model("crm_sales", "Lead").objects.using(ALIAS).annotate(
            address=Lower("intake_email")).filter(tenant_id=scope["tenant_id"], project_id=scope["project_id"], address=lookup).exclude(status__in=("spam", "converted")).exists():
        return "lead"
    local, _, domain = lookup.rpartition("@")
    own = {address.lower().rpartition("@")[2] for address in (row["source__route__sender_address"] or "", *row["source__route__aliases"])}
    # Our own domain writes for others too: the forms of our sites.
    return "shared" if SHARED.match(local) or (domain in own and domain not in PUBLIC_MAIL) else None


PUBLIC_MAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "icloud.com", "me.com", "proton.me", "protonmail.com", "mail.ru", "yandex.ru"}


def set_sender_muted(*, user_id, tenant_id, project_id, source_id, muted, sure=False):
    """Mute the sender of one conversation in this project, or take that back. The address is the stored one, never the browser's.

    Who may read the mail here may do it; nothing reaches the mailbox. Asking twice changes nothing.
    Without `sure` a client, an open lead or an address of many people is refused once (MuteUnsure), so nobody falls silent unseen.
    """
    from cmdop_crm.communications.models import ThreadSummary

    if not isinstance(source_id, UUID) or type(muted) is not bool or type(sure) is not bool:
        raise ValueError("A thread and a state are required.")
    with transaction.atomic(using=ALIAS):
        tenant, actor, grants = _workspace_mail_grants(user_id, tenant_id, project_id)
        row = ThreadSummary.objects.using(ALIAS).filter(
            source_id=source_id, source__mailbox__tenant_id=tenant.pk, source__mailbox__enabled=True, source__route__enabled=True,
            source__route__project_id=project_id, source__route_id__in=grants.values("route_id"),
        ).values("sender_email", "source__route__sender_address", "source__route__aliases").first()
        if row is None:
            raise MailUnavailable()
        lookup = None if _from_mailbox(row) else _mute_key(row["sender_email"])
        if lookup is None:
            raise ValueError("This conversation has no sender to mute.")
        if muted and not sure and lookup not in _muted(tenant.pk, project_id):
            doubt = _mute_doubt(row, dict(actor_id=actor.pk, tenant_id=tenant.pk, project_id=project_id), lookup)
            if doubt:
                raise MuteUnsure(doubt)
        # The tenant lock held since _workspace_mail_grants makes this one writer at a time.
        MutedSender.objects.using(ALIAS).update_or_create(
            project_id=project_id, lookup=lookup, defaults={"muted": muted, "actor_id": actor.pk},
            create_defaults={"tenant_id": tenant.pk, "address": row["sender_email"], "muted": muted, "actor_id": actor.pk})
        return {"sourceId": str(source_id), "muted": muted}


def unmute_sender(*, user_id, tenant_id, project_id, muted_id):
    """Take one address off the muted list of Settings."""
    with transaction.atomic(using=ALIAS):
        tenant, actor, grants = _workspace_mail_grants(user_id, tenant_id, project_id)
        row = MutedSender.objects.using(ALIAS).filter(pk=muted_id, tenant_id=tenant.pk, project_id=project_id).first() if grants.exists() else None
        if row is None:
            raise MailUnavailable()
        if row.muted:
            row.muted, row.actor_id = False, actor.pk
            row.save(using=ALIAS, update_fields=("muted", "actor_id", "changed_at"))
        return {"id": str(row.pk), "muted": False}


def _email_lookup(address):
    """The directory comparison form of an address (domain lowercased), or None when it is not an address."""
    from cmdop_crm.crm.apps.contacts.channels import normalize

    if not address:
        return None
    try:
        return normalize("email", address)[1]
    except ValueError:
        return None


def _sender_contacts(scope, addresses):
    """Exact email match in this project only: lookup -> the earliest contact bound here holding that email.

    A match never links or merges people; two contacts may hold one address, the first added is shown.
    The caller already holds the project's directory read grant (mail reads require it).
    """
    from cmdop_crm.crm.apps.contacts.models import ContactChannel, ContactProject

    lookups = {lookup for lookup in map(_email_lookup, addresses) if lookup}
    if not lookups:
        return {}
    rows = ContactChannel.objects.using(ALIAS).filter(
        Exists(directory_grants(**scope)),
        Exists(ContactProject.objects.using(ALIAS).filter(
            tenant_id=scope["tenant_id"], project_id=scope["project_id"], contact_id=OuterRef("contact_id"),
            enabled=True)),
        tenant_id=scope["tenant_id"], project_id=scope["project_id"], kind=ContactChannel.Kind.EMAIL, enabled=True,
        lookup__in=lookups,
    ).order_by("created_at", "id").values_list("lookup", "contact_id")
    found = {}
    for lookup, contact_id in rows:
        found.setdefault(lookup, str(contact_id))
    return found


class NoSenderAddress(Exception):
    """The conversation has no usable sender address to add."""


class SenderChanged(Exception):
    """The saved sender no longer agrees with the one the operator saw."""


def sender_tag(source_id, sender_name, sender_email):
    """Exact UTF-8 JSON tuple shared with the V2 reader. Never accept a contact payload from Web."""
    snapshot = ["crm-sender-v1", str(source_id), sender_name or "", sender_email or ""]
    digest = sha256(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    return f'"{digest.hexdigest()}"'


def add_thread_sender(*, user_id, tenant_id, project_id, source_id, command_id, expected_sender):
    """Add the sender of one production thread to People of this project, or return the person already there.

    Name and address come from the stored thread summary, never from the browser. One transaction creates the
    contact (directory create grant) and its email (channel grant) with their receipts. A repeat, a second click or
    another thread from the same address returns the existing person; nothing is merged or sent.
    """
    from cmdop_crm.access.directory import lock_channel_steward, lock_directory_creator
    from cmdop_crm.access.models import Project
    from cmdop_crm.communications.models import ThreadSummary
    from cmdop_crm.crm.apps.contacts.channels import add_channel
    from cmdop_crm.crm.apps.contacts.models import ChannelCommand, ContactProject, DirectoryCreation
    from cmdop_crm.crm.apps.contacts.presence import removed_contact, set_presence
    from cmdop_crm.crm.apps.contacts.services import create_record

    if not isinstance(source_id, UUID) or not isinstance(command_id, UUID):
        raise ValueError("A thread and command UUID are required.")
    with transaction.atomic(using=ALIAS):
        tenant, actor, grants = _workspace_mail_grants(user_id, tenant_id, project_id)
        summary = ThreadSummary.objects.using(ALIAS).filter(
            source_id=source_id, source__mailbox__tenant_id=tenant.pk, source__mailbox__enabled=True,
            source__route__enabled=True, source__route__project_id=project_id,
            source__route_id__in=grants.values("route_id"),
        ).values("sender_name", "sender_email", "source__route__sender_address", "source__route__aliases").first()
        if summary is None:
            raise MailUnavailable()
        scope = dict(actor_id=actor.pk, tenant_id=tenant.pk, project_id=project_id)
        try:
            lock_directory_creator(**scope)
            lock_channel_steward(**scope)
        except AccessUnavailable:
            raise MailUnavailable() from None
        # Serialize every sender add in this project (any operator) on the project row, after the tenant and
        # account locks above, so the match below and the create are one step: no two people for one address.
        if Project.objects.using(ALIAS).select_for_update().filter(
                pk=project_id, tenant_id=tenant.pk, enabled=True).only("pk").first() is None:
            raise MailUnavailable()
        result = {"sourceId": str(source_id), "created": False}
        # The Inbox poller and directory writers share the tenant lock held since _workspace_mail_grants.
        # Replay a committed creation before comparing today's sender. The paired channel command binds
        # that click to this source and snapshot, even after someone else replies in the same thread.
        key = dict(project_id=project_id, actor_id=actor.pk)
        creation_id = uuid5(command_id, "contact")
        email_id = uuid5(command_id, f"sender:{source_id}:{expected_sender}")
        created = DirectoryCreation.objects.using(ALIAS).filter(
            **key, kind="contact", command_id=creation_id).values_list("contact_id", flat=True).first()
        if created is not None:
            if not ChannelCommand.objects.using(ALIAS).filter(
                    **key, command_id=email_id, action="add", channel__contact_id=created,
                    channel__kind="email", channel__enabled=True, channel__project_id=project_id,
                    channel__tenant_id=tenant.pk).exists():
                raise SenderChanged()
            if not ContactProject.objects.using(ALIAS).filter(
                    tenant_id=tenant.pk, project_id=project_id, contact_id=created, enabled=True).exists():
                raise MailUnavailable()
            return {**result, "contactId": str(created)}
        # An older Web build may have seen the raw address. Neither that snapshot
        # nor today's null candidate may turn this sending account into a person.
        ours = _from_mailbox(summary)
        if expected_sender != sender_tag(source_id, summary["sender_name"], summary["sender_email"]):
            if not ours or expected_sender != sender_tag(source_id, summary["sender_name"], None):
                raise SenderChanged()
        if ours:
            raise NoSenderAddress()
        lookup = _email_lookup(summary["sender_email"])
        if lookup is None:
            raise NoSenderAddress()
        existing = _sender_contacts(scope, [summary["sender_email"]]).get(lookup)
        if existing is not None:
            return {**result, "contactId": existing}
        # Somebody took this person out of People before. Adding the sender again brings them back, with their history.
        removed = removed_contact(tenant_id=tenant.pk, project_id=project_id, email_lookup=lookup)
        if removed is not None:
            set_presence(**scope, kind="contact", record_id=removed, present=True, command_id=creation_id)
            return {**result, "contactId": str(removed)}
        name = (summary["sender_name"] or "").strip() or summary["sender_email"].strip()
        card = create_record(**scope, kind="contact", name=name[:255], command_id=creation_id)
        add_channel(**scope, contact_id=card.id, kind="email", value=summary["sender_email"],
                    command_id=email_id)
        return {**result, "contactId": str(card.id), "created": True}
