"""The project assistant's threads, runs and event log.

People ask, stop and decide approvals through commands with receipts. A thread is one person's in one project, and
every command and every read checks the person's `assistant_use` grant again. The runner writes back only through
`record`, which checks the run's owner and grant on every call, so a withdrawn grant ends the run at its next event.

The log is the truth: the panel reads "events after seq N" and never gets an event twice. Streamed text deltas that
arrive together are stored as one event.
"""
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from json import dumps
from uuid import UUID

from django.db import router, transaction
from django.db.models import Exists, F, OuterRef
from django.utils import timezone

from cmdop_crm.access.assistant import assistant_grants, lock_assistant_user
from cmdop_crm.access.directory import directory_grants
from cmdop_crm.access.services import ALIAS, AccessUnavailable, _primary
from cmdop_crm.crm.apps.contacts.services import CommandConflict

from . import runner as runners
from .events import TEXT_LIMIT, Event, error, validate
from .models import FOCUS_KINDS, Approval, Command, Proposal, Run, RunRead, Thread
from .models import Event as EventRow

QUESTION_LIMIT = 16 * 1024  # bytes of UTF-8
TITLE_LIMIT = 80
RUN_LIMIT = timedelta(minutes=10)
GRACE = timedelta(minutes=1)
EVENT_PAGE = 500
THREAD_PAGE = 50
RUN_PAGE = 20
# A worker that says nothing for this long is gone, and so is a run that nobody took.
LOST_AFTER = timedelta(seconds=60)
# Runs of one person in one project in 24 hours, and tool calls in one run.
DAY_LIMIT = 50
TOOL_LIMIT = 40
SESSION = re.compile(r"^[A-Za-z0-9-]{8,64}$")


class RunnerUnavailable(Exception):
    """No runner for this thread's engine on this server: the assistant cannot answer here."""


class Busy(Exception):
    """A run is already going in this thread."""


class LimitReached(Exception):
    """This person asked often enough today. `seconds` until the next question."""

    def __init__(self, seconds):
        super().__init__("Limit reached.")
        self.seconds = seconds


class NotPending(Exception):
    """The approval is decided already, or belongs to an earlier turn."""


PROPOSAL_LIMIT = 10


class ProposalRefused(Exception):
    """The run cannot take another proposal: it ended, or it reached its limit."""


@dataclass(frozen=True, slots=True)
class Access:
    use: bool
    runner: str
    engine: str | None


@dataclass(frozen=True, slots=True)
class EventView:
    seq: int
    kind: str
    data: dict


@dataclass(frozen=True, slots=True)
class ApprovalView:
    key: str
    title: str
    decision: str | None


@dataclass(frozen=True, slots=True)
class RunView:
    id: UUID
    thread_id: UUID
    question: str
    state: str
    last_seq: int
    created_at: datetime
    events: tuple = ()
    approvals: tuple = ()


@dataclass(frozen=True, slots=True)
class ThreadCard:
    id: UUID
    title: str
    engine: str
    updated_at: datetime
    active: bool


@dataclass(frozen=True, slots=True)
class ThreadView:
    id: UUID
    title: str
    engine: str
    runs: tuple


@dataclass(frozen=True, slots=True)
class EventPage:
    run_id: UUID
    state: str
    last_seq: int
    events: tuple


@dataclass(frozen=True, slots=True)
class RunInput:
    """What a runner needs to start the engine. Only the runner sees the session id."""
    run_id: UUID
    engine: str
    question: str
    resume_session: str | None
    approval: str | None
    approval_key: str | None = None
    focus_kind: str | None = None


@dataclass(frozen=True, slots=True)
class ProposalView:
    id: UUID
    run_id: UUID
    kind: str
    title: str
    target_kind: str
    target_id: UUID
    payload: dict
    created_at: datetime


def _models_on_primary():
    if any(router.db_for_write(m) != ALIAS for m in (Thread, Run, EventRow, Approval, Command, Proposal)):
        raise AccessUnavailable()


def _digest(*parts):
    return sha256(dumps(list(parts)).encode("utf-8")).hexdigest()


def _scope(actor_id, tenant_id, project_id):
    return dict(actor_id=actor_id, tenant_id=tenant_id, project_id=project_id)


def _own_threads(scope):
    return Thread.objects.using(ALIAS).filter(
        tenant_id=scope["tenant_id"], project_id=scope["project_id"], owner_id=scope["actor_id"])


def _own_runs(scope):
    return Run.objects.using(ALIAS).filter(
        tenant_id=scope["tenant_id"], project_id=scope["project_id"], owner_id=scope["actor_id"])


def _admitted(scope):
    if not assistant_grants(**scope).exists():
        raise AccessUnavailable()


def _receipt(scope, command_id):
    return Command.objects.using(ALIAS).filter(
        project_id=scope["project_id"], actor_id=scope["actor_id"], command_id=command_id).select_related("run").first()


def _title(question):
    line = " ".join(question.split())
    return line if len(line) <= TITLE_LIMIT else line[:TITLE_LIMIT - 1].rstrip() + "…"


def _run_view(run, *, events=(), approvals=()):
    return RunView(id=run.id, thread_id=run.thread_id, question=run.question, state=run.state, last_seq=run.last_seq,
                   created_at=run.created_at, events=tuple(events), approvals=tuple(approvals))


def _events(run, after=0, limit=EVENT_PAGE):
    rows = EventRow.objects.using(ALIAS).filter(run=run, seq__gt=after).order_by("seq")[:limit]
    return tuple(EventView(seq=row.seq, kind=row.kind, data=row.data) for row in rows)


# Reads ---------------------------------------------------------------------------------------------------

def assistant_access(*, actor_id, tenant_id, project_id):
    """Whether this person may ask here, and whether this server has a runner. Needs directory read."""
    _primary()
    _models_on_primary()
    scope = _scope(actor_id, tenant_id, project_id)
    if not directory_grants(**scope).exists():
        raise AccessUnavailable()
    runner = runners.configured()
    ready = runner is not None and runner.ready()
    return Access(use=assistant_grants(**scope).exists(), runner="ready" if ready else "unavailable",
                  engine=runner.engine if ready else None)


def list_threads(*, actor_id, tenant_id, project_id):
    """This person's threads in this project, newest first."""
    _primary()
    _models_on_primary()
    scope = _scope(actor_id, tenant_id, project_id)
    _admitted(scope)
    rows = _own_threads(scope).annotate(
        active=Exists(Run.objects.using(ALIAS).filter(thread=OuterRef("pk"), state=Run.State.RUNNING,
                                                      deadline__gte=timezone.now() - GRACE)),
    ).order_by("-updated_at", "-id")[:THREAD_PAGE]
    return tuple(ThreadCard(id=t.id, title=t.title, engine=t.engine, updated_at=t.updated_at, active=t.active)
                 for t in rows)


def read_thread(*, actor_id, tenant_id, project_id, thread_id):
    """One thread with its latest turns, each with its events and approvals."""
    if not isinstance(thread_id, UUID):
        raise AccessUnavailable()
    _primary()
    _models_on_primary()
    scope = _scope(actor_id, tenant_id, project_id)
    _admitted(scope)
    thread = _own_threads(scope).filter(pk=thread_id).first()
    if thread is None:
        raise AccessUnavailable()
    runs = list(Run.objects.using(ALIAS).filter(thread=thread).order_by("-created_at", "-id")[:RUN_PAGE])[::-1]
    views = []
    for run in runs:
        run = _expire(run)
        approvals = Approval.objects.using(ALIAS).filter(run=run).order_by("id")
        views.append(_run_view(run, events=_events(run), approvals=(
            ApprovalView(key=a.key, title=a.title, decision=a.decision) for a in approvals)))
    return ThreadView(id=thread.id, title=thread.title, engine=thread.engine, runs=tuple(views))


def read_events(*, actor_id, tenant_id, project_id, run_id, after):
    """The run's events after `after`, in order, each exactly once across reads."""
    if not isinstance(run_id, UUID):
        raise AccessUnavailable()
    if type(after) is not int or after < 0:
        raise ValueError("A non-negative sequence number is required.")
    _primary()
    _models_on_primary()
    scope = _scope(actor_id, tenant_id, project_id)
    _admitted(scope)
    run = _own_runs(scope).filter(pk=run_id).first()
    if run is None:
        raise AccessUnavailable()
    run = _expire(run)
    return EventPage(run_id=run.id, state=run.state, last_seq=run.last_seq, events=_events(run, after))


def _expire(run):
    """A running run past its deadline and grace failed: the runner is gone or stuck. With a worker its silence tells sooner."""
    if run.state != Run.State.RUNNING:
        return run
    now, runner = timezone.now(), runners.configured()
    silent = runner is not None and runner.queued and now > (run.beat_at or run.created_at) + LOST_AFTER
    if now <= run.deadline + GRACE and not silent:
        return run
    with transaction.atomic(using=ALIAS):
        run = Run.objects.using(ALIAS).select_for_update().get(pk=run.pk)
        if run.state == Run.State.RUNNING:
            _finish(run, Run.State.FAILED, [error("engine" if silent else "timeout")])
            _stop_later(run)
    return run


# Commands --------------------------------------------------------------------------------------------------

def ask(*, actor_id, tenant_id, project_id, thread_id, question, command_id, focus=None):
    """Ask in a new thread (thread_id None) or the person's own thread. Starts one run.

    `focus` is `(kind, id)` of the record the person has open, or None. It is not checked here: the agent's
    read_focus tool reads it under the person's grants like any other record.
    """
    if not isinstance(command_id, UUID) or (thread_id is not None and not isinstance(thread_id, UUID)):
        raise ValueError("A command UUID is required, and a thread UUID when continuing a thread.")
    if focus is not None and (not isinstance(focus, tuple) or len(focus) != 2 or focus[0] not in FOCUS_KINDS
                              or not isinstance(focus[1], UUID)):
        raise ValueError("Focus is a contact or deal id.")
    if type(question) is not str or not question.strip():
        raise ValueError("A question is required.")
    question = question.strip()
    if len(question.encode("utf-8")) > QUESTION_LIMIT:
        raise ValueError("The question is too long.")
    _primary()
    _models_on_primary()
    scope = _scope(actor_id, tenant_id, project_id)
    digest = _digest("ask", str(thread_id), question, focus and [focus[0], str(focus[1])])
    with transaction.atomic(using=ALIAS):
        lock_assistant_user(**scope)
        receipt = _receipt(scope, command_id)
        if receipt is not None:
            if receipt.action != Command.Action.ASK or receipt.payload_digest != digest:
                raise CommandConflict("Command already used with different input.")
            return _run_view(receipt.run)
        runner = runners.configured()
        if runner is None or not runner.ready():
            raise RunnerUnavailable()
        if thread_id is None:
            thread = Thread.objects.using(ALIAS).create(
                tenant_id=tenant_id, project_id=project_id, owner_id=actor_id, engine=runner.engine,
                title=_title(question))
        else:
            thread = _own_threads(scope).select_for_update().filter(pk=thread_id).first()
            if thread is None:
                raise AccessUnavailable()
            if thread.engine != runner.engine:
                raise RunnerUnavailable()
        run = _start_run(thread, question, runner, focus=focus)
        Command.objects.using(ALIAS).create(project_id=project_id, actor_id=actor_id, command_id=command_id,
                                            action=Command.Action.ASK, payload_digest=digest, run=run)
        return _run_view(run)


def stop(*, actor_id, tenant_id, project_id, run_id, command_id):
    """Ask the runner to stop the person's running run. Stopping a finished run changes nothing."""
    if not isinstance(run_id, UUID) or not isinstance(command_id, UUID):
        raise ValueError("A run UUID and a command UUID are required.")
    _primary()
    _models_on_primary()
    scope = _scope(actor_id, tenant_id, project_id)
    digest = _digest("stop", str(run_id))
    with transaction.atomic(using=ALIAS):
        lock_assistant_user(**scope)
        run = _own_runs(scope).select_for_update().filter(pk=run_id).first()
        if run is None:
            raise AccessUnavailable()
        receipt = _receipt(scope, command_id)
        if receipt is not None:
            if receipt.action != Command.Action.STOP or receipt.payload_digest != digest:
                raise CommandConflict("Command already used with different input.")
            return _run_view(run)
        if run.state == Run.State.RUNNING and not run.stop_requested:
            run.stop_requested = True
            run.save(using=ALIAS, update_fields=("stop_requested",))
            runner = runners.configured()
            if runner is None or (runner.queued and run.claimed_at is None):
                # Nothing else would close it.
                _finish(run, Run.State.STOPPED, [])
            else:
                _stop_later(run)
        Command.objects.using(ALIAS).create(project_id=project_id, actor_id=actor_id, command_id=command_id,
                                            action=Command.Action.STOP, payload_digest=digest, run=run)
        return _run_view(run)


def decide(*, actor_id, tenant_id, project_id, run_id, approval_key, decision, command_id):
    """Allow once or deny an approval of the person's latest finished turn. Allow starts the next run."""
    if not isinstance(run_id, UUID) or not isinstance(command_id, UUID):
        raise ValueError("A run UUID and a command UUID are required.")
    if decision not in Approval.Decision.values:
        raise ValueError("A decision is allow or deny.")
    if type(approval_key) is not str or not 0 < len(approval_key) <= 64:
        raise ValueError("An approval key is required.")
    _primary()
    _models_on_primary()
    scope = _scope(actor_id, tenant_id, project_id)
    digest = _digest("decide", str(run_id), approval_key, decision)
    with transaction.atomic(using=ALIAS):
        lock_assistant_user(**scope)
        run = _own_runs(scope).filter(pk=run_id).first()
        if run is None:
            raise AccessUnavailable()
        thread = Thread.objects.using(ALIAS).select_for_update().get(pk=run.thread_id)
        receipt = _receipt(scope, command_id)
        if receipt is not None:
            if receipt.action != Command.Action.DECIDE or receipt.payload_digest != digest:
                raise CommandConflict("Command already used with different input.")
            return _run_view(receipt.run)
        approval = Approval.objects.using(ALIAS).select_for_update().filter(run=run, key=approval_key).first()
        if approval is None:
            raise AccessUnavailable()
        latest = Run.objects.using(ALIAS).filter(thread=thread).order_by("-created_at", "-id").first()
        if approval.decision is not None or run.state == Run.State.RUNNING or latest.pk != run.pk:
            raise NotPending()
        approval.decision, approval.decided_at = decision, timezone.now()
        result = run
        if decision == Approval.Decision.ALLOW:
            runner = runners.configured()
            if runner is None or not runner.ready() or runner.engine != thread.engine:
                raise RunnerUnavailable()
            asked = run
            result = approval.next_run = _start_run(thread, "", runner, focus=(
                (asked.focus_kind, asked.focus_id) if asked.focus_kind else None))
        approval.save(using=ALIAS, update_fields=("decision", "decided_at", "next_run"))
        Command.objects.using(ALIAS).create(project_id=project_id, actor_id=actor_id, command_id=command_id,
                                            action=Command.Action.DECIDE, payload_digest=digest, run=result)
        return _run_view(result)


def _check_day(thread):
    since = timezone.now() - timedelta(days=1)
    times = list(Run.objects.using(ALIAS).filter(owner_id=thread.owner_id, project_id=thread.project_id, created_at__gt=since)
                 .order_by("-created_at").values_list("created_at", flat=True)[:DAY_LIMIT])
    if len(times) >= DAY_LIMIT:
        raise LimitReached(max(1, int((times[-1] - since).total_seconds()) + 1))


def _start_run(thread, question, runner, focus=None):
    current = Run.objects.using(ALIAS).filter(thread=thread, state=Run.State.RUNNING).first()
    if current is not None and _expire(current).state == Run.State.RUNNING:
        raise Busy()
    _check_day(thread)
    run = Run.objects.using(ALIAS).create(
        thread=thread, tenant_id=thread.tenant_id, project_id=thread.project_id, owner_id=thread.owner_id,
        question=question, deadline=timezone.now() + RUN_LIMIT,
        focus_kind=focus[0] if focus else "", focus_id=focus[1] if focus else None)
    thread.save(using=ALIAS, update_fields=("updated_at",))
    run_id = run.id
    transaction.on_commit(lambda: _dispatch(runner, run_id), using=ALIAS)
    return run


def _dispatch(runner, run_id):
    """Start the engine. A runner that cannot start fails the run at once, so the thread is free again."""
    try:
        runner.start(run_id)
    except Exception:
        with transaction.atomic(using=ALIAS):
            run = Run.objects.using(ALIAS).select_for_update().filter(pk=run_id, state=Run.State.RUNNING).first()
            if run is not None:
                _finish(run, Run.State.FAILED, [error("unavailable")])


def _stop_later(run):
    runner = runners.configured()
    if runner is not None:
        run_id = run.id
        transaction.on_commit(lambda: runner.stop(run_id), using=ALIAS)


# Runner side -------------------------------------------------------------------------------------------------

def run_input(run_id):
    """What the runner needs for a running run, or None when the run is not running or its owner lost the grant."""
    _primary()
    _models_on_primary()
    run = Run.objects.using(ALIAS).select_related("thread").filter(pk=run_id, state=Run.State.RUNNING).first()
    if run is None or not assistant_grants(actor_id=run.owner_id, tenant_id=run.tenant_id,
                                           project_id=run.project_id).exists():
        return None
    approval = Approval.objects.using(ALIAS).filter(next_run=run).first()
    return RunInput(run_id=run.id, engine=run.thread.engine, question=run.question,
                    resume_session=run.thread.engine_session or None, approval=approval.title if approval else None,
                    approval_key=approval.key if approval else None, focus_kind=run.focus_kind or None)


def issue_tool_key(run_id):
    """A fresh key for this running run's calls to CRM's MCP. Only its digest is stored; None if the run ended."""
    _primary()
    _models_on_primary()
    token = secrets.token_urlsafe(32)
    updated = Run.objects.using(ALIAS).filter(pk=run_id, state=Run.State.RUNNING).update(
        tool_key_digest=sha256(token.encode("ascii")).hexdigest())
    return token if updated else None


def tool_scope(token):
    """`(scope, run)` for a tool call: the running run that holds this key, if its owner still holds the grant.

    Tools never take a tenant, project or person from the agent; this is the only source. None for anything else.
    """
    if type(token) is not str or not 20 <= len(token) <= 128:
        return None
    _primary()
    _models_on_primary()
    run = Run.objects.using(ALIAS).filter(
        tool_key_digest=sha256(token.encode("ascii", "replace")).hexdigest(), state=Run.State.RUNNING,
        stop_requested=False, deadline__gte=timezone.now()).first()
    if run is None:
        return None
    scope = _scope(run.owner_id, run.tenant_id, run.project_id)
    return (scope, run) if assistant_grants(**scope).exists() else None


def count_call(run):
    """One more tool call of this run; False when it has had enough."""
    return bool(Run.objects.using(ALIAS).filter(pk=run.pk, tool_calls__lt=TOOL_LIMIT).update(tool_calls=F("tool_calls") + 1))


def read_key(kind, record_id=None):
    """The name of one read, as an approval carries it."""
    return f"{kind}:{record_id}" if record_id else kind


def may_read(run, key):
    """The person allowed this read for the answer in progress: this run, or the turns it continues."""
    while True:
        approval = Approval.objects.using(ALIAS).select_related("run").filter(next_run=run).first()
        if approval is None:
            return False
        if approval.key == key:
            return True
        run = approval.run


def note_read(run, kind, record_id=None, contacts=()):
    """Remember that the run read this record. Never what the record says."""
    RunRead.objects.using(ALIAS).get_or_create(run=run, kind=kind, record_id=record_id,
                                               defaults={"contacts": sorted({str(c) for c in contacts})})


def ask_to_read(run_id, key, title, reason):
    """End the turn with a question to the person. "Allow once" starts the next run, which may read this one record."""
    with transaction.atomic(using=ALIAS):
        run = Run.objects.using(ALIAS).select_for_update().filter(pk=run_id, state=Run.State.RUNNING).first()
        if run is None:
            raise AccessUnavailable()
        _finish(run, Run.State.ANSWERED, [Event("approval.requested", {"id": key, "title": title, "reason": reason})])


def _sources(run, target_kind, target_id, contacts):
    """`(records, mixed)`: what this conversation has read so far, and whether any of it is about somebody else."""
    wanted = {str(c) for c in contacts}
    reads = list(RunRead.objects.using(ALIAS).filter(run__thread_id=run.thread_id).order_by("id"))
    records = {(r.kind, str(r.record_id or "")): None for r in reads}
    mixed = any(r.kind == "obligations" or not (
        (r.kind == target_kind and r.record_id == target_id) or wanted.intersection(r.contacts)) for r in reads)
    return [{"kind": kind, "id": record_id or None} for kind, record_id in records], mixed


def propose(run_id, *, kind, target_kind, target_id, title, payload, contacts=()):
    """Store one proposal of a running run and put a `proposal` event in its log. Applies nothing.

    `contacts` are the people the target is about. The proposal keeps which records the conversation read, and says so when
    one of them belongs to somebody else: a mail can ask for another client's data, and reading and drafting are both allowed.
    """
    if kind not in Proposal.Kind.values or target_kind not in FOCUS_KINDS or not isinstance(target_id, UUID):
        raise ValueError("Invalid proposal.")
    title = " ".join(str(title).split())[:200]
    if not title:
        raise ValueError("Invalid proposal.")
    _primary()
    _models_on_primary()
    with transaction.atomic(using=ALIAS):
        run = Run.objects.using(ALIAS).select_for_update().filter(pk=run_id, state=Run.State.RUNNING).first()
        if run is None or Proposal.objects.using(ALIAS).filter(run=run).count() >= PROPOSAL_LIMIT:
            raise ProposalRefused()
        sources, mixed = _sources(run, target_kind, target_id, contacts)
        proposal = Proposal.objects.using(ALIAS).create(
            run=run, kind=kind, target_kind=target_kind, target_id=target_id, title=title,
            payload=payload | {"sources": sources, "mixed": mixed})
        _append(run, [Event("proposal", {"id": str(proposal.id), "kind": kind, "title": title, "mixed": mixed})])
        return proposal


def read_proposal(*, actor_id, tenant_id, project_id, proposal_id):
    """One of the person's own proposals in this project, for the panel to open the matching CRM command."""
    if not isinstance(proposal_id, UUID):
        raise AccessUnavailable()
    _primary()
    _models_on_primary()
    scope = _scope(actor_id, tenant_id, project_id)
    _admitted(scope)
    row = Proposal.objects.using(ALIAS).filter(
        pk=proposal_id, run__owner_id=actor_id, run__tenant_id=tenant_id, run__project_id=project_id).first()
    if row is None:
        raise AccessUnavailable()
    return ProposalView(id=row.id, run_id=row.run_id, kind=row.kind, title=row.title, target_kind=row.target_kind,
                        target_id=row.target_id, payload=row.payload, created_at=row.created_at)


def use_approval(run_id, key):
    """Use the one-time grant that started this run. True once; False for any other key or a second use."""
    _primary()
    _models_on_primary()
    return bool(Approval.objects.using(ALIAS).filter(
        next_run_id=run_id, next_run__state=Run.State.RUNNING, key=key, decision=Approval.Decision.ALLOW,
        used=False).update(used=True))


def forget_session(run_id):
    """A resumed turn failed before any text: the engine may no longer have the session, so the next turn starts fresh."""
    _primary()
    _models_on_primary()
    run = Run.objects.using(ALIAS).filter(pk=run_id).first()
    if run is not None:
        Thread.objects.using(ALIAS).filter(pk=run.thread_id).update(engine_session="")


def record(run_id, events, *, engine_session=None):
    """Append the engine's events in order; a `done` event finishes the run.

    Returns False when the runner must end the process now: the run is finished, stopped, past its deadline, or
    its owner no longer holds the grant (the run then fails as unavailable).
    """
    events = list(events)
    for event in events:
        if not isinstance(event, Event):
            raise TypeError("Runner events must be assistant events.")
        validate(event.kind, event.data)
    if engine_session is not None and (type(engine_session) is not str or not SESSION.match(engine_session)):
        raise ValueError("Unsafe engine session id.")
    _primary()
    _models_on_primary()
    with transaction.atomic(using=ALIAS):
        run = Run.objects.using(ALIAS).select_for_update().filter(pk=run_id).first()
        if run is None or run.state != Run.State.RUNNING:
            return False
        if not assistant_grants(actor_id=run.owner_id, tenant_id=run.tenant_id, project_id=run.project_id).exists():
            _finish(run, Run.State.FAILED, [error("unavailable")])
            return False
        if timezone.now() > run.deadline:
            _finish(run, Run.State.FAILED, [error("timeout")])
            return False
        if engine_session is not None:
            Thread.objects.using(ALIAS).filter(pk=run.thread_id).update(engine_session=engine_session)
        batch, done = [], None
        for event in _coalesce(events):
            if event.kind == "done":
                done = event.data["state"]
                break
            batch.append(event)
        if done is not None:
            _finish(run, done, batch)
            return False
        _append(run, batch)
        if run.claimed_at is not None:
            run.beat_at = timezone.now()
            run.save(using=ALIAS, update_fields=("beat_at",))
        return not run.stop_requested


def _coalesce(events):
    merged = []
    for event in events:
        last = merged[-1] if merged else None
        if (event.kind == "text.delta" and last is not None and last.kind == "text.delta"
                and len(last.data["text"]) + len(event.data["text"]) <= TEXT_LIMIT):
            merged[-1] = Event("text.delta", {"text": last.data["text"] + event.data["text"]})
        else:
            merged.append(event)
    return merged


def _append(run, events):
    rows = []
    for event in events:
        if event.kind == "approval.requested":
            if len(event.data["id"]) > 64:
                raise ValueError("Approval id is too long.")
            Approval.objects.using(ALIAS).get_or_create(run=run, key=event.data["id"],
                                                        defaults={"title": event.data["title"][:200]})
        run.last_seq += 1
        rows.append(EventRow(run=run, seq=run.last_seq, kind=event.kind, data=event.data))
    EventRow.objects.using(ALIAS).bulk_create(rows)
    run.save(using=ALIAS, update_fields=("last_seq",))


def _finish(run, state, events):
    state = getattr(state, "value", state)  # a Run.State member is not a plain str for the event check
    _append(run, [*events, Event("done", {"state": state})])
    run.state, run.finished_at, run.tool_key_digest = state, timezone.now(), ""
    run.save(using=ALIAS, update_fields=("state", "finished_at", "tool_key_digest"))
