"""Scoped native directory commands for an authenticated CRM host."""
from dataclasses import dataclass
from hashlib import sha256
from json import dumps
from uuid import UUID

from django.db import router, transaction
from django.db.models import Exists, F, Q
from django.db.models.functions import Lower

from cmdop_crm.access.directory import (
    directory_grants,
    lock_directory_creator,
    lock_directory_identity_editor,
    lock_directory_relation_editor,
)
from cmdop_crm.access.services import ALIAS, AccessUnavailable
from .models import (
    Affiliation,
    Company,
    CompanyProject,
    Contact,
    ContactProject,
    DirectoryCreation,
    DirectoryIdentityRevision,
    DirectoryRelationChange,
)


class CommandConflict(Exception):
    """This command key was already committed with different input."""


class VersionConflict(Exception):
    """The caller edited an older revision; access was rechecked before raising."""


@dataclass(frozen=True, slots=True)
class DirectoryCard:
    id: UUID
    kind: str
    name: str
    version: int
    project_version: int


FAMILIES = {"contact": (Contact, ContactProject), "company": (Company, CompanyProject)}


def _family(kind):
    if kind not in FAMILIES:
        raise ValueError("Unsupported directory family.")
    identity, binding = FAMILIES[kind]
    if any(router.db_for_write(m) != ALIAS for m in (identity, binding, DirectoryCreation, DirectoryIdentityRevision,
                                                      Affiliation, DirectoryRelationChange)):
        raise AccessUnavailable()
    return identity, binding


def _bindings(scope, kind):
    _, binding = _family(kind)
    return binding.objects.using(ALIAS).filter(
        Exists(directory_grants(**scope)),
        project_id=scope["project_id"], tenant_id=scope["tenant_id"], enabled=True,
    ).select_related(kind)


def _card(kind, binding):
    record = getattr(binding, kind)
    return DirectoryCard(record.pk, kind, record.name, record.version, binding.version)


def get_record(*, actor_id, tenant_id, project_id, kind, record_id):
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    binding = _bindings(scope, kind).filter(**{f"{kind}_id": record_id}).first()
    if binding is None:
        raise AccessUnavailable()
    return _card(kind, binding)


def list_records(*, actor_id, tenant_id, project_id, kind, search="", limit=50, after_id=None):
    """By name, whatever its case, then by id; with the current grant in the query returning the actual rows.

    `after_id` is the last record of the page before. Its place is its name of now: a rename between two pages may repeat or
    skip a neighbour, which the next look at the list puts right.
    """
    if (type(limit) is not int or not 1 <= limit <= 100 or not isinstance(search, str)
            or len(search) > 255 or "\x00" in search or (after_id is not None and not isinstance(after_id, UUID))):
        raise ValueError("Invalid directory page.")
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    bindings = _bindings(scope, kind).annotate(place=Lower(f"{kind}__name"))
    if search:
        bindings = bindings.filter(**{f"{kind}__name__icontains": search})
    if after_id is not None:
        # Also a record taken out of the project since: only its place is used, and only of this project.
        _, binding = _family(kind)
        last = binding.objects.using(ALIAS).filter(
            Exists(directory_grants(**scope)), project_id=project_id, tenant_id=tenant_id, **{f"{kind}_id": after_id},
        ).values_list(Lower(f"{kind}__name"), flat=True).first()
        if last is None:
            if not directory_grants(**scope).exists():
                raise AccessUnavailable()
            raise ValueError("The page before is not there any more.")
        bindings = bindings.filter(Q(place__gt=last) | Q(place=last, **{f"{kind}_id__gt": after_id}))
    rows = [_card(kind, row) for row in bindings.order_by("place", f"{kind}_id")[:limit]]
    if not rows and not directory_grants(**scope).exists():
        raise AccessUnavailable()
    return rows


def _clean_name(name):
    name = name.strip() if isinstance(name, str) else ""
    if not name or len(name) > 255 or "\x00" in name:
        raise ValueError("Invalid directory name.")
    return name


def create_record(*, actor_id, tenant_id, project_id, kind, name, command_id):
    """Create the identity, first binding and immutable command evidence together."""
    identity, binding_model = _family(kind)
    if not isinstance(name, str) or not isinstance(command_id, UUID):
        raise ValueError("A name and command UUID are required.")
    name = _clean_name(name)
    digest = sha256(name.encode("utf-8")).hexdigest()
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    key = dict(actor_id=actor_id, project_id=project_id, kind=kind, command_id=command_id)
    with transaction.atomic(using=ALIAS):
        lock_directory_creator(**scope)
        receipt = DirectoryCreation.objects.using(ALIAS).filter(**key).first()
        if receipt is not None:
            binding = _bindings(scope, kind).select_for_update(of=("self",)).filter(
                **{f"{kind}_id": getattr(receipt, f"{kind}_id")}).first()
            if binding is None:
                raise AccessUnavailable()
            if receipt.payload_digest != digest:
                raise CommandConflict("Command already used with different input.")
            return _card(kind, binding)

        record = identity.objects.using(ALIAS).create(tenant_id=tenant_id, name=name)
        binding = binding_model.objects.using(ALIAS).create(
            tenant_id=tenant_id, project_id=project_id, **{kind: record})
        DirectoryCreation.objects.using(ALIAS).create(**key, payload_digest=digest, **{kind: record})
        return _card(kind, binding)


def rename_record(*, actor_id, tenant_id, project_id, kind, record_id, name, expected_version, command_id):
    """Change the shared name of one identity visible in this project, with its revision and audit.

    Authority is the explicit shared-identity grant in the current project. Access is
    established before a version comparison, so a stale or foreign caller learns nothing.
    Only the addressed identity changes: no binding, project context or other project's
    row is touched, and no project is added.
    """
    identity, _ = _family(kind)
    if (not isinstance(record_id, UUID) or not isinstance(command_id, UUID)
            or type(expected_version) is not int or expected_version < 1):
        raise ValueError("A record UUID, command UUID and expected version are required.")
    name = _clean_name(name)
    digest = sha256(dumps([str(record_id), expected_version, name]).encode("utf-8")).hexdigest()
    scope = {"actor_id": actor_id, "tenant_id": tenant_id, "project_id": project_id}
    key = {"actor_id": actor_id, "project_id": project_id, "kind": kind, "command_id": command_id}
    with transaction.atomic(using=ALIAS):
        lock_directory_identity_editor(**scope)
        binding = _bindings(scope, kind).select_for_update(of=("self", kind)).filter(
            **{f"{kind}_id": record_id}).first()
        receipt = DirectoryIdentityRevision.objects.using(ALIAS).filter(**key).first()
        if receipt is not None:
            if binding is None or getattr(receipt, f"{kind}_id") != record_id or receipt.payload_digest != digest:
                if binding is None:
                    raise AccessUnavailable()
                raise CommandConflict("Command already used with different input.")
            return _card(kind, binding)
        if binding is None:
            raise AccessUnavailable()
        record = getattr(binding, kind)
        if record.version != expected_version:
            raise VersionConflict("Record changed; reload before editing.")
        if record.name == name:
            raise ValueError("Name is unchanged.")
        updated = identity.objects.using(ALIAS).filter(pk=record.pk, version=expected_version).update(
            name=name, version=F("version") + 1)
        if updated != 1:
            raise VersionConflict("Record changed; reload before editing.")
        DirectoryIdentityRevision.objects.using(ALIAS).create(
            **key, payload_digest=digest, **{kind: record},
            from_version=expected_version, to_version=expected_version + 1,
            previous_name=record.name, name=name,
        )
        record.refresh_from_db(using=ALIAS)
        return _card(kind, binding)


@dataclass(frozen=True, slots=True)
class AffiliationCard:
    """The record on the other side of an active edge, as seen from one record in this project."""
    id: UUID
    kind: str
    name: str
    version: int
    project_version: int
    relation_version: int


@dataclass(frozen=True, slots=True)
class AffiliationState:
    contact_id: UUID
    company_id: UUID
    active: bool
    relation_version: int


OTHER = {"contact": "company", "company": "contact"}


def _visible_edges(scope):
    """Active edges whose both bindings are enabled in the current, readable project.

    Withdrawing either record's project visibility (binding disabled) or the actor's
    read grant removes the edge from every listing and count in this scope.
    """
    return Affiliation.objects.using(ALIAS).filter(
        Exists(directory_grants(**scope)),
        project_id=scope["project_id"], active=True,
        contact_binding__enabled=True, contact_binding__tenant_id=scope["tenant_id"],
        company_binding__enabled=True, company_binding__tenant_id=scope["tenant_id"],
    )


def list_affiliations(*, actor_id, tenant_id, project_id, kind, record_id, limit=50, after_id=None):
    """Records on the other side of active edges for one visible record, keyset by their UUID."""
    _family(kind)
    if (not isinstance(record_id, UUID) or type(limit) is not int or not 1 <= limit <= 100
            or (after_id is not None and not isinstance(after_id, UUID))):
        raise ValueError("Invalid affiliation page.")
    scope = {"actor_id": actor_id, "tenant_id": tenant_id, "project_id": project_id}
    if not _bindings(scope, kind).filter(**{f"{kind}_id": record_id}).exists():
        raise AccessUnavailable()
    other = OTHER[kind]
    edges = _visible_edges(scope).filter(**{f"{kind}_binding__{kind}_id": record_id})
    if after_id is not None:
        edges = edges.filter(**{f"{other}_binding__{other}_id__gt": after_id})
    edges = edges.select_related(f"{other}_binding__{other}").order_by(f"{other}_binding__{other}_id")[:limit]
    rows = []
    for edge in edges:
        binding = getattr(edge, f"{other}_binding")
        record = getattr(binding, other)
        rows.append(AffiliationCard(record.pk, other, record.name, record.version, binding.version, edge.version))
    return rows


def set_affiliation(*, actor_id, tenant_id, project_id, contact_id, company_id, active, expected_version,
                    command_id):
    """Add (active=True) or remove (active=False) one Contact-Company edge in this project.

    Authority is the explicit relation-change grant; both records must be currently bound
    and enabled in the project. `expected_version` is the edge's current version, 0 when the
    pair is not linked here. Access is established before the version comparison.
    The edge change and its audit row commit together; the command key makes a retry safe.
    """
    _family("contact")
    if (not isinstance(contact_id, UUID) or not isinstance(company_id, UUID) or not isinstance(command_id, UUID)
            or type(active) is not bool or type(expected_version) is not int or expected_version < 0):
        raise ValueError("Contact, company, command UUIDs, a state and an expected version are required.")
    digest = sha256(dumps([str(contact_id), str(company_id), active, expected_version]).encode("utf-8")).hexdigest()
    scope = {"actor_id": actor_id, "tenant_id": tenant_id, "project_id": project_id}
    key = {"actor_id": actor_id, "project_id": project_id, "command_id": command_id}
    with transaction.atomic(using=ALIAS):
        lock_directory_relation_editor(**scope)
        # Contact binding first, then company binding: one lock order for every writer of this pair.
        contact = _bindings(scope, "contact").select_for_update(of=("self",)).filter(contact_id=contact_id).first()
        company = _bindings(scope, "company").select_for_update(of=("self",)).filter(company_id=company_id).first()
        if contact is None or company is None:
            raise AccessUnavailable()
        receipt = DirectoryRelationChange.objects.using(ALIAS).filter(**key).select_related("affiliation").first()
        if receipt is not None:
            edge = receipt.affiliation
            if (edge.contact_binding_id != contact.pk or edge.company_binding_id != company.pk
                    or receipt.payload_digest != digest):
                raise CommandConflict("Command already used with different input.")
            edge.refresh_from_db(using=ALIAS)
            return AffiliationState(contact_id, company_id, edge.active, edge.version)
        edge = Affiliation.objects.using(ALIAS).select_for_update().filter(
            project_id=project_id, contact_binding=contact, company_binding=company).first()
        current = edge.version if edge is not None else 0
        # A pair that was unlinked reads as "not linked", so 0 also links it again.
        again = active and expected_version == 0 and edge is not None and not edge.active
        if current != expected_version and not again:
            raise VersionConflict("Relation changed; reload before editing.")
        if (edge is not None and edge.active) == active:
            raise ValueError("Relation is already in that state.")
        if edge is None:
            edge = Affiliation.objects.using(ALIAS).create(
                project_id=project_id, contact_binding=contact, company_binding=company, active=True, version=1)
            from_version = 0
        else:
            from_version = edge.version
            updated = Affiliation.objects.using(ALIAS).filter(pk=edge.pk, version=from_version).update(
                active=active, version=F("version") + 1)
            if updated != 1:
                raise VersionConflict("Relation changed; reload before editing.")
            edge.refresh_from_db(using=ALIAS)
        DirectoryRelationChange.objects.using(ALIAS).create(
            **key, payload_digest=digest, affiliation=edge,
            action=DirectoryRelationChange.Action.ADD if active else DirectoryRelationChange.Action.REMOVE,
            from_version=from_version, to_version=edge.version,
        )
        return AffiliationState(contact_id, company_id, edge.active, edge.version)


@dataclass(frozen=True, slots=True)
class DirectoryAccess:
    """The signed-in actor's current directory actions in one project, derived on the server."""
    read: bool
    create: bool
    identity_change: bool
    relation_change: bool


def get_directory_access(*, actor_id, tenant_id, project_id):
    """Current grants for UI affordances only; every command still re-checks its own grant under lock."""
    grant = directory_grants(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id).values(
        "directory_create", "directory_identity_change", "directory_relation_change").first()
    if grant is None:
        raise AccessUnavailable()
    return DirectoryAccess(True, grant["directory_create"], grant["directory_identity_change"],
                           grant["directory_relation_change"])
