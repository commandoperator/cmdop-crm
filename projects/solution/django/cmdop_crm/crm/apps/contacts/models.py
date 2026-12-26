"""Native directory identities, project visibility and durable creation evidence."""
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q


class Identity(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    tenant = models.ForeignKey("crm_access.Tenant", on_delete=models.PROTECT)
    name = models.CharField(max_length=255)
    version = models.PositiveBigIntegerField(default=1)

    class Meta:
        abstract = True
        constraints = [
            models.UniqueConstraint(fields=("id", "tenant"), name="dir_%(class)s_id_tenant"),
            models.CheckConstraint(condition=~Q(name="") & Q(version__gte=1), name="dir_%(class)s_name_version"),
        ]


class Contact(Identity):
    # Set by a merge: this record's links went to that contact; an undo clears it.
    merged_into = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    # The person asked to be erased (cmdop_crm.crm.erasure): an empty row that nothing shows or fills again.
    erased_at = models.DateTimeField(null=True, blank=True)


class Company(Identity):
    pass


class ProjectBinding(models.Model):
    tenant = models.ForeignKey("crm_access.Tenant", on_delete=models.PROTECT)
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    enabled = models.BooleanField(default=True)
    version = models.PositiveBigIntegerField(default=1)

    class Meta:
        abstract = True
        constraints = [
            models.UniqueConstraint(fields=("id", "project"), name="dir_%(class)s_id_project"),
            models.CheckConstraint(condition=Q(version__gte=1), name="dir_%(class)s_version_positive"),
        ]


class ContactProject(ProjectBinding):
    contact = models.ForeignKey(Contact, on_delete=models.PROTECT)

    class Meta(ProjectBinding.Meta):
        constraints = [
            *ProjectBinding.Meta.constraints,
            models.UniqueConstraint(fields=("project", "contact"), name="directory_project_contact"),
        ]


class CompanyProject(ProjectBinding):
    company = models.ForeignKey(Company, on_delete=models.PROTECT)

    class Meta(ProjectBinding.Meta):
        constraints = [
            *ProjectBinding.Meta.constraints,
            models.UniqueConstraint(fields=("project", "company"), name="directory_project_company"),
        ]


class Affiliation(models.Model):
    """One project-scoped Contact-Company edge. Removal clears `active`; the row and its history stay."""
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    contact_binding = models.ForeignKey(ContactProject, on_delete=models.PROTECT)
    company_binding = models.ForeignKey(CompanyProject, on_delete=models.PROTECT)
    active = models.BooleanField(default=True)
    version = models.PositiveBigIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("contact_binding", "company_binding"), name="directory_affiliation_unique"),
            models.CheckConstraint(condition=Q(version__gte=1), name="directory_affiliation_version_positive"),
        ]


class DirectoryCreation(models.Model):
    """One row is both the command receipt and the create audit event."""
    class Kind(models.TextChoices):
        CONTACT = "contact", "Contact"
        COMPANY = "company", "Company"

    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    kind = models.CharField(max_length=12, choices=Kind)
    command_id = models.UUIDField()
    payload_digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)
    contact = models.OneToOneField(Contact, on_delete=models.PROTECT, null=True)
    company = models.OneToOneField(Company, on_delete=models.PROTECT, null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "actor", "kind", "command_id"), name="directory_create_command"),
            models.CheckConstraint(
                condition=(
                    Q(kind="contact", contact__isnull=False, company__isnull=True)
                    | Q(kind="company", contact__isnull=True, company__isnull=False)
                ),
                name="directory_create_binding_kind",
            ),
        ]


class DirectoryIdentityRevision(models.Model):
    """Command receipt and audit event for one shared-identity change seen through a project."""
    class Kind(models.TextChoices):
        CONTACT = "contact", "Contact"
        COMPANY = "company", "Company"

    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    kind = models.CharField(max_length=12, choices=Kind)
    command_id = models.UUIDField()
    payload_digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)
    contact = models.ForeignKey(Contact, on_delete=models.PROTECT, null=True)
    company = models.ForeignKey(Company, on_delete=models.PROTECT, null=True)
    from_version = models.PositiveBigIntegerField()
    to_version = models.PositiveBigIntegerField()
    previous_name = models.CharField(max_length=255)
    name = models.CharField(max_length=255)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "actor", "kind", "command_id"),
                                    name="directory_identity_command"),
            models.CheckConstraint(
                condition=(
                    Q(kind="contact", contact__isnull=False, company__isnull=True)
                    | Q(kind="company", contact__isnull=True, company__isnull=False)
                ),
                name="directory_identity_revision_kind",
            ),
            models.CheckConstraint(
                condition=Q(from_version__gte=1, to_version=F("from_version") + 1)
                & ~Q(name="") & ~Q(name=F("previous_name")),
                name="directory_identity_revision_step",
            ),
        ]


class DirectoryPresenceChange(models.Model):
    """Command receipt and audit event: a record was removed from a project, or brought back (presence.py)."""
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    kind = models.CharField(max_length=12, choices=DirectoryCreation.Kind)
    command_id = models.UUIDField()
    payload_digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)
    contact = models.ForeignKey(Contact, on_delete=models.PROTECT, null=True)
    company = models.ForeignKey(Company, on_delete=models.PROTECT, null=True)
    present = models.BooleanField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "actor", "kind", "command_id"), name="directory_presence_command"),
            models.CheckConstraint(
                condition=(Q(kind="contact", contact__isnull=False, company__isnull=True)
                           | Q(kind="company", contact__isnull=True, company__isnull=False)),
                name="directory_presence_kind"),
        ]


class Note(models.Model):
    """A person's own words beside a record of one project (notes.py). Never edited; taken off, and back, by `removed_at`.

    The record is named by kind and id: a lead and a deal belong to an app that a deployment may not have, and no record is ever deleted.
    """
    class Kind(models.TextChoices):
        CONTACT = "contact", "Contact"
        COMPANY = "company", "Company"
        LEAD = "lead", "Lead"
        DEAL = "deal", "Deal"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    tenant = models.ForeignKey("crm_access.Tenant", on_delete=models.PROTECT)
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    kind = models.CharField(max_length=12, choices=Kind)
    record_id = models.UUIDField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    text = models.TextField()
    command_id = models.UUIDField()
    created_at = models.DateTimeField(auto_now_add=True)
    removed_at = models.DateTimeField(null=True, blank=True)
    removed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "author", "command_id"), name="directory_note_command"),
            models.CheckConstraint(condition=Q(kind__in=("contact", "company", "lead", "deal")) & ~Q(text=""), name="directory_note_kind"),
        ]
        indexes = [models.Index(fields=("project", "kind", "record_id", "-created_at"), name="directory_note_record")]


class DirectoryRelationChange(models.Model):
    """Command receipt and audit event for one affiliation add or remove in a project."""
    class Action(models.TextChoices):
        ADD = "add", "Add"
        REMOVE = "remove", "Remove"

    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    command_id = models.UUIDField()
    payload_digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)
    affiliation = models.ForeignKey(Affiliation, on_delete=models.PROTECT)
    action = models.CharField(max_length=8, choices=Action)
    from_version = models.PositiveBigIntegerField()
    to_version = models.PositiveBigIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "actor", "command_id"), name="directory_relation_command"),
            models.CheckConstraint(
                condition=Q(action__in=("add", "remove")) & Q(to_version__gte=1)
                & Q(to_version=F("from_version") + 1),
                name="directory_relation_change_step",
            ),
        ]


class ContactRestriction(models.Model):
    """One contact-wide suppression flag in one tenant (do not contact, do not follow up).

    `blocked` stays null until an ordered source observation arrives: unknown never clears.
    Only `observe_restriction`, the reviewed `release_restriction` and a person's own `mark_restriction` write it.
    """
    class Flag(models.TextChoices):
        CONTACT = "contact", "Do not contact"
        FOLLOW_UP = "followup", "Do not follow up"

    tenant = models.ForeignKey("crm_access.Tenant", on_delete=models.PROTECT)
    contact = models.ForeignKey(Contact, on_delete=models.PROTECT)
    flag = models.CharField(max_length=12, choices=Flag)
    source_position = models.PositiveBigIntegerField(default=0)
    source_blocked = models.BooleanField(null=True)
    blocked = models.BooleanField(null=True)
    needs_review = models.BooleanField(default=False)
    revision = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("tenant", "contact", "flag"), name="directory_restriction_flag"),
            models.CheckConstraint(condition=Q(flag__in=("contact", "followup")), name="directory_restriction_kind"),
        ]


class RestrictionObservation(models.Model):
    """Ordered source evidence for one flag. The reason is private and never leaves through a read."""
    restriction = models.ForeignKey(ContactRestriction, on_delete=models.PROTECT, related_name="observations")
    position = models.PositiveBigIntegerField()
    value = models.BooleanField(null=True)
    reason = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("restriction", "position"), name="directory_restriction_position"),
            models.CheckConstraint(condition=Q(position__gte=1), name="directory_restriction_position_positive"),
        ]


class RestrictionRelease(models.Model):
    """Command receipt and audit of one reviewed release, at the restriction's exact revision."""
    restriction = models.ForeignKey(ContactRestriction, on_delete=models.PROTECT, related_name="releases")
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    command_id = models.UUIDField()
    payload_digest = models.CharField(max_length=64)
    evidence = models.TextField()
    from_revision = models.PositiveBigIntegerField()
    to_revision = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "actor", "command_id"), name="directory_release_command"),
            models.UniqueConstraint(fields=("restriction", "to_revision"), name="directory_release_revision"),
            models.CheckConstraint(condition=Q(to_revision=F("from_revision") + 1) & ~Q(evidence=""),
                                   name="directory_release_step"),
        ]


class RestrictionMark(models.Model):
    """Command receipt and audit: a person set "do not contact" by hand, or took their own mark back."""
    restriction = models.ForeignKey(ContactRestriction, on_delete=models.PROTECT, related_name="marks")
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    command_id = models.UUIDField()
    blocked = models.BooleanField()
    # What the flag said before a mark; taking the mark back returns to it.
    previous = models.BooleanField(null=True)
    to_revision = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "actor", "command_id"), name="directory_mark_command"),
            models.UniqueConstraint(fields=("restriction", "to_revision"), name="directory_mark_revision"),
        ]


class ContactChannel(models.Model):
    """One email or phone of a contact, exposed in one project only.

    `value` keeps what was supplied. `lookup` is a comparison form (email with its domain lowercased; phone only as an
    explicit E.164 number) and is null for an unresolved phone. A match never links or merges people: two contacts may
    hold the same address. A channel is never deleted or edited; it is retired and a new one added.
    """
    class Kind(models.TextChoices):
        EMAIL = "email", "Email"
        PHONE = "phone", "Phone"

    class Source(models.TextChoices):
        OPERATOR = "operator", "Operator"
        IMPORT = "import", "Import"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    tenant = models.ForeignKey("crm_access.Tenant", on_delete=models.PROTECT)
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    contact = models.ForeignKey(Contact, on_delete=models.PROTECT, related_name="channels")
    kind = models.CharField(max_length=8, choices=Kind)
    value = models.CharField(max_length=320)
    lookup = models.CharField(max_length=320, null=True)
    source = models.CharField(max_length=10, choices=Source)
    enabled = models.BooleanField(default=True)
    revision = models.PositiveBigIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(Q(kind__in=("email", "phone")), Q(source__in=("operator", "import")), ~Q(value=""), ~Q(lookup=""),
                                     Q(revision__gte=1)), name="directory_channel_valid"),
            models.UniqueConstraint(fields=("project", "contact", "kind", "lookup"),
                                    condition=Q(enabled=True, lookup__isnull=False), name="directory_channel_lookup"),
            models.UniqueConstraint(fields=("project", "contact", "kind", "value"),
                                    condition=Q(enabled=True, lookup__isnull=True), name="directory_channel_unresolved"),
        ]


class ChannelCommand(models.Model):
    """Command receipt and audit of one channel add or retire."""
    class Action(models.TextChoices):
        ADD = "add", "Add"
        RETIRE = "retire", "Retire"

    channel = models.ForeignKey(ContactChannel, on_delete=models.PROTECT, related_name="commands")
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    action = models.CharField(max_length=8, choices=Action)
    command_id = models.UUIDField()
    payload_digest = models.CharField(max_length=64)
    to_revision = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "actor", "command_id"), name="directory_channel_command"),
            models.UniqueConstraint(fields=("channel", "to_revision"), name="directory_channel_revision"),
            models.CheckConstraint(condition=Q(action__in=("add", "retire")) & Q(to_revision__gte=1),
                                   name="directory_channel_command_valid"),
        ]


class ContactMerge(models.Model):
    """Command receipt and audit of one merge of two contacts. Undone at most once."""
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    command_id = models.UUIDField()
    payload_digest = models.CharField(max_length=64)
    survivor = models.ForeignKey(Contact, on_delete=models.PROTECT, related_name="+")
    merged = models.ForeignKey(Contact, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    undone_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+")
    undone_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "actor", "command_id"), name="directory_merge_command"),
            models.CheckConstraint(condition=~Q(survivor=F("merged")), name="directory_merge_two"),
            models.CheckConstraint(condition=Q(undone_by__isnull=True, undone_at__isnull=True)
                                   | Q(undone_by__isnull=False, undone_at__isnull=False), name="directory_merge_undo"),
        ]


class MergeStep(models.Model):
    """One field a merge changed on one row, with its value before and after, so an undo restores it exactly."""
    merge = models.ForeignKey(ContactMerge, on_delete=models.PROTECT, related_name="steps")
    position = models.PositiveIntegerField()
    model = models.CharField(max_length=64)  # app_label.ModelName
    row = models.CharField(max_length=64)  # the row's primary key, as text
    field = models.CharField(max_length=64)
    before = models.JSONField(null=True)
    after = models.JSONField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("merge", "position"), name="directory_merge_step")]
