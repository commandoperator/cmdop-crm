"""The morning brief: one read of what the day starts with.

Built from the desk's obligations (`obligations.read_obligations`) and the sales reads, each under its own grant.
A section this operator cannot read, or that has no source yet, is `unavailable`: the brief never shows a known
zero for it. `today` is the host's day; nothing here reads a clock.

Sections, in the order they are worked: new leads since yesterday; replies owed, oldest first; follow-ups due today; calls today
(no calendar source yet); held for review; gone quiet (a follow-up the rules set has passed); waiting on them;
and on Mondays the review of open deals under 60.
"""
from dataclasses import dataclass
from datetime import date, timedelta

from django.apps import apps
from django.db import transaction

from cmdop_crm.access.services import ALIAS, AccessUnavailable

from .obligations import read_obligations

SECTIONS = ("new_leads", "replies", "follow_ups_today", "calls_today", "held", "gone_quiet", "waiting", "review")


@dataclass(frozen=True, slots=True)
class BriefSection:
    key: str
    available: bool
    items: list
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class MorningBrief:
    today: date
    sections: list


def _sales(read, **kwargs):
    if not apps.is_installed("cmdop_crm.crm.apps.sales"):
        return None
    try:
        with transaction.atomic(using=ALIAS):
            return read(**kwargs)
    except AccessUnavailable:
        return None


def read_morning_brief(*, actor_id, tenant_id, project_id, today):
    if type(today) is not date:
        raise ValueError("today must be a calendar day.")
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    try:
        desk = read_obligations(**scope, today=today)
    except AccessUnavailable:
        desk = None
    sections = {}

    def put(key, result):
        sections[key] = BriefSection(key, False, []) if result is None else BriefSection(key, True, *result)

    if apps.is_installed("cmdop_crm.crm.apps.sales"):
        from .apps.sales.events import snoozed
        from .apps.sales.reads import list_held_leads, list_new_leads, list_review_deals
        hidden, woken = snoozed(actor_id=actor_id, project_id=project_id, today=today)

        def leads(result, card=lambda row: row):
            # Snoozed leads stay out until their day, then come first.
            if result is None:
                return None
            rows, truncated = result
            rows = [r for r in rows if f"lead:{card(r).id}" not in hidden]
            rows.sort(key=lambda r: f"lead:{card(r).id}" not in woken)
            return rows, truncated

        put("new_leads", leads(_sales(list_new_leads, **scope, since=today - timedelta(days=1))))
        put("held", leads(_sales(list_held_leads, **scope), card=lambda h: h.card))
        review = _sales(list_review_deals, **scope)
        # Read every day, so a missing grant shows as unavailable; its rows go out on Mondays only.
        put("review", review if review is None or today.weekday() == 0 else ([], False))
    else:
        for key in ("new_leads", "held", "review"):
            put(key, None)

    def from_desk(kinds, keep, order):
        if desk is None:
            return None
        sources = [s for s in desk.sources if set(s.kinds) & set(kinds)]
        if not sources or all(s.coverage == "unavailable" for s in sources):
            return None
        rows = sorted((i for i in desk.items if i.kind in kinds and keep(i)), key=order)
        return rows, any(s.truncated for s in sources)

    oldest = lambda i: (i.due_on is None, i.due_on or today, i.id)  # noqa: E731 - undated last
    put("replies", from_desk(("reply",), lambda i: True, oldest))
    put("follow_ups_today", from_desk(("followup",), lambda i: i.due_on == today, oldest))
    put("gone_quiet", from_desk(("followup",), lambda i: i.due_on is not None and i.due_on < today, oldest))
    put("waiting", from_desk(("waiting",), lambda i: True, oldest))
    put("calls_today", None)
    if not any(s.available for s in sections.values()):
        raise AccessUnavailable()
    return MorningBrief(today, [sections[k] for k in SECTIONS])
