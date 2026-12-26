"""Native Leads and Deals: project-scoped records, configured pipelines and the stage audit.

Pipelines,
stages, lead statuses and option keys are consumer configuration rows or keys, never code. Cross-record edges
are tied to one project by composite foreign keys added in the migration (`sales_*`), so PostgreSQL itself
refuses a lead, deal, participant or stage that mixes projects or pipelines.
"""
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q


class Pipeline(models.Model):
    """One configured pipeline of a project (Realty: Buyers, Sellers, Developers, Referral partners)."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    tenant = models.ForeignKey("crm_access.Tenant", on_delete=models.PROTECT)
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    key = models.SlugField(max_length=64)
    name = models.CharField(max_length=120)
    position = models.PositiveSmallIntegerField(default=0)
    enabled = models.BooleanField(default=True)
    # [[min_probability, max_gap_days], ...], highest first: the longest an open deal may go without contact.
    follow_up_bands = models.JSONField(default=list, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "key"), name="sales_pipeline_key"),
            models.UniqueConstraint(fields=("id", "project"), name="sales_pipeline_id_project"),
            models.CheckConstraint(condition=~Q(key="") & ~Q(name=""), name="sales_pipeline_named"),
        ]


class Stage(models.Model):
    """One configured stage of a pipeline. `outcome` marks the final stages; `weight` feeds the forecast.

    `owner_only` marks a stage only the owner sets (the `sales_final` grant), open or final: a deal enters or leaves it
    only on the owner's move. Final stages also ask for a confirmation; an owner-only open stage does not.
    `contact_type` is the sales type a person earns by reaching this stage (lead, prospect, client); blank earns none.
    """
    class ContactType(models.TextChoices):
        LEAD = "lead", "Lead"
        PROSPECT = "prospect", "Prospect"
        CLIENT = "client", "Client"

    class Outcome(models.TextChoices):
        OPEN = "open", "Open"
        WON = "won", "Won"
        LOST = "lost", "Lost"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    pipeline = models.ForeignKey(Pipeline, on_delete=models.PROTECT, related_name="stages")
    key = models.SlugField(max_length=64)
    name = models.CharField(max_length=120)
    position = models.PositiveSmallIntegerField(default=0)
    outcome = models.CharField(max_length=8, choices=Outcome, default=Outcome.OPEN)
    weight = models.PositiveSmallIntegerField(default=0)
    owner_only = models.BooleanField(default=False)
    contact_type = models.CharField(max_length=8, choices=ContactType, blank=True, default="")
    # The follow-up rule (followups.py): gaps in days, one per follow-up done here, then a repeating gap or none.
    follow_up_days = models.JSONField(default=list, blank=True)
    follow_up_every = models.PositiveSmallIntegerField(null=True, blank=True)
    # Dated touches counted from the day the deal closed: [{"key": "anniversary", "after": 365, "every": 365},
    # {"key": "referral_ask", "after": 90}]. The nearer of these and the gap rule is the next follow-up.
    follow_up_dates = models.JSONField(default=list, blank=True)
    # Where mail moves a deal from here: the stage key after a one-to-one message is sent, and after they reply.
    # Blank stays put. Only an open, unarchived, not owner-only stage of the same pipeline is a target.
    after_sent = models.SlugField(max_length=64, blank=True, default="")
    after_reply = models.SlugField(max_length=64, blank=True, default="")
    # The owner's "remove": no deal may sit here; it stays for history and is no longer a target.
    archived = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("pipeline", "key"), name="sales_stage_key"),
            models.UniqueConstraint(fields=("id", "pipeline"), name="sales_stage_id_pipeline"),
            models.CheckConstraint(condition=Q(weight__lte=100), name="sales_stage_weight_percent"),
            models.CheckConstraint(condition=Q(outcome__in=("open", "won", "lost")), name="sales_stage_outcome"),
            models.CheckConstraint(condition=~Q(key="") & ~Q(name=""), name="sales_stage_named"),
        ]


class Brand(models.Model):
    """A brand a project answers under, with the address its replies go from.

    One project may carry several (two trade names of one business). The address is the deployment's,
    set when the mailbox is connected; blank means the brand cannot send yet.
    """
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    key = models.SlugField(max_length=64)
    name = models.CharField(max_length=120)
    sending_address = models.EmailField(blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "key"), name="sales_brand_key"),
            models.CheckConstraint(condition=~Q(key="") & ~Q(name=""), name="sales_brand_named"),
        ]


class LeadSource(models.Model):
    """Where a lead can come from, and what that decides.

    The source sets the brand, the mailbox a reply goes from and the reply standard. `sender` says which mailbox:
    the brand's, the one the lead arrived in, or one decided per lead (by property or listing; held when unclear).
    `replies` says what a lead gets: a draft, no reply (intake only), or a place on the timeline (Calendly, Zoom).
    The reply standard is the owner's wording; a draft uses it first. Autopilot is off until the owner turns it on.
    """
    class Sender(models.TextChoices):
        BRAND = "brand", "The brand's mailbox"
        ARRIVED = "arrived", "The mailbox it arrived in"
        PER_LEAD = "per_lead", "Decided per lead"

    class Replies(models.TextChoices):
        DRAFT = "draft", "A draft reply"
        NONE = "none", "No reply, intake only"
        TIMELINE = "timeline", "On the timeline only"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    key = models.SlugField(max_length=64)
    name = models.CharField(max_length=160)
    position = models.PositiveSmallIntegerField(default=0)
    brand = models.ForeignKey(Brand, on_delete=models.PROTECT, null=True, blank=True)
    sender = models.CharField(max_length=8, choices=Sender, default=Sender.BRAND)
    bcc = models.EmailField(blank=True, default="")
    replies = models.CharField(max_length=8, choices=Replies, default=Replies.DRAFT)
    reply_standard = models.TextField(blank=True, default="")
    autopilot = models.BooleanField(default=False)
    enabled = models.BooleanField(default=True)
    # Markets this source's leads never enter the CRM from (for example a country the business does not serve); compared case-blind.
    excluded_markets = models.JSONField(default=list, blank=True)
    # The pipeline a ready lead from this source opens in; blank leaves it to the operator (by form type).
    pipeline_key = models.SlugField(max_length=64, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "key"), name="sales_lead_source_key"),
            models.CheckConstraint(condition=~Q(key="") & ~Q(name=""), name="sales_lead_source_named"),
            models.CheckConstraint(condition=Q(sender__in=("brand", "arrived", "per_lead")),
                                   name="sales_lead_source_sender"),
            models.CheckConstraint(condition=Q(replies__in=("draft", "none", "timeline")),
                                   name="sales_lead_source_replies"),
            models.CheckConstraint(condition=~Q(sender="brand") | Q(brand__isnull=False) | ~Q(replies="draft"),
                                   name="sales_lead_source_brand_sender"),
            models.CheckConstraint(condition=Q(autopilot=False) | Q(replies="draft", enabled=True),
                                   name="sales_lead_source_autopilot"),
        ]


class IntakeActor(models.Model):
    """The deployment's service account that acts on ready leads in one project.

    A user with an address under `.invalid` (no mail is ever delivered, so no sign-in code or Google account reaches
    it) and no password. It works through the same commands as a person, under its own grants: sales read and change,
    directory read, create and channel change. Never final or owner-only stages, never a rename, merge or send.
    """
    project = models.OneToOneField("crm_access.Project", on_delete=models.PROTECT, primary_key=True)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)


class SourceKey(models.Model):
    """Import identity: tenant + source collection + page. Absent for natively created records."""
    source_collection = models.CharField(max_length=120, null=True, blank=True)
    source_page = models.CharField(max_length=120, null=True, blank=True)

    class Meta:
        abstract = True


class LiveDeals(models.Manager):
    """Every read, sweep and board sees these: a deal opened by mistake and taken back is in none of them."""

    def get_queryset(self):
        return super().get_queryset().filter(voided_at__isnull=True)


class Deal(SourceKey):
    objects = LiveDeals()
    every = models.Manager()  # with the voided ones: erasing a person only

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    tenant = models.ForeignKey("crm_access.Tenant", on_delete=models.PROTECT)
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    name = models.CharField(max_length=255)
    pipeline = models.ForeignKey(Pipeline, on_delete=models.PROTECT)
    stage = models.ForeignKey(Stage, on_delete=models.PROTECT)
    version = models.PositiveBigIntegerField(default=1)
    # Dates the desk and the forecast read.
    next_follow_up_on = models.DateField(null=True, blank=True)
    # Why that day, when a dated touch set it (a `follow_up_dates` key such as "anniversary"); blank for the gap rule.
    next_follow_up_reason = models.CharField(max_length=32, blank=True, default="")
    # A pause over the stage, not a stage: the deal keeps its stage and comes back on this day (sales.set_on_hold).
    on_hold_until = models.DateField(null=True, blank=True)
    on_hold_reason = models.CharField(max_length=160, blank=True, default="")
    # Follow-ups done on the current stage, and one-to-one follow-ups sent since they last answered.
    follow_up_step = models.PositiveIntegerField(default=0)
    unanswered_follow_ups = models.PositiveIntegerField(default=0)
    closing_on = models.DateField(null=True, blank=True)
    qualified_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    # Written by the operator only; no automation writes it.
    next_step = models.TextField(blank=True, default="")
    stage_evidence = models.TextField(blank=True, default="")
    outcome_reason = models.CharField(max_length=64, blank=True, default="")
    # Realty attributes the sales screens show ; keys come from configuration.
    budget_band = models.CharField(max_length=64, blank=True, default="")
    close_probability = models.PositiveSmallIntegerField(null=True, blank=True)
    probability_reason = models.TextField(blank=True, default="")
    product = models.JSONField(default=list, blank=True)
    area = models.CharField(max_length=64, blank=True, default="")
    # The owner's private fields: read and written only under `sales_private`; no other read returns them.
    commission = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    fees = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    money_currency = models.CharField(max_length=3, blank=True, default="")
    private_notes = models.TextField(blank=True, default="")
    # Its inquiry was turned into a deal by mistake (services.undo_convert). The row stays for the receipts.
    voided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("id", "project"), name="sales_deal_id_project"),
            models.UniqueConstraint(fields=("tenant", "source_collection", "source_page"), name="sales_deal_source",
                                    condition=Q(source_page__isnull=False)),
            models.CheckConstraint(condition=~Q(name="") & Q(version__gte=1), name="sales_deal_name_version"),
            models.CheckConstraint(condition=Q(close_probability__isnull=True) | Q(close_probability__lte=100),
                                   name="sales_deal_probability_percent"),
            models.CheckConstraint(condition=Q(source_page__isnull=True, source_collection__isnull=True)
                                   | Q(source_page__isnull=False, source_collection__isnull=False),
                                   name="sales_deal_source_pair"),
        ]
        indexes = [models.Index(fields=("project", "next_follow_up_on"), name="sales_deal_follow_up")]


class Lead(SourceKey):
    """An incoming request. Its intake fields are evidence of the submission and never edit a contact."""
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    tenant = models.ForeignKey("crm_access.Tenant", on_delete=models.PROTECT)
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    name = models.CharField(max_length=255, blank=True, default="")
    received_at = models.DateTimeField()
    status = models.CharField(max_length=64)
    source = models.CharField(max_length=64, blank=True, default="")
    version = models.PositiveBigIntegerField(default=1)
    # Durable producer event key: the same submission twice is one lead.
    intake_key = models.CharField(max_length=200, null=True, blank=True)
    contact_binding = models.ForeignKey("crm_contacts.ContactProject", on_delete=models.PROTECT, null=True, blank=True)
    deal = models.ForeignKey(Deal, on_delete=models.PROTECT, null=True, blank=True, related_name="leads")
    owner = models.ForeignKey("crm_access.Membership", on_delete=models.PROTECT, null=True, blank=True)
    next_step_on = models.DateField(null=True, blank=True)
    intake_email = models.CharField(max_length=320, blank=True, default="")
    intake_phone = models.CharField(max_length=64, blank=True, default="")
    intake_company = models.CharField(max_length=255, blank=True, default="")
    form = models.CharField(max_length=160, blank=True, default="")
    message = models.TextField(blank=True, default="")
    ad_consent = models.BooleanField(null=True, blank=True)
    # Where the person wants the answer (email, phone, telegram, whatsapp) and their handle there. The CRM never writes there.
    contact_channel = models.CharField(max_length=16, blank=True, default="", db_default="")
    contact_handle = models.CharField(max_length=200, blank=True, default="", db_default="")
    # What else the form asked, as short named texts, e.g. {"country": "DE"}. Shown as facts, never interpreted.
    details = models.JSONField(blank=True, default=dict, db_default=models.Value({}, models.JSONField()))
    # An answer somebody prepared elsewhere, moved in with the lead. A person copies or opens it; the CRM never sends it.
    reply_subject = models.CharField(max_length=200, blank=True, default="", db_default="")
    reply_text = models.TextField(blank=True, default="", db_default="")
    # Who wrote it, a person or a program, in words the reader sees; and when it came here.
    reply_author = models.CharField(max_length=120, blank=True, default="", db_default="")
    reply_prepared_at = models.DateTimeField(null=True, blank=True)
    # The person asked to be erased (cmdop_crm.crm.erasure): the row stays empty, so that an import does not bring them back.
    erased_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True, default="")
    # Admission: what the engine decided when the lead came in. Nothing is created from it here.
    # ready: a known source and one clear person (or nobody, a new person); held: waits for the owner, with why.
    lead_source = models.ForeignKey(LeadSource, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    admission = models.CharField(max_length=8, choices=[("ready", "Ready"), ("held", "Held for review")],
                                 blank=True, default="")
    admission_reason = models.CharField(max_length=24, blank=True, default="")
    match_binding = models.ForeignKey("crm_contacts.ContactProject", on_delete=models.PROTECT, null=True, blank=True,
                                      related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("id", "project"), name="sales_lead_id_project"),
            models.UniqueConstraint(fields=("project", "intake_key"), name="sales_lead_intake_key",
                                    condition=Q(intake_key__isnull=False)),
            models.UniqueConstraint(fields=("tenant", "source_collection", "source_page"), name="sales_lead_source",
                                    condition=Q(source_page__isnull=False)),
            models.CheckConstraint(condition=~Q(status="") & Q(version__gte=1), name="sales_lead_status_version"),
            models.CheckConstraint(condition=Q(source_page__isnull=True, source_collection__isnull=True)
                                   | Q(source_page__isnull=False, source_collection__isnull=False),
                                   name="sales_lead_source_pair"),
            models.CheckConstraint(condition=(Q(admission="held") & ~Q(admission_reason=""))
                                   | (Q(admission__in=("", "ready")) & Q(admission_reason="")),
                                   name="sales_lead_admission"),
        ]
        indexes = [models.Index(fields=("project", "status", "-received_at"), name="sales_lead_queue")]


ROLES = ("client", "family", "lawyer", "banker", "cbi_agent", "developer_contact", "other_agent",
         "other_person", "person", "referrer")


class DealParticipant(models.Model):
    """A directory contact's role on a deal. One contact may hold several roles; removal clears `active`."""
    class Role(models.TextChoices):
        CLIENT = "client", "Client"
        FAMILY = "family", "Spouse and family"
        LAWYER = "lawyer", "Lawyer"
        BANKER = "banker", "Banker"
        CBI_AGENT = "cbi_agent", "CBI agent"
        DEVELOPER_CONTACT = "developer_contact", "Developer contact"
        OTHER_AGENT = "other_agent", "Other agent"
        OTHER_PERSON = "other_person", "Other person"
        PERSON = "person", "Person"
        REFERRER = "referrer", "Referred by"

    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    deal = models.ForeignKey(Deal, on_delete=models.PROTECT, related_name="participants")
    contact_binding = models.ForeignKey("crm_contacts.ContactProject", on_delete=models.PROTECT)
    role = models.CharField(max_length=24, choices=Role)
    active = models.BooleanField(default=True)
    version = models.PositiveBigIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("deal", "contact_binding", "role"), name="sales_participant_role"),
            models.CheckConstraint(condition=Q(role__in=ROLES), name="sales_participant_role_known"),
            models.CheckConstraint(condition=Q(version__gte=1), name="sales_participant_version"),
        ]


class StageChange(models.Model):
    """Command receipt and audit row for one stage move. The evidence is required; an undo is its own row."""
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    deal = models.ForeignKey(Deal, on_delete=models.PROTECT, related_name="stage_changes")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    command_id = models.UUIDField()
    payload_digest = models.CharField(max_length=64)
    from_stage = models.ForeignKey(Stage, on_delete=models.PROTECT, related_name="+", null=True)
    to_stage = models.ForeignKey(Stage, on_delete=models.PROTECT, related_name="+")
    from_version = models.PositiveBigIntegerField()
    to_version = models.PositiveBigIntegerField()
    evidence = models.TextField()
    reverses = models.OneToOneField("self", on_delete=models.PROTECT, null=True, blank=True, related_name="reversed_by")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "actor", "command_id"), name="sales_stage_change_command"),
            models.CheckConstraint(condition=Q(from_version__gte=1, to_version=F("from_version") + 1),
                                   name="sales_stage_change_versions"),
            models.CheckConstraint(condition=~Q(evidence=""), name="sales_stage_change_evidence"),
            models.CheckConstraint(condition=Q(from_stage__isnull=True) | ~Q(from_stage=F("to_stage")),
                                   name="sales_stage_change_moves"),
        ]


class SalesCommand(models.Model):
    """Command receipt and audit row for lead status, convert, follow-up and on-hold changes."""
    class Kind(models.TextChoices):
        LEAD_STATUS = "lead_status", "Lead status"
        CONVERT = "convert", "Convert lead"
        UNCONVERT = "unconvert", "Take a conversion back"
        ATTACH = "attach", "Link a lead to an open deal"
        FOLLOW_UP = "follow_up", "Next follow-up"
        ON_HOLD = "on_hold", "On hold"
        CONTACT = "contact", "One-to-one contact"
        EDIT = "edit", "Edit deal fields"
        UNDO = "undo", "Undo a field change"
        RELEASE = "release", "Release a held lead"

    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    kind = models.CharField(max_length=16, choices=Kind)
    command_id = models.UUIDField()
    payload_digest = models.CharField(max_length=64)
    lead = models.ForeignKey(Lead, on_delete=models.PROTECT, null=True, related_name="+")
    deal = models.ForeignKey(Deal, on_delete=models.PROTECT, null=True, related_name="+")
    from_version = models.PositiveBigIntegerField()
    to_version = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "actor", "kind", "command_id"), name="sales_command_key"),
            models.CheckConstraint(condition=Q(from_version__gte=1, to_version=F("from_version") + 1),
                                   name="sales_command_versions"),
            models.CheckConstraint(condition=Q(kind__in=("lead_status", "convert", "unconvert", "attach", "follow_up", "on_hold", "contact", "edit", "undo",
                                                          "release")),
                                   name="sales_command_kind"),
            models.CheckConstraint(
                condition=(Q(kind__in=("lead_status", "release"), lead__isnull=False, deal__isnull=True)
                           | Q(kind__in=("convert", "unconvert", "attach"), lead__isnull=False, deal__isnull=False)
                           | Q(kind__in=("follow_up", "on_hold", "contact", "edit"), lead__isnull=True,
                               deal__isnull=False)
                           | Q(kind="undo", lead__isnull=True, deal__isnull=False)
                           | Q(kind="undo", lead__isnull=False, deal__isnull=True)),
                name="sales_command_target"),
        ]


class FieldChange(models.Model):
    """History of one record: who or what changed which fields, when, and from what.

    Every sales writer adds a row, the intake account and the follow-up rules included; nothing edits or deletes one.
    `changes` is `{field: [before, after]}` in JSON form (days as ISO dates). An undo is a row of its own that
    `reverses` the one it restores; a change is undone at most once.
    """
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    deal = models.ForeignKey(Deal, on_delete=models.PROTECT, null=True, related_name="field_changes")
    lead = models.ForeignKey(Lead, on_delete=models.PROTECT, null=True, related_name="field_changes")
    changes = models.JSONField()
    reverses = models.OneToOneField("self", on_delete=models.PROTECT, null=True, related_name="reversed_by")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(deal__isnull=False, lead__isnull=True)
                                   | Q(deal__isnull=True, lead__isnull=False), name="sales_field_change_record"),
            models.CheckConstraint(condition=~Q(changes={}), name="sales_field_change_nonempty"),
        ]
        indexes = [models.Index(fields=("deal", "-created_at"), name="sales_field_change_deal"),
                   models.Index(fields=("lead", "-created_at"), name="sales_field_change_lead")]


CHOICE_FIELDS = ("budget_band", "area", "product")


class FieldChoice(models.Model):
    """One choice of a deal field in one project. Once a field has any, its value comes from them.

    A choice is never deleted: a retired one (`enabled=False`) stays on the deals that hold it, and its key never
    changes; the label does.
    """
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    field = models.CharField(max_length=32)
    key = models.CharField(max_length=64)
    label = models.CharField(max_length=120)
    position = models.PositiveSmallIntegerField(default=0)
    enabled = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "field", "key"), name="sales_choice_key"),
            models.CheckConstraint(condition=Q(field__in=CHOICE_FIELDS), name="sales_choice_field"),
            models.CheckConstraint(condition=~Q(key="") & ~Q(label=""), name="sales_choice_named"),
        ]


class SchemaChange(models.Model):
    """Command receipt and history of one owner change to the schema: a stage, a pipeline or a choice.

    `changes` is `{field: [before, after]}`; a new row has `created` set and before values of None. An undo is a
    row of its own that `reverses` the one it restores, at most once.
    """
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    command_id = models.UUIDField()
    payload_digest = models.CharField(max_length=64)
    model = models.CharField(max_length=64)
    row = models.CharField(max_length=64)
    created = models.BooleanField(default=False)
    changes = models.JSONField()
    reverses = models.OneToOneField("self", on_delete=models.PROTECT, null=True, related_name="reversed_by")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "actor", "command_id"), name="sales_schema_command"),
            models.CheckConstraint(condition=~Q(changes={}), name="sales_schema_change_nonempty"),
        ]


class EngineEvent(models.Model):
    """One thing that happened, for the apps that follow the engine.

    Read in order from a cursor (`id`). Facts only: a kind, the row it is about and when; never mail text or a name.
    `dedupe` makes each event once: a lead once, a reply once per thread revision, a follow-up once per due day.
    `route` is set on mail events, which only readers of that mail route see.
    """
    class Kind(models.TextChoices):
        NEW_LEAD = "new_lead", "New lead"
        REPLY_RECEIVED = "reply_received", "Reply received"
        FOLLOW_UP_DUE = "follow_up_due", "Follow-up due"
        STAGE_PROPOSAL = "stage_proposal", "Stage proposal"  # reserved: no proposals are made yet

    id = models.BigAutoField(primary_key=True)
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    kind = models.CharField(max_length=16, choices=Kind)
    ref = models.CharField(max_length=64)
    dedupe = models.CharField(max_length=80)
    # The mail route's id, not a key: mail is optional per profile and sales is not.
    route_id = models.UUIDField(null=True)
    occurred_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "kind", "dedupe"), name="sales_event_once"),
            models.CheckConstraint(condition=Q(kind__in=("new_lead", "reply_received", "follow_up_due",
                                                         "stage_proposal")), name="sales_event_kind"),
            models.CheckConstraint(condition=Q(kind="reply_received", route_id__isnull=False)
                                   | (~Q(kind="reply_received") & Q(route_id__isnull=True)), name="sales_event_route"),
        ]


class IntakeBinding(models.Model):
    """The one project a lead intake's database role writes to. `crm_intake_store` asks here; the deployment's own step sets it."""
    role = models.CharField(max_length=63, primary_key=True)
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)


class EraseRequest(models.Model):
    """The site asks to erase the person of one lead, by its key: their account there is gone. Nothing happens by itself:
    a person runs `erase_requested`, which shows what would go first. `crm_intake_erase` writes the row."""
    class Outcome(models.TextChoices):
        ERASED = "erased"
        NO_LEAD = "no_lead"  # it never came; its key stays closed

    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    intake_key = models.CharField(max_length=200)
    requested_at = models.DateTimeField()
    done_at = models.DateTimeField(null=True, blank=True)
    outcome = models.CharField(max_length=16, choices=Outcome.choices, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["project", "intake_key"], name="crm_sales_erase_once")]


class Snooze(models.Model):
    """One person hides one item of their lists until a day ("remind me Monday").

    `item` is the list's own id: "mail:<source>", "deals:<deal>" or "lead:<lead>". On `until` it comes back at the
    top. Cleared snoozes keep their row (`cleared`); a new snooze of the same item replaces the live one.
    """
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    item = models.CharField(max_length=80)
    until = models.DateField()
    cleared = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "actor", "item"), condition=Q(cleared=False),
                                    name="sales_snooze_live"),
        ]


class LeadDraft(models.Model):
    """The current reply drafts of one lead: Short, Standard and Warm from `drafts.py`.

    `digest` is what they were drafted from (the lead, its source's standard, the rules); a change drafts again.
    `tones` is `{tone: body}`, an empty body for a withheld tone. `provider_draft_id` is the copy of the Standard
    draft in the brand mailbox's Drafts folder; it is made once and never sent from here.
    """
    id = models.BigAutoField(primary_key=True)
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    lead = models.OneToOneField(Lead, on_delete=models.PROTECT, related_name="drafts")
    digest = models.CharField(max_length=64)
    basis = models.CharField(max_length=8)
    sender = models.EmailField(blank=True, default="")
    tones = models.JSONField()
    withheld = models.JSONField(default=list, blank=True)
    missing = models.JSONField(default=dict, blank=True)
    model = models.CharField(max_length=120)
    created_at = models.DateTimeField(auto_now=True)
    provider_draft_id = models.CharField(max_length=200, blank=True, default="")
    copied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(basis__in=("standard", "example", "material")),
                                   name="sales_lead_draft_basis"),
        ]
