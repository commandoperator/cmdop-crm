"""Operational mail authority and source references, never a mailbox mirror."""
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q, Value


class Mailbox(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    tenant = models.ForeignKey("crm_access.Tenant", on_delete=models.PROTECT)
    # Verified stable physical identity, independent of a credential or alias.
    provider = models.CharField(max_length=32)
    physical_ref = models.CharField(max_length=200)
    enabled = models.BooleanField(default=False)
    incarnation = models.UUIDField(default=uuid4, unique=True, editable=False)
    binding_generation = models.PositiveBigIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("tenant", "provider", "physical_ref"),
                                    name="crm_mail_physical_unique"),
            # One physical mailbox belongs to one organization: its mail never reaches two.
            models.UniqueConstraint(fields=("provider", "physical_ref"), name="crm_mail_one_organization"),
            models.CheckConstraint(condition=Q(binding_generation__gte=1),
                                   name="crm_mail_binding_generation_positive"),
        ]


class MailRoute(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    mailbox = models.ForeignKey(Mailbox, on_delete=models.PROTECT)
    enabled = models.BooleanField(default=False)
    send_enabled = models.BooleanField(default=False)
    send_generation = models.PositiveBigIntegerField(default=1)
    sender_ref = models.CharField(max_length=200, blank=True, default="")
    sender_address = models.EmailField(blank=True, default="")
    # The mailbox's other addresses with the name people see, {"info@one.example": "One", "@two.example": "Two"}: a letter from one of them is ours (own_addresses.py).
    aliases = models.JSONField(blank=True, default=dict, db_default=Value({}, output_field=models.JSONField()))
    generation = models.PositiveBigIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "mailbox"), name="crm_mail_route_unique"),
            models.CheckConstraint(condition=Q(generation__gte=1), name="crm_mail_route_generation_positive"),
            models.CheckConstraint(condition=Q(send_generation__gte=1), name="crm_mail_send_generation_positive"),
            models.CheckConstraint(condition=Q(enabled=False) | (~Q(sender_ref="") & ~Q(sender_address="")),
                                   name="crm_mail_enabled_sender_required"),
        ]


class MailGrant(models.Model):
    route = models.ForeignKey(MailRoute, on_delete=models.PROTECT)
    access = models.ForeignKey("crm_access.ProjectAccess", on_delete=models.PROTECT)
    read = models.BooleanField(default=False)
    prepare = models.BooleanField(default=False)
    review = models.BooleanField(default=False)
    send = models.BooleanField(default=False)
    receipt_read = models.BooleanField(default=False)
    generation = models.PositiveBigIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("route", "access"), name="crm_mail_grant_unique"),
            models.CheckConstraint(condition=Q(read=True) | Q(prepare=False, review=False, send=False),
                                   name="crm_mail_grant_read_required"),
            models.CheckConstraint(condition=Q(generation__gte=1), name="crm_mail_grant_generation_positive"),
            models.CheckConstraint(condition=Q(send=False) | Q(review=True), name="crm_mail_send_requires_review"),
        ]


class ReplySource(models.Model):
    """Stable physical-mailbox reply obligation, not a stored message body.

    The qualified source adapter must resolve the occurrence independently
    of a credential, provider thread alias or project switch. Reassigning an
    existing occurrence to another route is not an automatic operation.
    """
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    mailbox = models.ForeignKey(Mailbox, on_delete=models.PROTECT)
    route = models.ForeignKey(MailRoute, on_delete=models.PROTECT)
    occurrence_ref = models.CharField(max_length=200)
    source_revision = models.CharField(max_length=200)
    source_sha256 = models.CharField(max_length=64)
    # Verified provider-specific recipient/thread/parent target fingerprint.
    provider_target_sha256 = models.CharField(max_length=64, blank=True, default="")
    complete = models.BooleanField(default=False)
    eligible = models.BooleanField(default=False)
    binding_generation = models.PositiveBigIntegerField()
    route_generation = models.PositiveBigIntegerField()
    generation = models.PositiveBigIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("mailbox", "occurrence_ref"), name="crm_mail_occurrence_unique"),
            models.CheckConstraint(condition=Q(generation__gte=1, binding_generation__gte=1, route_generation__gte=1),
                                   name="crm_mail_source_generations_positive"),
            models.CheckConstraint(condition=Q(complete=True) | Q(eligible=False),
                                   name="crm_mail_eligible_requires_complete"),
        ]

class Draft(models.Model):
    """One logical unsent reply per stable physical-mailbox occurrence."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    source = models.OneToOneField(ReplySource, on_delete=models.PROTECT, related_name="draft")
    current_number = models.PositiveBigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)


class DraftRevision(models.Model):
    """Append-only through the owning service; not a provider native draft."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    draft = models.ForeignKey(Draft, on_delete=models.PROTECT, related_name="revisions")
    number = models.PositiveBigIntegerField()
    operation_id = models.UUIDField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    author_context_sha256 = models.CharField(max_length=64)
    payload_sha256 = models.CharField(max_length=64)
    payload = models.JSONField(editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("draft", "number"), name="crm_mail_draft_revision_unique"),
            models.UniqueConstraint(fields=("draft", "operation_id"), name="crm_mail_draft_operation_unique"),
            models.CheckConstraint(condition=Q(number__gte=1), name="crm_mail_draft_number_positive"),
        ]


class ReviewTicket(models.Model):
    """An exact human presentation challenge, not a send or approval receipt.

    The owning send-intent transition consumes this row atomically with
    the durable intent. No independent approval/consumption operation.
    """
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    request_id = models.UUIDField()
    revision = models.ForeignKey(DraftRevision, on_delete=models.PROTECT, related_name="review_tickets")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    actor_context_sha256 = models.CharField(max_length=64)
    payload_sha256 = models.CharField(max_length=64)
    issued_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    effect_generation = models.UUIDField(null=True, default=None, editable=False)
    consumed_at = models.DateTimeField(null=True, default=None)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("actor", "request_id"), name="crm_mail_review_request_unique"),
            models.CheckConstraint(condition=Q(expires_at__gt=F("issued_at")),
                                   name="crm_mail_review_expiry_positive"),
            models.CheckConstraint(condition=Q(consumed_at__isnull=True) | Q(
                consumed_at__gte=F("issued_at"), consumed_at__lt=F("expires_at")),
                name="crm_mail_review_consumption_in_window"),
        ]

class SendIntent(models.Model):
    """One durable local outbox occurrence; no provider I/O in this model.

    Queued does not mean sent. A claimed/unknown external effect must hold
    the obligation until independently reconciled. The owning service
    creates queued intents, cancels provably unclaimed ones and admits
    one durable attempt and independently qualified provider observations.
    """

    class State(models.TextChoices):
        QUEUED = "queued", "Queued"
        CANCELED = "canceled", "Canceled before claim"
        CLAIMED = "claimed", "Claimed"
        PENDING_PROVIDER = "pending_provider", "Accepted by provider"
        HELD = "held", "Held"
        SENT = "sent", "Sent"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    source = models.ForeignKey(ReplySource, on_delete=models.PROTECT, related_name="send_intents")
    ticket = models.OneToOneField(ReviewTicket, on_delete=models.PROTECT, related_name="send_intent")
    revision = models.ForeignKey(DraftRevision, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    # The exact independent assignment used for selected confirmation. Historical
    # NULL rows may recover it only from the original selected ticket proof.
    selected_assignment_id = models.UUIDField(null=True, editable=False)
    actor_context_sha256 = models.CharField(max_length=64)
    source_context_sha256 = models.CharField(max_length=64)
    payload_sha256 = models.CharField(max_length=64)
    send_generation = models.PositiveBigIntegerField()
    # Independent deployment/recovery epoch. Historical NULL is not eligible
    # for a new dispatch; existing provider evidence remains readable.
    effect_generation = models.UUIDField(null=True, default=None, editable=False)
    state = models.CharField(max_length=16, choices=State.choices, default=State.QUEUED)
    created_at = models.DateTimeField()
    dispatch_before = models.DateTimeField()
    canceled_at = models.DateTimeField(null=True, default=None)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("source",), condition=Q(
                state__in=["queued", "claimed", "pending_provider", "held", "sent"]),
                name="crm_mail_one_live_intent_per_source"),
            models.CheckConstraint(condition=Q(state__in=["queued", "canceled", "claimed", "pending_provider", "held", "sent"]),
                                   name="crm_mail_intent_known_state"),
            models.CheckConstraint(condition=Q(send_generation__gte=1),
                                   name="crm_mail_intent_send_generation_positive"),
            models.CheckConstraint(condition=Q(dispatch_before__gt=F("created_at")),
                                   name="crm_mail_intent_deadline_positive"),
            models.CheckConstraint(condition=Q(state="canceled", canceled_at__isnull=False) |
                                   (~Q(state="canceled") & Q(canceled_at__isnull=True)),
                                   name="crm_mail_intent_cancel_consistent"),
        ]

class SendAttempt(models.Model):
    """Exact one-time attempt identity, not proof of external I/O.

    A consumed local I/O gate is irreversible through this service.
    Losing the worker never releases the original source obligation.
    """

    class HoldReason(models.TextChoices):
        NONE = "", "Not held"
        STALE = "stale", "Current admission unavailable"
        DEADLINE = "deadline", "Dispatch window closed"
        LOSS = "loss", "Verified worker loss"
        UNKNOWN = "unknown", "External outcome unknown"
        CONFLICT = "conflict", "Conflicting provider evidence"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    intent = models.OneToOneField(SendIntent, on_delete=models.PROTECT, related_name="attempt")
    worker_id = models.UUIDField(editable=False)
    mailbox = models.ForeignKey(Mailbox, on_delete=models.PROTECT)
    incarnation = models.UUIDField(editable=False)
    binding_generation = models.PositiveBigIntegerField()
    provider = models.CharField(max_length=32)
    physical_ref = models.CharField(max_length=200)
    payload_sha256 = models.CharField(max_length=64)
    claimed_at = models.DateTimeField()
    provider_context = models.JSONField(null=True, default=None, editable=False)
    # This timestamp records consumption of the local gate, NOT provider
    # submission, acceptance, delivery, or proof a socket was opened.
    io_authorized_at = models.DateTimeField(null=True, default=None)
    accepted_at = models.DateTimeField(null=True, default=None)
    queue_ref = models.CharField(max_length=200, blank=True, default="")
    transmitted_at = models.DateTimeField(null=True, default=None)
    sent_ref = models.CharField(max_length=200, blank=True, default="")
    receipt_conflict = models.BooleanField(default=False)
    held_at = models.DateTimeField(null=True, default=None)
    hold_reason = models.CharField(max_length=16, choices=HoldReason.choices, default="", blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(binding_generation__gte=1),
                                   name="crm_mail_attempt_binding_positive"),
            models.UniqueConstraint(fields=("mailbox", "provider", "incarnation", "sent_ref"),
                                    condition=~Q(sent_ref=""), name="crm_mail_sent_object_one_owner"),
            models.CheckConstraint(condition=Q(queue_ref="") | Q(accepted_at__isnull=False),
                                   name="crm_mail_queue_requires_acceptance"),
            models.CheckConstraint(condition=Q(transmitted_at__isnull=True, sent_ref="") |
                                   (Q(transmitted_at__isnull=False) & ~Q(sent_ref="")),
                                   name="crm_mail_transmission_reference_required"),
            models.CheckConstraint(condition=Q(accepted_at__isnull=True) |
                                   Q(io_authorized_at__isnull=False, accepted_at__gte=F("io_authorized_at")),
                                   name="crm_mail_acceptance_after_gate"),
            models.CheckConstraint(condition=Q(transmitted_at__isnull=True) |
                                   Q(io_authorized_at__isnull=False, transmitted_at__gte=F("io_authorized_at")),
                                   name="crm_mail_transmission_after_gate"),
            models.CheckConstraint(condition=Q(io_authorized_at__isnull=True) |
                                   Q(io_authorized_at__gte=F("claimed_at")),
                                   name="crm_mail_attempt_io_after_claim"),
            models.CheckConstraint(condition=Q(held_at__isnull=True, hold_reason="") |
                                   Q(held_at__isnull=False, hold_reason__in=["stale", "deadline", "loss", "unknown", "conflict"]),
                                   name="crm_mail_attempt_hold_consistent"),
            models.CheckConstraint(condition=Q(held_at__isnull=True) | Q(held_at__gte=F("claimed_at")),
                                   name="crm_mail_attempt_hold_after_claim"),
            models.CheckConstraint(condition=Q(held_at__isnull=True) | Q(io_authorized_at__isnull=True) |
                                   Q(held_at__gte=F("io_authorized_at")),
                                   name="crm_mail_attempt_hold_after_io"),
        ]

class ProviderObservation(models.Model):
    """Append-only minimal evidence from the independent receipt reader.

    No body, recipient, raw response, provider token or credential.
    Exact observation replay is not another provider read or dispatch.
    """

    class Outcome(models.TextChoices):
        UNKNOWN = "unknown", "Unknown or incomplete"
        ACCEPTED = "accepted", "Provider accepted"
        TRANSMITTED = "transmitted", "Verified transmission"

    id = models.UUIDField(primary_key=True, editable=False)
    attempt = models.ForeignKey(SendAttempt, on_delete=models.PROTECT, related_name="observations")
    observer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    authority_sha256 = models.CharField(max_length=64)
    proof_sha256 = models.CharField(max_length=64)
    evidence_sha256 = models.CharField(max_length=64)
    outcome = models.CharField(max_length=16, choices=Outcome.choices)
    provider_ref = models.CharField(max_length=200, blank=True, default="")
    conflict = models.BooleanField(default=False)
    recorded_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(outcome__in=["unknown", "accepted", "transmitted"]),
                                   name="crm_mail_observation_known_outcome"),
            models.CheckConstraint(condition=~Q(outcome="transmitted") | ~Q(provider_ref=""),
                                   name="crm_mail_observed_transmission_ref"),
            models.CheckConstraint(condition=~Q(outcome="unknown") | Q(provider_ref=""),
                                   name="crm_mail_unknown_no_provider_ref"),
        ]


class MailSettingsGrant(models.Model):
    """Independent operational-settings permissions, not mailbox-body access."""
    route = models.ForeignKey(MailRoute, on_delete=models.PROTECT)
    access = models.ForeignKey("crm_access.ProjectAccess", on_delete=models.PROTECT)
    read = models.BooleanField(default=False)
    configure = models.BooleanField(default=False)
    routing_read = models.BooleanField(default=False)
    generation = models.PositiveBigIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("route", "access"), name="crm_mail_settings_grant_unique"),
            models.CheckConstraint(condition=Q(read=True) | Q(configure=False, routing_read=False),
                                   name="crm_mail_settings_read_required"),
            models.CheckConstraint(condition=Q(generation__gte=1), name="crm_mail_settings_grant_generation"),
        ]


class MailSenderChoice(models.Model):
    """A trusted qualified same-mailbox sender, not a connection or a selection."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    route = models.ForeignKey(MailRoute, on_delete=models.PROTECT)
    sender_ref = models.CharField(max_length=200)
    sender_address = models.EmailField()
    binding_generation = models.PositiveBigIntegerField()
    enabled = models.BooleanField(default=False)
    generation = models.PositiveBigIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("route", "sender_ref"), name="crm_mail_sender_choice_unique"),
            models.CheckConstraint(condition=Q(generation__gte=1, binding_generation__gte=1),
                                   name="crm_mail_sender_choice_generation"),
        ]


class MailSettingsReceipt(models.Model):
    """Immutable exact routing command receipt, never a provider effect."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    route = models.ForeignKey(MailRoute, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    change_id = models.UUIDField()
    expected_revision = models.PositiveBigIntegerField()
    resulting_revision = models.PositiveBigIntegerField()
    previous_choice = models.ForeignKey(MailSenderChoice, null=True, on_delete=models.PROTECT,
                                        related_name="+")
    selected_choice = models.ForeignKey(MailSenderChoice, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("route", "actor", "change_id"), name="crm_mail_settings_command_unique"),
            models.CheckConstraint(condition=Q(expected_revision__gte=1,
                                               resulting_revision__gt=F("expected_revision")),
                                   name="crm_mail_settings_receipt_revision"),
        ]


class ThreadSummary(models.Model):
    """What the Inbox list shows for one production source: written only by the mail poller.

    The CRM database keeps this much of a mail: sender, subject and a short snippet.
    The body is never stored; the thread view reads it live from the provider. Rows go away with their
    mailbox binding or route (see registry.configure_binding / configure_sender).
    """
    source = models.OneToOneField(ReplySource, on_delete=models.CASCADE, primary_key=True)
    mailbox = models.ForeignKey(Mailbox, on_delete=models.CASCADE)
    sender_name = models.CharField(max_length=200, blank=True, default="")
    sender_email = models.EmailField(max_length=254, blank=True, default="")
    # Set only while the newest message is the mailbox's own: who it waits for, so that "Waiting on them" can name them.
    party_name = models.CharField(max_length=200, blank=True, default="", db_default="")
    party_email = models.EmailField(max_length=254, blank=True, default="", db_default="")
    # Which alias of the mailbox the person wrote to; empty for the account itself. Our own answer keeps it.
    alias = models.EmailField(max_length=254, blank=True, default="", db_default="")
    subject = models.CharField(max_length=240, blank=True, default="")
    snippet = models.CharField(max_length=200, blank=True, default="")
    latest_message_at = models.DateTimeField()
    message_count = models.PositiveIntegerField()
    unread = models.BooleanField(default=False)
    # False: the owner archived or deleted it in the mailbox (production_mail.left_inbox). A new message brings it back.
    in_inbox = models.BooleanField(default=True, db_default=True)

    class Meta:
        indexes = [models.Index(fields=("mailbox", "-latest_message_at"), name="crm_mail_summary_latest")]
        constraints = [models.CheckConstraint(condition=Q(message_count__gte=1, message_count__lte=1000),
                                              name="crm_mail_summary_count_bounded")]


class ThreadDraft(models.Model):
    """Reply drafts for a thread whose latest message is someone else's.

    Drafted from the newest messages read live (the bodies are never stored; the drafts are the owner's own text).
    `source_revision` is the thread revision drafted; a newer message drafts again. `reply_to` is the provider's id of
    the message answered. `provider_draft_id` is the Standard draft's copy in the mailbox's Drafts folder,
    made once per revision and never sent from here.
    """
    id = models.BigAutoField(primary_key=True)
    source = models.OneToOneField(ReplySource, on_delete=models.CASCADE, related_name="drafts")
    source_revision = models.CharField(max_length=200)
    reply_to = models.CharField(max_length=200)
    # An old draft has no verified recipient. Never infer one from a later poll.
    context_sha256 = models.CharField(max_length=64, blank=True, default="")
    tones = models.JSONField()
    withheld = models.JSONField(default=list, blank=True)
    missing = models.JSONField(default=dict, blank=True)
    model = models.CharField(max_length=120)
    created_at = models.DateTimeField(auto_now=True)
    provider_draft_id = models.CharField(max_length=200, blank=True, default="")
    copied_at = models.DateTimeField(null=True, blank=True)
