"""Who was on a call, tied to People of the call's project, never by itself.

- A personal room's seat is its contact from the start (the link named the person).
- A guest seat (name and e-mail from the join form) gets *suggestions*: people of this project holding that e-mail or
  that explicit phone number. A suggestion is shown, never applied: the CRM rule is that a match never links or merges.
- "Add to People" creates a new person from the seat (directory create and channel grants, one transaction, receipts
  through the directory's own commands) and ties the seat to it. An address already held by someone here is refused
  with the suggestion instead, so the click never makes a second person for one address.
- "Link to existing" ties the seat to a person of this project; "Unlink" undoes only such a link.
- A call shows in the person's history read once a seat is theirs; the speaker's name follows the link.

Every read and write needs `calls_use` and directory read in the call's project and organization.
"""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid5

from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from cmdop_crm.access.directory import directory_grants, lock_channel_steward, lock_directory_creator
from cmdop_crm.access.models import Project
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.channels import add_channel, normalize
from cmdop_crm.crm.apps.contacts.models import Contact, ContactChannel, ContactProject
from cmdop_crm.crm.apps.contacts.services import create_record

from .models import Room, Seat
from .services import ALIAS, _access

SUGGESTION_LIMIT = 5


class AddressHeld(RuntimeError):
    """The seat's address already belongs to someone in this project: link that person instead."""

    def __init__(self, suggestions):
        super().__init__("The address is already on a person here.")
        self.suggestions = suggestions


class SeatTaken(RuntimeError):
    """This person already holds another seat of the call."""


@dataclass(frozen=True)
class SeatView:
    id: UUID
    role: str
    kind: str                    # "staff", "client" (personal link), "linked", "guest"
    name: str
    email: str | None
    phone: str | None
    contact_id: UUID | None
    suggestions: tuple           # ((contact_id, name), ...) for an unlinked guest only
    joined_at: object


def _scope(actor_id, tenant_id, project_id):
    access = _access(actor_id, tenant_id, project_id)
    if not access.directory_read:
        raise AccessUnavailable()
    return dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)


def _room(scope, room_id, *, lock=False) -> Room:
    rows = Room.objects.using(ALIAS).filter(pk=room_id, tenant_id=scope["tenant_id"], project_id=scope["project_id"])
    room = (rows.select_for_update() if lock else rows).first()
    if room is None:
        raise AccessUnavailable()
    return room


def _seat(room, seat_id, *, lock=False) -> Seat:
    rows = Seat.objects.using(ALIAS).select_related("contact").filter(pk=seat_id, room=room)
    seat = (rows.select_for_update(of=("self",)) if lock else rows).first()
    if seat is None:
        raise AccessUnavailable()
    return seat


def _lookups(seat):
    found = []
    for kind, value in (("email", seat.guest_email), ("phone", seat.guest_phone)):
        if value:
            try:
                lookup = normalize(kind, value)[1]
            except ValueError:
                continue
            if lookup is not None:
                found.append((kind, lookup))
    return found


def suggestions_for(scope, seat) -> tuple:
    """People of this project holding the seat's e-mail or explicit phone, earliest first; at most five."""
    pairs = _lookups(seat)
    if not pairs:
        return ()
    matched = ContactChannel.objects.using(ALIAS).none()
    for kind, lookup in pairs:
        matched = matched | ContactChannel.objects.using(ALIAS).filter(kind=kind, lookup=lookup)
    rows = (matched.filter(Exists(directory_grants(**scope)), tenant_id=scope["tenant_id"],
                           project_id=scope["project_id"], enabled=True,
                           contact_id__in=ContactProject.objects.using(ALIAS).filter(
                               tenant_id=scope["tenant_id"], project_id=scope["project_id"], enabled=True)
                           .values("contact_id"))
            .order_by("created_at", "id").values_list("contact_id", "contact__name"))
    seen, out = set(), []
    for contact_id, name in rows:
        if contact_id not in seen:
            seen.add(contact_id)
            out.append((contact_id, name))
        if len(out) == SUGGESTION_LIMIT:
            break
    return tuple(out)


def _view(scope, room, seat) -> SeatView:
    if seat.user_id is not None:
        kind = "staff"
    elif seat.contact_id is not None:
        kind = "client" if seat.contact_id == room.contact_id and seat.linked_by_id is None else "linked"
    else:
        kind = "guest"
    return SeatView(id=seat.id, role=seat.role, kind=kind, name=seat.display_name, email=seat.guest_email or None,
                    phone=seat.guest_phone or None, contact_id=seat.contact_id,
                    suggestions=suggestions_for(scope, seat) if kind == "guest" else (), joined_at=seat.joined_at)


def read_seats(*, actor_id, tenant_id, project_id, room_id) -> list[SeatView]:
    with transaction.atomic(using=ALIAS):
        scope = _scope(actor_id, tenant_id, project_id)
        room = _room(scope, room_id)
        seats = Seat.objects.using(ALIAS).select_related("contact").filter(room=room).order_by("created_at", "id")
        return [_view(scope, room, seat) for seat in seats]


def _visible_contact(scope, contact_id) -> Contact:
    if not isinstance(contact_id, UUID):
        raise AccessUnavailable()
    contact = Contact.objects.using(ALIAS).filter(
        pk=contact_id, tenant_id=scope["tenant_id"],
        pk__in=ContactProject.objects.using(ALIAS).filter(tenant_id=scope["tenant_id"],
                                                          project_id=scope["project_id"], enabled=True)
        .values("contact_id")).first()
    if contact is None:
        raise AccessUnavailable()
    return contact


def _tie(room, seat, contact_id, actor_id):
    if seat.contact_id == contact_id:
        return False
    if Seat.objects.using(ALIAS).filter(room=room, contact_id=contact_id).exclude(pk=seat.pk).exists():
        raise SeatTaken()
    Seat.objects.using(ALIAS).filter(pk=seat.pk).update(contact_id=contact_id, linked_by_id=actor_id,
                                                        linked_at=timezone.now())
    return True


def link_seat(*, actor_id, tenant_id, project_id, room_id, seat_id, contact_id) -> SeatView:
    """Tie an unlinked guest seat (or re-tie one linked here) to a person of this project."""
    with transaction.atomic(using=ALIAS):
        scope = _scope(actor_id, tenant_id, project_id)
        room = _room(scope, room_id, lock=True)
        seat = _seat(room, seat_id, lock=True)
        if seat.user_id is not None or (seat.contact_id is not None and seat.linked_by_id is None):
            raise AccessUnavailable()  # staff and the personal link's own seat are not relinked
        _visible_contact(scope, contact_id)
        _tie(room, seat, contact_id, actor_id)
        return _view(scope, room, _seat(room, seat_id))


def unlink_seat(*, actor_id, tenant_id, project_id, room_id, seat_id) -> SeatView:
    with transaction.atomic(using=ALIAS):
        scope = _scope(actor_id, tenant_id, project_id)
        room = _room(scope, room_id, lock=True)
        seat = _seat(room, seat_id, lock=True)
        if seat.linked_by_id is None:
            raise AccessUnavailable()
        Seat.objects.using(ALIAS).filter(pk=seat.pk).update(contact=None, linked_by=None, linked_at=None)
        return _view(scope, room, _seat(room, seat_id))


def add_seat_to_people(*, actor_id, tenant_id, project_id, room_id, seat_id, command_id) -> SeatView:
    """Create a person from an unlinked guest seat and tie the seat to them. A repeat returns the same seat."""
    if not isinstance(command_id, UUID):
        raise ValueError("A command UUID is required.")
    with transaction.atomic(using=ALIAS):
        scope = _scope(actor_id, tenant_id, project_id)
        lock_directory_creator(**scope)
        lock_channel_steward(**scope)
        # One add at a time per project, after the tenant and account locks: the match and the create are one step.
        if Project.objects.using(ALIAS).select_for_update().filter(
                pk=project_id, tenant_id=tenant_id, enabled=True).only("pk").first() is None:
            raise AccessUnavailable()
        room = _room(scope, room_id, lock=True)
        seat = _seat(room, seat_id, lock=True)
        if seat.contact_id is not None:
            if seat.linked_by_id is None:
                raise AccessUnavailable()
            return _view(scope, room, seat)  # already a person (a repeat of this add, or linked by someone)
        if seat.user_id is not None or not seat.guest_name:
            raise AccessUnavailable()
        held = suggestions_for(scope, seat)
        if held:
            raise AddressHeld(held)
        card = create_record(**scope, kind="contact", name=seat.guest_name[:255],
                             command_id=uuid5(command_id, "contact"))
        for kind, value in (("email", seat.guest_email), ("phone", seat.guest_phone)):
            if value:
                try:
                    add_channel(**scope, contact_id=card.id, kind=kind, value=value,
                                command_id=uuid5(command_id, kind))
                except ValueError:
                    if kind == "email":
                        raise
        _tie(room, seat, card.id, actor_id)
        return _view(scope, room, _seat(room, seat_id))


@dataclass(frozen=True)
class PersonCall:
    room_id: UUID
    title: str
    state: str
    created_at: object
    seat_id: UUID


def person_calls(*, actor_id, tenant_id, project_id, contact_id, limit: int = 50) -> list[PersonCall]:
    """The person's calls in this project, newest first: what their history shows."""
    with transaction.atomic(using=ALIAS):
        scope = _scope(actor_id, tenant_id, project_id)
        _visible_contact(scope, contact_id)
        rows = (Seat.objects.using(ALIAS)
                .filter(contact_id=contact_id, room__tenant_id=tenant_id, room__project_id=project_id)
                .select_related("room").order_by("-room__created_at", "-room_id")[:max(1, min(limit, 200))])
        return [PersonCall(room_id=s.room_id, title=s.room.title, state=s.room.state, created_at=s.room.created_at,
                           seat_id=s.id) for s in rows]
