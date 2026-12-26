"""A site may ask to erase the person of one of its leads. It leaves a request; a person carries it out (`erase_requested`).

`crm_intake_erase` is a third door for the lead intake process, bound to its one project like the other two. A key that was asked to be
erased stays closed: `crm_intake_store` answers a late repeat of that lead without storing it.
"""
from importlib import import_module

from django.db import migrations, models
import django.db.models.deletion

before = import_module("cmdop_crm.crm.apps.sales.migrations.0023_store_lead")
STORE = f"""
CREATE OR REPLACE FUNCTION crm_intake_store({before.ARGUMENTS}, OUT lead uuid, OUT outcome text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.crm_sales_intakebinding b WHERE b.role = session_user AND b.project_id = p_project) THEN
        outcome := 'unavailable'; RETURN;
    END IF;
    /*closed*/
    SELECT s.outcome INTO outcome FROM public.crm_store_lead(p_tenant, p_project, p_key, p_market, p_announce, p_received_at, p_name, p_source,
        p_email, p_email_lookup, p_phone, p_phone_lookup, p_company, p_form, p_message, p_ad_consent, p_channel, p_handle, p_details) s;
END
$$;
"""
CLOSED = """-- The same lock as the store itself: a request and its lead at the same moment come one after the other.
    PERFORM 1 FROM public.crm_access_tenant t WHERE t.id = p_tenant FOR UPDATE;
    IF EXISTS (SELECT 1 FROM public.crm_sales_eraserequest e WHERE e.project_id = p_project AND e.intake_key = p_key) THEN
        outcome := 'replay'; RETURN;
    END IF;"""
CREATE = STORE.replace("/*closed*/", CLOSED) + """
CREATE FUNCTION crm_intake_erase(p_tenant uuid, p_project uuid, p_key text) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM 1 FROM public.crm_access_tenant t WHERE t.id = p_tenant AND t.enabled FOR UPDATE;
    IF NOT FOUND OR NOT EXISTS (SELECT 1 FROM public.crm_sales_intakebinding b JOIN public.crm_access_project p ON p.id = b.project_id
                                 WHERE b.role = session_user AND p.id = p_project AND p.tenant_id = p_tenant AND p.enabled) THEN
        RETURN 'unavailable';
    END IF;
    INSERT INTO public.crm_sales_eraserequest (project_id, intake_key, requested_at, outcome)
    VALUES (p_project, p_key, clock_timestamp(), '') ON CONFLICT (project_id, intake_key) DO NOTHING;
    -- Never says whether the key has a lead.
    RETURN CASE WHEN FOUND THEN 'asked' ELSE 'replay' END;
END
$$;
REVOKE ALL ON FUNCTION crm_intake_erase(uuid, uuid, text) FROM PUBLIC;
"""
DROP = "DROP FUNCTION crm_intake_erase(uuid, uuid, text);" + STORE.replace("/*closed*/", "")


class Migration(migrations.Migration):
    dependencies = [("crm_access", "0014_api_keys"), ("crm_sales", "0023_store_lead")]
    operations = [
        migrations.CreateModel("EraseRequest", [
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("intake_key", models.CharField(max_length=200)),
            ("requested_at", models.DateTimeField()),
            ("done_at", models.DateTimeField(blank=True, null=True)),
            ("outcome", models.CharField(blank=True, choices=[("erased", "Erased"), ("no_lead", "No Lead")], max_length=16)),
            ("project", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="crm_access.project"))],
            options={"constraints": [models.UniqueConstraint(fields=("project", "intake_key"), name="crm_sales_erase_once")]}),
        migrations.RunSQL(CREATE, DROP),
    ]
