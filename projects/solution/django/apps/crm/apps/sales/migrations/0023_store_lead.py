"""One rule for a new lead, kept in the database, and a door to it for a process that may read nothing.

`crm_store_lead` is the rule: once per key, admitted or held, with its event. It runs with the caller's own rights, for an import.
`crm_intake_store` is the same for the lead intake process: its role may only call it, and it writes only to the one project
that role is bound to in `crm_sales_intakebinding`. `crm_intake_ready` says whether a lead would be stored now.
"""
from django.db import migrations, models
import django.db.models.deletion

ARGUMENTS = """
    p_tenant uuid, p_project uuid, p_key text, p_market text, p_announce boolean, p_received_at timestamptz, p_name text, p_source text,
    p_email text, p_email_lookup text, p_phone text, p_phone_lookup text, p_company text, p_form text, p_message text,
    p_ad_consent boolean, p_channel text, p_handle text, p_details jsonb"""
TYPES = "uuid, uuid, text, text, boolean, timestamptz, text, text, text, text, text, text, text, text, text, boolean, text, text, jsonb"

CREATE = f"""
-- What an incoming lead is, creating nothing. A source the project does not know, or has switched off, holds it. Then the person: by
-- email first (one contact is a clear match; several hold it), then by phone, which only ever holds it as a possible duplicate: a
-- known phone under a new address. Never by name alone. No address and no phone holds it too.
CREATE FUNCTION crm_lead_admission(p_project uuid, p_known boolean, p_email_lookup text, p_phone_lookup text,
                                   OUT admission text, OUT reason text, OUT binding bigint)
LANGUAGE plpgsql STABLE SET search_path = pg_catalog, pg_temp AS $$
DECLARE found bigint[];
BEGIN
    admission := 'held'; reason := ''; binding := NULL;
    IF NOT p_known THEN reason := 'unknown_source'; RETURN; END IF;
    IF p_email_lookup IS NULL AND p_phone_lookup IS NULL THEN reason := 'no_contact_details'; RETURN; END IF;
    IF p_email_lookup IS NOT NULL THEN
        found := ARRAY(SELECT b.id FROM public.crm_contacts_contactproject b WHERE b.project_id = p_project AND b.enabled AND b.contact_id IN (
            SELECT c.contact_id FROM public.crm_contacts_contactchannel c
             WHERE c.project_id = p_project AND c.kind = 'email' AND c.lookup = p_email_lookup AND c.enabled) ORDER BY b.id LIMIT 2);
        IF cardinality(found) = 1 THEN admission := 'ready'; binding := found[1]; RETURN; END IF;
        IF cardinality(found) > 1 THEN reason := 'several_matches'; RETURN; END IF;
    END IF;
    IF p_phone_lookup IS NOT NULL THEN
        SELECT b.id INTO binding FROM public.crm_contacts_contactproject b WHERE b.project_id = p_project AND b.enabled AND b.contact_id IN (
            SELECT c.contact_id FROM public.crm_contacts_contactchannel c
             WHERE c.project_id = p_project AND c.kind = 'phone' AND c.lookup = p_phone_lookup AND c.enabled) ORDER BY b.id LIMIT 1;
        IF binding IS NOT NULL THEN reason := 'possible_duplicate'; RETURN; END IF;
    END IF;
    admission := 'ready';
END
$$;

CREATE FUNCTION crm_store_lead({ARGUMENTS}, OUT lead uuid, OUT outcome text)
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    source public.crm_sales_leadsource%ROWTYPE;
    stored public.crm_sales_lead%ROWTYPE;
    decided record;
BEGIN
    -- One writer at a time in an organization, as everywhere else in Sales.
    PERFORM 1 FROM public.crm_access_tenant t WHERE t.id = p_tenant FOR UPDATE;
    IF NOT FOUND OR NOT EXISTS (SELECT 1 FROM public.crm_access_project p WHERE p.id = p_project AND p.tenant_id = p_tenant AND p.enabled) THEN
        outcome := 'unavailable'; RETURN;
    END IF;
    SELECT * INTO source FROM public.crm_sales_leadsource s WHERE s.project_id = p_project AND s.key = p_source;
    IF source.id IS NOT NULL AND p_market <> '' AND EXISTS (
            SELECT 1 FROM jsonb_array_elements_text(source.excluded_markets) m WHERE lower(m) = p_market) THEN
        outcome := 'excluded'; RETURN;
    END IF;
    SELECT * INTO stored FROM public.crm_sales_lead l WHERE l.project_id = p_project AND l.intake_key = p_key;
    IF stored.id IS NOT NULL THEN
        lead := stored.id;
        -- Somebody who asked to be erased does not come back with a repeat of the same request.
        outcome := CASE WHEN stored.erased_at IS NOT NULL OR (stored.received_at, stored.name, stored.source, stored.intake_email,
            stored.intake_phone, stored.intake_company, stored.form, stored.message, stored.contact_channel, stored.contact_handle, stored.details)
            = (p_received_at, p_name, p_source, p_email, p_phone, p_company, p_form, p_message, p_channel, p_handle, p_details)
            AND stored.ad_consent IS NOT DISTINCT FROM p_ad_consent THEN 'replay' ELSE 'conflict' END;
        RETURN;
    END IF;
    IF source.id IS NOT NULL AND NOT source.enabled THEN source.id := NULL; END IF;
    SELECT * INTO decided FROM public.crm_lead_admission(p_project, source.id IS NOT NULL, p_email_lookup, p_phone_lookup);
    INSERT INTO public.crm_sales_lead (id, tenant_id, project_id, name, received_at, status, source, version, intake_key, intake_email, intake_phone,
        intake_company, form, message, ad_consent, contact_channel, contact_handle, details, notes, lead_source_id, admission, admission_reason,
        match_binding_id, created_at)
    VALUES (gen_random_uuid(), p_tenant, p_project, p_name, p_received_at, 'new', p_source, 1, p_key, p_email, p_phone, p_company, p_form, p_message,
        p_ad_consent, p_channel, p_handle, p_details, '', source.id, decided.admission, decided.reason, decided.binding, clock_timestamp())
    RETURNING id INTO lead;
    IF p_announce THEN
        INSERT INTO public.crm_sales_engineevent (project_id, kind, ref, dedupe, occurred_at)
        VALUES (p_project, 'new_lead', lead::text, lead::text, p_received_at);
    END IF;
    outcome := 'applied';
END
$$;

CREATE FUNCTION crm_intake_store({ARGUMENTS}, OUT lead uuid, OUT outcome text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.crm_sales_intakebinding b WHERE b.role = session_user AND b.project_id = p_project) THEN
        outcome := 'unavailable'; RETURN;
    END IF;
    SELECT s.outcome INTO outcome FROM public.crm_store_lead(p_tenant, p_project, p_key, p_market, p_announce, p_received_at, p_name, p_source,
        p_email, p_email_lookup, p_phone, p_phone_lookup, p_company, p_form, p_message, p_ad_consent, p_channel, p_handle, p_details) s;
END
$$;

-- Both switched on, and a source to tell leads apart.
CREATE FUNCTION crm_intake_ready(p_tenant uuid, p_project uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (SELECT 1 FROM public.crm_sales_intakebinding b JOIN public.crm_access_project p ON p.id = b.project_id
                     JOIN public.crm_access_tenant t ON t.id = p.tenant_id
                    WHERE b.role = session_user AND p.id = p_project AND t.id = p_tenant AND p.enabled AND t.enabled
                      AND EXISTS (SELECT 1 FROM public.crm_sales_leadsource s WHERE s.project_id = p.id AND s.enabled))
$$;
REVOKE ALL ON FUNCTION crm_intake_store({TYPES}) FROM PUBLIC;
REVOKE ALL ON FUNCTION crm_intake_ready(uuid, uuid) FROM PUBLIC;
"""
DROP = f"""
DROP FUNCTION crm_intake_ready(uuid, uuid);
DROP FUNCTION crm_intake_store({TYPES});
DROP FUNCTION crm_store_lead({TYPES});
DROP FUNCTION crm_lead_admission(uuid, boolean, text, text);
"""


class Migration(migrations.Migration):
    dependencies = [("crm_access", "0014_api_keys"), ("crm_contacts", "0013_address_state_any_case"), ("crm_sales", "0022_attach_lead")]
    operations = [
        migrations.CreateModel("IntakeBinding", [
            ("role", models.CharField(max_length=63, primary_key=True, serialize=False)),
            ("project", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="crm_access.project"))]),
        migrations.RunSQL(CREATE, DROP),
    ]
