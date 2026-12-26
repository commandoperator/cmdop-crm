"""Access authority for native sales (Leads and Deals) on the CRM primary.

Explicit project grants: read, change, final-stage authority (contract, closed, lost), and the owner's private
fields (commission, fees, private notes). Change and private require read; final requires change. Every command re-checks its own grant under lock.
"""
from django.contrib.auth import get_user_model
from django.db import connections, transaction

from .models import Membership, Project, ProjectAccess
from .services import ALIAS, AccessUnavailable, _bump, _primary, _require, _tenant

FIELDS = ("sales_read", "sales_change", "sales_final", "sales_private")


def set_sales_access(*, tenant_id, project_id, user_id, read, change=False, final=False, private=False):
    """Trusted policy provisioning, same shape as the directory grants."""
    _primary()
    if (any(type(x) is not bool for x in (read, change, final, private)) or (change and not read)
            or (final and not change) or (private and not read)):
        raise ValueError("Invalid sales grant.")
    with transaction.atomic(using=ALIAS):
        tenant = _require(_tenant(tenant_id))
        project = _require(Project.objects.using(ALIAS).filter(pk=project_id, tenant=tenant).first())
        member = _require(Membership.objects.using(ALIAS).filter(tenant=tenant, user_id=user_id).first())
        grant, _ = ProjectAccess.objects.using(ALIAS).get_or_create(project=project, membership=member)
        wanted = (read, change, final, private)
        if tuple(getattr(grant, f) for f in FIELDS) != wanted:
            for f, v in zip(FIELDS, wanted):
                setattr(grant, f, v)
            grant.save(using=ALIAS, update_fields=FIELDS)
            _bump(tenant)
        return grant


def sales_grants(*, actor_id, tenant_id, project_id):
    """Current account and sales admission for one project."""
    _primary()
    return ProjectAccess.objects.using(ALIAS).filter(
        project_id=project_id, project__tenant_id=tenant_id,
        project__enabled=True, project__tenant__enabled=True, membership__enabled=True,
        membership__tenant_id=tenant_id, membership__user_id=actor_id,
        membership__user__is_active=True, membership__user__deleted_at__isnull=True,
        sales_read=True,
    )


def lock_sales_actor(*, actor_id, tenant_id, project_id, action="sales_change"):
    """Lock order of every CRM writer: tenant, then the actor; then require the action's grant."""
    if action not in FIELDS:
        raise ValueError("Unknown sales action.")
    _primary()
    if not connections[ALIAS].in_atomic_block or not connections[ALIAS].features.has_select_for_update:
        raise AccessUnavailable()
    _require(_tenant(tenant_id))
    # Only the id is read, so a service role locks an account row without reading account data.
    _require(get_user_model()._base_manager.using(ALIAS).select_for_update().filter(
        pk=actor_id, is_active=True, deleted_at__isnull=True).values_list("pk", flat=True).first())
    _require(sales_grants(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id).filter(**{action: True}).first())
