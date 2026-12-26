"""Duplicate review, merge and undo of two contacts.

Nothing merges by itself and nothing is lost. A merge moves links, it never deletes: every field it changes is a
`MergeStep` with the value before and after, and an undo puts each one back. Per project of the merged contact:
where the survivor is not bound, the binding itself moves to the survivor (everything on it follows); where both
are, deals, leads, companies and mail inquiries switch to the survivor's binding and the merged binding is switched
off. A collision (the same address on both, the same role on one deal, the same company) switches the merged row off
instead: the survivor already holds it. Notes stay on their rows and are read with the survivor (notes.py). Do-not-contact never weakens, by the merge or by its undo: a merged block the survivor lacks moves to it;
a merged block over a survivor flag that is not blocked refuses the merge until that is settled. Call links move.

Merging is the owner's (section 8): it needs the shared-identity grant in every project the merged contact is in.
"""
from dataclasses import dataclass
from hashlib import sha256
from json import dumps
from uuid import UUID

from django.apps import apps
from django.db import connections, transaction
from django.db.models import Count, Value
from django.db.models.functions import Lower
from django.utils import timezone

from cmdop_crm.access.directory import directory_grants, lock_directory_identity_editor
from cmdop_crm.access.services import ALIAS, AccessUnavailable, _primary, _require, _tenant

from .apps.contacts.models import (Affiliation, Contact, ContactChannel, ContactMerge, ContactProject,
                                   ContactRestriction, MergeStep, Note)
from .apps.contacts.services import CommandConflict, VersionConflict

VERSION_FIELDS = ("version", "revision")


# Two rows for one link: the one kept is on when either was.
def _keep(steps, row, kept):
    if row.active and not kept.active:
        steps.set(kept, "active", True)
    steps.set(row, "active", False)


class _Steps:
    def __init__(self, merge):
        self.merge, self.position = merge, 0

    def seen(self, row, field):
        """Nothing changes; an undo finds this value again or is refused."""
        self.position += 1
        MergeStep.objects.using(ALIAS).create(merge=self.merge, position=self.position, model=row._meta.label,
                                              row=str(row.pk), field=field, before=_json(getattr(row, field)), after=_json(getattr(row, field)))

    def set(self, row, field, value):
        before = getattr(row, field)
        if before == value:
            return
        setattr(row, field, value)
        updates = [field]
        for name in VERSION_FIELDS:
            if hasattr(row, name):
                setattr(row, name, getattr(row, name) + 1)
                updates.append(name)
        row.save(using=ALIAS, update_fields=updates)
        self.position += 1
        MergeStep.objects.using(ALIAS).create(merge=self.merge, position=self.position, model=row._meta.label,
                                              row=str(row.pk), field=field, before=_json(before), after=_json(value))


def _json(value):
    return str(value) if isinstance(value, UUID) else value


def _installed(app_label, name):
    try:
        return apps.get_model(app_label, name)
    except LookupError:
        return None


def _rows(app_label, name, **filters):
    model = _installed(app_label, name)
    return [] if model is None else list(model.objects.using(ALIAS).select_for_update().filter(**filters))


def _bindings_of(contact):
    return list(ContactProject.objects.using(ALIAS).select_for_update().filter(contact=contact).order_by("id"))


def _move_binding_refs(steps, old, new):
    """Point everything on `old` at `new` (both in one project); collisions switch the old row off."""
    for row in _rows("crm_sales", "DealParticipant", contact_binding=old):
        kept = type(row).objects.using(ALIAS).select_for_update().filter(deal_id=row.deal_id, contact_binding=new, role=row.role).first()
        _keep(steps, row, kept) if kept else steps.set(row, "contact_binding_id", new.pk)
    for row in _rows("crm_sales", "Lead", contact_binding=old):
        steps.set(row, "contact_binding_id", new.pk)
    for row in _rows("crm_sales", "Lead", match_binding=old):
        steps.set(row, "match_binding_id", new.pk)
    for row in Affiliation.objects.using(ALIAS).select_for_update().filter(contact_binding=old):
        kept = Affiliation.objects.using(ALIAS).select_for_update().filter(contact_binding=new, company_binding_id=row.company_binding_id).first()
        _keep(steps, row, kept) if kept else steps.set(row, "contact_binding_id", new.pk)
    for row in _rows("crm_inquiry_contacts", "InquiryContact", contact_binding=old):
        steps.set(row, "contact_binding_id", new.pk)
        steps.set(row, "contact_id", new.contact_id)


def _restriction_plan(survivor, merged):
    ours = {r.flag: r for r in ContactRestriction.objects.using(ALIAS).select_for_update().filter(contact=survivor)}
    theirs = list(ContactRestriction.objects.using(ALIAS).select_for_update().filter(contact=merged))
    for row in theirs:
        kept = ours.get(row.flag)
        if kept is not None and row.blocked is True and kept.blocked is not True:
            raise MergeBlocked("do_not_contact")
    return [row for row in theirs if row.flag not in ours]


class MergeBlocked(ValueError):
    """The merge would weaken something; the argument says what: `do_not_contact`."""


def _digest(payload):
    return sha256(dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class MergeResult:
    merge_id: int
    survivor_id: UUID
    merged_id: UUID
    steps: int
    undone: bool


def _result(merge):
    return MergeResult(merge.pk, merge.survivor_id, merge.merged_id, merge.steps.count(), merge.undone_at is not None)


def merge_contacts(*, actor_id, tenant_id, project_id, survivor_id, merged_id, command_id):
    if not all(isinstance(x, UUID) for x in (survivor_id, merged_id, command_id)) or survivor_id == merged_id:
        raise ValueError("Two different contacts and a command UUID are required.")
    digest = _digest(dict(survivor=survivor_id, merged=merged_id))
    _primary()
    with transaction.atomic(using=ALIAS):
        lock_directory_identity_editor(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
        receipt = ContactMerge.objects.using(ALIAS).filter(project_id=project_id, actor_id=actor_id,
                                                           command_id=command_id).first()
        if receipt is not None:
            if receipt.payload_digest != digest:
                raise CommandConflict("Command already used with different input.")
            return _result(receipt)
        tenant = _require(_tenant(tenant_id))
        people = {c.pk: c for c in Contact.objects.using(ALIAS).select_for_update().filter(
            tenant=tenant, pk__in=(survivor_id, merged_id), merged_into__isnull=True, erased_at__isnull=True)}
        if len(people) != 2:
            raise AccessUnavailable()
        survivor, merged = people[survivor_id], people[merged_id]
        for contact in (survivor, merged):
            _require(ContactProject.objects.using(ALIAS).filter(project_id=project_id, contact=contact,
                                                                enabled=True).first())
        merged_bindings = _bindings_of(merged)
        for binding in merged_bindings:
            if not directory_grants(actor_id=actor_id, tenant_id=tenant_id, project_id=binding.project_id).filter(
                    directory_identity_change=True).exists():
                raise AccessUnavailable()
        moving_restrictions = _restriction_plan(survivor, merged)
        merge = ContactMerge.objects.using(ALIAS).create(project_id=project_id, actor_id=actor_id,
                                                         command_id=command_id, payload_digest=digest,
                                                         survivor=survivor, merged=merged)
        steps = _Steps(merge)
        ours = {b.project_id: b for b in _bindings_of(survivor)}
        for binding in merged_bindings:
            kept = ours.get(binding.project_id)
            if kept is None:
                steps.set(binding, "contact_id", survivor.pk)
                for row in _rows("crm_inquiry_contacts", "InquiryContact", contact_binding=binding):
                    steps.set(row, "contact_id", survivor.pk)
            else:
                _move_binding_refs(steps, binding, kept)
                # Taken out of this project under one record and present under the other: the person is present.
                if binding.enabled:
                    steps.set(kept, "enabled", True)
                steps.set(binding, "enabled", False)
        for channel in ContactChannel.objects.using(ALIAS).select_for_update().filter(contact=merged, enabled=True):
            same = ContactChannel.objects.using(ALIAS).filter(project_id=channel.project_id, contact=survivor,
                                                              kind=channel.kind, enabled=True)
            same = same.filter(lookup=channel.lookup) if channel.lookup else same.filter(lookup__isnull=True,
                                                                                         value=channel.value)
            steps.set(channel, "enabled", False) if same.exists() else steps.set(channel, "contact_id", survivor.pk)
        for row in moving_restrictions:
            steps.set(row, "contact_id", survivor.pk)
        for name in ("Room", "Seat"):
            for row in _rows("crm_calls", name, contact=merged):
                steps.set(row, "contact_id", survivor.pk)
        steps.set(merged, "merged_into_id", survivor.pk)
        for row in ContactRestriction.objects.using(ALIAS).filter(contact__in=(survivor, merged)).order_by("pk"):
            steps.seen(row, "revision")
        return _result(merge)


def _undo_state(merge, actor_id):
    """Whether this merge can be undone now, for the card and for the command alike.

    Not when anything it moved has changed. Not when anybody said anything about "do not contact" of either since: nobody could
    tell which of the two it was about, and one of them would come out less blocked than the person is.
    """
    if merge.undone_at is not None:
        return "undone"
    steps, spoken = list(merge.steps.using(ALIAS).order_by("position")), set()
    for step in steps:
        row = apps.get_model(*step.model.split(".")).objects.using(ALIAS).filter(pk=step.row).first()
        if row is None or _json(getattr(row, step.field)) != step.after:
            return "changed"
        if step.model == ContactRestriction._meta.label and step.field == "revision":
            spoken.add(step.row)
    if spoken != {str(pk) for pk in ContactRestriction.objects.using(ALIAS).filter(
            contact__in=(merge.survivor_id, merge.merged_id)).values_list("pk", flat=True)}:
        return "changed"
    projects = ContactProject.objects.using(ALIAS).filter(
        pk__in=[int(step.row) for step in steps if step.model == ContactProject._meta.label]).values_list("project_id", flat=True)
    # The same right as for the merge, in every project it reached.
    if any(not directory_grants(actor_id=actor_id, tenant_id=merge.merged.tenant_id, project_id=project).filter(
            directory_identity_change=True).exists() for project in {*projects, merge.project_id}):
        return "not_allowed"
    return "ready"


def undo_merge(*, actor_id, tenant_id, project_id, merge_id):
    """Put back every field one merge changed, newest first; refused if any of them changed again since."""
    if not isinstance(merge_id, int) or isinstance(merge_id, bool):
        raise ValueError("Invalid merge.")
    _primary()
    with transaction.atomic(using=ALIAS):
        lock_directory_identity_editor(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
        merge = _require(ContactMerge.objects.using(ALIAS).select_for_update().filter(
            pk=merge_id, project_id=project_id, project__tenant_id=tenant_id).first())
        if merge.undone_at is not None:
            raise VersionConflict("This merge was already undone.")
        if merge.survivor.erased_at is not None or merge.merged.erased_at is not None:
            raise VersionConflict("This person was erased; the merge cannot be undone.")
        state = _undo_state(merge, actor_id)
        if state == "not_allowed":
            raise AccessUnavailable()
        if state != "ready":
            raise VersionConflict("Changed since the merge; undo the later change first.")
        for step in merge.steps.order_by("-position"):
            if step.before == step.after:
                continue
            model = apps.get_model(*step.model.split("."))
            row = _require(model.objects.using(ALIAS).select_for_update().filter(pk=step.row).first())
            if _json(getattr(row, step.field)) != step.after:
                raise VersionConflict("Changed since the merge; undo the later change first.")
            # UUID keys were stored as text; integer keys and flags as they were.
            value = UUID(step.before) if isinstance(step.before, str) and step.field.endswith("_id") else step.before
            setattr(row, step.field, value)
            updates = [step.field] + [n for n in VERSION_FIELDS if hasattr(row, n)]
            for name in updates[1:]:
                setattr(row, name, getattr(row, name) + 1)
            row.save(using=ALIAS, update_fields=updates)
        merge.undone_by_id, merge.undone_at = actor_id, timezone.now()
        merge.save(using=ALIAS, update_fields=("undone_by", "undone_at"))
        return _result(merge)


@dataclass(frozen=True, slots=True)
class DuplicatePair:
    first_id: UUID
    first_name: str
    second_id: UUID
    second_name: str
    shared: list  # [(kind, lookup)], what both hold


def list_duplicate_candidates(*, actor_id, tenant_id, project_id, limit=50):
    """People in this project who share an email or an explicit phone: the review list, side by side."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Invalid duplicate page.")
    _primary()
    if not directory_grants(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id).filter(
            directory_read=True).exists():
        raise AccessUnavailable()
    visible = ContactProject.objects.using(ALIAS).filter(project_id=project_id, enabled=True,
                                                         contact__merged_into__isnull=True).values("contact_id")
    shared = (ContactChannel.objects.using(ALIAS).filter(
        project_id=project_id, enabled=True, lookup__isnull=False, contact_id__in=visible)
        .values("kind", "lookup").annotate(people=Count("contact_id", distinct=True)).filter(people__gt=1)
        .order_by("kind", "lookup")[:limit * 4])
    pairs = {}
    for group in shared:
        ids = sorted({str(c) for c in ContactChannel.objects.using(ALIAS).filter(
            project_id=project_id, enabled=True, kind=group["kind"], lookup=group["lookup"],
            contact_id__in=visible).values_list("contact_id", flat=True)})
        for i, first in enumerate(ids):
            for second in ids[i + 1:]:
                pairs.setdefault((first, second), []).append((group["kind"], group["lookup"]))
    names = dict(Contact.objects.using(ALIAS).filter(pk__in={x for p in pairs for x in p}).values_list("id", "name"))
    rows = [DuplicatePair(UUID(a), names[UUID(a)], UUID(b), names[UUID(b)], what)
            for (a, b), what in sorted(pairs.items())]
    return rows[:limit], len(rows) > limit


# One person's duplicates on their card -----------------------------------------------------------

CARD_LIMIT = 20


@dataclass(frozen=True, slots=True)
class Duplicate:
    id: UUID
    name: str
    shared: tuple  # ((kind, value), ...): email, phone, or the same name


@dataclass(frozen=True, slots=True)
class PastMerge:
    id: int
    merged_id: UUID
    merged_name: str
    at: object
    undo: str  # ready, undone, changed or not_allowed


@dataclass(frozen=True, slots=True)
class PersonDuplicates:
    contact_id: UUID
    people: tuple
    merges: tuple
    may_merge: bool


def _may_move():
    """The database role may change every row a merge moves. A deployment that did not grant it has no merging, and no button."""
    needed = [("crm_contacts_contactmerge", "undone_at")]
    if apps.is_installed("cmdop_crm.crm.apps.sales"):
        needed += [("crm_sales_dealparticipant", "contact_binding_id"), ("crm_sales_lead", "match_binding_id")]
    if apps.is_installed("cmdop_crm.calls"):
        needed += [("crm_calls_room", "contact_id"), ("crm_calls_seat", "contact_id")]
    with connections[ALIAS].cursor() as cursor:
        cursor.execute("SELECT bool_and(has_column_privilege(current_user, t, c, 'UPDATE')) FROM unnest(%s::text[], %s::text[]) AS x(t, c)",
                       [[t for t, _ in needed], [c for _, c in needed]])
        return bool(cursor.fetchone()[0])


def _here(scope, *people):
    """Bindings of these people that this reader sees in this project, or the refusal."""
    grants = directory_grants(**scope).filter(directory_read=True)
    found = {b.contact_id: b for b in ContactProject.objects.using(ALIAS).select_related("contact").filter(
        project_id=scope["project_id"], tenant_id=scope["tenant_id"], contact_id__in=people, enabled=True)}
    if not grants.exists() or len(found) != len(people):
        raise AccessUnavailable()
    return found


def person_duplicates(*, actor_id, tenant_id, project_id, contact_id):
    """People of this project who share an address, a phone or the exact name with this one, and what was merged into them."""
    if not isinstance(contact_id, UUID):
        raise ValueError("A contact UUID is required.")
    _primary()
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    with transaction.atomic(using=ALIAS):
        me = _here(scope, contact_id)[contact_id].contact
        others = ContactProject.objects.using(ALIAS).filter(
            project_id=project_id, tenant_id=tenant_id, enabled=True, contact__merged_into__isnull=True, contact__erased_at__isnull=True,
        ).exclude(contact_id=contact_id)
        mine = ContactChannel.objects.using(ALIAS).filter(project_id=project_id, contact_id=contact_id, enabled=True, lookup__isnull=False)
        shared = {}
        for channel in mine:
            for other in ContactChannel.objects.using(ALIAS).filter(
                    project_id=project_id, enabled=True, kind=channel.kind, lookup=channel.lookup, contact_id__in=others.values("contact_id"),
            ).values_list("contact_id", flat=True)[:CARD_LIMIT]:
                shared.setdefault(other, []).append((channel.kind, channel.value))
        for other in others.annotate(plain=Lower("contact__name")).filter(plain=Lower(Value(me.name))).order_by("contact_id").values_list(
                "contact_id", flat=True)[:CARD_LIMIT]:
            shared.setdefault(other, []).append(("name", me.name))
        names = dict(Contact.objects.using(ALIAS).filter(pk__in=shared).values_list("pk", "name"))
        people = tuple(Duplicate(pk, names[pk], tuple(shared[pk])) for pk in sorted(shared, key=lambda pk: (names[pk].lower(), str(pk)))[:CARD_LIMIT])
        merges = tuple(PastMerge(m.pk, m.merged_id, m.merged.name, m.created_at, _undo_state(m, actor_id)) for m in ContactMerge.objects.using(ALIAS).filter(
            project_id=project_id, survivor_id=contact_id, merged__erased_at__isnull=True).select_related("merged").order_by("-pk")[:CARD_LIMIT])
        may = directory_grants(**scope).filter(directory_identity_change=True).exists() and _may_move()
        return PersonDuplicates(contact_id, people, merges, may)


@dataclass(frozen=True, slots=True)
class MergeSide:
    id: UUID
    name: str
    emails: tuple
    phones: tuple
    companies: tuple
    do_not_contact: bool


@dataclass(frozen=True, slots=True)
class MergeReview:
    survivor: MergeSide
    merged: MergeSide
    deals: int
    leads: int
    notes: int
    other_projects: int
    blocked: str  # none, do_not_contact, other_project or not_allowed


def _side(scope, binding):
    channels = list(ContactChannel.objects.using(ALIAS).filter(project_id=scope["project_id"], contact_id=binding.contact_id, enabled=True)
                    .order_by("created_at", "id").values_list("kind", "value"))
    companies = Affiliation.objects.using(ALIAS).filter(contact_binding=binding, active=True, company_binding__enabled=True).order_by(
        "company_binding__company__name").values_list("company_binding__company__name", flat=True)[:CARD_LIMIT]
    return MergeSide(binding.contact_id, binding.contact.name, tuple(v for k, v in channels if k == "email"),
                     tuple(v for k, v in channels if k == "phone"), tuple(companies),
                     ContactRestriction.objects.using(ALIAS).filter(contact_id=binding.contact_id, flag="contact", blocked=True).exists())


def review_merge(*, actor_id, tenant_id, project_id, survivor_id, merged_id):
    """What a merge of these two would do, from this project's side. It changes nothing."""
    if not isinstance(survivor_id, UUID) or not isinstance(merged_id, UUID) or survivor_id == merged_id:
        raise ValueError("Two different contacts are required.")
    _primary()
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    with transaction.atomic(using=ALIAS):
        found = _here(scope, survivor_id, merged_id)
        old = found[merged_id]
        elsewhere = list(ContactProject.objects.using(ALIAS).filter(contact_id=merged_id).exclude(project_id=project_id).values_list("project_id", flat=True))
        ours = dict(ContactRestriction.objects.using(ALIAS).filter(contact_id=survivor_id).values_list("flag", "blocked"))
        blocked = "none"
        if not directory_grants(**scope).filter(directory_identity_change=True).exists() or not _may_move():
            blocked = "not_allowed"
        elif any(not directory_grants(actor_id=actor_id, tenant_id=tenant_id, project_id=p).filter(directory_identity_change=True).exists() for p in elsewhere):
            blocked = "other_project"
        elif any(flag in ours and ours[flag] is not True for flag in ContactRestriction.objects.using(ALIAS).filter(
                contact_id=merged_id, blocked=True).values_list("flag", flat=True)):
            blocked = "do_not_contact"
        deals = leads = 0
        if apps.is_installed("cmdop_crm.crm.apps.sales"):
            deals = apps.get_model("crm_sales", "DealParticipant").objects.using(ALIAS).filter(
                contact_binding=old, active=True, deal__voided_at__isnull=True).values("deal_id").distinct().count()
            leads = apps.get_model("crm_sales", "Lead").objects.using(ALIAS).filter(contact_binding=old).count()
        notes = Note.objects.using(ALIAS).filter(project_id=project_id, kind="contact", record_id=merged_id, removed_at__isnull=True).count()
        return MergeReview(_side(scope, found[survivor_id]), _side(scope, old), deals, leads, notes, len(elsewhere), blocked)


def undo_pair(*, actor_id, tenant_id, project_id, survivor_id, merged_id):
    """Undo the merge of these two that holds now."""
    with transaction.atomic(using=ALIAS):
        lock_directory_identity_editor(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
        merge = ContactMerge.objects.using(ALIAS).filter(project_id=project_id, project__tenant_id=tenant_id, survivor_id=survivor_id,
                                                         merged_id=merged_id).order_by("-pk").first()
        if merge is None:
            raise AccessUnavailable()
        return undo_merge(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id, merge_id=merge.pk)
