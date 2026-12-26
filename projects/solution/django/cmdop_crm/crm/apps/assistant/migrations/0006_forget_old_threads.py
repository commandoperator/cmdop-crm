from django.db import migrations

# The Web role may add to a conversation and never delete from it. This one function, run with its owner's rights, removes whole
# conversations by their age and nothing else; the CRM's own records are not touched. provision.py lets the Web role call it.
CREATE = """
CREATE FUNCTION crm_assistant_forget(days integer) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    old uuid[];
    turns uuid[];
BEGIN
    IF days IS NULL OR days < 7 THEN
        RAISE EXCEPTION 'A conversation is kept for seven days at least';
    END IF;
    SELECT array_agg(id) INTO old FROM (
        SELECT t.id FROM crm_assistant_thread t
        WHERE t.updated_at < now() - make_interval(days => days)
          AND NOT EXISTS (SELECT 1 FROM crm_assistant_run r WHERE r.thread_id = t.id AND r.state = 'running')
        ORDER BY t.updated_at LIMIT 200 FOR UPDATE OF t SKIP LOCKED) found;
    IF old IS NULL THEN
        RETURN 0;
    END IF;
    SELECT coalesce(array_agg(id), '{}') INTO turns FROM crm_assistant_run WHERE thread_id = ANY(old);
    DELETE FROM crm_assistant_command WHERE run_id = ANY(turns);
    DELETE FROM crm_assistant_proposal WHERE run_id = ANY(turns);
    DELETE FROM crm_assistant_runread WHERE run_id = ANY(turns);
    DELETE FROM crm_assistant_event WHERE run_id = ANY(turns);
    DELETE FROM crm_assistant_approval WHERE run_id = ANY(turns);
    DELETE FROM crm_assistant_run WHERE id = ANY(turns);
    DELETE FROM crm_assistant_thread WHERE id = ANY(old);
    RETURN cardinality(old);
END $$;
REVOKE ALL ON FUNCTION crm_assistant_forget(integer) FROM PUBLIC;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('crm_assistant', '0005_run_worker'),
    ]

    operations = [migrations.RunSQL(CREATE, "DROP FUNCTION crm_assistant_forget(integer);")]
