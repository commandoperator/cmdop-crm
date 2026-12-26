"""A contact's email and phone channels in one project: read, add and retire, with command receipts.

Exposure is one project: a channel added here is never shown in another project, even one that holds the same
contact. Normalization only supplies a comparison form. A match never links, merges or reveals another person.
"""
from dataclasses import dataclass
from hashlib import sha256
from json import dumps
from uuid import UUID

from django.db import router, transaction
from django.db.models import Exists

from cmdop_crm.access.directory import directory_grants, lock_channel_steward
from cmdop_crm.access.services import ALIAS, AccessUnavailable, _primary

from .channel_values import PER_KIND_LIMIT, normalize
from .models import ChannelCommand, ContactChannel, ContactProject, ContactRestriction
from .restrictions import mark_restriction, own_mark
from .services import CommandConflict, VersionConflict


class DuplicateChannel(Exception):
    """The contact already has this channel in this project."""


@dataclass(frozen=True, slots=True)
class Channel:
    id: UUID
    kind: str
    value: str
    # A phone is resolved only as an explicit international (E.164) number; an email always is.
    resolved: bool
    revision: int


@dataclass(frozen=True, slots=True)
class ContactChannels:
    contact_id: UUID
    items: tuple
    # The person asked not to be contacted: whoever reads an address here sees that beside it.
    do_not_contact: bool = False
    # This person may add and remove addresses here; every command checks the grant again under lock.
    may_change: bool = False
    # "Do not contact" is this person's own mark, so they may take it back.
    may_contact_again: bool = False


def _models_on_primary():
    if any(router.db_for_write(m) != ALIAS for m in (ContactChannel, ChannelCommand, ContactProject)):
        raise AccessUnavailable()


def _visible(scope, contact_id):
    return ContactProject.objects.using(ALIAS).filter(
        Exists(directory_grants(**scope)), project_id=scope["project_id"], tenant_id=scope["tenant_id"],
        contact_id=contact_id, enabled=True,
    ).exists()


def _items(scope, contact_id):
    rows = ContactChannel.objects.using(ALIAS).filter(
        tenant_id=scope["tenant_id"], project_id=scope["project_id"], contact_id=contact_id, enabled=True,
    ).order_by("kind", "created_at", "id")
    return ContactChannels(contact_id=contact_id, items=tuple(
        Channel(id=row.id, kind=row.kind, value=row.value, resolved=row.lookup is not None, revision=row.revision)
        for row in rows), do_not_contact=ContactRestriction.objects.using(ALIAS).filter(
            tenant_id=scope["tenant_id"], contact_id=contact_id, flag=ContactRestriction.Flag.CONTACT, blocked=True).exists(),
        may_change=(may_change := directory_grants(**scope).filter(channel_change=True).exists()),
        may_contact_again=may_change and own_mark(actor_id=scope["actor_id"], tenant_id=scope["tenant_id"], contact_id=contact_id) is not None)


def read_channels(*, actor_id, tenant_id, project_id, contact_id):
    """The contact's current channels in this project only."""
    _primary()
    _models_on_primary()
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    with transaction.atomic(using=ALIAS):
        if not isinstance(contact_id, UUID) or not _visible(scope, contact_id):
            raise AccessUnavailable()
        return _items(scope, contact_id)


def _receipt(scope, command_id):
    return ChannelCommand.objects.using(ALIAS).filter(
        project_id=scope["project_id"], actor_id=scope["actor_id"], command_id=command_id).select_related("channel").first()


def add_channel(*, actor_id, tenant_id, project_id, contact_id, kind, value, command_id):
    """Add one channel for a contact visible in this project, by its channel steward."""
    if not isinstance(contact_id, UUID) or not isinstance(command_id, UUID):
        raise ValueError("A contact UUID and command UUID are required.")
    value, lookup = normalize(kind, value)
    _primary()
    _models_on_primary()
    digest = sha256(dumps(["add", str(contact_id), kind, value]).encode("utf-8")).hexdigest()
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    with transaction.atomic(using=ALIAS):
        lock_channel_steward(**scope)
        binding = ContactProject.objects.using(ALIAS).select_for_update().filter(
            project_id=project_id, tenant_id=tenant_id, contact_id=contact_id, enabled=True).first()
        if binding is None:
            raise AccessUnavailable()
        receipt = _receipt(scope, command_id)
        if receipt is not None:
            if receipt.payload_digest != digest or receipt.channel.contact_id != contact_id:
                raise CommandConflict("Command already used with different input.")
            return _items(scope, contact_id)
        current = ContactChannel.objects.using(ALIAS).filter(
            project_id=project_id, contact_id=contact_id, kind=kind, enabled=True)
        same = current.filter(lookup=lookup) if lookup is not None else current.filter(lookup__isnull=True, value=value)
        if same.exists():
            raise DuplicateChannel()
        if current.count() >= PER_KIND_LIMIT:
            raise ValueError("Too many channels of this kind.")
        channel = ContactChannel.objects.using(ALIAS).create(
            tenant_id=tenant_id, project_id=project_id, contact_id=contact_id, kind=kind, value=value, lookup=lookup,
            source=ContactChannel.Source.OPERATOR)
        ChannelCommand.objects.using(ALIAS).create(
            channel=channel, project_id=project_id, actor_id=actor_id, action=ChannelCommand.Action.ADD,
            command_id=command_id, payload_digest=digest, to_revision=channel.revision)
        return _items(scope, contact_id)


def retire_channel(*, actor_id, tenant_id, project_id, contact_id, channel_id, expected_revision, command_id):
    """Retire one current channel at its exact revision. Nothing is deleted; the receipt keeps who and when."""
    if (not isinstance(contact_id, UUID) or not isinstance(channel_id, UUID) or not isinstance(command_id, UUID)
            or type(expected_revision) is not int or expected_revision < 1):
        raise ValueError("A contact, channel and command UUID and the channel's revision are required.")
    _primary()
    _models_on_primary()
    digest = sha256(dumps(["retire", str(contact_id), str(channel_id), expected_revision]).encode("utf-8")).hexdigest()
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    with transaction.atomic(using=ALIAS):
        lock_channel_steward(**scope)
        if not ContactProject.objects.using(ALIAS).filter(
                project_id=project_id, tenant_id=tenant_id, contact_id=contact_id, enabled=True).exists():
            raise AccessUnavailable()
        channel = ContactChannel.objects.using(ALIAS).select_for_update().filter(
            pk=channel_id, tenant_id=tenant_id, project_id=project_id, contact_id=contact_id).first()
        if channel is None:
            raise AccessUnavailable()
        receipt = _receipt(scope, command_id)
        if receipt is not None:
            if receipt.payload_digest != digest:
                raise CommandConflict("Command already used with different input.")
            return _items(scope, contact_id)
        if channel.revision != expected_revision or not channel.enabled:
            raise VersionConflict("Channel changed; reload before retiring.")
        channel.enabled = False
        channel.revision += 1
        channel.save(using=ALIAS, update_fields=("enabled", "revision"))
        ChannelCommand.objects.using(ALIAS).create(
            channel=channel, project_id=project_id, actor_id=actor_id, action=ChannelCommand.Action.RETIRE,
            command_id=command_id, payload_digest=digest, to_revision=channel.revision)
        return _items(scope, contact_id)


def mark_contact(*, actor_id, tenant_id, project_id, contact_id, blocked, command_id):
    """"Do not contact" by hand or taken back; the answer is the card's list, which says so."""
    with transaction.atomic(using=ALIAS):
        scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
        mark_restriction(**scope, contact_id=contact_id, blocked=blocked, command_id=command_id)
        return _items(scope, contact_id)
