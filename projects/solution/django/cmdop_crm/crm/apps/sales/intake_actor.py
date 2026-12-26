"""The deployment's intake service account and what it does with a ready lead, and with a
person's reply by mail.

A service account per deployment that opens the contact and the opportunity from a
ready lead by itself, with the change grant only. It is not a bypass: every step is the same command a person runs
(`create_record`, `add_channel`, `convert_lead`), checked against the account's own grants, and audited under it.
Each step's command id is derived from the lead, so a retry after a failure replays instead of creating twice.
"""
from uuid import UUID, uuid5

from django.contrib.auth import get_user_model
from django.db import transaction

from cmdop_crm.access.directory import set_directory_access
from cmdop_crm.access.models import Membership, Project
from cmdop_crm.access.sales import set_sales_access
from cmdop_crm.access.services import ALIAS, AccessUnavailable, _primary, _require, _tenant
from cmdop_crm.crm.apps.contacts.channels import add_channel, normalize
from cmdop_crm.crm.apps.contacts.models import ContactChannel
from cmdop_crm.crm.apps.contacts.services import create_record

from .models import IntakeActor, Lead, LeadSource
from .services import convert_lead, record_mail_contact

_STEPS = UUID("6f7f3f0e-8d2a-4c3b-9b8e-2d6a1f0c5e71")
SERVICE_DOMAIN = "service.invalid"


def _step(lead_id, name):
    return uuid5(_STEPS, f"{lead_id}:{name}")


def provision_intake_actor(*, tenant_id, project_id):
    """Trusted provisioning (like the grant setters): create or confirm the project's intake account. Idempotent."""
    _primary()
    with transaction.atomic(using=ALIAS):
        tenant = _require(_tenant(tenant_id))
        project = _require(Project.objects.using(ALIAS).filter(pk=project_id, tenant=tenant).first())
        actor = IntakeActor.objects.using(ALIAS).filter(project=project).first()
        if actor is None:
            user = get_user_model().objects.db_manager(ALIAS).create_user(
                email=f"intake+{project.pk}@{SERVICE_DOMAIN}", password=None)
            Membership.objects.using(ALIAS).create(tenant=tenant, user=user, enabled=True)
            actor = IntakeActor.objects.using(ALIAS).create(project=project, user=user)
        set_sales_access(tenant_id=tenant_id, project_id=project_id, user_id=actor.user_id, read=True, change=True)
        set_directory_access(tenant_id=tenant_id, project_id=project_id, user_id=actor.user_id, read=True, create=True,
                             channel_change=True)
        return actor.user_id


def _contact_for(scope, lead):
    if lead.match_binding_id is not None:
        return lead.match_binding.contact_id
    name = lead.name.strip() or lead.intake_email.strip() or "Unnamed inquiry"
    card = create_record(**scope, kind="contact", name=name[:255], command_id=_step(lead.pk, "contact"))
    for kind, value in (("email", lead.intake_email), ("phone", lead.intake_phone)):
        if value.strip():
            try:
                add_channel(**scope, contact_id=card.id, kind=kind, value=value, command_id=_step(lead.pk, kind))
            except ValueError:
                pass  # kept on the lead as evidence; an address the directory cannot read is not invented
    return card.id


def act_on_ready_lead(*, tenant_id, project_id, lead_id):
    """Open the contact and the opportunity for one ready lead, as the project's intake account.

    Only a lead that is ready, new and dealless, from an enabled source that drafts replies and names its pipeline.
    Anything else is left as it is (returns None): held leads wait for the owner; intake-only and timeline sources
    open nothing; a source without a pipeline leaves the lead to the operator.
    """
    _primary()
    actor = IntakeActor.objects.using(ALIAS).filter(project_id=project_id, project__tenant_id=tenant_id).first()
    if actor is None:
        raise AccessUnavailable()
    lead = Lead.objects.using(ALIAS).select_related("lead_source", "match_binding").filter(
        pk=lead_id, project_id=project_id, tenant_id=tenant_id).first()
    source = lead.lead_source if lead is not None else None
    if (lead is None or lead.admission != "ready" or lead.status != "new" or lead.deal_id is not None
            or source is None or not source.enabled or source.replies != LeadSource.Replies.DRAFT
            or not source.pipeline_key):
        return None
    scope = dict(actor_id=actor.user_id, tenant_id=tenant_id, project_id=project_id)
    contact_id = _contact_for(scope, lead)
    received = lead.received_at.date()
    return convert_lead(**scope, lead_id=lead.pk, expected_version=lead.version, command_id=_step(lead.pk, "convert"),
                        contact_id=contact_id, pipeline_key=source.pipeline_key,
                        evidence=f"Inquiry of {received.isoformat()} through {source.name}", follow_up_on=received)


def act_on_ready_leads(*, tenant_id, project_id, limit=50):
    """Sweep the project's ready leads, oldest first; returns how many were opened."""
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("Invalid sweep size.")
    _primary()
    ids = list(Lead.objects.using(ALIAS).filter(
        project_id=project_id, tenant_id=tenant_id, admission="ready", status="new", deal__isnull=True,
    ).order_by("received_at", "id").values_list("id", flat=True)[:limit])
    return sum(act_on_ready_lead(tenant_id=tenant_id, project_id=project_id, lead_id=i) is not None for i in ids)


def record_reply(*, tenant_id, project_id, sender_email, on, message_key):
    """A person replied by mail: move and reschedule their open deals as the project's service
    account (intake), once per message. The mail poller calls it; no account, no known address or no open deal is
    nothing to do. Returns the deals it touched."""
    actor_id = IntakeActor.objects.using(ALIAS).filter(project_id=project_id).values_list("user_id", flat=True).first()
    if actor_id is None:
        return []
    try:
        _, lookup = normalize(ContactChannel.Kind.EMAIL, sender_email or "")
    except ValueError:
        return []
    contacts = (ContactChannel.objects.using(ALIAS).filter(
        tenant_id=tenant_id, project_id=project_id, kind=ContactChannel.Kind.EMAIL, lookup=lookup,
        contact__merged_into__isnull=True).values_list("contact_id", flat=True).distinct().order_by("contact_id"))
    touched = []
    for contact_id in contacts:
        touched += record_mail_contact(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id,
                                       contact_id=contact_id, direction="received", on=on, message_key=message_key)
    return touched
