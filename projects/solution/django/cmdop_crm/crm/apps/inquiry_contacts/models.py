"""Verified contact for one registered inquiry in its original routing context."""
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q


class InquiryContact(models.Model):
    source = models.OneToOneField("crm_communications.ReplySource", primary_key=True, on_delete=models.PROTECT)
    tenant = models.ForeignKey("crm_access.Tenant", on_delete=models.PROTECT)
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    route = models.ForeignKey("crm_communications.MailRoute", on_delete=models.PROTECT)
    mailbox = models.ForeignKey("crm_communications.Mailbox", on_delete=models.PROTECT)
    contact_binding = models.ForeignKey("crm_contacts.ContactProject", on_delete=models.PROTECT)
    contact_id = models.UUIDField(editable=False)
    mailbox_incarnation = models.UUIDField(editable=False)
    binding_generation = models.PositiveBigIntegerField(editable=False)
    route_generation = models.PositiveBigIntegerField(editable=False)
    enabled = models.BooleanField(default=True)
    # Why this one message may be answered. "they_wrote": nobody ever said the person may be contacted; they wrote to us and
    # get an answer to exactly that message. It says nothing about the person, whose flag stays unknown.
    consent = models.CharField(max_length=16, blank=True, default="", db_default="",
                               choices=(("observed", "Observed"), ("they_wrote", "They wrote to us")))

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(binding_generation__gte=1, route_generation__gte=1),
                name="inquiry_contact_positive_epochs",
            ),
        ]


class ThreadDone(models.Model):
    """A person finished this conversation, up to a moment. Only in the CRM: the mailbox is never touched.

    One row for one conversation; `until` null: brought back. A message newer than `until` brings it back too (queue.py).
    With `wake_on` it was not finished but put off: it comes back by itself on that day.
    """
    source = models.OneToOneField("crm_communications.ReplySource", primary_key=True, on_delete=models.CASCADE, related_name="+")
    until = models.DateTimeField(null=True)
    wake_on = models.DateField(null=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    changed_at = models.DateTimeField(auto_now=True)


class MutedSender(models.Model):
    """Mail from this address needs no answer in this project. Only in the CRM: the mailbox is never touched.

    One row for one address, never deleted by the Web; `muted` false: taken back.
    """
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    tenant = models.ForeignKey("crm_access.Tenant", on_delete=models.PROTECT, related_name="+")
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT, related_name="+")
    # The address as the mail showed it, and its comparison form (workspace._mute_key: normalized, lower case).
    address = models.EmailField(max_length=254)
    lookup = models.CharField(max_length=320)
    muted = models.BooleanField(default=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    changed_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("project", "lookup"), name="inquiry_muted_sender")]
