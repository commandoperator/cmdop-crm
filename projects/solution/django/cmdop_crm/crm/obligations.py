"""The desk's obligations read: what the operator owes in one project, by source.

Each source is read under its own grant. A source this operator cannot read, or that is not built or not
installed in this profile, is listed as `unavailable`, so the desk never shows a known zero for it.
Only when no source can be read at all is the project refused. Items carry facts; the profile writes the text.
"""
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from django.apps import apps
from django.db import transaction

from cmdop_crm.access.services import ALIAS, AccessUnavailable

KINDS = ("reply", "followup", "promised", "waiting")
COVERAGE = ("complete", "incomplete", "unavailable")


@dataclass(frozen=True, slots=True)
class ObligationSource:
    id: str
    kinds: tuple
    coverage: str
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class ObligationItem:
    id: str
    kind: str
    source_id: str
    contact_id: UUID | None
    contact_name: str | None
    deal_id: UUID | None
    deal_name: str | None
    due_on: date | None
    revision: str


@dataclass(frozen=True, slots=True)
class Obligations:
    today: date
    sources: list
    items: list
    # Items this person snoozed whose day has come: they go back on top. Snoozed ones are not in `items`.
    woken: frozenset = frozenset()


def _mail(actor_id, tenant_id, project_id):
    source = ("mail", ("reply", "waiting"))
    if not apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts"):
        return ObligationSource(*source, "unavailable"), []
    from cmdop_crm.communications.registry import MailUnavailable
    from cmdop_crm.crm.apps.inquiry_contacts.workspace import list_reply_obligations, list_thread_obligations
    try:
        page = list_reply_obligations(user_id=actor_id, tenant_id=tenant_id, project_id=project_id)
        threads, threads_truncated = list_thread_obligations(user_id=actor_id, tenant_id=tenant_id,
                                                             project_id=project_id)
    except MailUnavailable:
        return ObligationSource(*source, "unavailable"), []
    # A reply source has no received time recorded, so it has no due day and never counts in Today.
    items = [ObligationItem(f"mail:{r.source_id}", "reply", "mail", r.contact_id, r.contact_name, None, None, None,
                            str(r.revision)) for r in page.items]
    # A polled conversation is due from the day its newest message arrived.
    items += [ObligationItem(f"mail:{t.source_id}", t.kind, "mail", t.contact_id, t.name, None, None, t.due_on,
                             str(t.revision)) for t in threads]
    return ObligationSource(*source, "incomplete" if page.undecided else "complete",
                            page.truncated or threads_truncated), items


def _deals(actor_id, tenant_id, project_id):
    source = ("deals", ("followup",))
    if not apps.is_installed("cmdop_crm.crm.apps.sales"):
        return ObligationSource(*source, "unavailable"), []
    from cmdop_crm.crm.apps.sales.reads import list_follow_ups
    try:
        with transaction.atomic(using=ALIAS):
            page = list_follow_ups(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    except AccessUnavailable:
        return ObligationSource(*source, "unavailable"), []
    items = [ObligationItem(f"deals:{f.deal_id}", "followup", "deals", f.contact_id, f.contact_name, f.deal_id,
                            f.deal_name, f.due_on, str(f.version)) for f in page.items]
    return ObligationSource(*source, "complete", page.truncated), items


def read_obligations(*, actor_id, tenant_id, project_id, today):
    """`today` is the host's calendar day; this read compares nothing with a clock."""
    if type(today) is not date:
        raise ValueError("today must be a calendar day.")
    sources, items = [], []
    for read in (_mail, _deals):
        source, rows = read(actor_id, tenant_id, project_id)
        sources.append(source)
        items.extend(rows)
    # Promised and waiting come from tasks, which have no native source yet.
    sources.append(ObligationSource("tasks", ("promised", "waiting"), "unavailable"))
    if all(source.coverage == "unavailable" for source in sources):
        raise AccessUnavailable()
    hidden, woken = _snoozed(actor_id, project_id, today)
    items = [i for i in items if i.id not in hidden]
    items.sort(key=lambda i: i.id not in woken)  # stable: woken first, the rest as they were
    return Obligations(today, sources, items, frozenset(i.id for i in items if i.id in woken))


def _snoozed(actor_id, project_id, today):
    if not apps.is_installed("cmdop_crm.crm.apps.sales"):
        return set(), set()
    from cmdop_crm.crm.apps.sales.events import snoozed
    return snoozed(actor_id=actor_id, project_id=project_id, today=today)
