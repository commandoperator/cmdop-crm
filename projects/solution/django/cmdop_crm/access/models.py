"""Tenant, project and membership records for scoped application access."""

from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q


class Tenant(models.Model):
    """An organization. Every directory, mail and sales record belongs to exactly one; nothing crosses it."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    # The organization's name as its members see it (Team A, Team B). Unique when set; the trusted provisioning step
    # finds an organization by it.
    display_name = models.CharField(max_length=120, blank=True, null=True, unique=True)
    enabled = models.BooleanField(default=False)
    policy_generation = models.PositiveBigIntegerField(default=1)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(policy_generation__gte=1), name="crm_access_tenant_generation_positive")
        ]


class Project(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    display_name = models.CharField(max_length=160, blank=True, null=True)
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="projects")
    enabled = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("id", "tenant"), name="crm_project_id_tenant"),
        ]


class Membership(models.Model):
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="crm_memberships")
    enabled = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("tenant", "user"), name="crm_access_membership_unique")
        ]


class ProjectAccess(models.Model):
    membership = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="project_access")
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="member_access")
    knowledge_read = models.BooleanField(default=False)
    directory_read = models.BooleanField(default=False)
    directory_create = models.BooleanField(default=False)
    # Authority over shared Contact/Company identity facts seen through this
    # project. Distinct from create and from future project-context edits.
    directory_identity_change = models.BooleanField(default=False)
    # Authority to add or remove project-scoped Contact-Company affiliations.
    directory_relation_change = models.BooleanField(default=False)
    # Native sales: read, change, and final-stage authority (won or lost). Change needs read; final needs change.
    sales_read = models.BooleanField(default=False)
    sales_change = models.BooleanField(default=False)
    sales_final = models.BooleanField(default=False)
    # The owner's private deal fields (commission, fees, private notes): read and write. Needs read.
    sales_private = models.BooleanField(default=False)
    # Policy authority: release a contact restriction after review. Distinct from every edit grant; needs read.
    restriction_release = models.BooleanField(default=False)
    # Channel steward: add or retire a contact's email and phone channels in this project. Needs read.
    channel_change = models.BooleanField(default=False)
    # Ask the project assistant (agent chat). Needs read; the assistant only prepares, it never sends or applies.
    assistant_use = models.BooleanField(default=False)
    # Start and host video calls in this project. Needs read: a call is tied to the project's people.
    calls_use = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("membership", "project"), name="crm_access_project_grant_unique"),
            models.CheckConstraint(condition=Q(directory_create=False) | Q(directory_read=True),
                                   name="crm_directory_create_requires_read"),
            models.CheckConstraint(condition=Q(directory_identity_change=False) | Q(directory_read=True),
                                   name="crm_directory_identity_change_requires_read"),
            models.CheckConstraint(condition=Q(directory_relation_change=False) | Q(directory_read=True),
                                   name="crm_directory_relation_change_requires_read"),
            models.CheckConstraint(condition=Q(sales_change=False) | Q(sales_read=True),
                                   name="crm_sales_change_requires_read"),
            models.CheckConstraint(condition=Q(sales_final=False) | Q(sales_change=True),
                                   name="crm_sales_final_requires_change"),
            models.CheckConstraint(condition=Q(sales_private=False) | Q(sales_read=True),
                                   name="crm_sales_private_requires_read"),
            models.CheckConstraint(condition=Q(restriction_release=False) | Q(directory_read=True),
                                   name="crm_restriction_release_requires_read"),
            models.CheckConstraint(condition=Q(channel_change=False) | Q(directory_read=True),
                                   name="crm_channel_change_requires_read"),
            models.CheckConstraint(condition=Q(assistant_use=False) | Q(directory_read=True),
                                   name="crm_assistant_use_requires_read"),
            models.CheckConstraint(condition=Q(calls_use=False) | Q(directory_read=True),
                                   name="crm_calls_use_requires_read"),
        ]


class KnowledgeBinding(models.Model):
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="knowledge_bindings")
    # Logical external key: the framework Knowledge app is optional and owns
    # Collection. Verify its existence on the same primary when admitting.
    # Never reassign a retained collection UUID to another project.
    collection_id = models.UUIDField(primary_key=True, editable=False)
    enabled = models.BooleanField(default=False)


class ThreadProject(models.Model):
    """Scope binding only, not another chat thread/message store.

    The future host verifies the canonical thread owner and lifecycle before
    provision. A closed binding is terminal; use a fresh thread on switch.
    """

    thread_id = models.UUIDField(primary_key=True, editable=False)
    access = models.ForeignKey(ProjectAccess, on_delete=models.PROTECT, related_name="thread_bindings")
    enabled = models.BooleanField(default=True)
    selection_generation = models.PositiveBigIntegerField(default=1)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(selection_generation__gte=1), name="crm_access_selection_generation_positive")
        ]


class KnowledgeOperatorGrant(models.Model):
    """Explicit private admin collection assignment, independent of chat."""
    access = models.ForeignKey(ProjectAccess, on_delete=models.PROTECT)
    binding = models.ForeignKey(KnowledgeBinding, on_delete=models.PROTECT)
    read = models.BooleanField(default=False)
    author = models.BooleanField(default=False)
    review = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("access", "binding"), name="crm_access_operator_collection_unique"),
            models.CheckConstraint(
                condition=Q(read=True) | Q(author=False, review=False),
                name="crm_access_operator_write_requires_read",
            ),
        ]


class ApiKey(models.Model):
    """A key for the CRM's API, for a person's own tool.

    The kind caps what the key may do, on top of the person's own grants: `read` reads; `write` also changes;
    `admin` also sets owner-only stages and reads private fields. Only the SHA-256 of the secret is kept; the key is
    shown once when issued (`manage.py api_keys issue`) and cannot be read again. A key is switched off, never deleted.
    """
    class Kind(models.TextChoices):
        READ = "read", "Read only"
        WRITE = "write", "Read and write"
        ADMIN = "admin", "Owner admin"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    membership = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="api_keys")
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="api_keys")
    kind = models.CharField(max_length=8, choices=Kind)
    label = models.CharField(max_length=80)
    prefix = models.CharField(max_length=12, unique=True)
    digest = models.CharField(max_length=64)
    enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(kind__in=("read", "write", "admin")), name="crm_api_key_kind"),
            models.CheckConstraint(condition=~Q(label=""), name="crm_api_key_label"),
            models.CheckConstraint(condition=Q(enabled=True, revoked_at__isnull=True) | Q(enabled=False),
                                   name="crm_api_key_revoked_off"),
        ]


class ApiCall(models.Model):
    """One call made with an API key: what was asked and how it ended, never the data."""
    class Outcome(models.TextChoices):
        OK = "ok", "Done"
        REFUSED = "refused", "Refused"
        FAILED = "failed", "Failed"

    id = models.BigAutoField(primary_key=True)
    key = models.ForeignKey(ApiKey, on_delete=models.PROTECT, related_name="calls")
    action = models.CharField(max_length=80)
    outcome = models.CharField(max_length=8, choices=Outcome)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=("key", "at"), name="crm_api_call_key_at")]
        constraints = [models.CheckConstraint(condition=Q(outcome__in=("ok", "refused", "failed")),
                                              name="crm_api_call_outcome")]
