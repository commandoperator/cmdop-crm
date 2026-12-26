"""Local primary-side assignment and read of the contact for one selected inquiry."""
from django.db import connections, router, transaction
from django.db.models import Exists, F

from cmdop_crm.access.directory import directory_grants
from cmdop_crm.access.models import Project, Tenant
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.communications.models import Mailbox, MailRoute, ReplySource
from cmdop_crm.communications.registry import ALIAS, MailUnavailable, read_selected_conversation
from cmdop_crm.crm.apps.contacts.models import Contact, ContactProject

from .models import InquiryContact


def _primary():
    models = (Tenant, Project, ReplySource, Mailbox, MailRoute, Contact, ContactProject, InquiryContact)
    if connections[ALIAS].vendor != "postgresql" or any(router.db_for_write(model) != ALIAS for model in models):
        raise MailUnavailable()


def bind_inquiry_contact(*, tenant_id, project_id, source_id, expected_source_generation,
                         contact_binding_id, expected_contact_id):
    """Provision a contact verified by a trusted host for this exact source version.

    This internal command has no user-facing caller. A matching name or address
    is insufficient. A replay cannot transfer or restore an existing assignment.
    """
    _primary()
    if type(expected_source_generation) is not int or expected_source_generation < 1:
        raise MailUnavailable()
    with transaction.atomic(using=ALIAS):
        tenant = Tenant.objects.using(ALIAS).select_for_update().filter(pk=tenant_id, enabled=True).first()
        if tenant is None:
            raise MailUnavailable()
        source = ReplySource.objects.using(ALIAS).filter(
            pk=source_id, generation=expected_source_generation,
            mailbox__tenant_id=tenant_id, mailbox__enabled=True,
            route__mailbox_id=F("mailbox_id"), route__project_id=project_id,
            route__project__tenant_id=tenant_id, route__project__enabled=True, route__enabled=True,
            binding_generation=F("mailbox__binding_generation"), route_generation=F("route__generation"),
        ).values("route_id", "mailbox_id", "mailbox__incarnation", "binding_generation", "route_generation").first()
        if source is None:
            raise MailUnavailable()
        binding = ContactProject.objects.using(ALIAS).select_for_update().filter(
            pk=contact_binding_id, contact_id=expected_contact_id, tenant_id=tenant_id, project_id=project_id, enabled=True,
        ).first()
        if binding is None:
            raise MailUnavailable()
        assignment = {
            "tenant_id": tenant_id, "project_id": project_id, "contact_binding_id": binding.pk,
            "contact_id": binding.contact_id,
            "route_id": source["route_id"], "mailbox_id": source["mailbox_id"],
            "mailbox_incarnation": source["mailbox__incarnation"],
            "binding_generation": source["binding_generation"], "route_generation": source["route_generation"],
        }
        link, _ = InquiryContact.objects.using(ALIAS).get_or_create(source_id=source_id, defaults=assignment)
        if not link.enabled or any(getattr(link, field) != value for field, value in assignment.items()):
            raise MailUnavailable()
        return link


def read_selected_contact(*, user_id, tenant_id, project_id, source_id):
    """Authorize both the selected mail occurrence and the current directory projection."""
    _primary()
    with transaction.atomic(using=ALIAS):
        # The outer transaction retains the tenant and account locks acquired by the mail reader.
        read_selected_conversation(user_id=user_id, tenant_id=tenant_id, project_id=project_id, source_id=source_id)
        try:
            grants = directory_grants(actor_id=user_id, tenant_id=tenant_id, project_id=project_id)
        except AccessUnavailable:
            raise MailUnavailable() from None
        contact = InquiryContact.objects.using(ALIAS).filter(
            Exists(grants), source_id=source_id, tenant_id=tenant_id, project_id=project_id,
            enabled=True, contact_binding__enabled=True,
            mailbox_incarnation=F("mailbox__incarnation"),
            binding_generation=F("mailbox__binding_generation"), route_generation=F("route__generation"),
            source__binding_generation=F("binding_generation"), source__route_generation=F("route_generation"),
        ).values_list("contact_id", "contact_binding__contact__name").first()
        if contact is not None:
            return {"sourceId": str(source_id), "state": "ready", "contact": {"id": str(contact[0]), "name": contact[1]}}
        if not grants.exists():
            raise MailUnavailable()
        return {"sourceId": str(source_id), "state": "unavailable"}
