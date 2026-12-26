"""One production conversation read live from the provider, for the page and for the assistant. Nothing is stored or sent."""
from asgiref.sync import async_to_sync
from django.db import transaction

from cmdop_crm.conf import setting
from cmdop_crm.communications import production_mail
from cmdop_crm.communications.production_thread import ThreadRead, read_thread
from cmdop_crm.communications.registry import ALIAS, MailUnavailable
from cmdop_crm.communications.source_api import _changed_observation

from .workspace import _email_lookup, _from_mailbox, _sender_contacts, _workspace_mail_grants


def read_live(scope_now, *, source_id):
    """`scope_now()` gives the viewer's current selected_thread_scope; it runs before and after the provider's answer."""
    scope = scope_now()
    key = setting("CRM_NYLAS_API_KEY")
    if key is None or scope.provider != "nylas" or scope.observation != "complete":
        return ThreadRead("unavailable")
    result = async_to_sync(read_thread)(physical_ref=scope.physical_ref, thread_id=scope.occurrence_ref, key=key,
                                        transport_factory=production_mail.tls_transport, source_id=source_id)
    # Recheck after network I/O, even on busy responses that could leave cached mail visible.
    return ThreadRead("unavailable") if _changed_observation(scope, scope_now()) is not None else result


def thread_head(*, user_id, tenant_id, project_id, source_id):
    """Subject and the other side of one conversation this person may read, with their contact in People or None."""
    from cmdop_crm.communications.models import ThreadSummary

    with transaction.atomic(using=ALIAS):
        tenant, actor, grants = _workspace_mail_grants(user_id, tenant_id, project_id)
        row = ThreadSummary.objects.using(ALIAS).filter(
            source_id=source_id, source__mailbox__tenant_id=tenant.pk, source__mailbox__enabled=True, source__route__enabled=True,
            source__route__project_id=project_id, source__route_id__in=grants.values("route_id"),
        ).values("sender_name", "sender_email", "subject", "source__route__sender_address", "source__route__aliases").first()
        if row is None:
            raise MailUnavailable()
        email = None if _from_mailbox(row) else row["sender_email"] or None
        people = _sender_contacts(dict(actor_id=actor.pk, tenant_id=tenant.pk, project_id=project_id), [email])
        return {"subject": row["subject"], "name": row["sender_name"] if email else "", "email": email,
                "contact_id": people.get(_email_lookup(email))}
