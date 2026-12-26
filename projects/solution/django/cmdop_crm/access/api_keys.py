"""API keys for a person's own tools.

A key belongs to one membership and one project and has a kind: `read`, `write` or `admin`. What a call may do is the
person's own grants capped by the kind, so a key never gives more than its owner has. Only the SHA-256 of the secret is
stored; `issue_api_key` returns the key once. Issuing and switching off are trusted operator steps (the
`api_keys` command, run by an operator on the server), never a form and never a key itself.
Every authenticated call is logged by action and outcome, never its data.
"""
import hmac
import secrets
from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from .models import ApiCall, ApiKey, Membership, Project, ProjectAccess
from .sales import FIELDS
from .services import ALIAS, AccessUnavailable, _primary, _require

TOKEN_PREFIX = "crm_"
# The most of a person's own sales grants each kind may use.
CEILING = {
    ApiKey.Kind.READ: frozenset({"sales_read"}),
    ApiKey.Kind.WRITE: frozenset({"sales_read", "sales_change"}),
    ApiKey.Kind.ADMIN: frozenset(FIELDS),
}


@dataclass(frozen=True, slots=True)
class ApiPrincipal:
    key_id: UUID
    user_id: object
    tenant_id: UUID
    project_id: UUID
    kind: str
    grants: frozenset  # the person's sales grants capped by the kind


def _digest(secret):
    return sha256(secret.encode()).hexdigest()


def issue_api_key(*, tenant_id, project_id, user_id, kind, label):
    """Trusted step: a new key for one person and project. Returns (key id, the key); the key is never shown again."""
    if kind not in ApiKey.Kind.values:
        raise ValueError("A key is read, write or admin.")
    if type(label) is not str or not label.strip() or len(label) > 80:
        raise ValueError("A key needs a label of at most 80 characters, such as the tool it is for.")
    _primary()
    with transaction.atomic(using=ALIAS):
        membership = _require(Membership.objects.using(ALIAS).filter(tenant_id=tenant_id, user_id=user_id,
                                                                     enabled=True).first())
        _require(Project.objects.using(ALIAS).filter(pk=project_id, tenant_id=tenant_id, enabled=True).first())
        prefix = secrets.token_hex(6)
        secret = secrets.token_urlsafe(32)
        key = ApiKey.objects.using(ALIAS).create(membership=membership, project_id=project_id, kind=kind,
                                                 label=label.strip(), prefix=prefix, digest=_digest(secret))
    return key.pk, f"{TOKEN_PREFIX}{prefix}_{secret}"


def revoke_api_key(*, key_id):
    """Trusted step: switch a key off for good. Idempotent."""
    _primary()
    with transaction.atomic(using=ALIAS):
        ApiKey.objects.using(ALIAS).filter(pk=key_id, enabled=True).update(enabled=False, revoked_at=timezone.now())


def _parse(token):
    if type(token) is not str or not token.startswith(TOKEN_PREFIX) or len(token) > 200:
        raise AccessUnavailable()
    prefix, _, secret = token[len(TOKEN_PREFIX):].partition("_")
    if len(prefix) != 12 or not secret:
        raise AccessUnavailable()
    return prefix, secret


def authenticate(token):
    """The principal a key speaks for, or AccessUnavailable: an unknown, switched-off or malformed key, a disabled
    person, project or organization, or a person with no sales read grant there."""
    prefix, secret = _parse(token)
    _primary()
    key = ApiKey.objects.using(ALIAS).select_related("membership__user").filter(prefix=prefix).first()
    if key is None or not hmac.compare_digest(key.digest, _digest(secret)) or not key.enabled:
        raise AccessUnavailable()
    membership = key.membership
    grant = ProjectAccess.objects.using(ALIAS).filter(
        membership=membership, project_id=key.project_id, project__enabled=True, project__tenant__enabled=True,
        membership__enabled=True, membership__user__is_active=True, membership__user__deleted_at__isnull=True,
        sales_read=True).values(*FIELDS).first()
    if grant is None:
        raise AccessUnavailable()
    granted = frozenset(f for f in FIELDS if grant[f])
    ApiKey.objects.using(ALIAS).filter(pk=key.pk).update(last_used_at=timezone.now())
    return ApiPrincipal(key.pk, membership.user_id, membership.tenant_id, key.project_id, key.kind,
                        granted & CEILING[key.kind])


def require(principal, grant):
    """Refuse unless the key and the person both allow it (`sales_read`, `sales_change`, `sales_final`,
    `sales_private`). The engine's own commands check the person's grants again under lock."""
    if grant not in FIELDS:
        raise ValueError("Unknown grant.")
    if grant not in principal.grants:
        raise AccessUnavailable()


def log_call(principal, action, outcome):
    """One line per call: the key, the action ("deals.list", "deal.move") and how it ended."""
    if outcome not in ApiCall.Outcome.values or type(action) is not str or not action or len(action) > 80:
        raise ValueError("Invalid call record.")
    ApiCall.objects.using(ALIAS).create(key_id=principal.key_id, action=action, outcome=outcome)
