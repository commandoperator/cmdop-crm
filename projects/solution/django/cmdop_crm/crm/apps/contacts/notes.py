"""Notes a person writes beside a contact, a company, a lead or a deal.

A note is read where its record is read, and written by whoever may change that record: People by its own rights, leads and deals by the
Sales rights. It is not edited; taking it off hides it and bringing it back shows it again. Erasing a person (cmdop_crm.crm.erasure) empties the
notes on them and on their leads.
"""
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from django.apps import apps
from django.db import router, transaction
from django.utils import timezone

from cmdop_crm.access.directory import directory_grants, lock_directory_creator
from cmdop_crm.access.services import ALIAS, AccessUnavailable, _primary

from .models import CompanyProject, Contact, ContactProject, Note
from .services import CommandConflict

TEXT_LIMIT = 4000
LIST_LIMIT = 100
SALES_KINDS = ("lead", "deal")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|[\ud800-\udfff]")


@dataclass(frozen=True, slots=True)
class NoteItem:
    id: UUID
    text: str
    # The writer's name, "" when the account has none; `mine` for the reader's own.
    author: str
    mine: bool
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Notes:
    kind: str
    record_id: UUID
    items: tuple
    # There are older ones than the list shows.
    truncated: bool
    # The reader may write here; every command checks the right again under lock.
    may_change: bool


def _checked(kind, record_id):
    if kind not in Note.Kind.values or not isinstance(record_id, UUID):
        raise ValueError("A known kind and a record UUID are required.")
    if kind in SALES_KINDS and not apps.is_installed("cmdop_crm.crm.apps.sales"):
        raise AccessUnavailable()
    _primary()
    if router.db_for_write(Note) != ALIAS:
        raise AccessUnavailable()


def _grants(scope, kind):
    if kind in SALES_KINDS:
        from cmdop_crm.access.sales import sales_grants
        return sales_grants(**scope), "sales_change"
    return directory_grants(**scope), "directory_create"


def _require_record(scope, kind, record_id):
    """The record is in this project and readable by this person; otherwise the same refusal as for one that does not exist."""
    place = dict(project_id=scope["project_id"], tenant_id=scope["tenant_id"])
    if kind == "contact":
        rows = ContactProject.objects.using(ALIAS).filter(contact_id=record_id, enabled=True, **place)
    elif kind == "company":
        rows = CompanyProject.objects.using(ALIAS).filter(company_id=record_id, enabled=True, **place)
    elif kind == "lead":
        rows = apps.get_model("crm_sales", "Lead").objects.using(ALIAS).filter(pk=record_id, erased_at__isnull=True, **place)
    else:
        rows = apps.get_model("crm_sales", "Deal").objects.using(ALIAS).filter(pk=record_id, **place)
    if not _grants(scope, kind)[0].exists() or not rows.exists():
        raise AccessUnavailable()


def _records(kind, record_id):
    """A contact and those merged into it: their notes go on with the one that stayed."""
    found, fresh = {record_id}, {record_id}
    while kind == "contact" and fresh:
        fresh = set(Contact.objects.using(ALIAS).filter(merged_into__in=fresh).values_list("pk", flat=True)) - found
        found |= fresh
    return found


def _list(scope, kind, record_id):
    rows = list(Note.objects.using(ALIAS).filter(
        project_id=scope["project_id"], tenant_id=scope["tenant_id"], kind=kind, record_id__in=_records(kind, record_id), removed_at__isnull=True,
    ).select_related("author").order_by("-created_at", "-id")[:LIST_LIMIT + 1])
    grants, action = _grants(scope, kind)
    return Notes(kind, record_id, tuple(
        NoteItem(row.pk, row.text, " ".join(x for x in (row.author.first_name, row.author.last_name) if x).strip(),
                 row.author_id == scope["actor_id"], row.created_at) for row in rows[:LIST_LIMIT]),
        len(rows) > LIST_LIMIT, grants.filter(**{action: True}).exists())


def read_notes(*, actor_id, tenant_id, project_id, kind, record_id):
    _checked(kind, record_id)
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    with transaction.atomic(using=ALIAS):
        _require_record(scope, kind, record_id)
        return _list(scope, kind, record_id)


def _lock_writer(scope, kind, record_id):
    if kind in SALES_KINDS:
        from cmdop_crm.access.sales import lock_sales_actor
        lock_sales_actor(**scope)
    else:
        lock_directory_creator(**scope)
    _require_record(scope, kind, record_id)


def add_note(*, actor_id, tenant_id, project_id, kind, record_id, text, command_id):
    _checked(kind, record_id)
    if not isinstance(text, str) or not isinstance(command_id, UUID):
        raise ValueError("A text and a command UUID are required.")
    text = unicodedata.normalize("NFC", text.replace("\r\n", "\n")).strip()
    if not text or len(text) > TEXT_LIMIT or _CONTROL.search(text):
        raise ValueError(f"A note has 1 to {TEXT_LIMIT} plain characters.")
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    with transaction.atomic(using=ALIAS):
        _lock_writer(scope, kind, record_id)
        said = Note.objects.using(ALIAS).filter(project_id=project_id, author_id=actor_id, command_id=command_id).first()
        if said is None:
            Note.objects.using(ALIAS).create(tenant_id=tenant_id, project_id=project_id, kind=kind, record_id=record_id, author_id=actor_id,
                                             text=text, command_id=command_id)
        elif (said.kind, said.record_id, said.text) != (kind, record_id, text):
            raise CommandConflict("Command already used with different input.")
        return _list(scope, kind, record_id)


def set_note_present(*, actor_id, tenant_id, project_id, kind, record_id, note_id, present):
    """Take a note off (False) or bring it back (True). Asking for the state it has changes nothing, so it needs no receipt."""
    _checked(kind, record_id)
    if not isinstance(note_id, UUID) or type(present) is not bool:
        raise ValueError("A note UUID and a state are required.")
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    with transaction.atomic(using=ALIAS):
        _lock_writer(scope, kind, record_id)
        rows = Note.objects.using(ALIAS).filter(pk=note_id, tenant_id=tenant_id, project_id=project_id, kind=kind,
                                                record_id__in=_records(kind, record_id))
        if not rows.exists():
            raise AccessUnavailable()
        rows.filter(removed_at__isnull=not present).update(removed_at=None if present else timezone.now(),
                                                           removed_by_id=None if present else actor_id)
        return _list(scope, kind, record_id)
