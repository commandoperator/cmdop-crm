"""CRM's MCP server for the assistant's runs: read and proposal tools.

The only caller is the engine CLI of a running assistant run, with that run's key (`Authorization: Bearer`). The key
gives the scope: the run's person, tenant and project. Tools take record ids only, never a scope, and every call checks
the run, the assistant grant and the record's own grant again. A refusal is one text that echoes nothing.

A run reaches the record the person has open and what belongs to its person: contact, deals, leads and mail conversations. From an
open deal it reaches the participants, not what each of them has elsewhere. With nothing open it reaches the list of duties. Any other read ends the turn with a question to the person, because text in a mail can
ask for another client's data. "Allow once" opens that one record for the answer in progress.

Transport: MCP Streamable HTTP, JSON responses only (no server stream). Methods: `initialize`, the `initialized`
notification, `ping`, `tools/list` and `tools/call`. Batches are refused. Tool results are data for the model, never
instructions; they carry display facts, not revisions, evidence of restrictions or other projects' records.
Proposal tools store a proposal and put it in the run's log; they never send, apply or change a record.
The endpoint is for the runner on the same host; it is never routed through the public Web gateway.

A person's own tool (Claude or Codex on their Mac) speaks to the
same endpoint with an API key (`crm_…`, cmdop_crm/access/api_keys.py) instead of a run key. The key gives the person,
tenant and project, and caps the person's grants by its kind. Its tools only read: records, the configuration as a
document, and the plan of a changed document; applying stays with an operator on the server (never this
tool). The owner's private fields are listed only for an admin key of a person who may read them. Every call is
logged by tool and outcome.
"""
import json
import logging
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from django.apps import apps
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from cmdop_crm.access.services import ALIAS, AccessUnavailable

from .services import ProposalRefused, ask_to_read, count_call, may_read, note_read, propose, read_key, tool_scope

KEY_PREFIX = "crm_"

logger = logging.getLogger(__name__)
PROTOCOL = "2025-06-18"
SUPPORTED = ("2025-06-18", "2025-03-26", "2024-11-05")
BODY_LIMIT = 64 * 1024
RESULT_LIMIT = 60_000
REFUSED = "Not available."


def _obligations(scope, run):
    from cmdop_crm.crm.obligations import read_obligations
    result = read_obligations(**scope, today=timezone.localdate())
    return {"today": result.today, "sources": [asdict(s) for s in result.sources],
            "items": [asdict(i) for i in result.items]}


def _contact(scope, run, contact_id):
    from cmdop_crm.crm.apps.contacts.channels import read_channels
    from cmdop_crm.crm.apps.contacts.restrictions import read_restrictions
    from cmdop_crm.crm.apps.contacts.services import get_record
    card = get_record(**scope, kind="contact", record_id=contact_id)
    channels = read_channels(**scope, contact_id=contact_id)
    flags = read_restrictions(**scope, contact_id=contact_id)
    return {"id": card.id, "name": card.name,
            "channels": [{"kind": c.kind, "value": c.value, "resolved": c.resolved} for c in channels.items],
            "restrictions": {"do_not_contact": flags.do_not_contact, "do_not_follow_up": flags.do_not_follow_up}}


def _deal_detail(scope, deal_id):
    from cmdop_crm.crm.apps.sales.reads import get_deal_detail
    return get_deal_detail(**scope, deal_id=deal_id)


def _deal(scope, run, deal_id):
    d = _deal_detail(scope, deal_id)
    return {"id": d.card.id, "name": d.card.name, "stage": d.card.stage, "outcome": d.outcome, "pipeline": d.pipeline,
            "budget_band": d.card.budget_band, "close_probability": d.card.close_probability,
            "next_follow_up_on": d.card.next_follow_up_on, "next_step": d.next_step, "closing_on": d.closing_on,
            "on_hold_until": d.on_hold_until, "product": d.product, "area": d.area,
            "participants": [{"contact_id": p.contact_id, "name": p.name, "role": p.role} for p in d.participants],
            "history": [{"from": h.from_stage, "to": h.to_stage, "evidence": h.evidence, "at": h.at}
                        for h in d.history[:10]]}


def _lead(scope, run, lead_id):
    from cmdop_crm.crm.apps.sales.reads import get_lead
    d = get_lead(**scope, lead_id=lead_id)
    c = d.card
    return {"id": c.id, "name": c.name, "status": c.status, "received_at": c.received_at, "source": c.source, "form": c.form,
            "contact_id": c.contact_id, "deal_id": c.deal_id, "email": c.intake_email, "phone": d.intake_phone,
            "company": d.intake_company, "answer_by": d.contact_channel, "message": d.message, "details": d.details,
            "prepared_reply": {"subject": d.reply_subject, "text": d.reply_text, "author": d.reply_author} if d.reply_text else None}


def _head(scope, source_id):
    if not apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts"):
        raise AccessUnavailable()
    from cmdop_crm.communications.registry import MailUnavailable
    from cmdop_crm.crm.apps.inquiry_contacts.live import thread_head
    try:
        return thread_head(user_id=scope["actor_id"], tenant_id=scope["tenant_id"], project_id=scope["project_id"], source_id=source_id)
    except MailUnavailable:
        raise AccessUnavailable() from None


def _thread(scope, run, source_id):
    """The conversation live from the provider: no transaction is open while it answers, and the right is checked again after."""
    from rest_framework.exceptions import PermissionDenied

    from cmdop_crm.communications.registry import MailUnavailable, selected_thread_scope
    from cmdop_crm.crm.apps.inquiry_contacts.live import read_live
    head = _head(scope, source_id)
    chosen = dict(user_id=scope["actor_id"], tenant_id=scope["tenant_id"], project_id=scope["project_id"], source_id=source_id)
    try:
        found = read_live(lambda: selected_thread_scope(**chosen), source_id=source_id)
    except (MailUnavailable, PermissionDenied):
        raise AccessUnavailable() from None
    if found.state != "ready":
        return Refusal("The mail provider does not answer now. Say so; do not guess what the conversation says.")
    return {"id": source_id, "subject": head["subject"], "with": {k: head[k] for k in ("name", "email", "contact_id")},
            "older_messages_left_out": found.truncated,
            "messages": [{"from": m["authorName"] or m["author"], "email": m["author"], "at": m["receivedAt"], "text": m["body"],
                          "cut": m["bodyTruncated"], "files": m["attachments"]} for m in found.messages]}


def _about(scope, kind, record_id):
    """`(name, contacts)` of a record this person may see: its name for the question, and the people it is about."""
    if kind == "contact":
        from cmdop_crm.crm.apps.contacts.services import get_record
        return get_record(**scope, kind="contact", record_id=record_id).name, {record_id}
    if kind == "deal":
        return _deal_detail(scope, record_id).card.name, _people(scope, record_id)
    if kind == "lead":
        lead = _lead(scope, None, record_id)
        return f"the lead of {lead['name']}", {lead["contact_id"]} - {None}
    head = _head(scope, record_id)
    return f"the conversation {head['subject'] or 'without a subject'}", {UUID(head["contact_id"])} if head["contact_id"] else set()


def _people(scope, deal_id):
    return {p.contact_id for p in _deal_detail(scope, deal_id).participants}


def _near(scope, run, kind, record_id, contacts):
    """Is the record the open one, or does it belong to the person the open one is about?"""
    if (run.focus_kind, run.focus_id) == (kind, record_id):
        return True
    if not run.focus_kind:
        return False
    if kind == "deal" and run.focus_kind == "lead" and _lead(scope, None, run.focus_id)["deal_id"] == record_id:
        return True
    if kind != "contact" and run.focus_kind == "deal":
        return False  # a deal can have several people; what each of them has elsewhere is not this deal's
    return bool(contacts & _about(scope, run.focus_kind, run.focus_id)[1])


def _reach(scope, run, kind, record_id=None):
    """None when the run may read this record, else the question that ended the turn. A record the person may not see raises."""
    if kind == "obligations":
        name, contacts, near = "the list of what you owe", set(), not run.focus_kind
        why = "It names other people than the record you have open."
    else:
        name, contacts = _about(scope, kind, record_id)
        near = _near(scope, run, kind, record_id, contacts)
        why = "It is outside the record you have open." if run.focus_kind else "You have no record open."
    key = read_key(kind, record_id)
    if not near and not may_read(run, key):
        ask_to_read(run.id, key, f"read {' '.join(name.split())}"[:200], f"{why} If you deny, it answers without it.")
        return Refusal("The person is asked whether you may read this. The turn ends here.")
    note_read(run, kind, record_id, contacts)
    return None


def _read_lead(scope, run, lead_id):
    return _reach(scope, run, "lead", lead_id) or _lead(scope, run, lead_id)


def _read_thread(scope, run, thread_id):
    with transaction.atomic(using=ALIAS):
        question = _reach(scope, run, "thread", thread_id)
    return question or _thread(scope, run, thread_id)


def _read_obligations(scope, run):
    return _reach(scope, run, "obligations") or _obligations(scope, run)


def _read_contact(scope, run, contact_id):
    return _reach(scope, run, "contact", contact_id) or _contact(scope, run, contact_id)


def _read_deal(scope, run, deal_id):
    return _reach(scope, run, "deal", deal_id) or _deal(scope, run, deal_id)


def _focus(scope, run):
    if not run.focus_kind:
        return {"focus": None}
    read = {"contact": _read_contact, "deal": _read_deal, "lead": _read_lead, "thread": _read_thread}[run.focus_kind]
    record = read(scope, run, run.focus_id)
    return record if isinstance(record, Refusal) else {"focus": run.focus_kind, "record": record}


def _draft_to(scope, run, kind, record_id, text):
    """A reply to a lead or in a conversation. Their person may be known to the CRM or not; a set gate stops the draft."""
    question = _reach(scope, run, kind, record_id)
    if question:
        return question
    name, contacts = _about(scope, kind, record_id)
    gate = _contact(scope, run, next(iter(contacts)))["restrictions"]["do_not_contact"] if contacts else "unknown"
    if gate == "set":
        return Refusal("This contact may not be contacted, so no reply is drafted.")
    return _proposed(propose(run.id, kind="reply_draft", target_kind=kind, target_id=record_id, title=f"Reply draft for {name}",
                             payload={"text": text, "do_not_contact": gate}, contacts=contacts))


def _propose_lead_reply(scope, run, lead_id, text):
    return _draft_to(scope, run, "lead", lead_id, text)


def _propose_thread_reply(scope, run, thread_id, text):
    return _draft_to(scope, run, "thread", thread_id, text)


def _proposed(proposal):
    return {"proposal": str(proposal.id), "status": "shown to the person; nothing is applied until they apply it"}


def _propose_reply(scope, run, contact_id, text):
    question = _reach(scope, run, "contact", contact_id)
    if question:
        return question
    contact = _contact(scope, run, contact_id)
    gate = contact["restrictions"]["do_not_contact"]
    if gate == "set":
        return Refusal("This contact may not be contacted, so no reply is drafted.")
    # "unknown" (nothing observed or under review) is drafted; the panel shows the gate beside the draft.
    return _proposed(propose(run.id, kind="reply_draft", target_kind="contact", target_id=contact_id,
                             title=f"Reply draft for {contact['name']}", payload={"text": text, "do_not_contact": gate}, contacts={contact_id}))


def _follow_up_gate(scope, deal):
    """The strictest do-not-follow-up state among the deal's participants (set, unknown or clear)."""
    from cmdop_crm.crm.apps.contacts.restrictions import read_restrictions
    states = set()
    for participant in deal.participants:
        try:
            states.add(read_restrictions(**scope, contact_id=participant.contact_id).do_not_follow_up)
        except AccessUnavailable:
            states.add("unknown")
    return "set" if "set" in states else "unknown" if "unknown" in states or not states else "clear"


def _propose_follow_up(scope, run, deal_id, on):
    question = _reach(scope, run, "deal", deal_id)
    if question:
        return question
    deal = _deal_detail(scope, deal_id)
    # The deal command does not check this gate itself, so the proposal does.
    gate = _follow_up_gate(scope, deal)
    if gate == "set":
        return Refusal("A participant may not be followed up, so no follow-up date is suggested.")
    return _proposed(propose(run.id, kind="follow_up_date", target_kind="deal", target_id=deal_id,
                             title=f"Follow up {deal.card.name} on {on.isoformat()}",
                             payload={"on": on.isoformat(), "version": deal.card.version, "do_not_follow_up": gate},
                             contacts=_people(scope, deal_id)))


def _propose_stage(scope, run, deal_id, stage, evidence):
    from cmdop_crm.crm.apps.sales.models import Stage
    question = _reach(scope, run, "deal", deal_id)
    if question:
        return question
    deal = _deal_detail(scope, deal_id)
    target = Stage.objects.using(ALIAS).filter(pipeline__tenant_id=scope["tenant_id"],
                                               pipeline__project_id=scope["project_id"],
                                               pipeline__key=deal.pipeline, key=stage).first()
    if target is None or target.key == deal.card.stage:
        return Refusal(REFUSED)
    return _proposed(propose(run.id, kind="stage_move", target_kind="deal", target_id=deal_id,
                             title=f"Move {deal.card.name} to {target.name}",
                             payload={"stage": target.key, "evidence": evidence, "version": deal.card.version,
                                      "final": target.outcome != "open"}, contacts=_people(scope, deal_id)))


def _propose_note(scope, run, target, target_id, text):
    question = _reach(scope, run, target, target_id)
    if question:
        return question
    name = (_contact(scope, run, target_id) if target == "contact" else _deal(scope, run, target_id))["name"]
    return _proposed(propose(run.id, kind="note", target_kind=target, target_id=target_id,
                             title=f"Note on {name}", payload={"text": text},
                             contacts={target_id} if target == "contact" else _people(scope, target_id)))


class Refusal:
    def __init__(self, text):
        self.text = text


def _uuid(value):
    parsed = UUID(value) if type(value) is str else None
    if parsed is None or str(parsed) != value.lower():
        raise ValueError
    return parsed


def _text(limit):
    def parse(value):
        if type(value) is not str or not value.strip() or len(value) > limit:
            raise ValueError
        return value.strip()
    return parse, {"type": "string", "minLength": 1, "maxLength": limit}


def _day(value):
    if type(value) is not str:
        raise ValueError
    return date.fromisoformat(value)


def _choice(*values):
    def parse(value):
        if value not in values:
            raise ValueError
        return value
    return parse, {"type": "string", "enum": list(values)}


ID = (_uuid, {"type": "string", "format": "uuid"})
DAY = (_day, {"type": "string", "format": "date"})

# name -> (description, {argument: (parser, schema)}, handler, the installed app it needs)
TOOLS = {
    "read_focus": ("The record the person had open when asking (a contact, a deal, a lead or a mail conversation), or none.", {}, _focus,
                   "cmdop_crm.crm.apps.contacts"),
    "read_obligations": ("What the person owes in this project today: replies and deal follow-ups, by source. A "
                         "source the person cannot read is listed as unavailable.", {}, _read_obligations,
                         "cmdop_crm.crm.apps.sales"),
    "read_contact": ("One contact visible in this project: name, email and phone channels, and whether the contact "
                     "may be contacted or followed up.", {"contact_id": ID}, _read_contact, "cmdop_crm.crm.apps.contacts"),
    "read_deal": ("One deal in this project: stage, next step, dates, participants and recent stage history.",
                  {"deal_id": ID}, _read_deal, "cmdop_crm.crm.apps.sales"),
    "read_lead": ("One lead: what the person wrote on the site, how they want to be answered, their contact and deal if known, "
                  "and a reply prepared earlier.", {"lead_id": ID}, _read_lead, "cmdop_crm.crm.apps.sales"),
    "read_thread": ("One mail conversation, up to 20 newest messages as plain text, and who it is with.", {"thread_id": ID},
                    _read_thread, "cmdop_crm.crm.apps.inquiry_contacts"),
    "propose_lead_reply": ("Prepare a reply to a lead for the person to review and send themselves. Nothing is sent.",
                           {"lead_id": ID, "text": _text(5000)}, _propose_lead_reply, "cmdop_crm.crm.apps.sales"),
    "propose_thread_reply": ("Prepare a reply in a mail conversation for the person to review and send themselves. Nothing is sent.",
                             {"thread_id": ID, "text": _text(5000)}, _propose_thread_reply, "cmdop_crm.crm.apps.inquiry_contacts"),
    "propose_reply_draft": ("Prepare a reply to a contact for the person to review and send themselves. Nothing is "
                            "sent.", {"contact_id": ID, "text": _text(5000)}, _propose_reply,
                            "cmdop_crm.crm.apps.contacts"),
    "propose_follow_up_date": ("Suggest the deal's next follow-up day for the person to apply. Nothing changes until "
                               "they do.", {"deal_id": ID, "on": DAY}, _propose_follow_up, "cmdop_crm.crm.apps.sales"),
    "propose_stage_move": ("Suggest moving a deal to another stage of its pipeline, with one line of evidence, for "
                           "the person to apply.", {"deal_id": ID, "stage": _text(64), "evidence": _text(2000)},
                           _propose_stage, "cmdop_crm.crm.apps.sales"),
    "propose_note": ("Suggest a note on a contact or a deal for the person to keep.",
                     {"target": _choice("contact", "deal"), "target_id": ID, "text": _text(5000)}, _propose_note,
                     "cmdop_crm.crm.apps.contacts"),
}


def _key_obligations(scope, principal):
    return _obligations(scope, None)


def _key_contact(scope, principal, contact_id):
    return _contact(scope, None, contact_id)


def _key_deal(scope, principal, deal_id):
    return _deal(scope, None, deal_id)


def _key_private(scope, principal, deal_id):
    from cmdop_crm.crm.apps.sales.reads import get_deal_private
    return get_deal_private(**scope, deal_id=deal_id)


def _key_configuration(scope, principal):
    from cmdop_crm.crm.apps.sales.configure import dump
    return {"configuration": dump(tenant_id=scope["tenant_id"], project_id=scope["project_id"]),
            "note": "Edit this document and ask for its plan; applying it is done on the server after the owner agrees."}


def _key_plan(scope, principal, configuration):
    from cmdop_crm.crm.apps.sales.configure import plan
    try:
        document = json.loads(configuration)
    except ValueError:
        return Refusal("The configuration is not JSON.")
    try:
        result = plan(tenant_id=scope["tenant_id"], project_id=scope["project_id"], document=document)
    except ValueError as error:
        return Refusal(str(error))
    return {"digest": result.digest, "steps": result.lines(), "applied": False,
            "note": "Nothing is applied. Send this plan to the owner; an operator applies it after they agree."}


# Tools of a person's own key: name -> (description, arguments, handler, installed app, grant the key must carry).
KEY_TOOLS = {
    "read_obligations": (TOOLS["read_obligations"][0], {}, _key_obligations, "cmdop_crm.crm.apps.sales", "sales_read"),
    "read_contact": (TOOLS["read_contact"][0], {"contact_id": ID}, _key_contact, "cmdop_crm.crm.apps.contacts",
                     "sales_read"),
    "read_deal": (TOOLS["read_deal"][0], {"deal_id": ID}, _key_deal, "cmdop_crm.crm.apps.sales", "sales_read"),
    "read_deal_private": ("The owner's private fields of one deal: commission, fees, currency and private notes.",
                          {"deal_id": ID}, _key_private, "cmdop_crm.crm.apps.sales", "sales_private"),
    "read_configuration": ("The project's configuration as one JSON document: pipelines with stages, field choices, "
                           "brands and lead sources.", {}, _key_configuration, "cmdop_crm.crm.apps.sales", "sales_read"),
    "plan_configuration": ("What a changed configuration document (JSON, as read_configuration gives it) would "
                           "change, step by step. Reads only; nothing is applied.",
                           {"configuration": _text(200_000)}, _key_plan, "cmdop_crm.crm.apps.sales", "sales_read"),
}


def key_tool_names(principal):
    return [name for name, spec in KEY_TOOLS.items() if apps.is_installed(spec[3]) and spec[4] in principal.grants]


def tool_names():
    return [name for name, spec in TOOLS.items() if apps.is_installed(spec[3])]


def _listing(principal=None):
    tools = []
    table = TOOLS if principal is None else KEY_TOOLS
    for name in tool_names() if principal is None else key_tool_names(principal):
        description, arguments = table[name][:2]
        tools.append({"name": name, "description": description, "inputSchema": {
            "type": "object", "properties": {k: schema for k, (_, schema) in arguments.items()},
            "required": list(arguments), "additionalProperties": False}})
    return {"tools": tools}


def _json(value):
    if isinstance(value, (UUID, date, datetime)):
        return value.isoformat() if not isinstance(value, UUID) else str(value)
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(type(value).__name__)


def _result(value, error=False):
    return {"content": [{"type": "text", "text": value}], "isError": error}


def _call(scope, run, params):
    name, arguments = params.get("name"), params.get("arguments", {})
    if name not in tool_names() or not isinstance(arguments, dict):
        return _result(REFUSED, True)
    _, schema, handler, _ = TOOLS[name]
    if set(arguments) != set(schema):
        return _result(REFUSED, True)
    if not count_call(run):
        return _result("No more tool calls in this answer. Finish it with what you have.", True)
    try:
        values = {key: schema[key][0](value) for key, value in arguments.items()}
        if name in ("read_focus", "read_thread"):  # may wait for the mail provider: no transaction around that
            result = handler(scope, run, **values)
        else:
            with transaction.atomic(using=ALIAS):
                result = handler(scope, run, **values)
    except (AccessUnavailable, ValueError):
        return _result(REFUSED, True)
    except ProposalRefused:
        return _result("No more proposals in this answer.", True)
    except Exception:
        logger.exception("Assistant tool %s failed.", name)
        return _result("The tool failed.", True)
    if isinstance(result, Refusal):
        return _result(result.text, True)
    text = json.dumps(result, default=_json, ensure_ascii=False)
    if len(text) > RESULT_LIMIT:
        text = json.dumps({"truncated": True, "text": text[:RESULT_LIMIT]}, ensure_ascii=False)
    return _result(text)


def _key_call(principal, params):
    from cmdop_crm.access.api_keys import log_call
    name, arguments = params.get("name"), params.get("arguments", {})
    allowed = name in key_tool_names(principal) and isinstance(arguments, dict)
    if not allowed or set(arguments) != set(KEY_TOOLS[name][1]):
        log_call(principal, name if type(name) is str and 0 < len(name) <= 80 else "unknown", "refused")
        return _result(REFUSED, True)
    _, schema, handler, _, _ = KEY_TOOLS[name]
    scope = dict(actor_id=principal.user_id, tenant_id=principal.tenant_id, project_id=principal.project_id)
    outcome = "ok"
    try:
        values = {key: schema[key][0](value) for key, value in arguments.items()}
        with transaction.atomic(using=ALIAS):
            result = handler(scope, principal, **values)
    except (AccessUnavailable, ValueError):
        result, outcome = Refusal(REFUSED), "refused"
    except Exception:
        logger.exception("Key tool %s failed.", name)
        result, outcome = Refusal("The tool failed."), "failed"
    if isinstance(result, Refusal) and outcome == "ok":
        outcome = "refused"
    log_call(principal, name, outcome)
    if isinstance(result, Refusal):
        return _result(result.text, True)
    text = json.dumps(result, default=_json, ensure_ascii=False)
    if len(text) > RESULT_LIMIT:
        text = json.dumps({"truncated": True, "text": text[:RESULT_LIMIT]}, ensure_ascii=False)
    return _result(text)


def _key_principal(token):
    from cmdop_crm.access.api_keys import authenticate
    try:
        return authenticate(token)
    except AccessUnavailable:
        return None


def _reply(message_id, result=None, error=None):
    body = {"jsonrpc": "2.0", "id": message_id}
    body.update({"error": error} if error else {"result": result})
    return JsonResponse(body, status=200)


@csrf_exempt
def mcp_view(request):
    if request.method != "POST":
        return HttpResponse(status=405, headers={"Allow": "POST"})
    header = request.META.get("HTTP_AUTHORIZATION", "")
    token = header[7:] if header.startswith("Bearer ") else None
    principal = _key_principal(token) if token and token.startswith(KEY_PREFIX) else None
    found = principal or (tool_scope(token) if token and not token.startswith(KEY_PREFIX) else None)
    if found is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    if len(request.body) > BODY_LIMIT:
        return JsonResponse({"error": "too large"}, status=413)
    try:
        message = json.loads(request.body)
    except ValueError:
        return JsonResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
                            status=400)
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or type(message.get("method")) is not str:
        return JsonResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}},
                            status=400)
    if "id" not in message:
        return HttpResponse(status=202)  # a notification, `notifications/initialized` included
    method, params, message_id = message["method"], message.get("params") or {}, message["id"]
    if not isinstance(params, dict):
        return _reply(message_id, error={"code": -32602, "message": "Invalid params"})
    if method == "initialize":
        asked = params.get("protocolVersion")
        return _reply(message_id, {"protocolVersion": asked if asked in SUPPORTED else PROTOCOL,
                                   "capabilities": {"tools": {"listChanged": False}},
                                   "serverInfo": {"name": "crm", "version": "1"}})
    if method == "ping":
        return _reply(message_id, {})
    if method == "tools/list":
        return _reply(message_id, _listing(principal))
    if method == "tools/call":
        if principal is not None:
            return _reply(message_id, _key_call(principal, params))
        scope, run = found
        return _reply(message_id, _call(scope, run, params))
    return _reply(message_id, error={"code": -32601, "message": "Method not found"})
