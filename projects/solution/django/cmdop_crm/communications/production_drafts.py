"""A lead's Standard draft, copied into the brand mailbox's Drafts folder,
and drafts for the threads that owe a reply.

One POST to the mailbox's Nylas grant creates a draft: To the lead's address, the subject, the body. It is never sent
from here: the owner sends it from the CRM or from Apple Mail. The copy is made once per kept draft (the provider's
draft id is stored); a new draft after the lead changed makes a new copy. A mailbox is used only when an enabled
route of the lead's project sends as the brand's address. Logs carry outcomes, never addresses, text or the key.
"""
import html
from datetime import timedelta

import httpx
from asgiref.sync import async_to_sync
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from pydantic import SecretStr

from cmdop_crm.crm.apps.contacts.channels import normalize
from cmdop_crm.crm.apps.contacts.models import ContactChannel
from cmdop_crm.crm.apps.sales.drafts import TONES, Draft, KeptDrafts, draft_from_material, fence
from cmdop_crm.crm.apps.sales.models import Brand, Deal, LeadDraft

from .models import MailRoute, ReplySource, ThreadDraft
from .nylas import ORIGINS
from .own_addresses import is_own
from .production_mail import PROVIDER, REQUEST_SECONDS, ProviderBusy, parse_physical_ref, tls_transport
from .production_thread import read_thread
from .provider_targets import canonical_digest
from .registry import ALIAS, MailUnavailable, selected_thread_scope

MAX_SUBJECT = 200


class NotCopied(Exception):
    """Nothing to copy, said by a reason for the log: withheld, no address, no mailbox, already copied."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _body_html(text):
    return "<br>".join(html.escape(line) for line in text.splitlines())


def _subject(lead):
    topic = " ".join((lead.form or "").split())[:MAX_SUBJECT - 4]
    return "Re: " + (topic or "Your inquiry")


def _route(lead_draft):
    for route in MailRoute.objects.using(ALIAS).select_related("mailbox").filter(
            project_id=lead_draft.project_id, enabled=True, mailbox__enabled=True, mailbox__provider=PROVIDER,
            sender_address__iexact=lead_draft.sender):
        try:
            return parse_physical_ref(route.mailbox.physical_ref)
        except MailUnavailable:
            continue
    raise NotCopied("no mailbox")


async def provider_post(*, region, path, payload, key: SecretStr, transport_factory=tls_transport):
    """One bounded POST to the mailbox region's Nylas origin; the same refusals as the poller's GET."""
    if region not in ORIGINS or not path.startswith("/v3/grants/"):
        raise MailUnavailable()
    async with httpx.AsyncClient(base_url=ORIGINS[region], transport=transport_factory(),
                                 timeout=REQUEST_SECONDS, follow_redirects=False) as client:
        try:
            response = await client.post(path, json=payload, headers={
                "Authorization": "Bearer " + key.get_secret_value(), "Accept": "application/json"})
        except httpx.TimeoutException:
            raise ProviderBusy("timeout") from None
        except httpx.HTTPError:
            raise ProviderBusy("network") from None
    if response.status_code == 429 or response.status_code >= 500:
        raise ProviderBusy(str(response.status_code))
    if response.status_code not in (200, 201):
        raise MailUnavailable()
    try:
        data = response.json()["data"]
    except (ValueError, KeyError, TypeError):
        raise MailUnavailable() from None
    if type(data) is not dict or type(data.get("id")) is not str or not data["id"] or len(data["id"]) > 200:
        raise MailUnavailable()
    return data["id"]


def copy_to_drafts(*, lead_draft_id, key: SecretStr, transport_factory=tls_transport):
    """Copy one kept Standard draft into the brand mailbox's Drafts folder; returns the provider's draft id."""
    row = LeadDraft.objects.using(ALIAS).select_related("lead").get(pk=lead_draft_id)
    if row.provider_draft_id:
        raise NotCopied("already copied")
    body = (row.tones or {}).get("standard", "")
    if "standard" in row.withheld or not body.strip():
        raise NotCopied("withheld")
    lead = row.lead
    try:
        validate_email(lead.intake_email)
        validate_email(row.sender)
    except ValidationError:
        raise NotCopied("no address") from None
    region, grant_id = _route(row)
    payload = {"subject": _subject(lead), "to": [{"email": lead.intake_email, **({"name": lead.name} if lead.name else {})}],
               "body": _body_html(body)}
    draft_id = async_to_sync(provider_post)(region=region, path=f"/v3/grants/{grant_id}/drafts", payload=payload,
                                            key=key, transport_factory=transport_factory)
    with transaction.atomic(using=ALIAS):
        # Kept only if the drafts did not change meanwhile; a changed set is copied again on the next pass.
        LeadDraft.objects.using(ALIAS).filter(pk=row.pk, digest=row.digest, provider_draft_id="").update(
            provider_draft_id=draft_id, copied_at=timezone.now())
    return draft_id


# Threads that owe a reply ------------------------------------------------------------------------------------

THREAD_WINDOW = timedelta(days=7)
THREAD_MESSAGES = 10
THREAD_BODY = 2500


def _ours(address, route):
    return is_own(address, route.sender_address, route.aliases)


def _threads():
    """A complete Inbox observation on the same active route and mailbox."""
    return ReplySource.objects.using(ALIAS).select_related("route", "mailbox", "threadsummary").filter(
        complete=True, mailbox__enabled=True, mailbox__provider=PROVIDER, mailbox__tenant__enabled=True,
        route__enabled=True, route__project__enabled=True, route__project__tenant_id=F("mailbox__tenant_id"),
        route__mailbox_id=F("mailbox_id"), route_generation=F("route__generation"),
        binding_generation=F("mailbox__binding_generation"), threadsummary__mailbox_id=F("mailbox_id"),
    ).exclude(threadsummary__sender_email="").exclude(threadsummary__sender_email__iexact=F("route__sender_address"))


def _context(source, reply_to):
    summary = source.threadsummary
    return canonical_digest({
        "schema": "crm.thread-draft.v1", "source": str(source.pk), "revision": source.source_revision,
        "generation": source.generation, "route": str(source.route_id), "route_generation": source.route_generation,
        "project": str(source.route.project_id), "mailbox": str(source.mailbox_id),
        "binding": source.binding_generation, "incarnation": str(source.mailbox.incarnation),
        "physical_ref": source.mailbox.physical_ref, "from": source.route.sender_address,
        "thread": source.occurrence_ref, "reply_to": reply_to, "latest": summary.latest_message_at.isoformat(),
        "to": summary.sender_email, "name": summary.sender_name, "subject": summary.subject,
    })


def _matches(row):
    return (row.source_revision == row.source.source_revision
            and row.context_sha256 == _context(row.source, row.reply_to))


def owed_threads(*, now, limit=20):
    """Threads of enabled routes whose latest message is someone else's, from the last week, not yet drafted at
    this revision. Oldest first."""
    rows = _threads().filter(threadsummary__latest_message_at__gte=now - THREAD_WINDOW).order_by(
        "threadsummary__latest_message_at")
    drafted = dict(ThreadDraft.objects.using(ALIAS).filter(source__in=rows).values_list("source_id", "source_revision"))
    out = []
    for source in rows[:200]:
        if drafted.get(source.pk) == source.source_revision:
            continue
        out.append(source.pk)
        if len(out) == limit:
            break
    return out


def _person(project_id, tenant_id, address):
    """What the CRM knows of the sender: their name and open deals, for the material."""
    try:
        _, lookup = normalize(ContactChannel.Kind.EMAIL, address)
    except ValueError:
        return []
    contacts = list(ContactChannel.objects.using(ALIAS).filter(
        tenant_id=tenant_id, project_id=project_id, kind=ContactChannel.Kind.EMAIL, lookup=lookup,
        contact__merged_into__isnull=True).values_list("contact_id", "contact__name")[:3])
    lines = [f"In the CRM: {name}" for _, name in contacts]
    deals = Deal.objects.using(ALIAS).filter(
        project_id=project_id, stage__outcome="open",
        participants__contact_binding__contact_id__in=[c for c, _ in contacts]).values_list(
        "name", "stage__name").distinct()[:5]
    lines += [f"Opportunity: {name}, stage {stage}" for name, stage in deals]
    return lines


def prepare_thread_drafts(*, source_id, key: SecretStr, writer=None, transport_factory=tls_transport):
    """Draft a reply to the thread's latest message from its newest messages, read live; keep the drafts.
    Raises ProviderBusy when the provider asks to wait, NotCopied when there is nothing to answer."""
    source = _threads().filter(pk=source_id).first()
    if source is None:
        raise NotCopied("thread unavailable")
    route, summary = source.route, source.threadsummary
    read = async_to_sync(read_thread)(physical_ref=source.mailbox.physical_ref, thread_id=source.occurrence_ref,
                                      key=key, transport_factory=transport_factory)
    if read.state == "busy":
        raise ProviderBusy("thread")
    if read.state != "ready" or not read.messages:
        raise NotCopied("thread unavailable")
    latest = read.messages[-1]
    if _ours(latest["author"], route):
        raise NotCopied("answered")
    if (not latest["author"] or latest["author"] != summary.sender_email
            or latest["receivedAt"] != summary.latest_message_at.isoformat()
            or len(read.messages) > 1 and read.messages[-2]["receivedAt"] == latest["receivedAt"]):
        raise NotCopied("unconfirmed latest sender")
    context = _context(source, latest["id"])
    lines = [f"Subject: {summary.subject}"] + _person(route.project_id, source.mailbox.tenant_id, latest["author"])
    lines += ["", "Newest messages, oldest first:"]
    for message in read.messages[-THREAD_MESSAGES:]:
        who = "The owner" if _ours(message["author"], route) else (message["authorName"] or "They")
        lines.append(f"[{message['receivedAt'][:10]}] {who}:\n{message['body'][:THREAD_BODY]}")
    brand = Brand.objects.using(ALIAS).filter(project_id=route.project_id,
                                              sending_address__iexact=route.sender_address).values_list(
        "name", flat=True).first()
    drafts, model = draft_from_material(material=fence("\n".join(lines)), sends_as=brand or "", writer=writer)
    values = dict(source_revision=source.source_revision, reply_to=latest["id"], model=model, context_sha256=context,
                  tones={d.tone: d.body for d in drafts}, withheld=[d.tone for d in drafts if d.withheld],
                  missing={d.tone: d.missing for d in drafts if d.missing}, provider_draft_id="", copied_at=None)
    with transaction.atomic(using=ALIAS):
        # Serialize with observation updates only after both external reads have finished.
        current = _threads().select_for_update(of=("self", "threadsummary")).filter(pk=source_id).first()
        if current is None or _context(current, latest["id"]) != context:
            raise NotCopied("thread changed")
        if ThreadDraft.objects.using(ALIAS).filter(source=source, source_revision=source.source_revision).exists():
            raise NotCopied("already drafted")
        row, _ = ThreadDraft.objects.using(ALIAS).update_or_create(source=source, defaults=values)
    return row


def copy_thread_draft(*, thread_draft_id, key: SecretStr, transport_factory=tls_transport):
    """Copy one thread's Standard draft into its mailbox's Drafts folder as a reply to the message answered."""
    row = ThreadDraft.objects.using(ALIAS).select_related(
        "source__mailbox", "source__route", "source__threadsummary").filter(
            pk=thread_draft_id, source__in=_threads()).first()
    if row is None or not _matches(row):
        raise NotCopied("thread changed")
    if row.provider_draft_id:
        raise NotCopied("already copied")
    body = (row.tones or {}).get("standard", "")
    if "standard" in row.withheld or not body.strip():
        raise NotCopied("withheld")
    summary = row.source.threadsummary
    try:
        validate_email(summary.sender_email)
    except ValidationError:
        raise NotCopied("no address") from None
    region, grant_id = parse_physical_ref(row.source.mailbox.physical_ref)
    subject = summary.subject if summary.subject.lower().startswith("re:") else "Re: " + summary.subject
    payload = {"subject": subject[:MAX_SUBJECT], "reply_to_message_id": row.reply_to, "body": _body_html(body),
               "to": [{"email": summary.sender_email, **({"name": summary.sender_name} if summary.sender_name else {})}]}
    draft_id = async_to_sync(provider_post)(region=region, path=f"/v3/grants/{grant_id}/drafts", payload=payload,
                                            key=key, transport_factory=transport_factory)
    with transaction.atomic(using=ALIAS):
        ThreadDraft.objects.using(ALIAS).filter(
            pk=row.pk, source_revision=row.source_revision, context_sha256=row.context_sha256, provider_draft_id=""
        ).update(provider_draft_id=draft_id, copied_at=timezone.now())
    return draft_id


def get_thread_drafts(*, user_id, tenant_id, project_id, source_id):
    """The kept drafts of a thread for a person who may read it, or None while none are ready for its revision."""
    scope = selected_thread_scope(user_id=user_id, tenant_id=tenant_id, project_id=project_id, source_id=source_id)
    row = ThreadDraft.objects.using(ALIAS).select_related(
        "source__mailbox", "source__route", "source__threadsummary").filter(
            source_id=source_id, source__in=_threads(), source__generation=scope.source_generation,
            source_revision=scope.source_revision).first()
    if row is None or not _matches(row):
        return None
    drafts = tuple(Draft(t, row.tones.get(t, ""), t in row.withheld, row.missing.get(t, 0)) for t in TONES)
    return KeptDrafts("material", scope.sender_address, drafts, row.model, row.created_at, bool(row.provider_draft_id))
