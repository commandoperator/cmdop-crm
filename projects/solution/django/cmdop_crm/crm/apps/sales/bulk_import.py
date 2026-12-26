"""Move people and old leads in from another system: the same commands a person runs, no new path.

Rows are dicts, contacts before leads:

    {"type": "contact", "source": "shop-user", "id": "17", "name": "...", "emails": ["..."], "phones": ["..."],
     "do_not_contact": true}
    {"type": "lead", "key": "shop-lead:9", "source": "old_forms", "received_at": "2026-01-31T10:00:00+00:00",
     "status": "contacted", "name": "", "email": "", "phone": "", "company": "", "form": "", "message": "",
     "contact_channel": "telegram", "contact_handle": "", "details": {"country": "DE"},
     "reply_subject": "", "reply_text": "", "reply_author": ""}

Everything runs in one transaction as the project's intake account. A dry run does all of it and rolls back, so its
numbers are what the real run gives. One refused row stops the real run whole. A repeated run changes nothing: contacts
replay by their source and id, leads by their key. An exact email known on one contact joins the row to that contact.

`reply_text` with `reply_author`, who or what wrote it, is an answer prepared elsewhere. A repeated run replaces them while the lead is still new.

`do_not_contact` is for a person who asked for that in the other system: true, or leave it out. It blocks replies and
follow-ups for the whole contact; only a reviewed release takes it away, never a later import.

Old leads raise no `new_lead` event, and their lead source must not name a pipeline: the sweep that opens deals from
ready leads would otherwise answer years of history. Outcomes carry row numbers, never names or addresses.
"""
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID, uuid5

from django.db import transaction

from cmdop_crm.access.services import ALIAS, AccessUnavailable, _primary
from cmdop_crm.crm.apps.contacts.channels import add_channel, normalize
from cmdop_crm.crm.apps.contacts.models import ContactChannel, ContactRestriction, DirectoryCreation
from cmdop_crm.crm.apps.contacts.restrictions import observe_restriction
from cmdop_crm.crm.apps.contacts.services import CommandConflict, VersionConflict, create_record

from .models import EraseRequest, IntakeActor, Lead, LeadSource
from .services import APPLIED, LEAD_STATUSES, prepare_reply, record_intake, set_lead_status

_ROWS = UUID("b3c0f7a2-51d6-4a0c-9e6f-7d1f2a8c4e90")
CONTACT_KEYS = {"type", "source", "id", "name", "emails", "phones", "do_not_contact"}
LEAD_KEYS = {"type", "key", "source", "received_at", "status", "name", "email", "phone", "company", "form", "message",
             "ad_consent", "contact_channel", "contact_handle", "details", "reply_subject", "reply_text",
             "reply_author"}


@dataclass
class Result:
    counts: Counter = field(default_factory=Counter)
    refused: list = field(default_factory=list)  # (row number, reason)
    applied: bool = False


class Refused(ValueError):
    """A row the import cannot take; the text names the reason, never the data."""


def _step(project_id, *parts):
    return uuid5(_ROWS, ":".join(map(str, (project_id, *parts))))


def _strings(row, name):
    values = row.get(name, [])
    if not isinstance(values, list) or any(not isinstance(v, str) or not v.strip() for v in values):
        raise Refused(f"{name} is not a list of texts")
    return values


def _contact(scope, row):
    source, key = row.get("source"), row.get("id")
    if set(row) - CONTACT_KEYS or not all(isinstance(v, str) and v.strip() for v in (source, key)):
        raise Refused("a contact needs source and id, and no other fields")
    if row.get("do_not_contact", True) is not True:
        raise Refused("do_not_contact is true or left out")
    emails, phones = _strings(row, "emails"), _strings(row, "phones")
    name = (row.get("name") or "").strip() or next(iter(emails), "")
    if not name:
        raise Refused("a contact needs a name or an email")
    project_id, step = scope["project_id"], _step(scope["project_id"], "contact", source, key)
    created = DirectoryCreation.objects.using(ALIAS).filter(
        project_id=project_id, actor_id=scope["actor_id"], command_id=step).select_related("contact").first()
    known = created is not None
    if known and created.contact.erased_at is not None:
        return "contact erased, left out"
    if not known:
        try:
            lookups = {normalize(ContactChannel.Kind.EMAIL, e)[1] for e in emails}
        except ValueError:
            raise Refused("an email is not readable") from None
        found = set(ContactChannel.objects.using(ALIAS).filter(
            project_id=project_id, kind=ContactChannel.Kind.EMAIL, lookup__in=lookups, enabled=True,
        ).values_list("contact_id", flat=True)[:2])
        if len(found) > 1:
            raise Refused("its emails belong to several contacts")
        if found:
            return _marked(scope, row, found.pop(), "contact joined")
    card = create_record(**scope, kind="contact", name=name[:255], command_id=step)
    for kind, values in ((ContactChannel.Kind.EMAIL, emails), (ContactChannel.Kind.PHONE, phones)):
        for value in values:
            try:
                add_channel(**scope, contact_id=card.id, kind=kind, value=value,
                            command_id=_step(project_id, "channel", source, key, kind, value))
            except ValueError:
                raise Refused(f"a {kind} is not readable") from None
    return _marked(scope, row, card.id, "contact same" if known else "contact new")


def _marked(scope, row, contact_id, outcome):
    if "do_not_contact" not in row:
        return outcome
    # One known fact of the old system, so always its first position: a repeated run replays it.
    observe_restriction(tenant_id=scope["tenant_id"], contact_id=contact_id, flag=ContactRestriction.Flag.CONTACT,
                        position=1, value=True, reason=f"moved in from {row['source']}")
    return outcome + ", do not contact"


def _lead(scope, row, sources):
    if set(row) - LEAD_KEYS:
        raise Refused("a lead has unknown fields")
    source, status = row.get("source"), row.get("status")
    if source not in sources:
        raise Refused("its lead source is not configured or is off")
    if sources[source]:
        raise Refused("its lead source opens deals; old leads need a source without a pipeline")
    if status not in LEAD_STATUSES or status == "converted":
        raise Refused("its status is not one an old lead can have")
    try:
        received_at = datetime.fromisoformat(row.get("received_at"))
    except (TypeError, ValueError):
        raise Refused("received_at is not a date and time") from None
    texts = {k: row.get(k) or "" for k in ("name", "email", "phone", "company", "form", "message",
                                                "contact_channel", "contact_handle")}
    place = {k: scope[k] for k in ("tenant_id", "project_id")}
    if EraseRequest.objects.using(ALIAS).filter(project_id=scope["project_id"], intake_key=str(row.get("key") or "")).exists():
        return "lead left out: its person asked to be erased"
    lead_id, outcome = record_intake(**place, intake_key=row.get("key"), received_at=received_at, source=source,
                                     ad_consent=row.get("ad_consent"), details=row.get("details"),
                                     announce=False, **texts)
    # Before the status: an answered lead keeps the text that came with it.
    reply = {k: row.get(f"reply_{k}") or "" for k in ("subject", "text", "author")}
    prepared = any(reply.values()) and prepare_reply(project_id=scope["project_id"], lead_id=lead_id, **reply)
    if outcome != APPLIED:
        return "lead same, new prepared reply" if prepared else "lead same"
    if status != "new":
        set_lead_status(**scope, lead_id=lead_id, status=status, expected_version=1,
                        command_id=_step(scope["project_id"], "status", row["key"]))
    lead = Lead.objects.using(ALIAS).get(pk=lead_id)
    if lead.admission == "held":
        return f"lead new, held: {lead.admission_reason}"
    return "lead new, known person" if lead.match_binding_id else "lead new, unknown person"


def run(*, tenant_id, project_id, rows, apply=False):
    """Import `rows`; without `apply`, or when any row is refused, nothing stays."""
    _primary()
    actor = IntakeActor.objects.using(ALIAS).filter(project_id=project_id, project__tenant_id=tenant_id).first()
    if actor is None:
        raise AccessUnavailable()
    scope = dict(actor_id=actor.user_id, tenant_id=tenant_id, project_id=project_id)
    sources = dict(LeadSource.objects.using(ALIAS).filter(project_id=project_id, enabled=True)
                   .values_list("key", "pipeline_key"))
    result, leads_began = Result(), False
    with transaction.atomic(using=ALIAS):
        for number, row in enumerate(rows, 1):
            try:
                kind = row.get("type") if isinstance(row, dict) else None
                if kind not in ("contact", "lead"):
                    raise Refused("its type is neither contact nor lead")
                if kind == "contact" and leads_began:
                    raise Refused("contacts come before leads, so leads find their person")
                leads_began = kind == "lead"
                with transaction.atomic(using=ALIAS):
                    result.counts[_contact(scope, row) if kind == "contact" else _lead(scope, row, sources)] += 1
            except Refused as error:
                result.refused.append((number, str(error)))
            except (CommandConflict, VersionConflict):
                result.refused.append((number, "it was imported before with different values"))
            except ValueError:
                result.refused.append((number, "a value is missing, too long or of the wrong kind"))
        result.applied = apply and not result.refused
        if not result.applied:
            transaction.set_rollback(True, using=ALIAS)
    return result
