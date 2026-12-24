"""Trusted-host services for the first CRM access domain.

No API, admin writer, model/tool-supplied scope, or implicit staff grant.
Policy writers serialize on the owning tenant and increment its epoch.
Unreviewed direct ORM writes are not a supported authorization interface.
"""

from uuid import UUID

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import router, transaction
from django.db.models import F

from .scope import ProjectReadGrant, ProjectScope

from .models import KnowledgeBinding, KnowledgeOperatorGrant, Membership, Project, ProjectAccess, Tenant, ThreadProject

ALIAS = "default"
MODELS = (Tenant, Project, Membership, ProjectAccess, KnowledgeBinding, ThreadProject, KnowledgeOperatorGrant)


class AccessUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("Project access unavailable.")


def _primary():
    # The first CRM contract is one primary for account/access/Knowledge.
    # Do not accidentally obtain an authorization snapshot from a replica.
    if any(router.db_for_write(m) != ALIAS for m in (*MODELS, get_user_model())):
        raise AccessUnavailable()


def _collection_model():
    if not apps.is_installed("django_cfg.apps.tools.knowledge"):
        raise AccessUnavailable()
    collection = apps.get_model("cfg_knowledge", "Collection")
    if router.db_for_write(collection) != ALIAS:
        raise AccessUnavailable()
    return collection


def _tenant(tenant_id):
    return Tenant.objects.using(ALIAS).select_for_update().filter(pk=tenant_id).first()


def _require(value):
    if value is None:
        raise AccessUnavailable()
    return value


def _bool(value):
    if type(value) is not bool:
        raise ValueError("An explicit boolean policy is required.")
    return value


def _bump(tenant):
    Tenant.objects.using(ALIAS).filter(pk=tenant.pk).update(policy_generation=F("policy_generation") + 1)


def _flag(row, name, value, tenant):
    if getattr(row, name) != value:
        setattr(row, name, value)
        row.save(using=ALIAS, update_fields=(name,))
        _bump(tenant)
    return row


def set_tenant_enabled(*, tenant_id, enabled: bool):
    _primary()
    _bool(enabled)
    with transaction.atomic(using=ALIAS):
        tenant = _require(_tenant(tenant_id))
        return _flag(tenant, "enabled", enabled, tenant)


def set_project_enabled(*, tenant_id, project_id, enabled: bool):
    _primary()
    _bool(enabled)
    with transaction.atomic(using=ALIAS):
        tenant = _require(_tenant(tenant_id))
        project = _require(Project.objects.using(ALIAS).filter(pk=project_id, tenant=tenant).first())
        return _flag(project, "enabled", enabled, tenant)


def set_membership_enabled(*, tenant_id, user_id, enabled: bool):
    _primary()
    _bool(enabled)
    with transaction.atomic(using=ALIAS):
        tenant = _require(_tenant(tenant_id))
        # Account identity is owned by Django-CFG. Enabling a membership
        # does not enable the account or any project grant.
        if not get_user_model()._default_manager.using(ALIAS).filter(pk=user_id).exists():
            raise AccessUnavailable()
        row, _ = Membership.objects.using(ALIAS).get_or_create(tenant=tenant, user_id=user_id)
        return _flag(row, "enabled", enabled, tenant)


def set_project_knowledge_read(*, tenant_id, project_id, user_id, enabled: bool):
    _primary()
    _bool(enabled)
    with transaction.atomic(using=ALIAS):
        tenant = _require(_tenant(tenant_id))
        project = _require(Project.objects.using(ALIAS).filter(pk=project_id, tenant=tenant).first())
        member = _require(Membership.objects.using(ALIAS).filter(tenant=tenant, user_id=user_id).first())
        row, _ = ProjectAccess.objects.using(ALIAS).get_or_create(project=project, membership=member)
        return _flag(row, "knowledge_read", enabled, tenant)


def set_collection_enabled(*, tenant_id, project_id, collection_id: UUID, enabled: bool):
    _primary()
    _bool(enabled)
    if type(collection_id) is not UUID:
        raise AccessUnavailable()
    collection = _collection_model()
    with transaction.atomic(using=ALIAS):
        tenant = _require(_tenant(tenant_id))
        project = _require(Project.objects.using(ALIAS).filter(pk=project_id, tenant=tenant).first())
        if enabled and not collection.objects.using(ALIAS).filter(pk=collection_id).exists():
            raise AccessUnavailable()
        # A globally unique, retained UUID cannot be silently remapped.
        # get_or_create handles concurrent insert conflicts on the key.
        if enabled:
            row, _ = KnowledgeBinding.objects.using(ALIAS).get_or_create(
                collection_id=collection_id, defaults={"project": project}
            )
        else:
            row = _require(KnowledgeBinding.objects.using(ALIAS).filter(pk=collection_id).first())
        if row.project_id != project.pk:
            raise AccessUnavailable()
        return _flag(row, "enabled", enabled, tenant)


def _admitted_access():
    return ProjectAccess.objects.using(ALIAS).filter(
        knowledge_read=True, membership__enabled=True, membership__user__is_active=True,
        membership__user__deleted_at__isnull=True,
        project__enabled=True, project__tenant__enabled=True,
        membership__tenant_id=F("project__tenant_id"),
    )


def bind_thread(*, tenant_id, project_id, user_id, thread_id: UUID):
    """Bind a verified server-owned thread; never rebind or reopen it.

    Only the future authenticated host/thread owner may call this service
    after verifying the canonical thread identity. Client IDs alone are
    not admission. There is no public caller in this source slice.
    """
    _primary()
    if type(thread_id) is not UUID:
        raise AccessUnavailable()
    with transaction.atomic(using=ALIAS):
        _require(_tenant(tenant_id))
        access = _require(_admitted_access().filter(
            project_id=project_id, project__tenant_id=tenant_id,
            membership__user_id=user_id,
        ).first())
        binding, _ = ThreadProject.objects.using(ALIAS).get_or_create(thread_id=thread_id, defaults={"access": access})
        if binding.access_id != access.pk or not binding.enabled:
            raise AccessUnavailable()
        return binding


def close_thread(*, user_id, thread_id: UUID):
    """Invalidate one actor's old scope; deliberately works after revoke."""
    _primary()
    with transaction.atomic(using=ALIAS):
        row = _require(ThreadProject.objects.using(ALIAS).select_for_update(of=("self",)).filter(
            thread_id=thread_id, access__membership__user_id=user_id,
        ).first())
        if row.enabled:
            ThreadProject.objects.using(ALIAS).filter(pk=row.pk).update(
                enabled=False, selection_generation=F("selection_generation") + 1
            )


def resolve_grant(*, user_id, thread_id: UUID) -> ProjectReadGrant | None:
    """Single primary query for all current authorization facts and UUIDs."""
    try:
        _primary()
        collection = _collection_model()
        if type(thread_id) is not UUID or user_id is None:
            return None
        access = _admitted_access().filter(membership__user_id=user_id)
        rows = list(ThreadProject.objects.using(ALIAS).filter(
            thread_id=thread_id, enabled=True, access__in=access,
            access__project__knowledge_bindings__enabled=True,
        ).values_list(
            "access__membership__user_id", "access__project__tenant_id", "access__project_id",
            "selection_generation", "access__project__tenant__policy_generation",
            "access__membership__user__updated_at", "access__membership__user__tokens_valid_after",
            "access__project__knowledge_bindings__collection_id",
        )[:1001])
        if not rows or len(rows) > 1000:
            return None
        identity = rows[0][:7]
        if any(row[:7] != identity for row in rows):
            return None
        collections = frozenset(row[7] for row in rows)
        if len(collections) != len(rows):
            return None
        existing = frozenset(collection.objects.using(ALIAS).filter(pk__in=collections).values_list("pk", flat=True))
        if existing != collections:
            return None
        actor, tenant, project, selection, generation, account_updated_at, tokens_valid_after = identity
        if account_updated_at is None:
            return None
        return ProjectReadGrant(
            ProjectScope(str(actor), str(tenant), str(project), thread_id, selection, generation,
                         account_updated_at, tokens_valid_after),
            collections,
        )
    except (AccessUnavailable, ValidationError, ValueError, TypeError):
        return None


def resolve_turn(scope) -> ProjectReadGrant | None:
    user = scope.user
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return None
    thread = getattr(scope, "thread", None)
    if thread is not None and (getattr(thread, "pk", None) != scope.thread_id
                               or getattr(thread, "owner_id", None) != user.pk):
        return None
    # A trusted KindScope already comes from the framework host. Do not
    # consume scope.context, thread_context or any model-provided grants.
    return resolve_grant(user_id=user.pk, thread_id=scope.thread_id)


def resolve_current(expected: ProjectScope) -> ProjectReadGrant | None:
    grant = resolve_grant(user_id=expected.actor_id, thread_id=expected.thread_id)
    return grant if grant is not None and grant.scope == expected else None


OWNER_GRANTS = dict(
    knowledge_read=True, directory_read=True, directory_create=True, directory_identity_change=True,
    directory_relation_change=True, sales_read=True, sales_change=True, sales_final=True, sales_private=True,
    restriction_release=True, channel_change=True, assistant_use=True, calls_use=True,
)


def provision_owner_workspace(*, user_id, project_name="Reforms"):
    """Give a named owner one enabled workspace with one fully granted project; idempotent.

    Only the trusted operator step calls this (production bootstrap, owner database role): the Web role cannot
    write access tables, so a sign-in never grants itself a workspace.
    """
    with transaction.atomic(using=ALIAS):
        user = get_user_model().objects.using(ALIAS).select_for_update().get(pk=user_id)
        if Membership.objects.using(ALIAS).filter(user=user).exists():
            return False
        tenant = Tenant.objects.using(ALIAS).create(enabled=True)
        project = Project.objects.using(ALIAS).create(tenant=tenant, enabled=True, display_name=project_name)
        membership = Membership.objects.using(ALIAS).create(tenant=tenant, user=user, enabled=True)
        ProjectAccess.objects.using(ALIAS).create(membership=membership, project=project, **OWNER_GRANTS)
        return True


def _organization_name(name):
    if type(name) is not str or name != name.strip() or not 1 <= len(name) <= 120:
        raise ValueError("An organization needs a trimmed name of 1-120 characters.")
    return name


def provision_organization(*, name, owner_user_id, projects):
    """Make sure the organization `name` exists with these projects, and that the owner holds full grants in it.

    Trusted operator step only (production bootstrap, owner role). Idempotent: an existing organization, project or
    membership is reused; nothing outside this organization is read or changed, so a person's other organizations
    stay as they are. Returns the organization id and whether anything was created.
    """
    _primary()
    _organization_name(name)
    projects = tuple(projects)
    if not projects or len(set(projects)) != len(projects):
        raise ValueError("An organization needs at least one distinctly named project.")
    for project in projects:
        _organization_name(project)
    created = False
    with transaction.atomic(using=ALIAS):
        user = get_user_model().objects.using(ALIAS).select_for_update().get(pk=owner_user_id)
        tenant = Tenant.objects.using(ALIAS).select_for_update().filter(display_name=name).first()
        if tenant is None:
            tenant = Tenant.objects.using(ALIAS).create(display_name=name, enabled=True)
            created = True
        membership = Membership.objects.using(ALIAS).filter(tenant=tenant, user=user).first()
        if membership is None:
            membership = Membership.objects.using(ALIAS).create(tenant=tenant, user=user, enabled=True)
            created = True
        for project_name in projects:
            project = Project.objects.using(ALIAS).filter(tenant=tenant, display_name=project_name).first()
            if project is None:
                project = Project.objects.using(ALIAS).create(tenant=tenant, enabled=True, display_name=project_name)
                created = True
            if not ProjectAccess.objects.using(ALIAS).filter(membership=membership, project=project).exists():
                ProjectAccess.objects.using(ALIAS).create(membership=membership, project=project, **OWNER_GRANTS)
                created = True
        if created:
            _bump(tenant)
    return tenant.pk, created


def name_owner_workspace(*, owner_user_id, name):
    """Give the owner's one nameless organization its name (`provision_owner_workspace` made it before names existed). Returns whether it did.

    Nothing to do when the owner already has an organization with this name. Two nameless ones, or a name that is somebody else's, are refused.
    """
    _primary()
    _organization_name(name)
    with transaction.atomic(using=ALIAS):
        mine = Tenant.objects.using(ALIAS).filter(memberships__user_id=owner_user_id, memberships__enabled=True)
        if mine.filter(display_name=name).exists():
            return False
        if Tenant.objects.using(ALIAS).filter(display_name=name).exists():
            raise ValueError(f"The organization {name} exists and is not this owner's.")
        nameless = list(mine.filter(display_name__isnull=True).values_list("pk", flat=True)[:2])
        if len(nameless) != 1:
            raise ValueError("The owner does not have exactly one nameless organization.")
        tenant = Tenant.objects.using(ALIAS).select_for_update().get(pk=nameless[0])
        tenant.display_name = name
        tenant.save(using=ALIAS, update_fields=("display_name",))
        _bump(tenant)
        return True


def provision_planned_organizations(*, owner_user_id, organizations):
    """The organizations a release plan names, `{name: [project, ...]}`, all or none. Returns the names created or completed.

    Only the plan's one owner gets grants. A name that belongs to somebody else's organization is refused, never joined; a project the
    organization has and the plan does not name stays as it is.
    """
    _primary()
    changed = []
    with transaction.atomic(using=ALIAS):
        for name, projects in organizations.items():
            taken = Tenant.objects.using(ALIAS).select_for_update().filter(display_name=_organization_name(name)).first()
            if taken is not None and not (taken.enabled and Membership.objects.using(ALIAS).filter(
                    tenant=taken, user_id=owner_user_id, enabled=True).exists()):
                raise ValueError(f"The organization {name} exists and is not this owner's, or is switched off.")
            if provision_organization(name=name, owner_user_id=owner_user_id, projects=projects)[1]:
                changed.append(name)
    return changed


def member_organizations(*, user_id):
    """The enabled organizations a person belongs to, by name: what the workspace endpoint lists."""
    _primary()
    return list(Membership.objects.using(ALIAS).filter(user_id=user_id, enabled=True, tenant__enabled=True)
                .order_by("tenant__display_name", "tenant_id").values_list("tenant_id", "tenant__display_name"))


def project_organization(*, user_id, project_id):
    """The organization of a project the person may open (enabled membership, tenant, project and an access row)."""
    _primary()
    row = (ProjectAccess.objects.using(ALIAS)
           .filter(membership__user_id=user_id, membership__enabled=True, membership__tenant__enabled=True,
                   project_id=project_id, project__enabled=True)
           .values_list("project__tenant_id", "membership__tenant_id").first())
    if row is None or row[0] != row[1]:
        raise AccessUnavailable()
    return row[0]
