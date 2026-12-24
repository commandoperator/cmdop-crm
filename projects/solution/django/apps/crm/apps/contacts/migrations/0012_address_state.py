"""May an address be answered? One question, answered by the database itself, so that whoever asks needs no right to read the directory.

The sender of confirmed replies runs under a role of its own. It may call this and learns one word; it reads no address, no name
and no flag. The Web asks the same way: there is one rule, not two.
"""
from django.db import migrations

CREATE = """
CREATE FUNCTION crm_address_state(uuid, text) RETURNS text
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
REVOKE ALL ON FUNCTION crm_address_state(uuid, text) FROM PUBLIC;
"""


class Migration(migrations.Migration):
    dependencies = [("crm_contacts", "0011_restriction_mark")]
    operations = [migrations.RunSQL(CREATE, "DROP FUNCTION crm_address_state(uuid, text);")]
