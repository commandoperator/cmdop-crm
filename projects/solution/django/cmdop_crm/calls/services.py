"""Calls services: create a room, enter as staff, join by link, admit a second device, close.

Staff act only with `calls_use` in the room's own project and organization; the organization always comes from the
room, never from the request. A guest's answer never tells whether an e-mail or a person is known: join looks nothing
up (person suggestions are in `people`). Every refusal of the public join is the same `JoinRefused`.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from cmdop_crm.access.models import ProjectAccess
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.models import ContactProject, ContactRestriction

from . import conf, livekit, throttle
from .models import Room, Seat
from .tokens import mint_join_token

ALIAS = "default"
CLAIM = re.compile(r"^[A-Za-z0-9_-]{43}$")
PHONE = re.compile(r"^\+?[0-9 ()-]{5,32}$")


class CallsUnavailable(RuntimeError):
    """The section is off here, or the actor holds no calls grant in this project."""


class ContactRestricted(RuntimeError):
    """The person is marked "do not contact" (or the flag is unknown): no invitation goes out."""


class JoinRefused(RuntimeError):
    """One answer for every refused public join: unknown, closed, expired, full, throttled or a bad form."""


@dataclass(frozen=True)
class JoinGrant:
    state: str                 # "joined" or "waiting"
    token: str | None = None
    server_url: str | None = None
    identity: str | None = None
    claim: str | None = None   # handed out once; the device keeps it to come back to its seat


def _settings():
    cfg = conf.current()
    if not cfg.available:
        raise CallsUnavailable()
    return cfg


def _access(actor_id, tenant_id, project_id, *, use=True) -> ProjectAccess:
    access = (ProjectAccess.objects.using(ALIAS).select_related("project", "membership")
              .filter(membership__user_id=actor_id, membership__enabled=True, membership__tenant_id=tenant_id,
                      membership__tenant__enabled=True, project_id=project_id, project__tenant_id=tenant_id,
                      project__enabled=True, **({"calls_use": True} if use else {})).first())
    if access is None:
        raise AccessUnavailable()
    return access


def call_access(*, actor_id, tenant_id, project_id) -> dict:
    """UI affordance only: is the section on here, and may this person start calls in this project. A stranger to the project is refused."""
    access = _access(actor_id, tenant_id, project_id, use=False)
    return {"available": conf.current().available, "can_use": access.calls_use}


def _room(actor_id, tenant_id, project_id, room_id, *, lock=False) -> Room:
    _access(actor_id, tenant_id, project_id)
    rows = Room.objects.using(ALIAS).filter(pk=room_id, tenant_id=tenant_id, project_id=project_id)
    room = (rows.select_for_update() if lock else rows).first()
    if room is None:
        raise AccessUnavailable()
    return room


def _digest(claim: str) -> str:
    return hashlib.sha256(claim.encode()).hexdigest()


def _grant(cfg, room: Room, seat: Seat, name: str, claim: str | None = None) -> JoinGrant:
    Seat.objects.using(ALIAS).filter(pk=seat.pk).update(joined_at=timezone.now())
    token = mint_join_token(cfg, room=room.media_name, identity=seat.identity, role=seat.role, name=name)
    return JoinGrant("joined", token=token, server_url=cfg.livekit_url, identity=seat.identity, claim=claim)


def create_room(*, actor_id, tenant_id, project_id, title: str = "", contact_id=None, recorded: bool = True) -> Room:
    cfg = _settings()
    if type(title) is not str or len(title) > 200 or type(recorded) is not bool:
        raise ValueError("A title of at most 200 characters and an explicit recording choice are required.")
    with transaction.atomic(using=ALIAS):
        _access(actor_id, tenant_id, project_id)
        expires = None
        if contact_id is not None:
            # A personal link only for a person this project holds, in this organization.
            if not ContactProject.objects.using(ALIAS).filter(tenant_id=tenant_id, project_id=project_id,
                                                              contact_id=contact_id, enabled=True).exists():
                raise AccessUnavailable()
            # A personal link is an invitation: a "do not contact" flag that is set or still unknown refuses it
            # (unknown never clears, as for mail).
            if ContactRestriction.objects.using(ALIAS).filter(tenant_id=tenant_id, contact_id=contact_id,
                                                              flag=ContactRestriction.Flag.CONTACT).exclude(
                    blocked=False).exists():
                raise ContactRestricted()
            expires = timezone.now() + timedelta(days=cfg.personal_link_days)
        return Room.objects.using(ALIAS).create(tenant_id=tenant_id, project_id=project_id, created_by_id=actor_id,
                                                title=title.strip(), recorded=recorded, contact_id=contact_id,
                                                personal_expires_at=expires)


def enter(*, actor_id, tenant_id, project_id, room_id, name: str) -> JoinGrant:
    cfg = _settings()
    with transaction.atomic(using=ALIAS):
        room = _room(actor_id, tenant_id, project_id, room_id, lock=True)
        if room.state != Room.State.OPEN:
            raise AccessUnavailable()
        seat, _ = Seat.objects.using(ALIAS).get_or_create(room=room, user_id=actor_id,
                                                          defaults={"role": Seat.Role.HOST})
        return _grant(cfg, room, seat, name[:80] or "Host")


def release_personal_seat(*, actor_id, tenant_id, project_id, room_id) -> bool:
    """The host lets the next device take the client's seat (a second device waits until then)."""
    _settings()
    with transaction.atomic(using=ALIAS):
        room = _room(actor_id, tenant_id, project_id, room_id, lock=True)
        return Seat.objects.using(ALIAS).filter(room=room, contact__isnull=False).exclude(
            claim_sha256="").update(claim_sha256="") == 1


def close(*, actor_id, tenant_id, project_id, room_id) -> bool:
    """Close the link for good, then end the call for everyone in it. The link closes first and stays closed when the media
    server does not answer (`LiveKitUnavailable`): asking again ends the call then."""
    _settings()
    closed, name = _close_link(actor_id, tenant_id, project_id, room_id)
    livekit.client().delete_room(name)
    return closed


def _close_link(actor_id, tenant_id, project_id, room_id) -> tuple[bool, str]:
    with transaction.atomic(using=ALIAS):
        room = _room(actor_id, tenant_id, project_id, room_id, lock=True)
        if room.state == Room.State.CLOSED:
            return False, room.media_name
        Room.objects.using(ALIAS).filter(pk=room.pk).update(state=Room.State.CLOSED, closed_at=timezone.now())
        return True, room.media_name


def _form(name, email, phone):
    if type(name) is not str or not 1 <= len(name.strip()) <= 80 or type(email) is not str or len(email) > 254:
        raise JoinRefused()
    try:
        validate_email(email)
    except ValidationError:
        raise JoinRefused() from None
    if phone not in (None, "") and (type(phone) is not str or not PHONE.match(phone)):
        raise JoinRefused()
    # The address as typed; the directory's comparison form (domain lowercased) is applied when matching.
    return name.strip(), email.strip(), (phone or "").strip()


def join(*, slug: str, address: str, claim: str | None = None, name=None, email=None, phone=None,
         challenge_passed: bool = False) -> JoinGrant:
    """The public join of `meet.<domain>`. `challenge_passed` is the caller's Turnstile result for a general link."""
    try:
        cfg = _settings()
    except CallsUnavailable:
        raise JoinRefused() from None
    throttle.check_misses(address, limit=cfg.lookup_limit)
    if claim is not None and (type(claim) is not str or not CLAIM.match(claim)):
        raise JoinRefused()
    with transaction.atomic(using=ALIAS):
        room = (Room.objects.using(ALIAS).select_for_update()
                .filter(slug=slug, state=Room.State.OPEN, link_enabled=True,
                        tenant__enabled=True, project__enabled=True).first()) if type(slug) is str else None
        if room is None:
            throttle.record_miss(address, window=cfg.lookup_window_s)
            raise JoinRefused()
        throttle.spend_join(room.pk, address, limit=cfg.room_join_limit, window=cfg.lookup_window_s)
        if room.contact_id is not None:
            return _join_personal(cfg, room, claim)
        return _join_general(cfg, room, claim, name, email, phone, challenge_passed)


def _join_personal(cfg, room: Room, claim):
    if room.personal_expires_at <= timezone.now():
        raise JoinRefused()
    seat = Seat.objects.using(ALIAS).select_for_update().filter(room=room, contact_id=room.contact_id).first()
    if seat is None:
        seat = Seat.objects.using(ALIAS).create(room=room, role=Seat.Role.GUEST, contact_id=room.contact_id)
    if seat.claim_sha256:
        if claim is not None and hmac.compare_digest(seat.claim_sha256, _digest(claim)):
            return _grant(cfg, room, seat, room.contact.name[:80])
        return JoinGrant("waiting")
    fresh = secrets.token_urlsafe(32)
    Seat.objects.using(ALIAS).filter(pk=seat.pk).update(claim_sha256=_digest(fresh))
    return _grant(cfg, room, seat, room.contact.name[:80], claim=fresh)


def _join_general(cfg, room: Room, claim, name, email, phone, challenge_passed):
    if claim is not None:
        seat = Seat.objects.using(ALIAS).filter(room=room, user__isnull=True, contact__isnull=True,
                                                claim_sha256=_digest(claim)).first()
        if seat is not None:
            return _grant(cfg, room, seat, seat.display_name)
    if not cfg.general_links or challenge_passed is not True:
        raise JoinRefused()
    name, email, phone = _form(name, email, phone)
    guests = Seat.objects.using(ALIAS).filter(room=room, role=Seat.Role.GUEST).count()
    if guests >= cfg.guest_cap:
        raise JoinRefused()
    fresh = secrets.token_urlsafe(32)
    seat = Seat.objects.using(ALIAS).create(room=room, role=Seat.Role.GUEST, guest_name=name, guest_email=email,
                                            guest_phone=phone, claim_sha256=_digest(fresh))
    return _grant(cfg, room, seat, name, claim=fresh)
