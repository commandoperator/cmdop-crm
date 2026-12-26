"""The neutral event contract between the assistant runner and the chat panel.

Every engine's output is translated into these kinds before anything is stored or streamed. Events carry display
text, step titles from CRM's own tool map, fixed error codes and counts. They never carry tool inputs or outputs,
file paths, engine error text, prompts, engine ids or the engine's session id. `events.schema.json` is the
published form.

Text: `text.delta` appends to the answer being written; `text` is a whole segment sent only when it was not streamed.
So the answer is the concatenation of every `text.delta` and `text` in order, each part exactly once.
Steps: ids are local to the run (s1, s2, ...).
Approval: a turn that needs approval ends with `approval.requested`; "Allow once" is a command that records a one-time
grant and starts the next turn. No run waits open for a person.
"""
from dataclasses import dataclass, field

STATUS_STATES = ("running", "retrying")
DONE_STATES = ("answered", "stopped", "failed")
ERROR_CODES = ("signed_out", "refused_tool", "engine", "timeout", "unavailable", "output", "limit")
ERROR_TEXT = {
    "signed_out": "The server agent is signed out. An administrator signs it in on the server.",
    "refused_tool": "The agent tried to use something outside the CRM's own tools, so the run was stopped.",
    "engine": "The agent could not finish this answer. Retry, or edit the question.",
    "timeout": "The agent took too long, so the run was stopped.",
    "unavailable": "The assistant is not available here.",
    "output": "The agent's output could not be read, so the run was stopped.",
    "limit": "This answer reached its limit, so it was stopped. Ask a narrower question.",
}
PROPOSAL_KINDS = ("reply_draft", "follow_up_date", "stage_move", "note")

# kind -> {field: type}; every field is required and no other field is allowed.
SHAPES = {
    "status": {"state": str},
    "text.delta": {"text": str},
    "text": {"text": str},
    "step.started": {"id": str, "title": str},
    "step.finished": {"id": str, "ok": bool},
    "approval.requested": {"id": str, "title": str, "reason": str},
    # `mixed`: the conversation also read records of somebody else than the one this proposal is for.
    "proposal": {"id": str, "kind": str, "title": str, "mixed": bool},
    "usage": {"input_tokens": int, "output_tokens": int},
    "error": {"code": str, "message": str},
    "done": {"state": str},
}
CHOICES = {("status", "state"): STATUS_STATES, ("done", "state"): DONE_STATES, ("error", "code"): ERROR_CODES,
           ("proposal", "kind"): PROPOSAL_KINDS}
TEXT_LIMIT = 100_000


@dataclass(frozen=True, slots=True)
class Event:
    kind: str
    data: dict = field(default_factory=dict)

    def __post_init__(self):
        validate(self.kind, self.data)


def validate(kind, data):
    shape = SHAPES.get(kind)
    if shape is None:
        raise ValueError("Unknown event kind.")
    if not isinstance(data, dict) or set(data) != set(shape):
        raise ValueError(f"Event {kind} has the wrong fields.")
    for name, typ in shape.items():
        value = data[name]
        if type(value) is not typ:
            raise ValueError(f"Event {kind}.{name} has the wrong type.")
        if typ is str and len(value) > TEXT_LIMIT:
            raise ValueError(f"Event {kind}.{name} is too long.")
        if typ is int and value < 0:
            raise ValueError(f"Event {kind}.{name} is negative.")
        allowed = CHOICES.get((kind, name))
        if allowed is not None and value not in allowed:
            raise ValueError(f"Event {kind}.{name} is not an allowed value.")


def error(code):
    return Event("error", {"code": code, "message": ERROR_TEXT[code]})


def schema():
    """The JSON Schema of one event, as published in events.schema.json."""
    json_type = {str: "string", bool: "boolean", int: "integer"}
    variants = []
    for kind, shape in SHAPES.items():
        props = {}
        for name, typ in shape.items():
            prop = {"type": json_type[typ]}
            if typ is str:
                prop["maxLength"] = TEXT_LIMIT
            if typ is int:
                prop["minimum"] = 0
            if (kind, name) in CHOICES:
                prop["enum"] = list(CHOICES[(kind, name)])
            props[name] = prop
        variants.append({
            "type": "object", "additionalProperties": False, "required": ["kind", "data"],
            "properties": {"kind": {"const": kind}, "data": {
                "type": "object", "additionalProperties": False, "required": list(shape), "properties": props}},
        })
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "crm-assistant-event",
            "title": "CRM assistant event", "oneOf": variants}
