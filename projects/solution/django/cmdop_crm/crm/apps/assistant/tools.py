"""The CRM tools the agent may call, by engine tool name, with the step title the panel shows.

The adapter ends a run that uses or is offered any other tool. CRM's MCP server implements these; each one
rechecks the person's grants and none sends or applies.
"""
TITLES = {
    "mcp__crm__read_focus": "Read the open record",
    "mcp__crm__read_contact": "Read the contact",
    "mcp__crm__read_deal": "Read the deal",
    "mcp__crm__read_lead": "Read the lead",
    "mcp__crm__read_obligations": "Read What I owe",
    "mcp__crm__read_thread": "Read the conversation",
    "mcp__crm__propose_reply_draft": "Draft a reply",
    "mcp__crm__propose_lead_reply": "Draft a reply to the lead",
    "mcp__crm__propose_thread_reply": "Draft a reply in the conversation",
    "mcp__crm__propose_follow_up_date": "Suggest a follow-up date",
    "mcp__crm__propose_stage_move": "Suggest a stage move",
    "mcp__crm__propose_note": "Suggest a note",
}
