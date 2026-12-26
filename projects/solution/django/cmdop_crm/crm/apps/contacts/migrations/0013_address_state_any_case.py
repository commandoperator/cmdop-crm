"""The same question without regard to case. The directory keeps the part before @ as it was written, so ann@ and Ann@ may stand on
two records; whoever asked not to be contacted under one of them is not to be written to under the other.
"""
from django.db import migrations

ANY_CASE = """
CREATE OR REPLACE FUNCTION crm_address_state(uuid, text) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    WITH RECURSIVE known(id) AS (
        SELECT contact_id FROM public.crm_contacts_contactchannel
         WHERE tenant_id = $1 AND kind = 'email' AND lower(lookup) = lower($2)
        UNION
        SELECT c.merged_into_id FROM public.crm_contacts_contact c JOIN known k ON c.id = k.id
         WHERE c.tenant_id = $1 AND c.merged_into_id IS NOT NULL
    )
    SELECT CASE WHEN bool_or(r.blocked IS TRUE) THEN 'blocked' WHEN bool_or(r.needs_review) THEN 'review' ELSE 'clear' END
      FROM public.crm_contacts_contactrestriction r
     WHERE r.tenant_id = $1 AND r.flag = 'contact' AND r.contact_id IN (SELECT id FROM known)
$$;
"""
AS_WRITTEN = """
CREATE OR REPLACE FUNCTION crm_address_state(uuid, text) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    WITH RECURSIVE known(id) AS (
        SELECT contact_id FROM public.crm_contacts_contactchannel
         WHERE tenant_id = $1 AND kind = 'email' AND lookup = $2
        UNION
        SELECT c.merged_into_id FROM public.crm_contacts_contact c JOIN known k ON c.id = k.id
         WHERE c.tenant_id = $1 AND c.merged_into_id IS NOT NULL
    )
    SELECT CASE WHEN bool_or(r.blocked IS TRUE) THEN 'blocked' WHEN bool_or(r.needs_review) THEN 'review' ELSE 'clear' END
      FROM public.crm_contacts_contactrestriction r
     WHERE r.tenant_id = $1 AND r.flag = 'contact' AND r.contact_id IN (SELECT id FROM known)
$$;
"""


class Migration(migrations.Migration):
    dependencies = [("crm_contacts", "0012_address_state")]
    operations = [migrations.RunSQL(ANY_CASE, AS_WRITTEN)]
