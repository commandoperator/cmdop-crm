"""Operational sender selection over the existing mail route authority.

One physical mailbox at a time. No intake alias owner, provider
enrollment, send activation, model write or HTTP route. A trusted host
must authenticate the actor and resolve the exact current route.
"""
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import router, transaction

from cmdop_crm.access.models import ProjectAccess
from .intents import _cancel_current_unclaimed
from .models import MailSettingsGrant, MailSenderChoice, MailSettingsReceipt, SendIntent, SendAttempt
from .registry import (
    ALIAS, MailUnavailable, _primary as registry_primary, _require, _route, _id,
    _key, _generation, _booleans, configure_sender,
)

MAX_CHOICES = 100


def _primary():
    registry_primary()
    if any(router.db_for_write(model) != ALIAS for model in (
        MailSettingsGrant, MailSenderChoice, MailSettingsReceipt, SendIntent, SendAttempt,
    )):
        raise MailUnavailable()


def _scope(tenant_id, mailbox_id, route_id, project_id):
    tenant, box, route = _route(tenant_id, mailbox_id, route_id)
    if route.project_id != _id(project_id):
        raise MailUnavailable()
    return tenant, box, route


def set_settings_grant(*, tenant_id, mailbox_id, route_id, project_id, access_id,
                       expected_generation, read, configure, routing_read):
    """Independent route-bound settings policy, serialized with all writers."""
    _primary()
    _booleans(read, configure, routing_read)
    _generation(expected_generation, zero=True)
    if (configure or routing_read) and not read:
        raise MailUnavailable()
    with transaction.atomic(using=ALIAS):
        tenant, _, route = _scope(tenant_id, mailbox_id, route_id, project_id)
        access = _require(ProjectAccess.objects.using(ALIAS).filter(
            pk=access_id, project=route.project, membership__tenant=tenant).first())
        grant = MailSettingsGrant.objects.using(ALIAS).filter(route=route, access=access).first()
        if grant is None:
            if expected_generation != 0:
                raise MailUnavailable()
            grant = MailSettingsGrant.objects.using(ALIAS).create(route=route, access=access)
        elif grant.generation != expected_generation:
            raise MailUnavailable()
        if (grant.read, grant.configure, grant.routing_read) != (read, configure, routing_read):
            grant.read, grant.configure, grant.routing_read = read, configure, routing_read
            grant.generation += 1
            grant.save(using=ALIAS, update_fields=("read", "configure", "routing_read", "generation"))
        return grant.generation


@dataclass(frozen=True, slots=True)
class SenderChoiceVersion:
    choice_id: UUID
    generation: int


def qualify_sender_choice(*, tenant_id, mailbox_id, route_id, project_id, binding_generation,
                          expected_generation, sender_ref, sender_address, enabled):
    """Trusted independently verified sender identity; no provider request.

    A changed address under an existing stable ref is not silently accepted.
    Requalification after a connection change requires the new exact
    binding generation. Revoking the selected identity disables the route.
    """
    _primary()
    _generation(binding_generation)
    _generation(expected_generation, zero=True)
    _booleans(enabled)
    _key(sender_ref)
    _key(sender_address, 254)
    try:
        validate_email(sender_address)
    except ValidationError:
        raise MailUnavailable() from None
    with transaction.atomic(using=ALIAS):
        tenant, box, route = _scope(tenant_id, mailbox_id, route_id, project_id)
        if box.binding_generation != binding_generation:
            raise MailUnavailable()
        if enabled and (not tenant.enabled or not box.enabled or not route.project.enabled or not route.enabled):
            raise MailUnavailable()
        row = MailSenderChoice.objects.using(ALIAS).filter(route=route, sender_ref=sender_ref).first()
        if row is None:
            if expected_generation != 0 or MailSenderChoice.objects.using(ALIAS).filter(route=route).count() >= MAX_CHOICES:
                raise MailUnavailable()
            row = MailSenderChoice.objects.using(ALIAS).create(
                route=route, sender_ref=sender_ref, sender_address=sender_address,
                binding_generation=binding_generation, enabled=enabled)
        else:
            if row.generation != expected_generation or row.sender_address != sender_address:
                raise MailUnavailable()
            if (row.enabled, row.binding_generation) != (enabled, binding_generation):
                row.enabled, row.binding_generation = enabled, binding_generation
                row.generation += 1
                row.save(using=ALIAS, update_fields=("enabled", "binding_generation", "generation"))
        if not enabled and route.enabled and (route.sender_ref, route.sender_address) == (sender_ref, sender_address):
            configure_sender(tenant_id=tenant.pk, mailbox_id=box.pk, route_id=route.pk,
                expected_generation=route.generation, enabled=False,
                sender_ref=sender_ref, sender_address=sender_address)
            _cancel_current_unclaimed(route, box.pk)
        return SenderChoiceVersion(row.pk, row.generation)


@dataclass(frozen=True, slots=True)
class SenderOption:
    ref: UUID
    address: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class SenderSettings:
    revision: int
    can_configure: bool
    routing_state: str
    selected: UUID | None
    choices: tuple[SenderOption, ...] = field(repr=False)
    review_required: bool = True
    automatic_sending: bool = False


@dataclass(frozen=True, slots=True)
class SettingsResult:
    state: str
    revision: int | None
    receipt_id: UUID | None
    previous: UUID | None = field(repr=False)
    selected: UUID | None = field(repr=False)
    saved_at: datetime | None = None


def _authorize(*, user_id, tenant_id, project_id, mailbox_id, route_id):
    tenant, box, route = _scope(tenant_id, mailbox_id, route_id, project_id)
    if not tenant.enabled or not route.project.enabled:
        raise MailUnavailable()
    user = _require(get_user_model()._base_manager.using(ALIAS).select_for_update().filter(
        pk=user_id, is_active=True, deleted_at__isnull=True).first())
    grant = _require(MailSettingsGrant.objects.using(ALIAS).select_for_update(of=("self",)).filter(
        route=route, access__project_id=project_id, access__membership__tenant=tenant,
        access__membership__enabled=True, access__membership__user_id=user.pk, read=True).first())
    return tenant, box, route, user, grant


def _choices(box, route):
    if not box.enabled or not route.enabled:
        return []
    rows = list(MailSenderChoice.objects.using(ALIAS).filter(
        route=route, enabled=True, binding_generation=box.binding_generation).order_by("pk")[:MAX_CHOICES+1])
    if len(rows) > MAX_CHOICES:
        raise MailUnavailable()
    return rows


def _selected(route, rows):
    matches = [row for row in rows if (row.sender_ref, row.sender_address) == (route.sender_ref, route.sender_address)]
    if len(matches) > 1:
        raise MailUnavailable()
    return matches[0] if matches else None


def read_sender_settings(**scope):
    """Read the exact local setting; native host still owns session checks."""
    _primary()
    with transaction.atomic(using=ALIAS):
        _, box, route, _, grant = _authorize(**scope)
        if not grant.routing_read:
            return SenderSettings(route.generation, grant.configure, "denied", None, ())
        rows = _choices(box, route)
        selected = _selected(route, rows)
        return SenderSettings(route.generation, grant.configure,
            "ready" if rows else "unavailable", selected.pk if selected else None,
            tuple(SenderOption(row.pk, row.sender_address) for row in rows))


def _result(row, grant):
    if row.selected_choice.route_id != row.route_id or (
            row.previous_choice is not None and row.previous_choice.route_id != row.route_id):
        raise MailUnavailable()
    return SettingsResult("saved", row.resulting_revision, row.pk,
        row.previous_choice_id if grant.routing_read else None,
        row.selected_choice_id if grant.routing_read else None, row.created_at)


def read_settings_receipt(*, change_id, **scope):
    """Own committed receipt only; absent readback is not proof of rollback."""
    _primary()
    _id(change_id)
    with transaction.atomic(using=ALIAS):
        _, _, route, user, grant = _authorize(**scope)
        row = MailSettingsReceipt.objects.using(ALIAS).filter(
            route=route, actor=user, change_id=change_id).select_related("previous_choice", "selected_choice").first()
        return _result(row, grant) if row else SettingsResult("unconfirmed", None, None, None, None)


def _change_sender_locked(tenant, box, route, chosen):
    """Shared owner transition. Caller holds the tenant/mailbox/route locks."""
    result = configure_sender(tenant_id=tenant.pk, mailbox_id=box.pk, route_id=route.pk,
        expected_generation=route.generation, enabled=True,
        sender_ref=chosen.sender_ref, sender_address=chosen.sender_address)
    _cancel_current_unclaimed(route, box.pk)
    return result


def _standalone_write_allowed(route):
    # Optional composition is the sole operator command owner for its bound
    # route. Other independently configured routes retain the standalone seam.
    if apps.is_installed("cmdop_crm.operational_settings"):
        binding = apps.get_model("crm_operational_settings", "SettingsBinding")
        if binding.objects.using(ALIAS).filter(route=route).exists():
            raise MailUnavailable()


def save_sender_settings(*, change_id, expected_settings_revision, changes, **scope):
    """Commit the same-mailbox selection and exact receipt with existing route lock.

    This slice accepts only sender_binding_ref; intake alias and cross-mailbox
    settings belong to their not-yet-admitted owners. Opaque IDs are selectors,
    not grants. No-op does not advance a revision or create a receipt.
    """
    _primary()
    _id(change_id)
    _generation(expected_settings_revision)
    if type(changes) is not dict or set(changes) != {"sender_binding_ref"}:
        raise MailUnavailable()
    chosen_id = _id(changes["sender_binding_ref"])
    with transaction.atomic(using=ALIAS, durable=True):
        tenant, box, route, user, grant = _authorize(**scope)
        if not grant.configure or not grant.routing_read:
            raise MailUnavailable()
        _standalone_write_allowed(route)
        prior = MailSettingsReceipt.objects.using(ALIAS).filter(
            route=route, actor=user, change_id=change_id).select_related("previous_choice", "selected_choice").first()
        if prior is not None:
            if (prior.expected_revision, prior.selected_choice_id) != (expected_settings_revision, chosen_id):
                raise MailUnavailable()
            return _result(prior, grant)
        if route.generation != expected_settings_revision:
            raise MailUnavailable()
        rows = _choices(box, route)
        chosen = next((row for row in rows if row.pk == chosen_id), None)
        if chosen is None:
            raise MailUnavailable()
        previous = _selected(route, rows)
        if previous is not None and previous.pk == chosen.pk:
            return SettingsResult("unchanged", route.generation, None, chosen.pk, chosen.pk)
        result = _change_sender_locked(tenant, box, route, chosen)
        row = MailSettingsReceipt.objects.using(ALIAS).create(
            route=route, actor=user, change_id=change_id,
            expected_revision=expected_settings_revision, resulting_revision=result.generation,
            previous_choice=previous, selected_choice=chosen)
        return _result(row, grant)
