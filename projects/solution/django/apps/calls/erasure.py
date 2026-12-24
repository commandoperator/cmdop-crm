"""What calls keep about people, and when it goes.

- Audio, transcript and summary are kept; a per-deployment audio retention exists in the settings
  and is off by default (0). Their sweep arrives with the recording.
- A guest seat never tied to a person is erased after the guest retention (90 days by default): the seat row goes,
  and with it everything recorded under that seat once it is stored (rows cascade from the seat).
- `erase_person` removes a person from every call of their organization: their seats lose the person, the name, the
  address and the device claim (the seat stays as an anonymous "Erased person" so the call's shape survives); a personal
  room stops naming them and is closed. The CRM has no contact erase yet; when it comes, it calls this function.

Neither step reads or writes another organization's rows. Both are idempotent.
"""
from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import conf
from .models import Room, Seat

ALIAS = "default"
ERASED = "Erased person"


def sweep_guests(*, now=None) -> int:
    """Delete guest seats never tied to a person, older than the guest retention. Returns how many went."""
    days = conf.current().guest_retention_days
    cutoff = (now or timezone.now()) - timedelta(days=days)
    with transaction.atomic(using=ALIAS):
        stale = Seat.objects.using(ALIAS).filter(role=Seat.Role.GUEST, user__isnull=True, contact__isnull=True,
                                                 created_at__lt=cutoff).exclude(guest_name=ERASED)
        count = stale.count()
        stale.delete()
        return count


def erase_person(*, tenant_id, contact_id) -> dict:
    """Take one person out of every call of their organization. Returns counts of what changed."""
    now = timezone.now()
    with transaction.atomic(using=ALIAS):
        rooms = Room.objects.using(ALIAS).select_for_update().filter(tenant_id=tenant_id, contact_id=contact_id)
        room_ids = list(rooms.values_list("pk", flat=True))
        closed = rooms.filter(state=Room.State.OPEN).update(state=Room.State.CLOSED, closed_at=now)
        Room.objects.using(ALIAS).filter(pk__in=room_ids).update(contact=None, personal_expires_at=None)
        seats = Seat.objects.using(ALIAS).filter(Q(contact_id=contact_id), room__tenant_id=tenant_id)
        erased = seats.update(contact=None, linked_by=None, linked_at=None, guest_name=ERASED, guest_email="",
                              guest_phone="", claim_sha256="")
        return {"seats": erased, "rooms": len(room_ids), "closed": closed}
