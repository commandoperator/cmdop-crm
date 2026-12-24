-- Web role of a deployment. Applied by provision.py under the owner role on every provision.
-- Writes are listed table by table, never ALL TABLES: a new table stays read-only until it is listed here.
-- Access-granting tables (who may see which tenant, project, mailbox or knowledge) are written only by
-- the trusted operator step; the Web role may lock their rows (PostgreSQL FOR UPDATE needs UPDATE on one
-- column), never change what they grant.
GRANT USAGE ON SCHEMA public TO crm_web_runtime;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO crm_web_runtime;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON ALL TABLES IN SCHEMA public FROM crm_web_runtime;

-- Framework: sign-in, sessions, mail log, login throttling.
GRANT INSERT, UPDATE, DELETE ON
    django_cfg_accounts_customuser,
    django_cfg_accounts_otpsecret,
    django_cfg_accounts_registrationsource,
    django_cfg_accounts_userregistrationsource,
    django_cfg_accounts_useractivity,
    django_cfg_accounts_userapikey,
    django_cfg_oauth_connection,
    django_cfg_oauth_state,
    django_cfg_totp_backupcode,
    django_cfg_totp_totpdevice,
    django_cfg_totp_twofactorsession,
    django_cfg_mailer_emailcontent,
    django_cfg_mailer_emaillog,
    django_session,
    token_blacklist_outstandingtoken,
    token_blacklist_blacklistedtoken,
    axes_accessattempt,
    axes_accessattemptexpiration,
    axes_accessfailurelog,
    axes_accesslog
TO crm_web_runtime;

-- CRM business records the product reads, locks and changes.
GRANT INSERT, UPDATE, DELETE ON
    crm_access_threadproject,
    crm_communications_draft,
    crm_communications_draftrevision,
    crm_communications_mailbox,
    crm_communications_mailroute,
    crm_communications_mailsenderchoice,
    crm_communications_mailsettingsreceipt,
    crm_communications_providerobservation,
    crm_communications_replysource,
    crm_communications_reviewticket,
    crm_communications_sendattempt,
    crm_communications_sendintent,
    crm_contacts_affiliation,
    crm_contacts_channelcommand,
    crm_contacts_company,
    crm_contacts_companyproject,
    crm_contacts_contact,
    crm_contacts_contactchannel,
    crm_contacts_contactproject,
    crm_contacts_contactrestriction,
    crm_contacts_directorycreation,
    crm_contacts_directoryidentityrevision,
    crm_contacts_directoryrelationchange,
    crm_contacts_restrictionobservation,
    crm_contacts_restrictionrelease,
    crm_inquiry_contacts_inquirycontact
TO crm_web_runtime;

-- One question about an address ("do not contact"), for the roles that ask it. After a restore run this file again: a copy restored without rights has no limit here.
REVOKE ALL ON FUNCTION crm_address_state(uuid, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION crm_address_state(uuid, text) TO crm_web_runtime;
-- A receipt is written once and never changed.
GRANT INSERT ON crm_contacts_directorypresencechange TO crm_web_runtime;
GRANT INSERT ON crm_contacts_restrictionmark TO crm_web_runtime;
-- Two records of one person become one, and apart again: every change is a step written once; the Web marks a merge undone.
GRANT INSERT, UPDATE (undone_by_id, undone_at) ON crm_contacts_contactmerge TO crm_web_runtime;
GRANT INSERT ON crm_contacts_mergestep TO crm_web_runtime;
-- A note is written once; the Web may only take it off or bring it back.
GRANT INSERT, UPDATE (removed_at, removed_by_id) ON crm_contacts_note TO crm_web_runtime;
-- "Done" on a conversation: one row for each, never deleted by the Web.
GRANT INSERT, UPDATE ON crm_inquiry_contacts_threaddone TO crm_web_runtime;
-- A muted sender: one row for each address, never deleted by the Web, and its address never changes.
GRANT INSERT, UPDATE (muted, actor_id, changed_at) ON crm_inquiry_contacts_mutedsender TO crm_web_runtime;

-- Access-granting tables: lock only. crm_access_knowledgebinding is keyed by the bound collection itself,
-- so it has no inert column; the Web never locks it and it stays read-only.
GRANT UPDATE (policy_generation) ON crm_access_tenant TO crm_web_runtime;
GRANT UPDATE (id) ON
    crm_access_project,
    crm_access_membership,
    crm_access_projectaccess,
    crm_access_knowledgeoperatorgrant,
    crm_communications_mailgrant,
    crm_communications_mailsettingsgrant
TO crm_web_runtime;

GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO crm_web_runtime;

-- The production mail poller: its own role, read only on what it needs,
-- and writes only Inbox sources and their summaries. It locks tenant, mailbox and route rows through
-- one inert column each, like the Web role.
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM crm_mail_runtime;
-- A retained role may still have sequence privileges from a previous deployment.
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM crm_mail_runtime;
GRANT USAGE ON SCHEMA public TO crm_mail_runtime;
GRANT SELECT ON
    crm_access_tenant,
    crm_access_project,
    crm_access_membership,
    crm_access_projectaccess,
    crm_communications_mailbox,
    crm_communications_mailroute,
    crm_communications_mailgrant,
    crm_communications_replysource,
    crm_communications_threadsummary,
    django_content_type,
    django_migrations
TO crm_mail_runtime;
GRANT INSERT, UPDATE ON crm_communications_replysource TO crm_mail_runtime;
GRANT INSERT, UPDATE, DELETE ON crm_communications_threadsummary TO crm_mail_runtime;
GRANT UPDATE (policy_generation) ON crm_access_tenant TO crm_mail_runtime;
GRANT UPDATE (id) ON crm_communications_mailbox, crm_communications_mailroute TO crm_mail_runtime;
