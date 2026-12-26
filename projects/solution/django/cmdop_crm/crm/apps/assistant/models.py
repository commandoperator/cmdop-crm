"""Assistant threads, runs and their ordered event log, per project and per person.

The event log is the record of what the person saw. A thread belongs to one person in one project; nobody else reads
it, an administrator included, through these services. The engine's session id is kept only to resume the next turn
and is never serialized or streamed.
"""
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q

from .events import SHAPES

ENGINES = ("claude", "codex")
FOCUS_KINDS = ("contact", "deal", "lead", "thread")  # a thread is a mail conversation
PROPOSAL_KINDS = ("reply_draft", "follow_up_date", "stage_move", "note")
RUN_STATES = ("running", "answered", "stopped", "failed")


class Thread(models.Model):
    class Engine(models.TextChoices):
        CLAUDE = "claude", "Claude Code"
        CODEX = "codex", "Codex"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    tenant = models.ForeignKey("crm_access.Tenant", on_delete=models.PROTECT)
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    engine = models.CharField(max_length=8, choices=Engine.choices)
    # Kept only to resume the engine on the next turn. Never serialized, logged or streamed.
    engine_session = models.CharField(max_length=64, blank=True, default="")
    title = models.CharField(max_length=160)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("id", "tenant", "project", "owner"), name="assistant_thread_scope"),
            models.CheckConstraint(condition=Q(Q(engine__in=ENGINES), ~Q(title="")), name="assistant_thread_valid"),
        ]


class Run(models.Model):
    """One turn: one engine process. At most one is running in a thread."""

    class State(models.TextChoices):
        RUNNING = "running", "Running"
        ANSWERED = "answered", "Answered"
        STOPPED = "stopped", "Stopped"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    thread = models.ForeignKey(Thread, on_delete=models.PROTECT, related_name="runs")
    tenant = models.ForeignKey("crm_access.Tenant", on_delete=models.PROTECT)
    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    # The person's question as asked. Blank for a turn that continues after an approval.
    question = models.TextField(blank=True)
    state = models.CharField(max_length=8, choices=State.choices, default=State.RUNNING)
    stop_requested = models.BooleanField(default=False)
    last_seq = models.PositiveIntegerField(default=0)
    deadline = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True)
    # SHA-256 of the run's key for CRM's MCP. The key itself lives only in the run's 0600 MCP config; cleared at the end.
    tool_key_digest = models.CharField(max_length=64, blank=True, default="")
    # The record the person had open when asking ("Agent sees"). The read_focus tool rechecks its grant.
    focus_kind = models.CharField(max_length=8, blank=True, default="")
    focus_id = models.UUIDField(null=True)
    # Taken by the worker (queue.py), and its last sign of life. Both stay empty where Django runs the engine itself.
    claimed_at = models.DateTimeField(null=True)
    beat_at = models.DateTimeField(null=True)
    tool_calls = models.PositiveIntegerField(default=0)
    # The worker's last stored report. A repeated one, after a lost answer, is not stored twice.
    reports = models.PositiveIntegerField(default=0)
    # Which model answered, in the provider's own words. Empty until it has said so.
    model = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("thread",), condition=Q(state="running"), name="assistant_one_active_run"),
            models.UniqueConstraint(fields=("tool_key_digest",), condition=~Q(tool_key_digest=""),
                                    name="assistant_run_tool_key"),
            models.CheckConstraint(
                condition=Q(Q(focus_kind="", focus_id__isnull=True), Q(focus_kind__in=FOCUS_KINDS, focus_id__isnull=False),
                            _connector="OR"),
                name="assistant_run_focus"),
            models.CheckConstraint(condition=Q(state__in=RUN_STATES), name="assistant_run_state"),
            models.CheckConstraint(
                condition=Q(Q(state="running", finished_at__isnull=True),
                            Q(~Q(state="running"), finished_at__isnull=False), _connector="OR"),
                name="assistant_run_finished"),
        ]


class RunRead(models.Model):
    """What a run read, without what it said: for the person's question "what did it look at" and for the warning on a
    proposal that uses another client's records."""

    run = models.ForeignKey(Run, on_delete=models.PROTECT, related_name="reads")
    kind = models.CharField(max_length=11)
    record_id = models.UUIDField(null=True)
    # The contacts the record is about, as strings. Empty for the list of duties, which is about many.
    contacts = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("run", "kind", "record_id"), nulls_distinct=False, name="assistant_run_read"),
            models.CheckConstraint(
                condition=Q(Q(kind="obligations", record_id__isnull=True), Q(kind__in=FOCUS_KINDS, record_id__isnull=False),
                            _connector="OR"), name="assistant_run_read_valid"),
        ]


class Event(models.Model):
    run = models.ForeignKey(Run, on_delete=models.PROTECT, related_name="events")
    seq = models.PositiveIntegerField()
    kind = models.CharField(max_length=24)
    data = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("run", "seq"), name="assistant_event_seq"),
            models.CheckConstraint(condition=Q(Q(seq__gte=1), Q(kind__in=tuple(SHAPES))), name="assistant_event_valid"),
        ]


class Approval(models.Model):
    """An approval the agent asked for. "Allow once" records the decision and starts the next run."""

    class Decision(models.TextChoices):
        ALLOW = "allow", "Allow once"
        DENY = "deny", "Deny"

    run = models.ForeignKey(Run, on_delete=models.PROTECT, related_name="approvals")
    key = models.CharField(max_length=64)
    title = models.CharField(max_length=200)
    decision = models.CharField(max_length=5, choices=Decision.choices, null=True)
    decided_at = models.DateTimeField(null=True)
    # The run that continues after "Allow once". The grant it carries is used at most once.
    next_run = models.OneToOneField(Run, on_delete=models.PROTECT, null=True, related_name="continues")
    used = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("run", "key"), name="assistant_approval_key"),
            models.CheckConstraint(
                condition=Q(Q(decision__isnull=True, decided_at__isnull=True, next_run__isnull=True, used=False),
                            Q(decision="deny", decided_at__isnull=False, next_run__isnull=True, used=False),
                            Q(decision="allow", decided_at__isnull=False, next_run__isnull=False),
                            _connector="OR"),
                name="assistant_approval_decided"),
        ]


class Command(models.Model):
    """A receipt for each person's command, so a retried request does the work once."""

    class Action(models.TextChoices):
        ASK = "ask", "Ask"
        STOP = "stop", "Stop"
        DECIDE = "decide", "Decide"

    project = models.ForeignKey("crm_access.Project", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    command_id = models.UUIDField()
    action = models.CharField(max_length=8, choices=Action.choices)
    payload_digest = models.CharField(max_length=64)
    run = models.ForeignKey(Run, on_delete=models.PROTECT, related_name="commands")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "actor", "command_id"), name="assistant_command"),
            models.CheckConstraint(condition=Q(action__in=("ask", "stop", "decide")), name="assistant_command_valid"),
        ]


class Proposal(models.Model):
    """A change the agent prepared. Nothing is applied: the person opens it and applies it through the CRM's own
    command, which checks the grant, the record's version and idempotency again."""

    class Kind(models.TextChoices):
        REPLY_DRAFT = "reply_draft", "Reply draft"
        FOLLOW_UP_DATE = "follow_up_date", "Follow-up date"
        STAGE_MOVE = "stage_move", "Stage move"
        NOTE = "note", "Note"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    run = models.ForeignKey(Run, on_delete=models.PROTECT, related_name="proposals")
    kind = models.CharField(max_length=16, choices=Kind.choices)
    target_kind = models.CharField(max_length=8)
    target_id = models.UUIDField()
    title = models.CharField(max_length=200)
    # Kind-specific fields: text, a day, a stage key with evidence and the deal version it was prepared on.
    payload = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(Q(kind__in=PROPOSAL_KINDS), Q(target_kind__in=FOCUS_KINDS), ~Q(title="")),
                                   name="assistant_proposal_valid"),
        ]
