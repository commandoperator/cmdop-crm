"""Engine events and snoozes.

Events: new lead (at intake), reply received (from the mail poller), follow-up due (a daily sweep the worker runs
with its own day), stage proposal (reserved). Each happens once (`dedupe`) and carries no text. A reader sees the
sales kinds under the sales read grant and a reply only on a mail route it reads.

Snoozes: a person hides one item of their lists until a day; on that day it comes back at the top until they act
on it (clear it) or snooze it again. Nothing here reads a clock: the day comes from the caller.
"""
import re
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from django.apps import apps
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from cmdop_crm.access.directory import directory_grants
from cmdop_crm.access.sales import sales_grants
from cmdop_crm.access.services import ALIAS, AccessUnavailable, _primary

from .models import Deal, DealParticipant, EngineEvent, Snooze, Stage

SALES_KINDS = ("new_lead", "follow_up_due", "stage_proposal")
EVENT_PAGE = 200
ITEM = re.compile(r"^(mail|deals|lead):[0-9a-f-]{1,64}$")


def emit(*, project_id, kind, ref, dedupe, at, route_id=None):
    """Record one event once; returns True when it is new. Called inside the writer's own transaction."""
    _, made = EngineEvent.objects.using(ALIAS).get_or_create(
        project_id=project_id, kind=kind, dedupe=str(dedupe)[:80],
        defaults=dict(ref=str(ref), occurred_at=at, route_id=route_id))
    return made


def emit_due_follow_ups(*, tenant_id, project_id, today):
    """The worker's daily sweep: one `follow_up_due` per deal and due day, for the deals the follow-up list shows."""
    if type(today) is not date:
        raise ValueError("today must be a calendar day.")
    from cmdop_crm.crm.apps.contacts.models import ContactRestriction
    _primary()
    with transaction.atomic(using=ALIAS):
        due = Deal.objects.using(ALIAS).filter(
            Q(stage__outcome=Stage.Outcome.OPEN) | Q(stage__follow_up_every__isnull=False)
            | ~Q(stage__follow_up_days=[]) | ~Q(stage__follow_up_dates=[]), project_id=project_id, tenant_id=tenant_id,
            next_follow_up_on__lte=today,
        ).exclude(Exists(DealParticipant.objects.using(ALIAS).filter(
            deal=OuterRef("pk"), active=True, role=DealParticipant.Role.CLIENT,
            contact_binding__contact__in=ContactRestriction.objects.using(ALIAS).filter(blocked=True)
            .values("contact_id")))).values_list("pk", "next_follow_up_on")
        at = timezone.make_aware(datetime.combine(today, datetime.min.time()))
        return sum(emit(project_id=project_id, kind="follow_up_due", ref=pk, dedupe=f"{pk}:{on.isoformat()}", at=at)
                   for pk, on in due)


@dataclass(frozen=True, slots=True)
class Event:
    id: int
    kind: str
    ref: str
    occurred_at: datetime


def _mail_routes(actor_id, tenant_id, project_id):
    if not apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts"):
        return None
    from cmdop_crm.communications.registry import MailUnavailable
    from cmdop_crm.crm.apps.inquiry_contacts.workspace import _workspace_mail_grants
    try:
        _, _, grants = _workspace_mail_grants(actor_id, tenant_id, project_id)
    except (MailUnavailable, AccessUnavailable):
        return None
    # No readable route is no mail access, not an empty one: with no sales grant either, the read is refused.
    return grants.values("route_id") if grants.exists() else None


def list_events(*, actor_id, tenant_id, project_id, after_id=0, limit=EVENT_PAGE):
    """Events after a cursor, oldest first, each kind under its own grant. Returns (events, next cursor)."""
    if type(after_id) is not int or after_id < 0 or type(limit) is not int or not 1 <= limit <= EVENT_PAGE:
        raise ValueError("Invalid event page.")
    _primary()
    with transaction.atomic(using=ALIAS):
        sales = sales_grants(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id).exists()
        routes = _mail_routes(actor_id, tenant_id, project_id)
        if not sales and routes is None:
            raise AccessUnavailable()
        seen = Q(kind__in=SALES_KINDS) if sales else Q(pk__in=[])
        if routes is not None:
            seen |= Q(kind="reply_received", route_id__in=routes)
        rows = list(EngineEvent.objects.using(ALIAS).filter(seen, project_id=project_id, project__tenant_id=tenant_id,
                                                            pk__gt=after_id).order_by("pk")[:limit])
        return [Event(r.pk, r.kind, r.ref, r.occurred_at) for r in rows], (rows[-1].pk if rows else after_id)


# Snoozes ------------------------------------------------------------------------------------------------

def _member(actor_id, tenant_id, project_id):
    _primary()
    if not directory_grants(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id).filter(
            directory_read=True).exists():
        raise AccessUnavailable()


def snooze_item(*, actor_id, tenant_id, project_id, item, until):
    """Hide one item of my lists until `until` (a later snooze of the same item replaces this one)."""
    if type(item) is not str or not ITEM.match(item) or type(until) is not date:
        raise ValueError("Invalid snooze.")
    with transaction.atomic(using=ALIAS):
        _member(actor_id, tenant_id, project_id)
        Snooze.objects.using(ALIAS).filter(project_id=project_id, actor_id=actor_id, item=item,
                                           cleared=False).update(cleared=True)
        return Snooze.objects.using(ALIAS).create(project_id=project_id, actor_id=actor_id, item=item,
                                                  until=until).until


def clear_snooze(*, actor_id, tenant_id, project_id, item):
    """I acted on it or changed my mind: the item is an ordinary list item again."""
    with transaction.atomic(using=ALIAS):
        _member(actor_id, tenant_id, project_id)
        return Snooze.objects.using(ALIAS).filter(project_id=project_id, actor_id=actor_id, item=item,
                                                  cleared=False).update(cleared=True) > 0


def snoozed(*, actor_id, project_id, today):
    """(hidden, woken): items hidden until after today, and items whose day has come, for this person."""
    rows = Snooze.objects.using(ALIAS).filter(project_id=project_id, actor_id=actor_id, cleared=False)
    hidden = set(rows.filter(until__gt=today).values_list("item", flat=True))
    woken = set(rows.filter(until__lte=today).values_list("item", flat=True))
    return hidden, woken


def lead_item(lead_id):
    return f"lead:{lead_id}" if isinstance(lead_id, UUID) else f"lead:{UUID(str(lead_id))}"
