"""Shared CRM scope value types, independent of Django and optional Knowledge.

These are internal immutable observations, not authenticated principals,
permission tokens or proof of thread ownership. The admitted host and
current primary access services must establish those facts. Keep collection
grants separate from generic project scope.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True, slots=True)
class ProjectScope:
    actor_id: str
    workspace_id: str
    project_id: str
    thread_id: UUID
    selection_generation: int
    policy_generation: int
    # Native account stamps observed on the same primary as the grant.
    # These are not a universal monotonic account epoch.
    account_updated_at: datetime | None = None
    tokens_valid_after: datetime | None = None

    def __post_init__(self) -> None:
        if (any(type(v) is not str or not v.strip() or len(v) > 128
                for v in (self.actor_id, self.workspace_id, self.project_id))
                or type(self.thread_id) is not UUID
                or any(type(v) is not int or v < 1
                       for v in (self.selection_generation, self.policy_generation))
                or any(v is not None and (type(v) is not datetime or v.utcoffset() is None)
                       for v in (self.account_updated_at, self.tokens_valid_after))):
            raise ValueError("Invalid trusted knowledge scope")


@dataclass(frozen=True, slots=True)
class ProjectReadGrant:
    scope: ProjectScope
    collections: frozenset[UUID]

    def __post_init__(self) -> None:
        if (type(self.scope) is not ProjectScope or type(self.collections) is not frozenset
                or len(self.collections) > 1000 or any(type(v) is not UUID for v in self.collections)):
            raise ValueError("Invalid trusted knowledge read grant")
