"""Sales commands: lead intake, lead status, convert, stage move and undo, next follow-up.

Every command by an operator:
- locks the tenant and the actor, then re-checks its sales grant (final stages need `sales_final`);
- is idempotent by (project, actor, command UUID): the same input returns the same result, other input
  under the same key raises CommandConflict;
- compares the record's version after access is established, so a stale or foreign caller learns nothing;
- leaves one receipt and audit row (`SalesCommand`, or `StageChange` for stage moves).
Lead intake is a trusted producer path (no actor), idempotent by the per-project intake key.
"""
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from json import dumps
from uuid import UUID, uuid5

from django.db import connections, router, transaction
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone
from psycopg.types.json import Jsonb

from cmdop_crm.conf import setting
from cmdop_crm.access.models import Project
from cmdop_crm.access.sales import lock_sales_actor, sales_grants
from cmdop_crm.access.services import ALIAS, AccessUnavailable, _primary, _require, _tenant
from cmdop_crm.crm.apps.contacts.channels import add_channel, normalize as normalize_channel
from cmdop_crm.crm.apps.contacts.models import ContactChannel, ContactProject, ContactRestriction
from cmdop_crm.crm.apps.contacts.presence import set_presence
from cmdop_crm.crm.apps.contacts.services import CommandConflict, VersionConflict, create_record

from . import followups, history, schema
from .models import CHOICE_FIELDS
from .models import (Brand, Deal, DealParticipant, FieldChange, Lead, LeadSource, Pipeline, SalesCommand, Stage,
                     StageChange)

APPLIED, REPLAY, EXCLUDED = "applied", "replay", "excluded"
# Core lead statuses. "converted" is set only by convert_lead.
LEAD_STATUSES = ("new", "contacted", "qualified", "not_now", "spam", "converted")
SETTABLE_STATUSES = LEAD_STATUSES[:-1]
CONTACT_CHANNELS = ("", "email", "phone", "telegram", "whatsapp")
DETAIL_KEY = re.compile(r"[a-z][a-zA-Z0-9]{0,31}")


class DealInUse(Exception):
    """Somebody worked on the deal, so its conversion is not undone."""


class FinalStageUnconfirmed(Exception):
    """A final stage was requested without the operator's explicit confirmation."""


@dataclass(frozen=True, slots=True)
class LeadState:
    id: UUID
    status: str
    version: int
    deal_id: UUID | None


@dataclass(frozen=True, slots=True)
class DealState:
    id: UUID
    name: str
    pipeline: str
    stage: str
    outcome: str
    version: int
    next_follow_up_on: date | None


def _models_on_primary():
    _primary()
    if any(router.db_for_write(m) != ALIAS for m in (Pipeline, Stage, Deal, Lead, DealParticipant, SalesCommand,
                                                      StageChange, ContactProject, FieldChange)):
        raise AccessUnavailable()


def _digest(payload):
    return sha256(dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _text(value, *, required=False, limit=10_000):
    if not isinstance(value, str) or "\x00" in value or len(value) > limit:
        raise ValueError("Invalid text.")
    value = value.strip()
    if required and not value:
        raise ValueError("A non-blank value is required.")
    return value


def _command(command_id, expected_version=None):
    if not isinstance(command_id, UUID):
        raise ValueError("A command UUID is required.")
    if expected_version is not None and (type(expected_version) is not int or expected_version < 1):
        raise ValueError("An expected version is required.")


def _lead_state(lead):
    return LeadState(lead.pk, lead.status, lead.version, lead.deal_id)


def _deal_state(deal):
    return DealState(deal.pk, deal.name, deal.pipeline.key, deal.stage.key, deal.stage.outcome, deal.version,
                     deal.next_follow_up_on)


def _receipt(model, key, digest):
    row = model.objects.using(ALIAS).filter(**key).first()
    if row is not None and row.payload_digest != digest:
        raise CommandConflict("Command already used with different input.")
    return row


# Configuration (trusted provisioning by the consumer) -------------------------------------------------

def configure_pipelines(*, tenant_id, project_id, pipelines):
    """Create a project's missing pipelines and stages from consumer configuration. Never deletes, never edits.

    Once made, a pipeline or stage is the business's own: people rename, reorder and tune it in the schema editor
    (schema.py) and a re-seed keeps all of it; a stage new to the seed is added at the end.
    """
    for spec in pipelines:
        followups.validate_bands(spec.get("follow_up_bands", []))
        for stage in spec["stages"]:
            followups.validate_rule(stage.get("follow_up_days", []), stage.get("follow_up_every"))
            followups.validate_dates(stage.get("follow_up_dates", []))
    _models_on_primary()
    with transaction.atomic(using=ALIAS):
        tenant = _require(_tenant(tenant_id))
        project = _require(Project.objects.using(ALIAS).filter(pk=project_id, tenant=tenant).first())
        for p_pos, spec in enumerate(pipelines):
            pipeline, _ = Pipeline.objects.using(ALIAS).get_or_create(
                project=project, key=spec["key"], defaults=dict(
                    tenant=tenant, name=spec["name"], position=p_pos, enabled=True,
                    follow_up_bands=spec.get("follow_up_bands", [])))
            if not any(s.get("outcome", "open") == "open" for s in spec["stages"]):
                raise ValueError("A pipeline needs at least one open stage.")
            existing = set(pipeline.stages.using(ALIAS).values_list("key", flat=True))
            last = pipeline.stages.using(ALIAS).order_by("-position").values_list("position", flat=True).first()
            fresh = not existing
            for s_pos, stage in enumerate(spec["stages"]):
                if stage["key"] in existing:
                    continue
                last = s_pos if fresh else (last or 0) + 1
                Stage.objects.using(ALIAS).create(
                    pipeline=pipeline, key=stage["key"], name=stage["name"], position=last,
                    outcome=stage.get("outcome", "open"), weight=stage.get("weight", 0),
                    owner_only=stage.get("owner_only", False), contact_type=stage.get("contact_type", ""),
                    follow_up_days=stage.get("follow_up_days", []), follow_up_every=stage.get("follow_up_every"),
                    follow_up_dates=stage.get("follow_up_dates", []), after_sent=stage.get("after_sent", ""), after_reply=stage.get("after_reply", ""))
        return Pipeline.objects.using(ALIAS).filter(project=project).count()


def configure_lead_sources(*, tenant_id, project_id, brands, sources):
    """Create or update a project's brands and lead sources from consumer configuration. Never deletes.

    A brand's sending address is kept when the configuration leaves it out: the deployment sets it, not the seed.
    """
    _models_on_primary()
    with transaction.atomic(using=ALIAS):
        tenant = _require(_tenant(tenant_id))
        project = _require(Project.objects.using(ALIAS).filter(pk=project_id, tenant=tenant).first())
        by_key = {}
        for spec in brands:
            defaults = dict(name=spec["name"])
            if "sending_address" in spec:
                defaults["sending_address"] = spec["sending_address"]
            by_key[spec["key"]], _ = Brand.objects.using(ALIAS).update_or_create(
                project=project, key=spec["key"], defaults=defaults)
        for position, spec in enumerate(sources):
            brand_key = spec.get("brand")
            brand = None
            if brand_key:
                brand = by_key.get(brand_key) or Brand.objects.using(ALIAS).filter(project=project, key=brand_key).first()
                if brand is None:
                    raise ValueError("A lead source names a brand this project does not have.")
            # The owner's own settings (wording, bcc, autopilot, on or off) change only when the configuration names
            # them; a re-seed never wipes a standard they loaded or turns the autopilot off.
            owned = {f: spec[f] for f in ("bcc", "reply_standard", "autopilot", "enabled", "excluded_markets",
                                          "pipeline_key") if f in spec}
            LeadSource.objects.using(ALIAS).update_or_create(
                project=project, key=spec["key"],
                defaults=dict(name=spec["name"], position=position, brand=brand, sender=spec.get("sender", "brand"),
                              replies=spec.get("replies", "draft"), **owned),
                create_defaults=dict(name=spec["name"], position=position, brand=brand,
                                     sender=spec.get("sender", "brand"), replies=spec.get("replies", "draft"),
                                     **({"enabled": True} | owned)))
        return LeadSource.objects.using(ALIAS).filter(project=project).count()


# Lead intake (trusted producer, no actor) -----------------------------------------------------------

def _channel_lookup(kind, value):
    try:
        return normalize_channel(kind, value)[1] if value else None
    except ValueError:
        return None


def _admission(project_id, source, email, phone):
    """What the lead is now: the database's own rule (`crm_lead_admission`). Returns (admission, reason, binding)."""
    with connections[ALIAS].cursor() as cursor:
        cursor.execute("SELECT admission, reason, binding FROM crm_lead_admission(%s, %s, %s, %s)", [
            project_id, source is not None, _channel_lookup(ContactChannel.Kind.EMAIL, email),
            _channel_lookup(ContactChannel.Kind.PHONE, phone)])
        admission, reason, binding = cursor.fetchone()
    return admission, reason, None if binding is None else ContactProject.objects.using(ALIAS).get(pk=binding)


def _channel(value):
    if value not in CONTACT_CHANNELS:
        raise ValueError("Unknown contact channel.")
    return value


REPLY_LIMIT = 8000


def _details(value):
    """At most 20 named texts of a form; blank ones are left out."""
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > 20 or any(
            not isinstance(k, str) or not DETAIL_KEY.fullmatch(k) for k in value):
        raise ValueError("Invalid details.")
    return {k: text for k, v in sorted(value.items()) if (text := _text(v, limit=2000))}


def record_intake(*, tenant_id, project_id, intake_key, received_at, name="", source="", email="", phone="",
                  company="", form="", message="", ad_consent=None, market="", contact_channel="", contact_handle="",
                  details=None, announce=True):
    """Store one submission as a lead. The same intake key twice is one lead; other input under it conflicts.

    Raw email, phone and company stay on the lead as evidence; nothing here edits a contact. `source` is the lead
    source's key; a lead from one of that source's excluded markets is not stored at all (EXCLUDED). A stored lead
    carries the admission decision; nothing is created from it here. The rule itself is `crm_store_lead` in the database. `announce=False` is for old records
    moved in from another system: they are stored without a `new_lead` event.
    """
    intake_key = _text(intake_key, required=True, limit=200)
    if not isinstance(received_at, datetime) or timezone.is_naive(received_at) or ad_consent not in (True, False, None):
        raise ValueError("Invalid intake.")
    market = _text(market, limit=64).casefold()
    values = dict(received_at=received_at, status="new", name=_text(name, limit=255), source=_text(source, limit=64),
                  intake_email=_text(email, limit=320), intake_phone=_text(phone, limit=64),
                  intake_company=_text(company, limit=255), form=_text(form, limit=160), message=_text(message),
                  ad_consent=ad_consent, contact_channel=_channel(contact_channel),
                  contact_handle=_text(contact_handle, limit=200), details=_details(details))
    _models_on_primary()
    # The lead intake process has a role that may only call its own door to the same rule (migration 0023).
    door = "crm_intake_store" if setting("CRM_INTAKE_DOOR", False) else "crm_store_lead"
    given = [tenant_id, project_id, intake_key, market, announce, received_at, values["name"], values["source"],
             values["intake_email"], _channel_lookup(ContactChannel.Kind.EMAIL, values["intake_email"]),
             values["intake_phone"], _channel_lookup(ContactChannel.Kind.PHONE, values["intake_phone"]), values["intake_company"],
             values["form"], values["message"], ad_consent, values["contact_channel"], values["contact_handle"], Jsonb(values["details"])]
    with transaction.atomic(using=ALIAS), connections[ALIAS].cursor() as cursor:
        cursor.execute(f"SELECT lead, outcome FROM {door}({', '.join(['%s'] * len(given))})", given)
        lead_id, outcome = cursor.fetchone()
    if outcome == "unavailable":
        raise AccessUnavailable()
    if outcome == "conflict":
        raise CommandConflict("Intake key already used with different input.")
    return lead_id, outcome


def request_erasure(*, tenant_id, project_id, intake_key):
    """The lead intake's own door (migration 0024): remember that the site asks to erase this lead's person. True the first time."""
    intake_key = _text(intake_key, required=True, limit=200)
    with transaction.atomic(using=ALIAS), connections[ALIAS].cursor() as cursor:
        cursor.execute("SELECT crm_intake_erase(%s, %s, %s)", [tenant_id, project_id, intake_key])
        outcome = cursor.fetchone()[0]
    if outcome == "unavailable":
        raise AccessUnavailable()
    return outcome == "asked"


def prepare_reply(*, project_id, lead_id, subject, text, author):
    """Keep an answer somebody prepared beside a lead that is still new. True when it changed.

    A display aid for the person who answers: no version step and no history. After a mark the text stays as it was.
    """
    subject, text = _text(subject, limit=200), _text(text, required=True, limit=REPLY_LIMIT)
    author = _text(author, required=True, limit=120)
    if any(ord(c) < 32 for c in subject + author):
        raise ValueError("The subject and the author are one line each.")
    values = dict(reply_subject=subject, reply_text=text, reply_author=author)
    return bool(Lead.objects.using(ALIAS).filter(pk=lead_id, project_id=project_id, status="new",
                                                  erased_at__isnull=True).exclude(
        **values).update(reply_prepared_at=timezone.now(), **values))


# Operator commands ----------------------------------------------------------------------------------

def _locked_lead(scope, lead_id):
    return _require(Lead.objects.using(ALIAS).select_for_update().filter(
        erased_at__isnull=True, pk=lead_id, project_id=scope["project_id"], tenant_id=scope["tenant_id"]).first())


def _locked_deal(scope, deal_id):
    return _require(Deal.objects.using(ALIAS).select_for_update(of=("self",)).select_related("pipeline", "stage").filter(
        pk=deal_id, project_id=scope["project_id"], tenant_id=scope["tenant_id"]).first())


def set_lead_status(*, actor_id, tenant_id, project_id, lead_id, status, expected_version, command_id):
    """Not now, Spam, Contacted, Qualified: a status change at the lead's version, with undo by another change."""
    if status not in SETTABLE_STATUSES:
        raise ValueError("Unsupported lead status.")
    _command(command_id, expected_version)
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    digest = _digest(dict(lead=lead_id, status=status, expected=expected_version))
    key = dict(project_id=project_id, actor_id=actor_id, kind=SalesCommand.Kind.LEAD_STATUS, command_id=command_id)
    _models_on_primary()
    with transaction.atomic(using=ALIAS):
        lock_sales_actor(**scope)
        if _receipt(SalesCommand, key, digest) is not None:
            return _lead_state(_locked_lead(scope, lead_id))
        lead = _locked_lead(scope, lead_id)
        if lead.version != expected_version or lead.status == "converted":
            raise VersionConflict("Lead changed; reload before editing.")
        from_version, before = lead.version, history.snapshot(lead)
        lead.status, lead.version = status, lead.version + 1
        lead.save(using=ALIAS, update_fields=("status", "version"))
        history.log(actor_id=actor_id, project_id=project_id, record=lead, before=before)
        SalesCommand.objects.using(ALIAS).create(**key, payload_digest=digest, lead=lead,
                                                 from_version=from_version, to_version=lead.version)
        return _lead_state(lead)


RELEASES = ("source", "contact", "not_a_lead")


def release_held_lead(*, actor_id, tenant_id, project_id, lead_id, expected_version, command_id, decision,
                      source_key="", contact_id=None):
    """Decide on a lead the engine held, as one versioned command.

    `source`: an unknown source is named (an enabled source of this project); the lead is then admitted again, so a
    lead that also has no contact details, or matches several people, stays held for that reason. `contact`: a
    possible duplicate or several matches is resolved to one contact, or to none (`contact_id=None`: a new person);
    the contact must share the lead's email or phone in this project, so a release never binds by name or by hand.
    `not_a_lead`: spam, on any held lead. A released lead is `ready`; it converts as usual. Needs `sales_change`.
    """
    if decision not in RELEASES:
        raise ValueError("Unsupported release.")
    _command(command_id, expected_version)
    source_key = _text(source_key, limit=64)
    if (decision == "source") != bool(source_key) or (decision != "contact" and contact_id is not None):
        raise ValueError("Invalid release.")
    if contact_id is not None and not isinstance(contact_id, UUID):
        raise ValueError("Invalid contact.")
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    digest = _digest(dict(lead=lead_id, decision=decision, source=source_key, contact=contact_id,
                          expected=expected_version))
    key = dict(project_id=project_id, actor_id=actor_id, kind=SalesCommand.Kind.RELEASE, command_id=command_id)
    _models_on_primary()
    with transaction.atomic(using=ALIAS):
        lock_sales_actor(**scope)
        if _receipt(SalesCommand, key, digest) is not None:
            return _lead_state(_locked_lead(scope, lead_id))
        lead = _locked_lead(scope, lead_id)
        if lead.version != expected_version or lead.admission != "held" or lead.status in ("converted", "spam"):
            raise VersionConflict("Lead changed; reload before deciding.")
        from_version, before = lead.version, history.snapshot(lead)
        fields = ["admission", "admission_reason", "version"]
        if decision == "not_a_lead":
            lead.status, lead.admission, lead.admission_reason = "spam", "ready", ""
            fields.append("status")
        elif decision == "source":
            if lead.admission_reason != "unknown_source":
                raise VersionConflict("This lead is not held for its source.")
            source = LeadSource.objects.using(ALIAS).filter(project_id=project_id, key=source_key, enabled=True).first()
            if source is None:
                raise ValueError("Unknown or disabled source.")
            lead.lead_source = source
            lead.admission, lead.admission_reason, lead.match_binding = _admission(
                project_id, source, lead.intake_email, lead.intake_phone)
            fields += ["lead_source", "match_binding"]
        else:
            if lead.admission_reason not in ("possible_duplicate", "several_matches"):
                raise VersionConflict("This lead is not held for its person.")
            binding = None
            if contact_id is not None:
                lookups = [(kind, value) for kind, value in (
                    (ContactChannel.Kind.EMAIL, _channel_lookup(ContactChannel.Kind.EMAIL, lead.intake_email)),
                    (ContactChannel.Kind.PHONE, _channel_lookup(ContactChannel.Kind.PHONE, lead.intake_phone)),
                ) if value is not None]
                shared = Q()
                for kind, value in lookups:
                    shared |= Q(kind=kind, lookup=value)
                if not lookups or not ContactChannel.objects.using(ALIAS).filter(
                        shared, project_id=project_id, contact_id=contact_id, enabled=True).exists():
                    raise ValueError("That contact does not share this lead's email or phone.")
                binding = _require(ContactProject.objects.using(ALIAS).filter(
                    project_id=project_id, tenant_id=tenant_id, contact_id=contact_id, enabled=True).first())
            lead.admission, lead.admission_reason, lead.match_binding = "ready", "", binding
            fields.append("match_binding")
        lead.version += 1
        lead.save(using=ALIAS, update_fields=fields)
        history.log(actor_id=actor_id, project_id=project_id, record=lead, before=before)
        SalesCommand.objects.using(ALIAS).create(**key, payload_digest=digest, lead=lead,
                                                 from_version=from_version, to_version=lead.version)
        return _lead_state(lead)


def convert_lead(*, actor_id, tenant_id, project_id, lead_id, expected_version, command_id, contact_id,
                 pipeline_key, evidence, deal_name="", follow_up_on=None):
    """Link the confirmed contact, open a deal at the pipeline's first open stage, mark the lead converted.

    The contact must already be visible in this project: an existing match the operator accepted. One removed from People comes back,
    if they have the lead's own address, as when the same sender is added from the mail. `contact_id` None makes a new
    person from the lead's own name, email and phone, in the same transaction and under the operator's own directory rights; it is
    refused when the address already belongs to somebody here. The contact becomes the deal's client.
    """
    _command(command_id, expected_version)
    evidence = _text(evidence, required=True)
    deal_name = _text(deal_name, limit=255)
    if follow_up_on is not None and type(follow_up_on) is not date:
        raise ValueError("Invalid follow-up date.")
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    digest = _digest(dict(lead=lead_id, contact=contact_id, pipeline=pipeline_key, evidence=evidence,
                          name=deal_name, follow_up=follow_up_on, expected=expected_version))
    key = dict(project_id=project_id, actor_id=actor_id, kind=SalesCommand.Kind.CONVERT, command_id=command_id)
    _models_on_primary()
    with transaction.atomic(using=ALIAS):
        lock_sales_actor(**scope)
        receipt = _receipt(SalesCommand, key, digest)
        if receipt is not None:
            return _lead_state(_locked_lead(scope, lead_id))
        lead = _locked_lead(scope, lead_id)
        if lead.version != expected_version or lead.deal_id is not None or lead.status == "converted":
            raise VersionConflict("Lead changed; reload before converting.")
        if contact_id is None:
            contact_id = _person_of(scope, lead, command_id)
        elif any(not b.enabled for b in lead_people(lead) if b.contact_id == contact_id):
            set_presence(**scope, kind="contact", record_id=contact_id, present=True, command_id=uuid5(command_id, "presence"))
        binding = _require(ContactProject.objects.using(ALIAS).select_related("contact").filter(
            project_id=project_id, tenant_id=tenant_id, contact_id=contact_id, enabled=True).first())
        pipeline = _require(Pipeline.objects.using(ALIAS).filter(
            project_id=project_id, key=pipeline_key, enabled=True).first())
        first = _require(pipeline.stages.using(ALIAS).filter(outcome=Stage.Outcome.OPEN, archived=False)
                         .order_by("position").first())
        deal = Deal.objects.using(ALIAS).create(
            tenant_id=tenant_id, project_id=project_id, pipeline=pipeline, stage=first,
            name=deal_name or lead.name or binding.contact.name, stage_evidence=evidence,
            next_follow_up_on=follow_up_on)
        DealParticipant.objects.using(ALIAS).create(project_id=project_id, deal=deal, contact_binding=binding,
                                                    role=DealParticipant.Role.CLIENT)
        from_version, before = lead.version, history.snapshot(lead)
        lead.contact_binding, lead.deal, lead.status, lead.version = binding, deal, "converted", lead.version + 1
        lead.save(using=ALIAS, update_fields=("contact_binding", "deal", "status", "version"))
        history.log(actor_id=actor_id, project_id=project_id, record=lead, before=before)
        SalesCommand.objects.using(ALIAS).create(**key, payload_digest=digest, lead=lead, deal=deal,
                                                 from_version=from_version, to_version=lead.version)
        return _lead_state(lead)


def open_deal_of(lead, contact_id):
    """The person's newest open deal in this project, or None: where another inquiry of theirs may belong."""
    return Deal.objects.using(ALIAS).select_related("stage").filter(
        Exists(DealParticipant.objects.using(ALIAS).filter(deal=OuterRef("pk"), contact_binding__contact_id=contact_id, active=True)),
        project_id=lead.project_id, tenant_id=lead.tenant_id, pipeline__enabled=True, stage__outcome=Stage.Outcome.OPEN,
    ).order_by("-created_at", "-pk").first()


def attach_lead(*, actor_id, tenant_id, project_id, lead_id, deal_id, contact_id, expected_version, command_id):
    """Another inquiry of somebody who has an open deal joins that deal instead of opening a second one.

    The person must have the inquiry's own address and take part in the deal. Only the inquiry changes, never the deal:
    `undo_convert` takes the link back whatever happened to the deal since.
    """
    _command(command_id, expected_version)
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    digest = _digest(dict(lead=lead_id, deal=deal_id, contact=contact_id, expected=expected_version))
    key = dict(project_id=project_id, actor_id=actor_id, kind=SalesCommand.Kind.ATTACH, command_id=command_id)
    _models_on_primary()
    with transaction.atomic(using=ALIAS):
        lock_sales_actor(**scope)
        if _receipt(SalesCommand, key, digest) is not None:
            return _lead_state(_locked_lead(scope, lead_id))
        lead = _locked_lead(scope, lead_id)
        if lead.version != expected_version or lead.deal_id is not None or lead.status == "converted":
            raise VersionConflict("Lead changed; reload before linking.")
        deal = _locked_deal(scope, deal_id)
        person = _require(next((b for b in lead_people(lead) if b.contact_id == contact_id), None))
        taking_part = DealParticipant.objects.using(ALIAS).filter(deal=deal, contact_binding=person, active=True).exists()
        if deal.stage.outcome != Stage.Outcome.OPEN or not taking_part:
            raise VersionConflict("That deal is closed or not this person's any more.")
        if not person.enabled:
            set_presence(**scope, kind="contact", record_id=contact_id, present=True, command_id=uuid5(command_id, "presence"))
        from_version, before = lead.version, history.snapshot(lead)
        lead.contact_binding, lead.deal, lead.status, lead.version = person, deal, "converted", lead.version + 1
        lead.save(using=ALIAS, update_fields=("contact_binding", "deal", "status", "version"))
        history.log(actor_id=actor_id, project_id=project_id, record=lead, before=before)
        SalesCommand.objects.using(ALIAS).create(**key, payload_digest=digest, lead=lead, deal=deal,
                                                 from_version=from_version, to_version=lead.version)
        return _lead_state(lead)


def _restricted(tenant_id, contacts):
    return ContactRestriction.objects.using(ALIAS).filter(tenant_id=tenant_id, contact_id__in=contacts, flag=ContactRestriction.Flag.CONTACT,
                                                          blocked=True).values("contact_id")


def _lead_addresses(lead):
    return [(kind, lookup) for kind, value in ((ContactChannel.Kind.EMAIL, lead.intake_email), (ContactChannel.Kind.PHONE, lead.intake_phone))
            if (lookup := _channel_lookup(kind, value)) is not None]


def asked_not_to_be_contacted(lead):
    """Whether the lead's person asked not to be contacted: the linked or matched one, or anybody here with its address.

    Upper and lower case do not matter here, unlike in a match: naming one person too many is the safe mistake.
    """
    people = {b.contact_id for b in (lead.contact_binding, lead.match_binding) if b is not None}
    # An address taken off the card since still belongs to the person who asked.
    known = ContactChannel.objects.using(ALIAS).filter(project_id=lead.project_id)
    for kind, lookup in _lead_addresses(lead):
        people.update(known.filter(kind=kind, lookup__iexact=lookup).values_list("contact_id", flat=True))
    return _restricted(lead.tenant_id, people).exists()


def lead_people(lead):
    """Who has this lead's email or phone here: who asked not to be contacted first, also when the address was taken off their card,
    then those in People, then the ones with the email. Also people removed from this project, never an erased or merged one."""
    found = {}
    for kind, lookup in _lead_addresses(lead):
        holders = ContactChannel.objects.using(ALIAS).filter(project_id=lead.project_id, kind=kind)
        marked = _restricted(lead.tenant_id, holders.filter(lookup__iexact=lookup).values("contact_id"))
        for binding in ContactProject.objects.using(ALIAS).select_related("contact").filter(
                Q(contact_id__in=holders.filter(lookup=lookup, enabled=True).values("contact_id")) | Q(contact_id__in=marked),
                project_id=lead.project_id, tenant_id=lead.tenant_id, contact__erased_at__isnull=True,
                contact__merged_into__isnull=True).annotate(marked=Exists(marked.filter(contact_id=OuterRef("contact_id")))).order_by(
                "contact__name", "pk"):
            if binding.pk not in found:
                binding.found_by = str(kind)
                found[binding.pk] = binding
    return sorted(found.values(), key=lambda b: (not b.marked, not b.enabled))


def _person_of(scope, lead, command_id):
    """A new person with the lead's name, email and phone. The steps carry ids of the conversion, so a repeat makes nobody twice."""
    found = [(kind, value) for kind, value in ((ContactChannel.Kind.EMAIL, lead.intake_email), (ContactChannel.Kind.PHONE, lead.intake_phone))
             if _channel_lookup(kind, value) is not None]
    if lead_people(lead):
        raise ValueError("Somebody here already has this email or phone.")
    if asked_not_to_be_contacted(lead):  # an erased or merged person's mark: a new card would come without it
        raise ValueError("Somebody with this email or phone asked not to be contacted.")
    name = lead.name.strip() or lead.intake_email.strip() or lead.intake_phone.strip()
    if not name:
        raise ValueError("This inquiry has no name, email or phone.")
    person = create_record(**scope, kind="contact", name=name, command_id=uuid5(command_id, "person"))
    for kind, value in found:
        add_channel(**scope, contact_id=person.id, kind=kind, value=value, command_id=uuid5(command_id, kind))
    return person.id


def undo_convert(*, actor_id, tenant_id, project_id, lead_id, expected_version, command_id):
    """Take a conversion back: the inquiry is what it was before, the deal is in no list any more.

    Only while nobody worked on the deal: after a move, a new date or a mail from the client it is a deal, to be closed and not
    undone. The person stays in People, where one click removes them. An inquiry that joined an open deal only leaves it.
    """
    _command(command_id, expected_version)
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    digest = _digest(dict(lead=lead_id, unconvert=True, expected=expected_version))
    key = dict(project_id=project_id, actor_id=actor_id, kind=SalesCommand.Kind.UNCONVERT, command_id=command_id)
    _models_on_primary()
    with transaction.atomic(using=ALIAS):
        lock_sales_actor(**scope)
        if _receipt(SalesCommand, key, digest) is not None:
            return _lead_state(_locked_lead(scope, lead_id))
        lead = _locked_lead(scope, lead_id)
        if lead.version != expected_version or lead.status != "converted" or lead.deal_id is None:
            raise VersionConflict("Lead changed; reload before undoing.")
        deal = _locked_deal(scope, lead.deal_id)
        joined = SalesCommand.objects.using(ALIAS).filter(lead=lead, deal=deal, kind__in=(
            SalesCommand.Kind.CONVERT, SalesCommand.Kind.ATTACH)).order_by("-pk").values_list("kind", flat=True).first() == SalesCommand.Kind.ATTACH
        if not joined and (deal.version != 1 or Lead.objects.using(ALIAS).filter(deal=deal).exclude(pk=lead.pk).exists()):
            raise DealInUse()
        turned = next((c.changes["status"] for c in FieldChange.objects.using(ALIAS).filter(lead=lead).order_by("-id")
                       if c.changes.get("status", ["", ""])[1] == "converted"), ["new", "converted"])
        from_version, before = lead.version, history.snapshot(lead)
        lead.status, lead.deal, lead.contact_binding, lead.version = turned[0], None, None, lead.version + 1
        lead.save(using=ALIAS, update_fields=("status", "deal", "contact_binding", "version"))
        history.log(actor_id=actor_id, project_id=project_id, record=lead, before=before)
        if not joined:
            DealParticipant.objects.using(ALIAS).filter(deal=deal, active=True).update(active=False)
            Deal.objects.using(ALIAS).filter(pk=deal.pk).update(voided_at=timezone.now(), version=F("version") + 1)
        SalesCommand.objects.using(ALIAS).create(**key, payload_digest=digest, lead=lead, deal=deal,
                                                 from_version=from_version, to_version=lead.version)
        return _lead_state(lead)


def _has_rules(pipeline):
    return bool(pipeline.follow_up_bands) or pipeline.stages.using(ALIAS).filter(
        Q(follow_up_every__isnull=False) | ~Q(follow_up_days=[]) | ~Q(follow_up_dates=[])).exists()


def _apply_rules(deal, since):
    """Set the next follow-up from the rules, in a pipeline that has any; otherwise leave the operator's day."""
    if not _has_rules(deal.pipeline):
        return
    deal.next_follow_up_on = followups.next_follow_up(
        since=since, days=deal.stage.follow_up_days, every=deal.stage.follow_up_every, step=deal.follow_up_step,
        open_stage=deal.stage.outcome == Stage.Outcome.OPEN, bands=deal.pipeline.follow_up_bands,
        probability=deal.close_probability, unanswered=deal.unanswered_follow_ups, hold_until=deal.on_hold_until)
    deal.next_follow_up_reason = ""
    dated = deal.stage.follow_up_dates and deal.closed_at and followups.next_date(
        closed_on=timezone.localtime(deal.closed_at).date(), dates=deal.stage.follow_up_dates, since=since)
    if dated and (deal.next_follow_up_on is None or dated[0] <= deal.next_follow_up_on):
        deal.next_follow_up_on, deal.next_follow_up_reason = dated


def _move(scope, deal, stage, evidence, key, digest, confirm_final, reverses=None):
    if stage.pk == deal.stage_id:
        raise ValueError("The deal is already at this stage.")
    if stage.archived:
        raise ValueError("That stage was removed from the pipeline.")
    final = stage.outcome != Stage.Outcome.OPEN or deal.stage.outcome != Stage.Outcome.OPEN
    if final and not confirm_final:
        raise FinalStageUnconfirmed("A final stage needs an explicit confirmation.")
    if final or stage.owner_only or deal.stage.owner_only:
        lock_sales_actor(**scope, action="sales_final")
    from_stage, from_version, before = deal.stage, deal.version, history.snapshot(deal)
    deal.stage, deal.version, deal.stage_evidence = stage, deal.version + 1, evidence
    deal.closed_at = timezone.now() if stage.outcome != Stage.Outcome.OPEN else None
    deal.follow_up_step = 0
    _apply_rules(deal, timezone.localdate())
    deal.save(using=ALIAS, update_fields=("stage", "version", "stage_evidence", "closed_at", "follow_up_step",
                                          "next_follow_up_on", "next_follow_up_reason"))
    history.log(actor_id=scope["actor_id"], project_id=scope["project_id"], record=deal, before=before)
    StageChange.objects.using(ALIAS).create(**key, payload_digest=digest, deal=deal, from_stage=from_stage,
                                            to_stage=stage, from_version=from_version, to_version=deal.version,
                                            evidence=evidence, reverses=reverses)
    return _deal_state(deal)


def move_stage(*, actor_id, tenant_id, project_id, deal_id, stage_key, evidence, expected_version, command_id,
               confirm_final=False):
    """Move a deal to another stage of its own pipeline, with one line of evidence.

    Entering or leaving a final stage (won or lost) needs confirm_final and the `sales_final` grant. Entering or
    leaving an owner-only stage needs the `sales_final` grant, without a second confirmation.
    """
    _command(command_id, expected_version)
    evidence = _text(evidence, required=True)
    if type(confirm_final) is not bool:
        raise ValueError("Invalid confirmation.")
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    digest = _digest(dict(deal=deal_id, stage=stage_key, evidence=evidence, expected=expected_version))
    key = dict(project_id=project_id, actor_id=actor_id, command_id=command_id)
    _models_on_primary()
    with transaction.atomic(using=ALIAS):
        lock_sales_actor(**scope)
        if _receipt(StageChange, key, digest) is not None:
            return _deal_state(_locked_deal(scope, deal_id))
        deal = _locked_deal(scope, deal_id)
        if deal.version != expected_version:
            raise VersionConflict("Deal changed; reload before moving it.")
        stage = _require(Stage.objects.using(ALIAS).filter(pipeline_id=deal.pipeline_id, key=stage_key).first())
        return _move(scope, deal, stage, evidence, key, digest, confirm_final)


def undo_stage_change(*, actor_id, tenant_id, project_id, change_id, evidence, expected_version, command_id,
                      confirm_final=False):
    """Reverse one stage change as a new change of its own. A change is reversed at most once."""
    _command(command_id, expected_version)
    evidence = _text(evidence, required=True)
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    digest = _digest(dict(undo=change_id, evidence=evidence, expected=expected_version))
    key = dict(project_id=project_id, actor_id=actor_id, command_id=command_id)
    _models_on_primary()
    with transaction.atomic(using=ALIAS):
        lock_sales_actor(**scope)
        receipt = _receipt(StageChange, key, digest)
        if receipt is not None:
            return _deal_state(_locked_deal(scope, receipt.deal_id))
        change = _require(StageChange.objects.using(ALIAS).filter(pk=change_id, project_id=project_id).first())
        deal = _locked_deal(scope, change.deal_id)
        if (deal.version != expected_version or deal.stage_id != change.to_stage_id or change.from_stage_id is None
                or StageChange.objects.using(ALIAS).filter(reverses=change).exists()):
            raise VersionConflict("The deal moved since this change; reload before undoing.")
        return _move(scope, deal, change.from_stage, evidence, key, digest, confirm_final, reverses=change)


def set_next_follow_up(*, actor_id, tenant_id, project_id, deal_id, on, expected_version, command_id):
    """Set or clear the deal's next follow-up day (the desk's Follow-up due reads it)."""
    _command(command_id, expected_version)
    if on is not None and type(on) is not date:
        raise ValueError("Invalid follow-up date.")
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    digest = _digest(dict(deal=deal_id, on=on, expected=expected_version))
    key = dict(project_id=project_id, actor_id=actor_id, kind=SalesCommand.Kind.FOLLOW_UP, command_id=command_id)
    _models_on_primary()
    with transaction.atomic(using=ALIAS):
        lock_sales_actor(**scope)
        if _receipt(SalesCommand, key, digest) is not None:
            return _deal_state(_locked_deal(scope, deal_id))
        deal = _locked_deal(scope, deal_id)
        if deal.version != expected_version:
            raise VersionConflict("Deal changed; reload before editing.")
        from_version, before = deal.version, history.snapshot(deal)
        Deal.objects.using(ALIAS).filter(pk=deal.pk).update(next_follow_up_on=on, next_follow_up_reason="",
                                                            version=F("version") + 1)
        deal.refresh_from_db(using=ALIAS)
        history.log(actor_id=actor_id, project_id=project_id, record=deal, before=before)
        SalesCommand.objects.using(ALIAS).create(**key, payload_digest=digest, deal=deal,
                                                 from_version=from_version, to_version=deal.version)
        return _deal_state(deal)


def set_on_hold(*, actor_id, tenant_id, project_id, deal_id, until, reason="", expected_version, command_id):
    """Pause a deal on its stage until a day, or end the pause (`until=None`).

    A pause is not a stage: the deal keeps its stage, path and forecast weight. Its next follow-up becomes the day it
    comes back, so the follow-up list brings it back without reading a clock. Ending the pause leaves the follow-up.
    """
    _command(command_id, expected_version)
    if until is not None and type(until) is not date:
        raise ValueError("Invalid on-hold date.")
    reason = _text(reason, limit=160)
    if until is None and reason:
        raise ValueError("A reason needs a date.")
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    digest = _digest(dict(deal=deal_id, until=until, reason=reason, expected=expected_version))
    key = dict(project_id=project_id, actor_id=actor_id, kind=SalesCommand.Kind.ON_HOLD, command_id=command_id)
    _models_on_primary()
    with transaction.atomic(using=ALIAS):
        lock_sales_actor(**scope)
        if _receipt(SalesCommand, key, digest) is not None:
            return _deal_state(_locked_deal(scope, deal_id))
        deal = _locked_deal(scope, deal_id)
        if deal.version != expected_version:
            raise VersionConflict("Deal changed; reload before editing.")
        if deal.stage.outcome != Stage.Outcome.OPEN:
            raise ValueError("A closed deal cannot be put on hold.")
        changes = dict(on_hold_until=until, on_hold_reason=reason)
        if until is not None:
            changes["next_follow_up_on"] = until
        from_version, before = deal.version, history.snapshot(deal)
        Deal.objects.using(ALIAS).filter(pk=deal.pk).update(**changes, version=F("version") + 1)
        deal.refresh_from_db(using=ALIAS)
        history.log(actor_id=actor_id, project_id=project_id, record=deal, before=before)
        SalesCommand.objects.using(ALIAS).create(**key, payload_digest=digest, deal=deal,
                                                 from_version=from_version, to_version=deal.version)
        return _deal_state(deal)


def record_contact(*, actor_id, tenant_id, project_id, deal_id, direction, on, expected_version, command_id):
    """Record one-to-one contact on a deal and set the next follow-up from the rules.

    `sent`: a follow-up went out (the next step of the stage's rule; one more unanswered). `received`: they answered
    (the rule starts again from that day; nothing unanswered). Newsletters and mass mailings are not contact and the
    caller does not record them. Outside a pipeline with rules only the counters change.
    """
    _command(command_id, expected_version)
    if direction not in ("sent", "received") or type(on) is not date:
        raise ValueError("Invalid contact.")
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    digest = _digest(dict(deal=deal_id, direction=direction, on=on, expected=expected_version))
    key = dict(project_id=project_id, actor_id=actor_id, kind=SalesCommand.Kind.CONTACT, command_id=command_id)
    _models_on_primary()
    with transaction.atomic(using=ALIAS):
        lock_sales_actor(**scope)
        if _receipt(SalesCommand, key, digest) is not None:
            return _deal_state(_locked_deal(scope, deal_id))
        deal = _locked_deal(scope, deal_id)
        if deal.version != expected_version:
            raise VersionConflict("Deal changed; reload before editing.")
        before = history.snapshot(deal)
        if direction == "sent":
            deal.follow_up_step += 1
            deal.unanswered_follow_ups += 1
        else:
            deal.follow_up_step = deal.unanswered_follow_ups = 0
        from_version = deal.version
        deal.version += 1
        _apply_rules(deal, on)
        deal.save(using=ALIAS, update_fields=("follow_up_step", "unanswered_follow_ups", "next_follow_up_on",
                                              "next_follow_up_reason", "version"))
        history.log(actor_id=actor_id, project_id=project_id, record=deal, before=before)
        SalesCommand.objects.using(ALIAS).create(**key, payload_digest=digest, deal=deal,
                                                 from_version=from_version, to_version=deal.version)
        return _deal_state(deal)


def _mail_target(deal, direction):
    """The stage mail moves this deal to, or None: an open, live, not owner-only stage of its pipeline."""
    key = deal.stage.after_sent if direction == "sent" else deal.stage.after_reply
    if not key or deal.stage.outcome != Stage.Outcome.OPEN:
        return None
    target = deal.pipeline.stages.using(ALIAS).filter(key=key, archived=False, outcome=Stage.Outcome.OPEN,
                                                      owner_only=False).first()
    return target if target is not None and target.pk != deal.stage_id else None


_MAIL = UUID("6f1c4d2e-7a3b-5c9d-8e10-2b4f6a8c0d1e")  # namespace of mail contact commands
MAIL_EVIDENCE = {"sent": "A one-to-one reply was sent.", "received": "They replied."}


def record_mail_contact(*, actor_id, tenant_id, project_id, contact_id, direction, on, message_key):
    """After one-to-one mail with a person, update each of their open deals. The message
    itself stays in the mail thread, which is the conversation record.

    `sent`: the stage's `after_sent` move if it has one (the stage's rule then starts from that day), otherwise the
    next step of the stage's rule; one more unanswered either way. `received`: the `after_reply` move if any, and the
    rule starts again from that day with nothing unanswered. Owner-only and final stages never move by mail. Once per
    message and deal (`message_key`, the provider's message id); a repeat returns the same deals unchanged.
    Newsletters and mass mailings are not contact and the caller does not record them.
    """
    if direction not in MAIL_EVIDENCE or type(on) is not date:
        raise ValueError("Invalid contact.")
    if type(message_key) is not str or not message_key or len(message_key) > 512:
        raise ValueError("A message key is required.")
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    _models_on_primary()
    out = []
    with transaction.atomic(using=ALIAS):
        lock_sales_actor(**scope)
        deal_ids = list(Deal.objects.using(ALIAS).filter(
            project_id=project_id, tenant_id=tenant_id, stage__outcome=Stage.Outcome.OPEN,
            participants__contact_binding__contact_id=contact_id,
            participants__contact_binding__enabled=True).order_by("id").values_list("id", flat=True).distinct())
        for deal_id in deal_ids:
            command_id = uuid5(_MAIL, f"{direction}:{message_key}:{deal_id}")
            digest = _digest(dict(deal=deal_id, direction=direction, on=on, message=message_key))
            key = dict(project_id=project_id, actor_id=actor_id, kind=SalesCommand.Kind.CONTACT, command_id=command_id)
            if _receipt(SalesCommand, key, digest) is not None:
                out.append(_deal_state(_locked_deal(scope, deal_id)))
                continue
            deal = _locked_deal(scope, deal_id)
            target = _mail_target(deal, direction)
            before, from_version = history.snapshot(deal), deal.version
            from_stage = deal.stage
            if target is not None:
                deal.stage, deal.stage_evidence, deal.follow_up_step = target, MAIL_EVIDENCE[direction], 0
            elif direction == "sent":
                deal.follow_up_step += 1
            if direction == "sent":
                deal.unanswered_follow_ups += 1
            else:
                deal.follow_up_step = deal.unanswered_follow_ups = 0
            deal.version += 1
            _apply_rules(deal, on)
            deal.save(using=ALIAS, update_fields=("stage", "stage_evidence", "follow_up_step", "unanswered_follow_ups",
                                                  "next_follow_up_on", "next_follow_up_reason", "version"))
            history.log(actor_id=actor_id, project_id=project_id, record=deal, before=before)
            SalesCommand.objects.using(ALIAS).create(**key, payload_digest=digest, deal=deal,
                                                     from_version=from_version, to_version=deal.version)
            if target is not None:
                StageChange.objects.using(ALIAS).create(**{k: v for k, v in key.items() if k != "kind"},
                                                        payload_digest=digest, deal=deal, from_stage=from_stage,
                                                        to_stage=target, from_version=from_version,
                                                        to_version=deal.version, evidence=MAIL_EVIDENCE[direction])
            out.append(_deal_state(deal))
    return out

def _field_value(field, value):
    """Validate one editable deal field; returns the value to store."""
    if field in ("commission", "fees"):
        if value is None:
            return None
        if type(value) not in (int, Decimal) or isinstance(value, bool):
            raise ValueError("An amount is a whole or decimal number.")
        amount = Decimal(value).quantize(Decimal("0.01"))
        if not Decimal(0) <= amount < Decimal(10) ** 12:
            raise ValueError("Invalid amount.")
        return amount
    if field == "money_currency":
        if type(value) is not str or not (value == "" or (len(value) == 3 and value.isascii() and value.isupper())):
            raise ValueError("A currency is three capital letters, such as USD.")
        return value
    if field in ("name", "probability_reason", "next_step", "budget_band", "area", "on_hold_reason",
                 "private_notes"):
        limit = {"name": 255, "budget_band": 64, "area": 64, "on_hold_reason": 160}.get(field, 10_000)
        return _text(value, required=field == "name", limit=limit)
    if field == "close_probability":
        if value is not None and (type(value) is not int or not 1 <= value <= 100):
            raise ValueError("A probability is 1 to 100.")
        return value
    if field == "product":
        if not isinstance(value, list) or len(value) > 20 or any(type(v) is not str or not 0 < len(v) <= 64
                                                                 for v in value):
            raise ValueError("Invalid product list.")
        return value
    if field in ("closing_on", "next_follow_up_on", "on_hold_until"):
        if value is not None and type(value) is not date:
            raise ValueError("Invalid date.")
        return value
    raise ValueError("This field is not edited here.")


EDITABLE = ("name", "close_probability", "probability_reason", "budget_band", "area", "product", "closing_on",
            "next_step", "commission", "fees", "money_currency", "private_notes")


def set_deal_fields(*, actor_id, tenant_id, project_id, deal_id, values, expected_version, command_id):
    """Edit a deal's own fields, all or none, with history. `next_step` is the owner's (`sales_final`);
    commission, fees, their currency and private notes need `sales_private`.

    The stage, the follow-up day and the pause have their own commands and are refused here.
    """
    _command(command_id, expected_version)
    if not isinstance(values, dict) or not values or any(f not in EDITABLE for f in values):
        raise ValueError("Edit one or more of: " + ", ".join(EDITABLE) + ".")
    clean = {f: _field_value(f, v) for f, v in values.items()}
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    digest = _digest(dict(deal=deal_id, values=clean, expected=expected_version))
    key = dict(project_id=project_id, actor_id=actor_id, kind=SalesCommand.Kind.EDIT, command_id=command_id)
    _models_on_primary()
    with transaction.atomic(using=ALIAS):
        lock_sales_actor(**scope)
        if history.OWNER_FIELDS & set(clean):
            lock_sales_actor(**scope, action="sales_final")
        if history.PRIVATE_FIELDS & set(clean):
            lock_sales_actor(**scope, action="sales_private")
        if _receipt(SalesCommand, key, digest) is not None:
            return _deal_state(_locked_deal(scope, deal_id))
        deal = _locked_deal(scope, deal_id)
        if deal.version != expected_version:
            raise VersionConflict("Deal changed; reload before editing.")
        for field in CHOICE_FIELDS:
            if field in clean:
                schema.check_choice(project_id, field, clean[field], getattr(deal, field))
        from_version, before = deal.version, history.snapshot(deal)
        for field, value in clean.items():
            setattr(deal, field, value)
        deal.version += 1
        deal.save(using=ALIAS, update_fields=(*clean, "version"))
        history.log(actor_id=actor_id, project_id=project_id, record=deal, before=before)
        SalesCommand.objects.using(ALIAS).create(**key, payload_digest=digest, deal=deal,
                                                 from_version=from_version, to_version=deal.version)
        return _deal_state(deal)


def undo_field_change(*, actor_id, tenant_id, project_id, change_id, expected_version, command_id):
    """Restore what one change replaced, as a change of its own. Each change is undone at most once.

    Refused when any of its fields changed again since (undo the later change first), when it touched a field an
    undo does not restore (the stage has `undo_stage_change`; follow-up counters are a record of contact), and on a
    converted lead.
    """
    _command(command_id, expected_version)
    if not isinstance(change_id, int) or isinstance(change_id, bool):
        raise ValueError("Invalid change.")
    scope = dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)
    digest = _digest(dict(undo=change_id, expected=expected_version))
    key = dict(project_id=project_id, actor_id=actor_id, kind=SalesCommand.Kind.UNDO, command_id=command_id)
    _models_on_primary()
    with transaction.atomic(using=ALIAS):
        lock_sales_actor(**scope)
        receipt = _receipt(SalesCommand, key, digest)
        if receipt is not None:
            return (_deal_state(_locked_deal(scope, receipt.deal_id)) if receipt.deal_id
                    else _lead_state(_locked_lead(scope, receipt.lead_id)))
        change = _require(FieldChange.objects.using(ALIAS).filter(pk=change_id, project_id=project_id).first())
        if set(change.changes) - history.UNDOABLE:
            raise ValueError("This change is not undone here.")
        if history.OWNER_FIELDS & set(change.changes):
            lock_sales_actor(**scope, action="sales_final")
        if history.PRIVATE_FIELDS & set(change.changes):
            lock_sales_actor(**scope, action="sales_private")
        record = _locked_deal(scope, change.deal_id) if change.deal_id else _locked_lead(scope, change.lead_id)
        now = history.snapshot(record)
        if (record.version != expected_version or FieldChange.objects.using(ALIAS).filter(reverses=change).exists()
                or any(now[f] != after for f, (_, after) in change.changes.items())
                or (change.lead_id and record.status == "converted")):
            raise VersionConflict("Changed since; reload before undoing.")
        from_version = record.version
        for field, (before, _) in change.changes.items():
            setattr(record, field, history.decode(field, before))
        record.version += 1
        record.save(using=ALIAS, update_fields=(*change.changes, "version"))
        history.log(actor_id=actor_id, project_id=project_id, record=record, before=now, reverses=change)
        target = {"deal": record} if change.deal_id else {"lead": record}
        SalesCommand.objects.using(ALIAS).create(**key, payload_digest=digest, from_version=from_version,
                                                 to_version=record.version, **target)
        return _deal_state(record) if change.deal_id else _lead_state(record)


# Reads -----------------------------------------------------------------------------------------------

def get_deal(*, actor_id, tenant_id, project_id, deal_id):
    _models_on_primary()
    if not sales_grants(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id).exists():
        raise AccessUnavailable()
    deal = Deal.objects.using(ALIAS).select_related("pipeline", "stage").filter(
        pk=deal_id, project_id=project_id, tenant_id=tenant_id).first()
    return _deal_state(_require(deal))
