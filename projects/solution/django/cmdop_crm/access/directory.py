"""Access authority for trusted directory callers on the CRM primary."""
from django.contrib.auth import get_user_model
from django.db import connections, transaction

from .models import Membership, Project, ProjectAccess
from .services import ALIAS, AccessUnavailable, _bump, _primary, _require, _tenant


def set_directory_access(*, tenant_id, project_id, user_id, read, create, identity_change=False,
                         relation_change=False, restriction_release=False, channel_change=False,
                         assistant_use=False):
    """Trusted policy provisioning of the whole directory grant. Every action, release included, requires read."""
    _primary()
    actions = (create, identity_change, relation_change, restriction_release, channel_change, assistant_use)
    if any(type(x) is not bool for x in (read, *actions)) or (any(actions) and not read):
        raise ValueError("Invalid directory grant.")
    with transaction.atomic(using=ALIAS):
        tenant = _require(_tenant(tenant_id))
        project = _require(Project.objects.using(ALIAS).filter(pk=project_id, tenant=tenant).first())
        member = _require(Membership.objects.using(ALIAS).filter(tenant=tenant, user_id=user_id).first())
        grant, _ = ProjectAccess.objects.using(ALIAS).get_or_create(project=project, membership=member)
        fields = ("directory_read", "directory_create", "directory_identity_change", "directory_relation_change",
                  "restriction_release", "channel_change", "assistant_use")
        wanted = (read, create, identity_change, relation_change, restriction_release, channel_change, assistant_use)
        if tuple(getattr(grant, f) for f in fields) != wanted:
            for f, v in zip(fields, wanted):
                setattr(grant, f, v)
            grant.save(using=ALIAS, update_fields=fields)
            _bump(tenant)
        return grant


def tenant_directory_grants(*, actor_id, tenant_id):
    """Current account and directory admission for projects in one tenant."""
    _primary()
    return ProjectAccess.objects.using(ALIAS).filter(
        project__tenant_id=tenant_id,
        project__enabled=True, project__tenant__enabled=True, membership__enabled=True,
        membership__tenant_id=tenant_id, membership__user_id=actor_id,
        membership__user__is_active=True, membership__user__deleted_at__isnull=True,
        directory_read=True,
    )


def directory_grants(*, actor_id, tenant_id, project_id):
    return tenant_directory_grants(actor_id=actor_id, tenant_id=tenant_id).filter(project_id=project_id)


def lock_directory_creator(*, actor_id, tenant_id, project_id):
    """Serialize with policy writers and account deactivation until the caller commits."""
    _lock_directory_actor(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id, action="directory_create")


def lock_directory_identity_editor(*, actor_id, tenant_id, project_id):
    """Same lock order as create; requires explicit shared-identity authority in this project."""
    _lock_directory_actor(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id,
                          action="directory_identity_change")


def lock_directory_relation_editor(*, actor_id, tenant_id, project_id):
    """Same lock order as create; requires the project's explicit affiliation authority."""
    _lock_directory_actor(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id,
                          action="directory_relation_change")



def lock_restriction_steward(*, actor_id, tenant_id, project_id):
    """Same lock order as every directory writer; requires the project's explicit release authority."""
    _lock_directory_actor(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id, action="restriction_release")



def lock_channel_steward(*, actor_id, tenant_id, project_id):
    """Same lock order as every directory writer; requires the project's channel authority."""
    _lock_directory_actor(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id, action="channel_change")


def _lock_directory_actor(*, actor_id, tenant_id, project_id, action):
    _primary()
    if not connections[ALIAS].in_atomic_block or not connections[ALIAS].features.has_select_for_update:
        raise AccessUnavailable()
    _require(_tenant(tenant_id))
    _require(get_user_model()._base_manager.using(ALIAS).select_for_update().filter(
        pk=actor_id, is_active=True, deleted_at__isnull=True).first())
    grants = directory_grants(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    _require(grants.filter(**{action: True}).first())
