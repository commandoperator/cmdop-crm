"""Erase one person from an organization's CRM when they ask for it.

What goes: name, addresses, message, the form's answers, a prepared reply and drafts, notes, the reasons written about
them, and the assistant's conversations about them. What stays, without the person: that a lead arrived, when and through which source, and that a contact existed. The
lead keeps its intake key and the contact its creation receipt, so a repeated import does not bring them back. New
requests under a new key are new.

Not touched, and reported so that a person finishes them: deals, mail in the mailbox, drafts already copied there. A
database dump from before still holds the person: after a restore, erase again by the same key or contact.

The operator runs it as the schema owner. It is idempotent and works in one organization only. Results are counts and
ids, never names or addresses.
"""
from dataclasses import dataclass, field

from django.apps import apps
from django.db import transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone

from cmdop_crm.access.services import ALIAS, _primary

from .apps.contacts.channels import normalize
from .apps.contacts.models import (ChannelCommand, Contact, ContactChannel, ContactMerge, ContactProject,
                                   DirectoryCreation, DirectoryIdentityRevision, MergeStep, Note, RestrictionObservation,
                                   RestrictionRelease)
from .apps.sales.models import Deal, DealParticipant, Lead, LeadDraft

ERASED = "Erased person"
NO_DIGEST = "0" * 64
EMAIL = ContactChannel.Kind.EMAIL


class PersonUnclear(ValueError):
    """The address or key names nobody, or several contacts; the text holds ids only."""


@dataclass
class Erasure:
    contacts: int = 0
    leads: int = 0
    contact_ids: tuple = ()
    deal_ids: tuple = ()  # still name the person: edit or close them by hand
    mailbox_drafts: int = 0  # copies in the mailbox's Drafts folder
    mail_threads: int = 0  # kept while the mailbox has them
    assistant_conversations: int = 0  # removed whole
    notes: int = 0  # beside the person and their inquiries
    deal_notes: int = 0  # beside their deals: may still name them, read and take off by hand
    calls: dict = field(default_factory=dict)


def _lookup(email):
    try:
        return normalize(EMAIL, email)[1] if email.strip() else None
    except ValueError:
        return None


def _holders(tenant_id, lookup):
    return set(ContactChannel.objects.using(ALIAS).filter(
        tenant_id=tenant_id, kind=EMAIL, lookup__iexact=lookup).values_list("contact_id", flat=True))


def _with_merged(tenant_id, ids):
    """The same person under every record a merge joined, in both directions."""
    known = set(ids)
    while True:
        rows = Contact.objects.using(ALIAS).filter(tenant_id=tenant_id).filter(Q(pk__in=known) | Q(merged_into__in=known))
        more = {i for row in rows.values_list("pk", "merged_into_id") for i in row if i is not None} | known
        if more == known:
            return known
        known = more


def _find(tenant_id, project_id, email, contact_id, intake_key):
    leads = Lead.objects.using(ALIAS).filter(tenant_id=tenant_id)
    seed, contacts = None, set()
    if intake_key is not None:
        seed = leads.filter(project_id=project_id, intake_key=intake_key).select_related("contact_binding").first()
        if seed is None:
            raise PersonUnclear("No lead has this key.")
        if seed.contact_binding_id:
            contacts = {seed.contact_binding.contact_id}
        else:
            email = seed.intake_email
    if contact_id is not None:
        if not Contact.objects.using(ALIAS).filter(pk=contact_id, tenant_id=tenant_id).exists():
            raise PersonUnclear("No contact has this id.")
        contacts = {contact_id}
    address = _lookup(email) if email else None
    if email and address is None and seed is None:
        raise PersonUnclear("The email is not readable.")
    if address and not contacts:
        contacts = _holders(tenant_id, address)
    people = _with_merged(tenant_id, contacts)
    if contacts and _with_merged(tenant_id, {next(iter(contacts))}) != people:
        raise PersonUnclear("Several contacts hold this address; erase each by its id: "
                            + ", ".join(sorted(map(str, contacts))))
    # Their other addresses too, except one that somebody else also holds: those leads may be the other person's.
    addresses = {a for a in ContactChannel.objects.using(ALIAS).filter(
        contact__in=people, kind=EMAIL, lookup__isnull=False).values_list("lookup", flat=True)} | ({address} if address else set())
    own = {a.lower() for a in addresses if _holders(tenant_id, a) <= people}
    match = Q(contact_binding__contact__in=people) | Q(match_binding__contact__in=people, admission="ready")
    if own:
        match |= Q(address__in=own)
    if seed is not None:
        match |= Q(pk=seed.pk)
    found = leads.annotate(address=Lower("intake_email")).filter(match)
    if not people and not found.exists():
        raise PersonUnclear("Nobody has this address.")
    return people, list(found.values_list("pk", flat=True)), own


def _erase_leads(ids, now):
    rows = Lead.objects.using(ALIAS).select_for_update().filter(pk__in=ids, erased_at__isnull=True)
    ids = [row.pk for row in rows]
    drafts = LeadDraft.objects.using(ALIAS).filter(lead__in=ids)
    copies = drafts.exclude(provider_draft_id="").count()
    drafts.delete()
    for row in rows:
        row.name = row.intake_email = row.intake_phone = row.intake_company = row.message = row.notes = ""
        row.contact_channel = row.contact_handle = row.reply_subject = row.reply_text = row.reply_author = ""
        row.admission = row.admission_reason = ""
        row.details, row.ad_consent, row.match_binding, row.next_step_on, row.reply_prepared_at = {}, None, None, None, None
        # Out of every list and sweep. A converted lead stays converted: its deal says so.
        row.status = row.status if row.status == "converted" else "not_now"
        row.erased_at, row.version = now, row.version + 1
        row.save(using=ALIAS)
    return len(ids), copies


def _erase_contacts(people, now):
    rows = list(Contact.objects.using(ALIAS).select_for_update().filter(pk__in=people, erased_at__isnull=True))
    ids = [row.pk for row in rows]
    for row in rows:
        row.name, row.erased_at, row.version = ERASED, now, row.version + 1
        row.save(using=ALIAS)
    ContactProject.objects.using(ALIAS).filter(contact__in=ids).update(enabled=False)
    ContactChannel.objects.using(ALIAS).filter(contact__in=ids).update(value="erased", lookup=None, enabled=False)
    # A digest of a known form of an address can be guessed back to the address.
    ChannelCommand.objects.using(ALIAS).filter(channel__contact__in=ids).update(payload_digest=NO_DIGEST)
    DirectoryCreation.objects.using(ALIAS).filter(contact__in=ids).update(payload_digest=NO_DIGEST)
    DirectoryIdentityRevision.objects.using(ALIAS).filter(contact__in=ids).update(
        previous_name="Erased", name=ERASED, payload_digest=NO_DIGEST)
    RestrictionObservation.objects.using(ALIAS).filter(restriction__contact__in=ids).update(reason="")
    RestrictionRelease.objects.using(ALIAS).filter(restriction__contact__in=ids).update(
        evidence="erased", payload_digest=NO_DIGEST)
    merges = ContactMerge.objects.using(ALIAS).filter(Q(survivor__in=ids) | Q(merged__in=ids))
    MergeStep.objects.using(ALIAS).filter(merge__in=merges).update(before=None, after=None)
    return len(ids)


def _forget_mutes(tenant_id, addresses):
    """An address stands in the muted list of Settings; the row goes whole."""
    if not addresses or not apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts"):
        return
    from .apps.inquiry_contacts.models import MutedSender
    MutedSender.objects.using(ALIAS).annotate(plain=Lower("lookup")).filter(tenant_id=tenant_id, plain__in=addresses).delete()


def _erase_notes(people, lead_ids):
    """What was written beside the person and their inquiries. Notes on a deal stay for the operator, as the deal does (`deal_ids`)."""
    return Note.objects.using(ALIAS).filter(Q(kind="contact", record_id__in=people) | Q(kind="lead", record_id__in=lead_ids)).exclude(
        text="erased").update(text="erased", removed_at=timezone.now())


def _forget_conversations(tenant_id, people, lead_ids, deal_ids, addresses):
    from cmdop_crm.crm.apps.assistant.erasure import forget_person

    records, words = {"contact": people, "lead": set(lead_ids), "deal": set(deal_ids)}, set(addresses)
    if apps.is_installed("cmdop_crm.communications") and addresses:
        from cmdop_crm.communications.models import ThreadSummary
        records["thread"] = set(ThreadSummary.objects.using(ALIAS).annotate(address=Lower("sender_email"), party=Lower("party_email")).filter(
            Q(address__in=addresses) | Q(party__in=addresses), mailbox__tenant_id=tenant_id).values_list("source_id", flat=True))
    words.update(Contact.objects.using(ALIAS).filter(pk__in=people, erased_at__isnull=True).values_list("name", flat=True))
    words.update(ContactChannel.objects.using(ALIAS).filter(contact__in=people, lookup__isnull=False).values_list("value", flat=True))
    for lead in Lead.objects.using(ALIAS).filter(pk__in=lead_ids, erased_at__isnull=True):
        words.update((lead.name, lead.intake_email, lead.intake_phone, lead.contact_handle))
    return forget_person(tenant_id=tenant_id, records=records, people=people, words=words)


def erase_person(*, tenant_id, project_id, email=None, contact_id=None, intake_key=None, apply=False):
    """Erase the one person named by exactly one of the three; without `apply` everything rolls back."""
    if sum(v is not None for v in (email, contact_id, intake_key)) != 1:
        raise ValueError("Name the person by one of email, contact or intake key.")
    _primary()
    now = timezone.now()
    with transaction.atomic(using=ALIAS):
        people, lead_ids, addresses = _find(tenant_id, project_id, email, contact_id, intake_key)
        deals = Deal.every.using(ALIAS).filter(
            Q(pk__in=DealParticipant.objects.using(ALIAS).filter(contact_binding__contact__in=people).values("deal"))
            | Q(leads__in=lead_ids), tenant_id=tenant_id)
        result = Erasure(contact_ids=tuple(sorted(people)), deal_ids=tuple(sorted(set(deals.values_list("pk", flat=True)))))
        if apps.is_installed("cmdop_crm.communications") and addresses:
            from cmdop_crm.communications.models import ThreadSummary
            result.mail_threads = ThreadSummary.objects.using(ALIAS).annotate(address=Lower("sender_email"), party=Lower("party_email")).filter(
                Q(address__in=addresses) | Q(party__in=addresses), mailbox__tenant_id=tenant_id).count()
        if apps.is_installed("cmdop_crm.calls"):
            from cmdop_crm.calls.erasure import erase_person as erase_from_calls
            for person in people:
                for key, count in erase_from_calls(tenant_id=tenant_id, contact_id=person).items():
                    result.calls[key] = result.calls.get(key, 0) + count
        if apps.is_installed("cmdop_crm.crm.apps.assistant"):  # before the names go: they are what it looks for
            result.assistant_conversations = _forget_conversations(tenant_id, people, lead_ids, result.deal_ids, addresses)
        result.leads, result.mailbox_drafts = _erase_leads(lead_ids, now)
        result.contacts = _erase_contacts(people, now)
        result.notes = _erase_notes(people, lead_ids)
        _forget_mutes(tenant_id, addresses)
        result.deal_notes = Note.objects.using(ALIAS).filter(kind="deal", record_id__in=result.deal_ids).count()
        if not apply:
            transaction.set_rollback(True, using=ALIAS)
    return result
