"""Trusted primary-side mailbox and source authority; no provider or public API.

Only the future authenticated host/qualified adapter may provision or observe
these records. Opaque keys and digests are server-derived. This local registry
does not certify physical mailbox equivalence, recipient verification, provider
health, an external event's recency, or a human approval. No body is retained.
"""
from dataclasses import asdict, dataclass, field
from datetime import datetime
from hashlib import sha256
import json
import re
from typing import Literal
from uuid import UUID, uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import connections, router, transaction
from django.db.models import Exists, F, OuterRef, Q

from cmdop_crm.access.models import Membership, Project, ProjectAccess, Tenant
from .models import Mailbox, MailRoute, MailGrant, ReplySource, SendIntent, ThreadSummary

ALIAS = "default"
MODELS = (Tenant, Project, Membership, ProjectAccess, Mailbox, MailRoute, MailGrant, ReplySource)
SHA = re.compile(r"[0-9a-f]{64}")
PROVIDER = re.compile(r"[a-z][a-z0-9_-]{0,31}")
Purpose = Literal["prepare", "review", "send"]


class MailUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("Mail source unavailable.")


@dataclass(frozen=True, slots=True)
class Binding:
    mailbox_id: UUID
    incarnation: UUID
    generation: int
    enabled: bool


@dataclass(frozen=True, slots=True)
class RouteVersion:
    route_id: UUID
    generation: int


@dataclass(frozen=True, slots=True)
class SourceVersion:
    source_id: UUID
    generation: int


# Wire key, immutable authority attribute, and current primary ReplySource lookup.
# Preserve this projection: existing drafts and tickets already contain its digest.
_SOURCE_CONTEXT_FIELDS = (
    ("tenant", "tenant_id", "mailbox__tenant_id"),
    ("project", "project_id", "route__project_id"),
    ("route", "route_id", "route_id"),
    ("mailbox", "mailbox_id", "mailbox_id"),
    ("source", "source_id", "pk"),
    ("occurrence", "occurrence_ref", "occurrence_ref"),
    ("tenant_generation", "tenant_generation", "mailbox__tenant__policy_generation"),
    ("incarnation", "incarnation", "mailbox__incarnation"),
    ("binding_generation", "binding_generation", "mailbox__binding_generation"),
    ("route_generation", "route_generation", "route__generation"),
    ("source_generation", "source_generation", "generation"),
    ("sender_ref", "sender_ref", "route__sender_ref"),
    ("sender_address", "sender_address", "route__sender_address"),
    ("source_revision", "source_revision", "source_revision"),
    ("source_sha256", "source_sha256", "source_sha256"),
    ("provider_target_sha256", "provider_target_sha256", "provider_target_sha256"),
)


def _source_digest(values):
    facts = {key: value for (key, _, _), value in zip(_SOURCE_CONTEXT_FIELDS, values, strict=True)}
    for key in ("tenant", "project", "route", "mailbox", "source", "incarnation"):
        facts[key] = str(facts[key])
    if not facts["provider_target_sha256"]:
        del facts["provider_target_sha256"]
    return sha256(json.dumps(facts, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=True).encode("ascii")).hexdigest()


def registered_source_digest(sources):
    """Digest the current physical binding and original routing facts of an authorized source."""
    values = sources.filter(binding_generation=F("mailbox__binding_generation"),
                            route_generation=F("route__generation")).values_list(
        *(lookup for _, _, lookup in _SOURCE_CONTEXT_FIELDS)).first()
    if values is None:
        raise MailUnavailable()
    return _source_digest(values)


@dataclass(frozen=True, slots=True)
class ReplyAuthority:
    """Private current observation, not a permission token or approval."""
    actor_id: str = field(repr=False)
    tenant_id: UUID = field(repr=False)
    project_id: UUID = field(repr=False)
    route_id: UUID = field(repr=False)
    mailbox_id: UUID = field(repr=False)
    source_id: UUID = field(repr=False)
    purpose: Purpose
    tenant_generation: int
    grant_generation: int
    incarnation: UUID = field(repr=False)
    binding_generation: int
    route_generation: int
    source_generation: int
    sender_ref: str = field(repr=False)
    sender_address: str = field(repr=False)
    occurrence_ref: str = field(repr=False)
    source_revision: str = field(repr=False)
    source_sha256: str = field(repr=False)
    account_updated_at: datetime = field(repr=False)
    tokens_valid_after: datetime | None = field(repr=False)
    send_enabled: bool = False
    send_generation: int = 1
    provider_target_sha256: str = field(default="", repr=False)

    @property
    def source_context_sha256(self) -> str:
        """Current source and routing facts shared by different human actors."""
        return _source_digest(getattr(self, attr) for _, attr, _ in _SOURCE_CONTEXT_FIELDS)

    @property
    def context_sha256(self) -> str:
        """Bind this exact internal authority into a future L2 input digest."""
        def encode(value):
            if isinstance(value, UUID):
                return str(value)
            if isinstance(value, datetime):
                return value.isoformat()
            raise TypeError("Unsupported mail context value")
        facts = asdict(self)
        if not self.provider_target_sha256:
            facts.pop("provider_target_sha256")
        if self.purpose == "prepare":
            facts.pop("send_enabled")
            facts.pop("send_generation")
        return sha256(json.dumps(facts, sort_keys=True, separators=(",", ":"),
                                 default=encode, ensure_ascii=True).encode("ascii")).hexdigest()


def _primary():
    if (connections[ALIAS].vendor != "postgresql"
            or any(router.db_for_write(m) != ALIAS for m in (*MODELS, get_user_model()))):
        raise MailUnavailable()


def _require(value):
    if value is None:
        raise MailUnavailable()
    return value


def _key(value, limit=200):
    # First admitted adapter uses bounded opaque printable ASCII identities;
    # no URLs, raw headers, recipient inference or user-selected bindings.
    if (type(value) is not str or not 0 < len(value) <= limit
            or any(ord(ch) <= 32 or ord(ch) >= 127 for ch in value)):
        raise MailUnavailable()
    return value


def _id(value):
    if type(value) is not UUID:
        raise MailUnavailable()
    return value


def _generation(value, *, zero=False):
    if type(value) is not int or value < (0 if zero else 1):
        raise MailUnavailable()
    return value


def _booleans(*values):
    if any(type(v) is not bool for v in values):
        raise MailUnavailable()


def _tenant(tenant_id):
    # Not the name: the sender of confirmed replies takes this lock too, and its role reads no name.
    return _require(Tenant.objects.using(ALIAS).select_for_update().defer("display_name").filter(pk=_id(tenant_id)).first())


def _mailbox(tenant_id, mailbox_id):
    # Every registry writer locks tenant, mailbox, route, then subordinate
    # records in this order. Existing CRM access mutations share tenant lock.
    tenant = _tenant(tenant_id)
    box = _require(Mailbox.objects.using(ALIAS).select_for_update().filter(
        tenant=tenant, pk=_id(mailbox_id)).first())
    return tenant, box


def _route(tenant_id, mailbox_id, route_id):
    tenant, box = _mailbox(tenant_id, mailbox_id)
    route = _require(MailRoute.objects.using(ALIAS).select_for_update(of=("self",)).filter(
        pk=_id(route_id), mailbox=box, project__tenant=tenant).first())
    return tenant, box, route


def _binding(box):
    return Binding(box.pk, box.incarnation, box.binding_generation, box.enabled)


def register_mailbox(*, tenant_id, provider: str, physical_ref: str) -> Binding:
    """Internal provision after independently verified physical identity."""
    _primary()
    if type(provider) is not str or not PROVIDER.fullmatch(provider):
        raise MailUnavailable()
    _key(physical_ref)
    with transaction.atomic(using=ALIAS):
        tenant = _tenant(tenant_id)
        # One physical mailbox, one organization (the database refuses it too: crm_mail_one_organization).
        if Mailbox.objects.using(ALIAS).filter(provider=provider, physical_ref=physical_ref).exclude(
                tenant=tenant).exists():
            raise MailUnavailable()
        box, _ = Mailbox.objects.using(ALIAS).get_or_create(
            tenant=tenant, provider=provider, physical_ref=physical_ref)
        return _binding(box)


def configure_binding(*, tenant_id, mailbox_id, expected_generation: int,
                      enabled: bool, replace_connection: bool = False) -> Binding:
    """Explicit current host observation/configuration, not credential enrollment."""
    _primary()
    _booleans(enabled, replace_connection)
    _generation(expected_generation)
    with transaction.atomic(using=ALIAS):
        _, box = _mailbox(tenant_id, mailbox_id)
        if box.binding_generation != expected_generation:
            raise MailUnavailable()
        if box.enabled != enabled or replace_connection:
            box.enabled = enabled
            if replace_connection:
                box.incarnation = uuid4()
            box.binding_generation += 1
            box.save(using=ALIAS, update_fields=("enabled", "incarnation", "binding_generation"))
        if not box.enabled or replace_connection:
            # Stored mail text leaves with the binding that let us read it.
            ThreadSummary.objects.using(ALIAS).filter(mailbox=box).delete()
        return _binding(box)


def register_route(*, tenant_id, mailbox_id, project_id) -> RouteVersion:
    _primary()
    with transaction.atomic(using=ALIAS):
        tenant, box = _mailbox(tenant_id, mailbox_id)
        project = _require(Project.objects.using(ALIAS).filter(pk=_id(project_id), tenant=tenant).first())
        route, _ = MailRoute.objects.using(ALIAS).get_or_create(mailbox=box, project=project)
        return RouteVersion(route.pk, route.generation)


def configure_sender(*, tenant_id, mailbox_id, route_id, expected_generation: int,
                     enabled: bool, sender_ref: str, sender_address: str) -> RouteVersion:
    """Only a trusted host may supply a provider-verified selected sender."""
    _primary()
    _generation(expected_generation)
    _booleans(enabled)
    if not enabled and sender_ref == "" and sender_address == "":
        pass  # Revocation does not require a still-eligible sender.
    else:
        _key(sender_ref)
        _key(sender_address, 254)
        try:
            validate_email(sender_address)
        except ValidationError:
            raise MailUnavailable() from None
    with transaction.atomic(using=ALIAS):
        _, _, route = _route(tenant_id, mailbox_id, route_id)
        if route.generation != expected_generation:
            raise MailUnavailable()
        if (route.enabled, route.sender_ref, route.sender_address) != (enabled, sender_ref, sender_address):
            route.enabled = enabled
            route.sender_ref = sender_ref
            route.sender_address = sender_address
            route.generation += 1
            route.save(using=ALIAS, update_fields=("enabled", "sender_ref", "sender_address", "generation"))
        if not route.enabled:
            ThreadSummary.objects.using(ALIAS).filter(source__route=route).delete()
        return RouteVersion(route.pk, route.generation)


def set_mail_grant(*, tenant_id, mailbox_id, route_id, access_id,
                   expected_generation: int, read: bool, prepare: bool, review: bool,
                   send: bool = False, receipt_read: bool = False) -> int:
    """Mail authority is independent of KB, staff and generic group grants."""
    _primary()
    _booleans(read, prepare, review, send, receipt_read)
    _generation(expected_generation, zero=True)
    if ((prepare or review or send) and not read) or (send and not review):
        raise MailUnavailable()
    with transaction.atomic(using=ALIAS):
        tenant, _, route = _route(tenant_id, mailbox_id, route_id)
        access = _require(ProjectAccess.objects.using(ALIAS).filter(
            pk=access_id, project_id=route.project_id, membership__tenant=tenant).first())
        grant = MailGrant.objects.using(ALIAS).filter(route=route, access=access).first()
        if grant is None:
            if expected_generation != 0:
                raise MailUnavailable()
            grant = MailGrant.objects.using(ALIAS).create(route=route, access=access)
        elif grant.generation != expected_generation:
            raise MailUnavailable()
        if (grant.read, grant.prepare, grant.review, grant.send, grant.receipt_read) != (
                read, prepare, review, send, receipt_read):
            grant.read, grant.prepare, grant.review, grant.send, grant.receipt_read = (
                read, prepare, review, send, receipt_read)
            grant.generation += 1
            grant.save(using=ALIAS, update_fields=("read", "prepare", "review", "send",
                                                  "receipt_read", "generation"))
        return grant.generation


def observe_source(*, tenant_id, mailbox_id, route_id, binding_generation: int,
                   route_generation: int, expected_generation: int,
                   occurrence_ref: str, source_revision: str, source_sha256: str,
                   complete: bool, eligible: bool, provider_target_sha256: str = "") -> SourceVersion:
    """CAS the authorized source projection; never treat a digest as identity.

    The future adapter must independently verify the full source coverage,
    physical obligation equivalence, current recipient/opt-out policy, and
    actual recency. A late read with an old expected generation cannot
    overwrite the latest accepted observation. Incomplete results disable
    preparation; there is no stored body or synthetic successful fallback.
    """
    _primary()
    _generation(binding_generation)
    _generation(route_generation)
    _generation(expected_generation, zero=True)
    _key(occurrence_ref)
    _key(source_revision)
    _booleans(complete, eligible)
    if (type(source_sha256) is not str or not SHA.fullmatch(source_sha256)
            or eligible and not complete):
        raise MailUnavailable()
    if (type(provider_target_sha256) is not str
            or (provider_target_sha256 and not SHA.fullmatch(provider_target_sha256))):
        raise MailUnavailable()
    with transaction.atomic(using=ALIAS):
        tenant, box, route = _route(tenant_id, mailbox_id, route_id)
        if complete and (box.provider == "nylas") != bool(provider_target_sha256):
            raise MailUnavailable()
        if (not tenant.enabled or not box.enabled or not route.enabled
                or not Project.objects.using(ALIAS).filter(pk=route.project_id, tenant=tenant, enabled=True).exists()
                or box.binding_generation != binding_generation or route.generation != route_generation):
            raise MailUnavailable()
        row = ReplySource.objects.using(ALIAS).select_for_update().filter(
            mailbox=box, occurrence_ref=occurrence_ref).first()
        values = dict(source_revision=source_revision, source_sha256=source_sha256,
                      provider_target_sha256=provider_target_sha256,
                      complete=complete, eligible=eligible, binding_generation=binding_generation,
                      route_generation=route_generation)
        if row is None:
            # An incomplete first read is not a verified source occurrence.
            if expected_generation != 0 or not complete:
                raise MailUnavailable()
            row = ReplySource.objects.using(ALIAS).create(
                mailbox=box, route=route, occurrence_ref=occurrence_ref, **values)
        else:
            if row.route_id != route.pk or row.generation != expected_generation:
                raise MailUnavailable()
            if not complete:
                # Keep the last complete revision/digest and its provenance.
                # The incomplete observation holds current preparation.
                values = {"complete": False, "eligible": False}
            if any(getattr(row, name) != value for name, value in values.items()):
                for name, value in values.items():
                    setattr(row, name, value)
                row.generation += 1
                row.save(using=ALIAS, update_fields=(*values, "generation"))
        return SourceVersion(row.pk, row.generation)


# The account columns mail authority reads. Loading only these keeps the password hash and every other
# sign-in field out of the mail roles' reach (the send role may SELECT exactly these).
ACCOUNT_FIELDS = ("id", "is_active", "deleted_at", "updated_at", "tokens_valid_after")


def _mail_actor(user_id):
    return _require(get_user_model()._base_manager.using(ALIAS).select_for_update().filter(
        pk=user_id, is_active=True, deleted_at__isnull=True).only(*ACCOUNT_FIELDS).first())


def _mail_read_grants(tenant_id, user_id):
    return MailGrant.objects.using(ALIAS).filter(
        read=True, access__project_id=F("route__project_id"), access__project__enabled=True,
        access__project__tenant_id=tenant_id, access__membership__tenant_id=tenant_id,
        access__membership__enabled=True, access__membership__user_id=user_id)


@dataclass(frozen=True, slots=True, repr=False)
class ThreadReadScope:
    actor_id: str
    tenant_id: UUID
    project_id: UUID
    source_id: UUID
    route_id: UUID
    mailbox_id: UUID
    provider: str
    physical_ref: str
    incarnation: UUID
    binding_generation: int
    sender_address: str
    occurrence_ref: str
    source_revision: str
    source_sha256: str
    provider_target_sha256: str
    source_generation: int
    route_generation: int
    observation: str
    # Access writes can revoke and then restore the same visible permissions.
    authority_version: tuple[int, int, int, datetime, datetime | None]


def tenant_mail_read_grants(*, user_id, tenant_id):
    """Actor and enabled mail routes in one tenant, locked against current policy writers."""
    _primary()
    if not connections[ALIAS].in_atomic_block:
        raise MailUnavailable()
    tenant = _tenant(tenant_id)
    if not tenant.enabled:
        raise MailUnavailable()
    actor = _mail_actor(user_id)
    grants = _mail_read_grants(tenant.pk, actor.pk).filter(
        route__enabled=True, route__mailbox__tenant_id=tenant.pk, route__mailbox__enabled=True,
    )
    return tenant, actor, grants


def project_mail_read_grants(*, user_id, tenant_id, project_id):
    _id(project_id)
    tenant, actor, grants = tenant_mail_read_grants(user_id=user_id, tenant_id=tenant_id)
    return tenant, actor, grants.filter(access__project_id=project_id)


def _project_sources(tenant, project_id, grants):
    return ReplySource.objects.using(ALIAS).filter(
        mailbox__tenant_id=tenant.pk, mailbox__enabled=True,
        route__mailbox_id=F("mailbox_id"), route__enabled=True, route__project_id=project_id,
        route_id__in=grants.values("route_id"))


def _selected_source(user_id, tenant_id, project_id, source_id):
    _id(source_id)
    tenant, actor, grants = project_mail_read_grants(user_id=user_id, tenant_id=tenant_id, project_id=project_id)
    return tenant, actor, grants, _project_sources(tenant, project_id, grants).filter(pk=source_id)


_OBSERVATION_FIELDS = ("complete", "binding_generation", "mailbox__binding_generation",
                       "route_generation", "route__generation")


def _observation(row):
    if (row["binding_generation"] != row["mailbox__binding_generation"]
            or row["route_generation"] != row["route__generation"]):
        return "stale"
    return "complete" if row["complete"] else "incomplete"


def project_source_observations(*, tenant, project_id, grants, after, limit):
    """Project only the observation fields of authorized routes under the caller's tenant lock."""
    if not connections[ALIAS].in_atomic_block:
        raise MailUnavailable()
    rows = _project_sources(tenant, project_id, grants)
    if after is not None:
        rows = rows.filter(pk__gt=after)
    page = rows.order_by("pk").values("pk", *_OBSERVATION_FIELDS)[:limit]
    return [{"sourceId": str(row["pk"]), "observation": _observation(row)} for row in page]



def project_reply_obligations(*, tenant, project_id, grants, limit):
    """Sources of this project still owed a reply, under the caller's tenant lock.

    Owed: a current, complete source admitted for reply with no `sent` intent. A queued, claimed, pending or
    held intent still owes (its effect is not confirmed); a canceled one never cleared anything. A source that is
    stale, incomplete or not admitted cannot be decided here, so it is reported as `undecided`, never dropped.
    """
    if not connections[ALIAS].in_atomic_block:
        raise MailUnavailable()
    # A polled production conversation is decided from its stored summary (workspace.list_thread_obligations),
    # never as an undecided reply source here.
    rows = _project_sources(tenant, project_id, grants).exclude(
        # Nor is the reply source of one of its messages: the conversation itself already stands in the queue.
        Exists(ThreadSummary.objects.using(ALIAS).filter(mailbox_id=OuterRef("mailbox_id"))))
    current = Q(complete=True, eligible=True, binding_generation=F("mailbox__binding_generation"),
                route_generation=F("route__generation"))
    owed = rows.filter(current).exclude(Exists(SendIntent.objects.using(ALIAS).filter(
        source_id=OuterRef("pk"), state=SendIntent.State.SENT)))
    page = list(owed.order_by("pk").values_list("pk", "generation", "binding_generation", "route_generation")
                [:limit + 1])
    return page[:limit], len(page) > limit, rows.exclude(current).exists()


def read_selected_conversation(*, user_id, tenant_id: UUID, project_id: UUID, source_id: UUID):
    """Only select the local observation fields for the metadata view."""
    with transaction.atomic(using=ALIAS):
        _, _, _, rows = _selected_source(user_id, tenant_id, project_id, source_id)
        row = _require(rows.values(*_OBSERVATION_FIELDS).first())
        return {"sourceId": str(source_id), "observation": _observation(row)}


def selected_thread_scope(*, user_id, tenant_id: UUID, project_id: UUID, source_id: UUID):
    """Server-private binding and epochs for one selected correspondence read."""
    with transaction.atomic(using=ALIAS):
        tenant, actor, grants, rows = _selected_source(user_id, tenant_id, project_id, source_id)
        row = _require(rows.values(
            *_OBSERVATION_FIELDS, "route_id", "mailbox_id", "mailbox__provider", "mailbox__physical_ref",
            "mailbox__incarnation", "route__sender_address", "occurrence_ref", "source_revision",
            "source_sha256", "provider_target_sha256", "generation").first())
        grant_id, grant_generation = _require(grants.filter(route_id=row["route_id"])
                                              .values_list("pk", "generation").first())
        return ThreadReadScope(
            actor_id=str(actor.pk), tenant_id=tenant.pk, project_id=project_id, source_id=source_id,
            route_id=row["route_id"], mailbox_id=row["mailbox_id"], provider=row["mailbox__provider"],
            physical_ref=row["mailbox__physical_ref"], incarnation=row["mailbox__incarnation"],
            binding_generation=row["mailbox__binding_generation"], sender_address=row["route__sender_address"],
            occurrence_ref=row["occurrence_ref"], source_revision=row["source_revision"],
            source_sha256=row["source_sha256"], provider_target_sha256=row["provider_target_sha256"],
            source_generation=row["generation"], route_generation=row["route__generation"],
            observation=_observation(row), authority_version=(tenant.policy_generation, grant_id,
                grant_generation, actor.updated_at, actor.tokens_valid_after))


def resolve_authority(*, user_id, source_id: UUID, purpose: Purpose) -> ReplyAuthority:
    """Current primary observation for one exact source and operation.

    The caller must be the authenticated host. IDs are only selectors.
    Lock and re-read under the same owning tenant/route used by writers.
    Later Review/dispatch services must join their transition to this
    lock and recheck all current source/evidence/policy, not cache this DTO.
    """
    _primary()
    if type(purpose) is not str or purpose not in ("prepare", "review", "send") or user_id is None:
        raise MailUnavailable()
    with transaction.atomic(using=ALIAS):
        # First query selects the lock domain; all identity is checked again.
        hint = _require(ReplySource.objects.using(ALIAS).filter(pk=_id(source_id)).values_list(
            "mailbox__tenant_id", "mailbox_id", "route_id").first())
        tenant, box, route = _route(*hint)
        row = _require(ReplySource.objects.using(ALIAS).select_for_update().filter(
            pk=source_id, mailbox=box, route=route).first())
        if (not tenant.enabled or not box.enabled or not route.enabled
                or not row.complete or not row.eligible
                or ((box.provider == "nylas") != bool(row.provider_target_sha256))
                or (row.provider_target_sha256 and not SHA.fullmatch(row.provider_target_sha256))
                or (purpose == "send" and not route.send_enabled)
                or (row.binding_generation, row.route_generation) != (box.binding_generation, route.generation)):
            raise MailUnavailable()
        user = _mail_actor(user_id)
        grant = _require(_mail_read_grants(tenant.pk, user.pk)
            .select_for_update(of=("self",)).filter(route=route, **{purpose: True}).first())
        return ReplyAuthority(str(user.pk), tenant.pk, route.project_id, route.pk, box.pk,
            row.pk, purpose, tenant.policy_generation, grant.generation, box.incarnation,
            box.binding_generation, route.generation, row.generation, route.sender_ref,
            route.sender_address, row.occurrence_ref, row.source_revision, row.source_sha256,
            user.updated_at, user.tokens_valid_after, route.send_enabled, route.send_generation,
            row.provider_target_sha256)

def configure_send(*, tenant_id, mailbox_id, route_id, expected_generation: int,
                   enabled: bool) -> int:
    """Trusted operator configuration; default disabled, separate Stop epoch.

    A future qualified provider/host must authorize enabling. A Stop never
    changes historical source identities or the selected sender. Existing
    queued intents are canceled under the same route lock by the intent
    owner, not here.
    """
    _primary()
    _generation(expected_generation)
    _booleans(enabled)
    with transaction.atomic(using=ALIAS):
        tenant, box, route = _route(tenant_id, mailbox_id, route_id)
        if route.send_generation != expected_generation:
            raise MailUnavailable()
        if enabled and (not tenant.enabled or not box.enabled or not route.enabled
                        or not Project.objects.using(ALIAS).filter(
                            pk=route.project_id, tenant=tenant, enabled=True).exists()):
            raise MailUnavailable()
        if route.send_enabled != enabled:
            route.send_enabled = enabled
            route.send_generation += 1
            route.save(using=ALIAS, update_fields=("send_enabled", "send_generation"))
        return route.send_generation
