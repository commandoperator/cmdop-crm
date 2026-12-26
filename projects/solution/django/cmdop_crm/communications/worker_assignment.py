"""Independent, trusted host assignment for one phase of a selected worker occurrence.

The host authenticates the executing worker independently of the selector. Its
non-database lease pins the exact human assignment, target and worker occurrence
across the local transaction or the bounded adapter call. A host without that
capability must decline. No resolver, worker job or provider is installed here.
"""
from collections.abc import Callable
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from uuid import UUID

from django.db import connections

from .drafts import ReplyTarget
from .intents import IntentUnavailable
from .models import SendIntent
from .registry import ALIAS


@dataclass(frozen=True, slots=True, repr=False)
class WorkerSelection:
    phase: str
    intent_id: UUID
    ticket_id: UUID
    actor_id: str
    tenant_id: UUID
    project_id: UUID
    source_id: UUID
    revision_id: UUID
    worker_id: UUID
    attempt_id: UUID | None


@dataclass(frozen=True, slots=True, repr=False)
class SelectedWorkerBinding:
    scope: WorkerSelection
    assignment_id: UUID
    target: ReplyTarget
    hold: Callable[[], AbstractContextManager[bool]]


class AssignmentLost(IntentUnavailable):
    """Authenticated original worker observed withdrawal of the resolved assignment."""


@contextmanager
def worker_assignment(*, host, phase, intent_id, worker_id, attempt_id=None):
    db = connections[ALIAS]
    if (db.in_atomic_block or not db.get_autocommit() or type(intent_id) is not UUID
            or type(worker_id) is not UUID or not worker_id.int
            or (phase != "claim" and type(attempt_id) is not UUID)):
        raise IntentUnavailable()
    rows = SendIntent.objects.using(ALIAS).filter(pk=intent_id)
    if phase != "claim":
        rows = rows.filter(attempt__pk=attempt_id, attempt__worker_id=worker_id)
    hint = rows.values_list("ticket_id", "actor_id", "source__mailbox__tenant_id",
                            "source__route__project_id", "source_id", "revision_id").first()
    if hint is None or host is None:
        raise IntentUnavailable()
    ticket_id, actor_id, tenant_id, project_id, source_id, revision_id = hint
    scope = WorkerSelection(phase, intent_id, ticket_id, str(actor_id), tenant_id,
                            project_id, source_id, revision_id, worker_id, attempt_id)
    try:
        binding = host.resolve_worker(scope)
        if (type(binding) is not SelectedWorkerBinding or type(binding.scope) is not WorkerSelection
                or binding.scope != scope or type(binding.assignment_id) is not UUID
                or not binding.assignment_id.int or type(binding.target) is not ReplyTarget
                or binding.target.source_id != source_id or binding.target.nylas is None
                or not callable(binding.hold)):
            raise IntentUnavailable()
        with binding.hold() as current:
            if db.in_atomic_block or not db.get_autocommit():
                raise IntentUnavailable()
            if current is False:
                raise AssignmentLost()
            if current is not True:
                raise IntentUnavailable()
            yield binding
    except TimeoutError:
        raise IntentUnavailable() from None
