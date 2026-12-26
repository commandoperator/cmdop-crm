"""What the Calls section reads. Three queues of one project, newest first, keyset pages:

- `live`: rooms still open;
- `follow-up`: rooms with a guest not yet tied to a person (Add to People or Link to existing waits);
- `all`: every room.

The call detail is the room, its link and its seats (with suggested people). Recording, transcript and summary join the
detail later. Every read needs `calls_use` and directory read in the call's own project and organization.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q

from cmdop_crm.access.services import AccessUnavailable

from . import conf
from .models import Room, Seat
from .people import _scope, read_seats
from .services import ALIAS

QUEUES = ("live", "follow-up", "all")
PAGE = 50


@dataclass(frozen=True)
class CallRow:
    id: UUID
    title: str
    state: str
    recorded: bool
    personal: bool
    created_at: datetime
    closed_at: datetime | None
    seats: int
    unlinked_guests: int
    people: tuple            # names of the people on the call (personal client and linked guests), at most three


def _cursor(value, tenant_id, project_id):
    """The cursor is the last room's id; its time is read here, inside the same project."""
    if value in (None, ""):
        return None
    try:
        room_id = UUID(value)
    except (ValueError, TypeError):
        raise ValueError("Bad cursor.") from None
    if str(room_id) != value:
        raise ValueError("Bad cursor.")
    stamp = Room.objects.using(ALIAS).filter(pk=room_id, tenant_id=tenant_id, project_id=project_id).values_list(
        "created_at", flat=True).first()
    if stamp is None:
        raise ValueError("Bad cursor.")
    return stamp, room_id


def list_calls(*, actor_id, tenant_id, project_id, queue: str, after: str | None = None):
    if queue not in QUEUES:
        raise ValueError("Unknown queue.")
    with transaction.atomic(using=ALIAS):
        _scope(actor_id, tenant_id, project_id)
        cursor = _cursor(after, tenant_id, project_id)
        unlinked = Seat.objects.using(ALIAS).filter(room=OuterRef("pk"), role=Seat.Role.GUEST, user__isnull=True,
                                                    contact__isnull=True)
        rows = (Room.objects.using(ALIAS).filter(tenant_id=tenant_id, project_id=project_id)
                .annotate(seat_count=Count("seats", distinct=True),
                          unlinked_count=Count("seats", distinct=True, filter=Q(
                              seats__role=Seat.Role.GUEST, seats__user__isnull=True, seats__contact__isnull=True))))
        if queue == "live":
            rows = rows.filter(state=Room.State.OPEN)
        elif queue == "follow-up":
            rows = rows.filter(Exists(unlinked))
        if cursor is not None:
            stamp, room = cursor
            rows = rows.filter(Q(created_at__lt=stamp) | Q(created_at=stamp, pk__lt=room))
        page = list(rows.order_by("-created_at", "-pk")[:PAGE + 1])
        more = len(page) > PAGE
        page = page[:PAGE]
        names = {}
        for room_id, name in (Seat.objects.using(ALIAS).filter(room__in=page, contact__isnull=False)
                              .order_by("created_at").values_list("room_id", "contact__name")):
            names.setdefault(room_id, [])
            if len(names[room_id]) < 3:
                names[room_id].append(name)
        items = [CallRow(id=r.pk, title=r.title, state=r.state, recorded=r.recorded, personal=r.contact_id is not None,
                         created_at=r.created_at, closed_at=r.closed_at, seats=r.seat_count,
                         unlinked_guests=r.unlinked_count, people=tuple(names.get(r.pk, ()))) for r in page]
        next_cursor = str(page[-1].pk) if more else None
        return items, next_cursor


def call_detail(*, actor_id, tenant_id, project_id, room_id) -> dict:
    with transaction.atomic(using=ALIAS):
        _scope(actor_id, tenant_id, project_id)
        room = Room.objects.using(ALIAS).select_related("contact").filter(
            pk=room_id, tenant_id=tenant_id, project_id=project_id).first()
        if room is None:
            raise AccessUnavailable()
        seats = read_seats(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id, room_id=room_id)
        meet = conf.current().meet_url
        return {"room": room, "seats": seats,
                "join_url": f"{meet}/j/{room.slug}" if meet and room.state == Room.State.OPEN else None}
