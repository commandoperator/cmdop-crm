-- Applied by bootstrap.py after runtime-role.sql, only where the deployment has Sales (`Deploy.sales`).

-- A person marks a lead (`Deploy.lead_marks`): its status and version, with a receipt and a history line. Never a DELETE, and no
-- other Sales write for the Web. The same rights as MARK_COLUMNS and MARK_INSERTS in projects/instance/provision.py.
GRANT UPDATE (status, version) ON crm_sales_lead TO crm_web_runtime;
GRANT INSERT ON crm_sales_salescommand, crm_sales_fieldchange TO crm_web_runtime;

-- A person turns a lead into a contact and a deal, and takes it back while nobody worked on the deal (`Deploy.lead_convert`). Of a deal
-- the Web may change only "taken back" and the version, of a participant only whether it counts. As CONVERT_* in provision.py.
GRANT UPDATE (contact_binding_id, deal_id) ON crm_sales_lead TO crm_web_runtime;
GRANT INSERT ON crm_sales_deal, crm_sales_dealparticipant TO crm_web_runtime;
GRANT UPDATE (voided_at, version) ON crm_sales_deal TO crm_web_runtime;
GRANT UPDATE (active) ON crm_sales_dealparticipant TO crm_web_runtime;

-- A person moves a deal, closes it, takes a move back and sets its next day (`Deploy.deal_moves`): the stage with what the pipeline's
-- rules derive from it, and one row of history. The name, the money and the notes of a deal stay out of reach.
GRANT UPDATE (stage_id, stage_evidence, closed_at, follow_up_step, next_follow_up_on, next_follow_up_reason) ON crm_sales_deal TO crm_web_runtime;
GRANT INSERT ON crm_sales_stagechange TO crm_web_runtime;

-- A merge of two people moves their deals and leads to the one who stays (cmdop_crm/crm/merge.py).
GRANT UPDATE (match_binding_id) ON crm_sales_lead TO crm_web_runtime;
GRANT UPDATE (contact_binding_id, version) ON crm_sales_dealparticipant TO crm_web_runtime;

-- A reply moves and reschedules the person's open deals, as the
-- project's intake account: read the person's address and deals, update the deal, write its receipts, history
-- and the reply event. Of the accounts it reads only the id and state of the row it locks, never account data.
GRANT SELECT ON
    crm_contacts_contactchannel,
    crm_contacts_contactproject,
    crm_sales_intakeactor,
    crm_sales_pipeline,
    crm_sales_stage,
    crm_sales_deal,
    crm_sales_dealparticipant,
    crm_sales_salescommand,
    crm_sales_stagechange,
    crm_sales_fieldchange,
    crm_sales_engineevent
TO crm_mail_runtime;
GRANT SELECT (id, is_active, deleted_at) ON django_cfg_accounts_customuser TO crm_mail_runtime;
GRANT UPDATE (id) ON django_cfg_accounts_customuser TO crm_mail_runtime;
GRANT UPDATE ON crm_sales_deal TO crm_mail_runtime;
GRANT INSERT ON crm_sales_salescommand, crm_sales_stagechange, crm_sales_fieldchange, crm_sales_engineevent
TO crm_mail_runtime;
