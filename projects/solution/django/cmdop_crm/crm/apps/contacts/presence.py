"""Remove a person or a company from a project, and bring it back.

Removing hides: the project binding is switched off, so lists, cards, searches, links to companies and the match of a mail sender
no longer find the record. Nothing is deleted. Its addresses, history, "do not contact" and links stay and return with it. Another project
of the same organization keeps its own binding. Erasing a person for good is another act (cmdop_crm.crm.erasure).

Whoever may add a record here may take it back. Two people stay: one in an open deal, because the deal would show a name that opens
nothing, and one who asked not to be contacted, because the card is what says so beside their mail.
"""
from dataclasses import dataclass
from hashlib import sha256
from json import dumps
from uuid import UUID

from django.apps import apps
from django.db import transaction
from django.db.models import F

from cmdop_crm.access.directory import lock_directory_creator
from cmdop_crm.access.services import ALIAS, AccessUnavailable

from .models import ContactRestriction, DirectoryPresenceChange
from .services import CommandConflict, _family


class RecordInUse(Exception):
    """The person stays; the argument says why: `open_deal` or `do_not_contact`."""


@dataclass(frozen=True, slots=True)
class Presence:
    id: UUID
    kind: str
    name: str
    present: bool
    project_version: int


def _open_deals(binding):
    if not apps.is_installed("cmdop_crm.crm.apps.sales"):
        return False
    participants = apps.get_model("crm_sales", "DealParticipant").objects.using(ALIAS)
    return participants.filter(contact_binding=binding, active=True, deal__closed_at__isnull=True).exists()


def set_presence(*, actor_id, tenant_id, project_id, kind, record_id, present, command_id):
    """Make the record present (True) or removed (False) in this project. Asking for the state it has changes nothing."""
    _, model = _family(kind)
    if not isinstance(record_id, UUID) or not isinstance(command_id, UUID) or type(present) is not bool:
        raise ValueError("A record UUID, a command UUID and a state are required.")
    digest = sha256(dumps([str(record_id), present]).encode()).hexdigest()
    key = dict(actor_id=actor_id, project_id=project_id, kind=kind, command_id=command_id)
    with transaction.atomic(using=ALIAS):
        lock_directory_creator(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
        binding = model.objects.using(ALIAS).select_for_update(of=("self",)).select_related(kind).filter(
            tenant_id=tenant_id, project_id=project_id, **{f"{kind}_id": record_id}).first()
        if binding is None:
            raise AccessUnavailable()
        record = getattr(binding, kind)
        # An erased person stays gone, and a merged one lives on in the record it was merged into.
        if kind == "contact" and (record.erased_at is not None or record.merged_into_id is not None):
            raise AccessUnavailable()
        receipt = DirectoryPresenceChange.objects.using(ALIAS).filter(**key).first()
        if receipt is not None:
            if receipt.payload_digest != digest:
                raise CommandConflict("Command already used with different input.")
        elif binding.enabled != present:
            if not present and kind == "contact":
                if _open_deals(binding):
                    raise RecordInUse("open_deal")
                # Also when the state still needs a person's review: only a known "no block" lets go of the card.
                if ContactRestriction.objects.using(ALIAS).filter(contact_id=record.pk, flag=ContactRestriction.Flag.CONTACT).exclude(
                        blocked=False, needs_review=False).exists():
                    raise RecordInUse("do_not_contact")
            model.objects.using(ALIAS).filter(pk=binding.pk).update(enabled=present, version=F("version") + 1)
            binding.refresh_from_db(using=ALIAS, fields=("enabled", "version"))
            DirectoryPresenceChange.objects.using(ALIAS).create(**key, payload_digest=digest, present=present, **{kind: record})
        return Presence(record.pk, kind, record.name, binding.enabled, binding.version)


def removed_contact(*, tenant_id, project_id, email_lookup):
    """The person with this address who was removed from this project last, or None. For adding the same sender again."""
    from .models import ContactChannel, ContactProject
    holders = ContactChannel.objects.using(ALIAS).filter(
        tenant_id=tenant_id, project_id=project_id, kind=ContactChannel.Kind.EMAIL, enabled=True, lookup=email_lookup)
    return ContactProject.objects.using(ALIAS).filter(
        tenant_id=tenant_id, project_id=project_id, enabled=False, contact_id__in=holders.values("contact_id"),
        contact__erased_at__isnull=True, contact__merged_into__isnull=True,
    ).order_by("-version", "-pk").values_list("contact_id", flat=True).first()
