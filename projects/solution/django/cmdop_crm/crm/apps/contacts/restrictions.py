"""Contact-wide suppression flags: ordered source evidence in, a project-scoped state out.

The directory's row rules, in Django.
Unknown never clears. An explicit false never relaxes an existing block; only a reviewed release
(`release_restriction`, with its own policy authority) can. A person who set the flag by hand (`mark_restriction`) may take
their own mark back while nothing else has touched the flag since.
"""
from dataclasses import dataclass
from hashlib import sha256
from json import dumps
from uuid import UUID

from django.db import router, transaction
from django.db.models import Exists

from cmdop_crm.access.directory import directory_grants, lock_channel_steward, lock_restriction_steward
from cmdop_crm.access.services import ALIAS, AccessUnavailable, _primary, _require, _tenant

from .models import Contact, ContactMerge, ContactProject, ContactRestriction, MergeStep, RestrictionMark, RestrictionObservation, RestrictionRelease
from .services import CommandConflict, VersionConflict

APPLIED, REPLAY, NEEDS_REVIEW = "applied", "replay", "needs_review"
FLAGS = (ContactRestriction.Flag.CONTACT, ContactRestriction.Flag.FOLLOW_UP)


@dataclass(frozen=True, slots=True)
class ContactRestrictions:
    contact_id: UUID
    do_not_contact: str
    do_not_follow_up: str
    # Each flag's revision, for a reviewed release at that exact revision (0: nothing observed yet).
    do_not_contact_revision: int = 0
    do_not_follow_up_revision: int = 0


class ReleaseRefused(Exception):
    """The flag is not releasable now: not set, still blocked by its source, or held for review."""


def _models_on_primary():
    if any(router.db_for_write(m) != ALIAS for m in (ContactRestriction, RestrictionObservation, RestrictionRelease,
                                                       Contact)):
        raise AccessUnavailable()


def _history_of(contact, flag):
    """Where this record's source history lives: on itself, or on the row that a merge moved to the one who stayed."""
    rows = ContactRestriction.objects.using(ALIAS).select_for_update()
    own = rows.filter(contact=contact, flag=flag).first()
    if own is None and contact.merged_into_id is not None:
        moved = MergeStep.objects.using(ALIAS).filter(
            merge__in=ContactMerge.objects.using(ALIAS).filter(merged=contact, undone_at__isnull=True),
            model=ContactRestriction._meta.label, field="contact_id").values_list("row", flat=True)
        own = rows.filter(pk__in=[int(pk) for pk in moved], flag=flag).first()
    return own or rows.get_or_create(tenant_id=contact.tenant_id, contact=contact, flag=flag)[0]


def _reach_who_stays(contact, row):
    """A source may go on naming a record that was merged into another: its block holds for the person, under whichever record they are shown."""
    if row.blocked is not True:
        return
    while contact.merged_into_id is not None:
        contact = Contact.objects.using(ALIAS).get(pk=contact.merged_into_id)
    if row.contact_id == contact.pk:
        return
    kept, _ = ContactRestriction.objects.using(ALIAS).select_for_update().get_or_create(
        tenant_id=contact.tenant_id, contact=contact, flag=row.flag)
    if kept.blocked is not True:
        kept.blocked = True
        kept.revision += 1
        kept.save(using=ALIAS, update_fields=("blocked", "revision"))


def observe_restriction(*, tenant_id, contact_id, flag, position, value, reason=""):
    """Admit one observation from an already verified, ordered source history (import side; no actor).

    Returns "applied", "replay" or "needs_review". `value` None records incomplete evidence.
    """
    if flag not in FLAGS:
        raise ValueError("Unsupported restriction.")
    # Numeric 0 and 1 compare equal to booleans but are not explicit source flags.
    if (type(position) is not int or position < 1 or (value is not None and type(value) is not bool)
            or type(reason) is not str):
        raise ValueError("Invalid restriction observation.")
    _primary()
    _models_on_primary()
    with transaction.atomic(using=ALIAS):
        # Same lock order as every directory and policy writer: the tenant first.
        tenant = _require(_tenant(tenant_id))
        contact = _require(Contact.objects.using(ALIAS).filter(pk=contact_id, tenant=tenant).first())
        row = _history_of(contact, flag)
        # A stored value may itself be None (incomplete evidence), so test presence, not truth.
        prior = list(row.observations.using(ALIAS).filter(position=position).values_list("value", flat=True)[:1])
        if prior and prior[0] is value:
            return REPLAY
        if position <= row.source_position:
            # A competing value at a known position, or an older unseen snapshot: hold the whole flag.
            if not row.needs_review:
                row.needs_review = True
                row.revision += 1
                row.save(using=ALIAS, update_fields=("needs_review", "revision"))
            return NEEDS_REVIEW
        RestrictionObservation.objects.using(ALIAS).create(
            restriction=row, position=position, value=value, reason=reason)
        row.source_position = position
        row.source_blocked = value
        row.blocked = True if (row.blocked is True or value is True) else value
        row.revision += 1
        row.save(using=ALIAS, update_fields=("source_position", "source_blocked", "blocked", "revision"))
        _reach_who_stays(contact, row)
        return APPLIED


def _state(row):
    if row is None or row.blocked is None:
        return "unknown"
    if row.blocked:
        return "set"
    return "unknown" if row.needs_review else "clear"


def read_restrictions(*, actor_id, tenant_id, project_id, contact_id):
    """Both flags for one contact visible in this project. Reasons and evidence stay private."""
    _primary()
    _models_on_primary()
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    with transaction.atomic(using=ALIAS):
        visible = ContactProject.objects.using(ALIAS).filter(
            Exists(directory_grants(**scope)), project_id=project_id, tenant_id=tenant_id,
            contact_id=contact_id, enabled=True,
        ).exists()
        if not visible:
            raise AccessUnavailable()
        rows = {row.flag: row for row in ContactRestriction.objects.using(ALIAS).filter(
            tenant_id=tenant_id, contact_id=contact_id)}
        general, follow_up = rows.get(ContactRestriction.Flag.CONTACT), rows.get(ContactRestriction.Flag.FOLLOW_UP)
        return ContactRestrictions(
            contact_id=contact_id,
            do_not_contact=_state(general),
            do_not_follow_up=_state(follow_up),
            do_not_contact_revision=general.revision if general else 0,
            do_not_follow_up_revision=follow_up.revision if follow_up else 0,
        )


def release_restriction(*, actor_id, tenant_id, project_id, contact_id, flag, expected_revision, evidence, command_id):
    """Reviewed release of one flag, by an actor with the project's release authority (the rehearsal's release_block).

    Releasable only when the flag is set, its latest complete source says false and nothing is held for review:
    an active or incomplete source block, or a contradiction, refuses even an authorized steward. The release
    happens once at the exact revision, with written evidence and an audit receipt. A later restrictive source
    observation reapplies the block at once. The same command returns the same result; changed input conflicts.
    """
    if flag not in FLAGS:
        raise ValueError("Unsupported restriction.")
    if (not isinstance(contact_id, UUID) or not isinstance(command_id, UUID)
            or type(expected_revision) is not int or expected_revision < 1 or type(evidence) is not str):
        raise ValueError("A contact UUID, command UUID, revision and evidence are required.")
    evidence = evidence.strip()
    if not evidence or len(evidence) > 10_000:
        raise ValueError("Written evidence is required.")
    _primary()
    _models_on_primary()
    digest = sha256(dumps([str(contact_id), flag, expected_revision, evidence]).encode("utf-8")).hexdigest()
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    with transaction.atomic(using=ALIAS):
        # Tenant, actor and grant first (every directory writer's lock order), then the restriction row.
        lock_restriction_steward(**scope)
        visible = ContactProject.objects.using(ALIAS).filter(
            project_id=project_id, tenant_id=tenant_id, contact_id=contact_id, enabled=True).exists()
        if not visible:
            raise AccessUnavailable()
        row = ContactRestriction.objects.using(ALIAS).select_for_update().filter(
            tenant_id=tenant_id, contact_id=contact_id, flag=flag).first()
        receipt = RestrictionRelease.objects.using(ALIAS).filter(
            project_id=project_id, actor_id=actor_id, command_id=command_id).first()
        if receipt is not None:
            if row is None or receipt.restriction_id != row.pk or receipt.payload_digest != digest:
                raise CommandConflict("Command already used with different input.")
            return read_restrictions(**scope, contact_id=contact_id)
        if row is None:
            raise ReleaseRefused()
        if row.revision != expected_revision:
            raise VersionConflict("Restriction changed; reload before releasing.")
        if not (row.blocked is True and row.source_blocked is False and not row.needs_review):
            raise ReleaseRefused()
        row.blocked = False
        row.revision += 1
        row.save(using=ALIAS, update_fields=("blocked", "revision"))
        RestrictionRelease.objects.using(ALIAS).create(
            restriction=row, project_id=project_id, actor_id=actor_id, command_id=command_id,
            payload_digest=digest, evidence=evidence, from_revision=expected_revision, to_revision=row.revision)
        return read_restrictions(**scope, contact_id=contact_id)


class MarkStays(Exception):
    """The block is not this person's own mark, or something has touched it since: only a reviewed release lifts it."""


def own_mark(*, actor_id, tenant_id, contact_id):
    """The actor's own mark that holds "do not contact" now, or None."""
    row = ContactRestriction.objects.using(ALIAS).filter(
        tenant_id=tenant_id, contact_id=contact_id, flag=ContactRestriction.Flag.CONTACT, blocked=True).first()
    return row and row.marks.using(ALIAS).filter(actor_id=actor_id, blocked=True, to_revision=row.revision).first()


def mark_restriction(*, actor_id, tenant_id, project_id, contact_id, blocked, command_id):
    """Set "do not contact" by hand, or take one's own mark back. It holds in every project of the organization.

    Whoever may change the person's addresses here may do it. Asking for the state it has changes nothing.
    """
    if not isinstance(contact_id, UUID) or not isinstance(command_id, UUID) or type(blocked) is not bool:
        raise ValueError("A contact UUID, a command UUID and a state are required.")
    _primary()
    _models_on_primary()
    with transaction.atomic(using=ALIAS):
        lock_channel_steward(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
        if not ContactProject.objects.using(ALIAS).filter(
                project_id=project_id, tenant_id=tenant_id, contact_id=contact_id, enabled=True).exists():
            raise AccessUnavailable()
        receipt = RestrictionMark.objects.using(ALIAS).select_related("restriction").filter(
            project_id=project_id, actor_id=actor_id, command_id=command_id).first()
        if receipt is not None:
            if receipt.restriction.contact_id != contact_id or receipt.blocked is not blocked:
                raise CommandConflict("Command already used with different input.")
            return
        flag = dict(tenant_id=tenant_id, contact_id=contact_id, flag=ContactRestriction.Flag.CONTACT)
        rows = ContactRestriction.objects.using(ALIAS).select_for_update()
        if blocked:
            row, _ = rows.get_or_create(**flag)
            if row.blocked is True:
                return
            previous, row.blocked = row.blocked, True
        else:
            row = rows.filter(**flag).first()
            if row is None or row.blocked is not True:
                return
            mark = own_mark(actor_id=actor_id, tenant_id=tenant_id, contact_id=contact_id)
            if mark is None:
                raise MarkStays()
            previous = True
            # Nobody but this person ever said anything about the flag: their word that it is over makes it clear, not unknown.
            row.blocked = False if row.source_position == 0 else mark.previous
        row.revision += 1
        row.save(using=ALIAS, update_fields=("blocked", "revision"))
        RestrictionMark.objects.using(ALIAS).create(restriction=row, project_id=project_id, actor_id=actor_id, command_id=command_id,
                                                    blocked=blocked, previous=previous, to_revision=row.revision)
