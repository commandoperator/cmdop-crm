"""Private operator policy for the released native Knowledge admin.

The framework authenticates staff and intersects these explicit collection
assignments with native model permissions. No chat or MCP role is inherited.
No runtime configuration or public entrypoint is installed here.
"""
from uuid import UUID

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import router, transaction
from django.db.models import Exists, F, OuterRef

from .models import KnowledgeBinding, KnowledgeOperatorGrant, Membership, ProjectAccess
from .services import ALIAS, AccessUnavailable, _bump, _collection_model, _primary, _require, _tenant

MAX_COLLECTIONS = 1000
RESOLVER = "cmdop_crm.access.knowledge_admin.resolve_admin"


def set_operator_grant(*, tenant_id, project_id, user_id, collection_id,
                       read: bool, author: bool, review: bool):
    """Trusted provisioning; exact collection binding, existing tenant lock."""
    _primary()
    if (type(collection_id) is not UUID or any(type(v) is not bool for v in (read, author, review))
            or (not read and (author or review))):
        raise AccessUnavailable()
    collection = _collection_model()
    with transaction.atomic(using=ALIAS):
        tenant = _require(_tenant(tenant_id))
        binding = _require(KnowledgeBinding.objects.using(ALIAS).select_related("project").filter(
            pk=collection_id, project_id=project_id, project__tenant=tenant).first())
        member = _require(Membership.objects.using(ALIAS).filter(tenant=tenant, user_id=user_id).first())
        if read and (not tenant.enabled or not binding.enabled or not binding.project.enabled
                     or not member.enabled
                     or not get_user_model()._base_manager.using(ALIAS).filter(
                         pk=user_id, is_active=True, is_staff=True, deleted_at__isnull=True).exists()
                     or not collection.objects.using(ALIAS).filter(pk=collection_id).exists()):
            raise AccessUnavailable()
        access, _ = ProjectAccess.objects.using(ALIAS).get_or_create(project=binding.project, membership=member)
        grant, _ = KnowledgeOperatorGrant.objects.using(ALIAS).get_or_create(access=access, binding=binding)
        if (grant.read, grant.author, grant.review) != (read, author, review):
            grant.read, grant.author, grant.review = read, author, review
            grant.save(using=ALIAS, update_fields=("read", "author", "review"))
            _bump(tenant)
        return grant


def resolve_admin(principal):
    """Only the native admin principal, never a selected chat/project context.

    Returns the current explicit operator subset. Native admin separately
    proves staff session/model permissions. This is not a session token or
    atomic cross-domain write/response fence.
    """
    from django_cfg.apps.tools.knowledge.access import KnowledgeAccess
    from django_cfg.apps.tools.knowledge.admin_access import KnowledgeAdminPrincipal
    from django_cfg.apps.tools.knowledge.services import primary_alias
    from django_cfg.apps.tools.knowledge.settings import knowledge_config

    denied = KnowledgeAccess()
    try:
        _primary()
        cfg = knowledge_config()
        if (type(principal) is not KnowledgeAdminPrincipal or principal.user_id is None
                or not cfg.enabled or cfg.admin_binding is None
                or cfg.admin_binding.access_resolver != RESOLVER or primary_alias() != ALIAS
                or router.db_for_read(get_user_model()) != ALIAS):
            return denied
        collection = _collection_model()
        grants = KnowledgeOperatorGrant.objects.using(ALIAS).filter(
            read=True, binding__enabled=True, access__project__enabled=True,
            access__project__tenant__enabled=True, access__membership__enabled=True,
            access__membership__user_id=principal.user_id,
            access__membership__user__is_active=True, access__membership__user__is_staff=True,
            access__membership__user__deleted_at__isnull=True,
            access__membership__tenant_id=F("access__project__tenant_id"),
            binding__project_id=F("access__project_id"),
        ).annotate(collection_exists=Exists(collection.objects.using(ALIAS).filter(pk=OuterRef("binding_id"))))
        rows = list(grants.values_list("binding_id", "author", "review", "collection_exists")[:MAX_COLLECTIONS+1])
        if not rows or len(rows) > MAX_COLLECTIONS or not all(row[3] for row in rows):
            return denied
        read = frozenset(row[0] for row in rows)
        if len(read) != len(rows):
            return denied
        return KnowledgeAccess(
            f"crm-operator:{principal.user_id}",
            read=read, author=frozenset(row[0] for row in rows if row[1]),
            review=frozenset(row[0] for row in rows if row[2]),
        )
    except (AccessUnavailable, ValidationError, ValueError, TypeError):
        return denied
