"""Field history of deals and leads: snapshot before, compare after, write one row.

Values are stored in JSON form: days as ISO dates, a stage by its key. `UNDOABLE` lists the fields an undo may
restore; a row that touched anything else (the stage, which has its own undo, or the follow-up counters, which
record what happened rather than a choice) is history only.
"""
from datetime import date
from decimal import Decimal

from cmdop_crm.access.services import ALIAS

from .models import FieldChange

DATES = frozenset({"closing_on", "next_follow_up_on", "on_hold_until"})
AMOUNTS = frozenset({"commission", "fees"})
# Read and written only under `sales_private`; their values are hidden in the history of anyone without it.
PRIVATE_FIELDS = frozenset({"commission", "fees", "money_currency", "private_notes"})
HIDDEN = "hidden"
DEAL_TRACKED = ("stage", "name", "close_probability", "probability_reason", "budget_band", "area", "product",
                "closing_on", "next_step", "next_follow_up_on", "next_follow_up_reason", "on_hold_until", "on_hold_reason",
                "follow_up_step",
                "unanswered_follow_ups", "commission", "fees", "money_currency", "private_notes")
# A lead's source and person are logged by key and contact id: who released a held lead, and how.
LEAD_TRACKED = ("status", "admission", "admission_reason", "lead_source", "match_binding")
UNDOABLE = frozenset({"name", "close_probability", "probability_reason", "budget_band", "area", "product",
                      "closing_on", "next_step", "next_follow_up_on", "on_hold_until", "on_hold_reason", "status",
                      "commission", "fees", "money_currency", "private_notes"})
# The fields only the owner sets: editing or restoring them needs `sales_final`.
OWNER_FIELDS = frozenset({"next_step"})


def _value(record, field):
    if field == "stage":
        return record.stage.key
    if field == "lead_source":
        return record.lead_source.key if record.lead_source_id else None
    if field == "match_binding":
        return str(record.match_binding.contact_id) if record.match_binding_id else None
    value = getattr(record, field)
    if isinstance(value, Decimal):
        return str(value)
    return value.isoformat() if isinstance(value, date) else value


def decode(field, value):
    if value is None:
        return None
    if field in DATES:
        return date.fromisoformat(value)
    return Decimal(value) if field in AMOUNTS else value


def redact(changes, private):
    """A history row as this reader may see it: private values become "hidden" without the private grant."""
    if private:
        return changes
    return {f: [HIDDEN, HIDDEN] if f in PRIVATE_FIELDS else pair for f, pair in changes.items()}


def snapshot(record):
    fields = DEAL_TRACKED if hasattr(record, "pipeline_id") else LEAD_TRACKED
    return {f: _value(record, f) for f in fields}


def log(*, actor_id, project_id, record, before, reverses=None):
    """Write the fields that changed since `before`; nothing when nothing changed. Returns the row or None."""
    after = snapshot(record)
    changes = {f: [before[f], after[f]] for f in before if before[f] != after[f]}
    if not changes:
        return None
    target = {"deal": record} if hasattr(record, "pipeline_id") else {"lead": record}
    return FieldChange.objects.using(ALIAS).create(project_id=project_id, actor_id=actor_id, changes=changes,
                                                   reverses=reverses, **target)
