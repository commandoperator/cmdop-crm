"""Create or update one instance's production schema and its restricted Web role. Run once per release, before the start.

Runs in the instance's own Django image under `settings_web`, as the one-off `provision` service of
`crm_core.py compose --provision`. It reads the names from crm-instance.json `deploy` and the passwords from
/run/secrets: `bootstrap_password` and `owner_password` are mounted in this process only. The mail and send roles are
not created here: no mailbox worker belongs to the private stack.
"""
import hashlib
import json
import os
import re
from pathlib import Path

import psycopg
from psycopg import sql

import deploy_facts  # noqa: F401  (chooses this instance's deployment)
from api.settings.deploy import current

ROLE_SQL = Path("/opt/crm/runtime-role.sql")
GRANTING = ("crm_access_tenant", "crm_access_project", "crm_access_membership", "crm_access_projectaccess",
            "crm_access_knowledgebinding", "crm_access_knowledgeoperatorgrant", "crm_communications_mailgrant",
            "crm_communications_mailsettingsgrant")
SIGN_IN = ("django_cfg_accounts_customuser", "django_cfg_accounts_userapikey", "django_cfg_oauth_connection",
           "django_cfg_oauth_state")


# `Deploy.lead_marks`: exactly what Core's set_lead_status writes for a person's mark. Never a DELETE.
MARK_COLUMNS = {("crm_sales_lead", "status"), ("crm_sales_lead", "version")}
MARK_INSERTS = {"crm_sales_salescommand", "crm_sales_fieldchange"}
# `Deploy.lead_convert`, on top of the marks: exactly what convert_lead and undo_convert write.
CONVERT_COLUMNS = MARK_COLUMNS | {("crm_sales_lead", "contact_binding_id"), ("crm_sales_lead", "deal_id"), ("crm_sales_deal", "voided_at"),
                                  ("crm_sales_deal", "version"), ("crm_sales_dealparticipant", "active")}
CONVERT_INSERTS = MARK_INSERTS | {"crm_sales_deal", "crm_sales_dealparticipant"}
# `Deploy.deal_moves`, on top of both: exactly what move_stage, undo_stage_change and set_next_follow_up write, and what a merge of two
# people moves with them (cmdop_crm/crm/merge.py). With fewer switches the page offers no merge: it asks for these columns first.
MOVE_COLUMNS = CONVERT_COLUMNS | {("crm_sales_deal", c) for c in (
    "stage_id", "stage_evidence", "closed_at", "follow_up_step", "next_follow_up_on", "next_follow_up_reason")} | {
    ("crm_sales_lead", "match_binding_id"), ("crm_sales_dealparticipant", "contact_binding_id"), ("crm_sales_dealparticipant", "version")}
MOVE_INSERTS = CONVERT_INSERTS | {"crm_sales_stagechange"}

# `Deploy.calls`: staff open and close a room, people take seats in it (web-production/calls-role.sql). Never a DELETE.
CALLS_COLUMNS = {("crm_calls_room", "state"), ("crm_calls_room", "closed_at"), ("crm_calls_seat", "joined_at"), ("crm_calls_seat", "claim_sha256"),
                 ("crm_calls_room", "contact_id"), ("crm_calls_seat", "contact_id")}  # the last two: a merge of two people
CALLS_INSERTS = {"crm_calls_room", "crm_calls_seat"}

# `Deploy.intake_db_user`: it hands a lead to one function and asks another whether it would be stored. It reads and writes no table.
INTAKE_DOORS = ("crm_intake_store", "crm_intake_ready", "crm_intake_erase")


def password(name):
    value = (Path("/run/secrets") / name).read_text().rstrip("\n")
    if len(value) < 16:
        raise ValueError(f"Incomplete database credential {name}")
    return value


def web_grants(source, web):
    """The Web part of Core's reviewed role file, for this instance's role. Statements for the mail role are left out."""
    statements = [s.strip() for s in re.sub(r"--[^\n]*", "", source).split(";") if s.strip()]
    # Taking a function from everybody names no role and belongs to every deployment.
    chosen = [s for s in statements if ("crm_web_runtime" in s and "crm_mail_runtime" not in s)
              or re.fullmatch(r"REVOKE ALL ON FUNCTION crm_\w+\([a-z, ]*\) FROM PUBLIC", s)]
    mail = [s for s in statements if "crm_mail_runtime" in s and "crm_web_runtime" not in s]
    # A statement naming both roles or neither would lose a grant without a word.
    if len(chosen) < 8 or len(chosen) + len(mail) != len(statements):
        raise RuntimeError("Core's role file changed: review provision.py")
    return ";\n".join(s.replace("crm_web_runtime", web) for s in chosen) + ";"


def mark_grants(web, enabled, convert=False, moves=False):
    """Take every Sales write from the Web role; give back the own rights of the mark, the conversion and the move only where the deployment asks."""
    tables = ", ".join(sorted({t for t, _ in MOVE_COLUMNS} | MOVE_INSERTS))
    found = [f"REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON {tables} FROM {web}"]
    if enabled:
        given, inserts = (MOVE_COLUMNS, MOVE_INSERTS) if convert and moves else (CONVERT_COLUMNS, CONVERT_INSERTS) if convert else (MARK_COLUMNS, MARK_INSERTS)
        for table in sorted({t for t, _ in given}):
            columns = ", ".join(sorted(c for t, c in given if t == table))
            found.append(f"GRANT UPDATE ({columns}) ON {table} TO {web}")
        found += [f"GRANT INSERT ON {table} TO {web}" for table in sorted(inserts)]
    return ";\n".join(found) + ";"


# `Deploy.assistant`: the conversation and its log. Rows are added and moved on, never deleted; no record of the CRM is among them.
ASSISTANT_CHANGES = ("crm_assistant_approval", "crm_assistant_run", "crm_assistant_thread")
ASSISTANT_INSERTS = ("crm_assistant_command", "crm_assistant_event", "crm_assistant_proposal", "crm_assistant_runread")


def assistant_grants(web):
    return (f"GRANT INSERT, UPDATE ON {', '.join(ASSISTANT_CHANGES)} TO {web};\n"
            f"GRANT INSERT ON {', '.join(ASSISTANT_INSERTS)} TO {web};\n"
            # Removes whole conversations by age, seven days at least. The role itself deletes nothing.
            f"GRANT EXECUTE ON FUNCTION crm_assistant_forget(integer) TO {web};")


def calls_grants(web):
    return "\n".join(f"GRANT INSERT, UPDATE ({', '.join(sorted(c for t, c in CALLS_COLUMNS if t == table))}) ON {table} TO {web};"
                     for table in sorted(CALLS_INSERTS))


def intake_grants(role):
    doors = ", ".join(INTAKE_DOORS)
    return ";\n".join((
        *(f"REVOKE ALL ON ALL {what} IN SCHEMA public FROM {role}" for what in ("TABLES", "SEQUENCES", "FUNCTIONS")),
        f"REVOKE ALL ON FUNCTION {doors} FROM PUBLIC", f"GRANT EXECUTE ON FUNCTION {doors} TO {role}")) + ";"


def create_roles(connect, database, bootstrap, owner, web, intake=""):
    with connect(bootstrap, "bootstrap_password") as db:
        db.execute("SELECT pg_advisory_xact_lock(727041)")
        for role, secret in ((owner, "owner_password"), (web, "db_password"), *([(intake, "intake_db_password")] if intake else [])):
            # A SCRAM verifier, made here: a failed statement in PostgreSQL's log must not carry the password.
            verifier = db.pgconn.encrypt_password(password(secret).encode(), role.encode(), b"scram-sha-256").decode()
            existing = db.execute("SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls "
                                  "FROM pg_roles WHERE rolname=%s", (role,)).fetchone()
            if existing is None:
                db.execute(sql.SQL("CREATE ROLE {} LOGIN NOINHERIT PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(verifier)))
                continue
            member = db.execute("SELECT 1 FROM pg_auth_members WHERE member = %s::regrole", (role,)).fetchone()
            if any(existing) or member:
                raise RuntimeError(f"Unexpected privileges on {role}")
            # The secret file is the truth: a changed one takes effect on this run.
            db.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(verifier)))
        names = dict(database=sql.Identifier(database), owner=sql.Identifier(owner), web=sql.Identifier(web))
        for statement in ("REVOKE ALL ON DATABASE {database} FROM PUBLIC",
                          "GRANT CONNECT ON DATABASE {database} TO {owner}, {web}",
                          "ALTER SCHEMA public OWNER TO {owner}", "REVOKE ALL ON SCHEMA public FROM PUBLIC",
                          "GRANT USAGE ON SCHEMA public TO {web}"):
            db.execute(sql.SQL(statement).format(**names))
        if intake:
            names["intake"] = sql.Identifier(intake)
            for statement in ("GRANT CONNECT ON DATABASE {database} TO {intake}", "GRANT USAGE ON SCHEMA public TO {intake}"):
                db.execute(sql.SQL(statement).format(**names))


def migrate(owner):
    # Only this one-off process reads the owner credential.
    import django
    from django.conf import settings
    from django.core.management import call_command

    settings.DATABASES["default"].update(USER=owner, PASSWORD=password("owner_password"))
    django.setup()
    call_command("migrate", interactive=False)
    call_command("migrate", check=True, interactive=False)


def planned_organizations(manifest, owners):
    """`organizations` of crm-instance.json, {name: [project, ...]}: made for the one named owner instead of the plain first workspace."""
    found = manifest.get("organizations", {})
    fits = lambda name: type(name) is str and name == name.strip() and 1 <= len(name) <= 120
    if type(found) is not dict or not all(fits(k) and type(v) is list and v and all(map(fits, v)) and len(set(v)) == len(v) for k, v in found.items()):
        raise ValueError("organizations maps each name to a list of distinct project names")
    if found and len(owners) != 1:
        raise ValueError("organizations need exactly one owner in CRM_WORKSPACE_OWNER_SHA256")
    return found


def owner_workspaces(project_name, manifest):
    """Named owners get their workspace after their first sign-in. The plan carries only SHA-256 of the addresses."""
    from django.contrib.auth import get_user_model

    from cmdop_crm.access.services import provision_owner_workspace, provision_planned_organizations
    owners = {h for h in os.environ.get("CRM_WORKSPACE_OWNER_SHA256", "").split(",") if h}
    if any(not re.fullmatch(r"[0-9a-f]{64}", h) for h in owners):
        raise ValueError("CRM_WORKSPACE_OWNER_SHA256 lists SHA-256 values")
    created, planned, made = 0, planned_organizations(manifest, owners), []
    for user_id, email in get_user_model().objects.values_list("pk", "email"):
        if email and hashlib.sha256(email.strip().lower().encode()).hexdigest() in owners:
            if planned:
                made += provision_planned_organizations(owner_user_id=user_id, organizations=planned)
            else:
                created += provision_owner_workspace(user_id=user_id, project_name=project_name)
    print(f"owner workspaces: {created} created, {len(owners)} owners named")
    if planned:
        print(f"organizations: {len(planned)} planned, created or completed: {', '.join(made) or 'none'}")


def verify(connect, web, marks=False, convert=False, moves=False):
    with connect(web, "db_password") as db:
        can_create, owns = db.execute("""
            SELECT has_schema_privilege(current_user, 'public', 'CREATE'),
                   EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                            WHERE n.nspname = 'public' AND pg_get_userbyid(c.relowner) = current_user)
        """).fetchone()
        if can_create or owns:
            raise RuntimeError("Web role may change the schema")
        # Access-granting tables: the Web role may lock rows through one inert column, never change a grant.
        granting = db.execute("""
            SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relname = ANY(%s)
               AND (has_table_privilege(current_user, c.oid, 'INSERT') OR has_table_privilege(current_user, c.oid, 'DELETE')
                    OR has_table_privilege(current_user, c.oid, 'UPDATE')
                    OR EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0
                                 AND NOT a.attisdropped AND a.attname NOT IN ('id', 'policy_generation')
                                 AND has_column_privilege(current_user, c.oid, a.attnum, 'UPDATE')))
        """, (list(GRANTING),)).fetchall()
        if granting:
            raise RuntimeError(f"Web role can change access grants: {[r[0] for r in granting]}")
        missing = [t for t in SIGN_IN if not db.execute(
            "SELECT has_table_privilege(current_user, %s, 'INSERT')", (t,)).fetchone()[0]]
        if missing:
            raise RuntimeError(f"Web role cannot complete sign-in: {missing}")
        # Production serves Sales read only, except a person's mark on a lead: name every write the role has.
        writes = db.execute("""
            SELECT c.relname, a.attname, has_column_privilege(current_user, c.oid, a.attnum, 'INSERT'),
                   has_column_privilege(current_user, c.oid, a.attnum, 'UPDATE'),
                   has_table_privilege(current_user, c.oid, 'DELETE, TRUNCATE')
              FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
              JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
             WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relname LIKE 'crm\\_sales\\_%%'
        """).fetchall()
        updates = {(table, column) for table, column, _, update, _ in writes if update}
        inserts = {table for table, _, insert, _, _ in writes if insert}
        deletes = {table for table, _, _, _, delete in writes if delete}
        if (updates, inserts, deletes) != ((MOVE_COLUMNS, MOVE_INSERTS, set()) if moves else (CONVERT_COLUMNS, CONVERT_INSERTS, set()) if convert else (MARK_COLUMNS, MARK_INSERTS, set()) if marks
                                           else (set(), set(), set())):
            raise RuntimeError(f"Web role's Sales writes differ from the plan: {sorted(updates)} {sorted(inserts)} {sorted(deletes)}")


def verify_intake(connect, intake):
    """The intake role may do nothing but hand over a lead; anything more or less stops the release."""
    with connect(intake, "intake_db_password") as db:
        tables = [r[0] for r in db.execute("""
            SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm') AND (pg_get_userbyid(c.relowner) = current_user
               OR has_table_privilege(current_user, c.oid, 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE')
               OR has_any_column_privilege(current_user, c.oid, 'SELECT, INSERT, UPDATE'))
        """).fetchall()]
        doors = {r[0] for r in db.execute("""
            SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
             WHERE n.nspname = 'public' AND p.prosecdef AND has_function_privilege(current_user, p.oid, 'EXECUTE')
        """).fetchall()}
        create = db.execute("SELECT has_schema_privilege(current_user, 'public', 'CREATE')").fetchone()[0]
        if create or tables or doors != set(INTAKE_DOORS):
            raise RuntimeError(f"The lead intake role may do more or less than hand over a lead: {tables} {sorted(doors)}")


def main():
    manifest = json.loads((Path(deploy_facts.__file__).resolve().parent.parent / "crm-instance.json").read_text())
    deploy, package = current(), manifest["django_package"]
    owner, bootstrap, web = f"{package}_owner", f"{package}_bootstrap", deploy.db_users["web"]
    intake = deploy.intake_db_user
    if len({owner, bootstrap, *deploy.db_users.values()}) != 5 or intake in (owner, bootstrap):
        raise ValueError("The owner and bootstrap roles must differ from the runtime roles")

    def connect(user, secret):
        return psycopg.connect(host=deploy.db_host, dbname=deploy.db_name, user=user, password=password(secret))

    create_roles(connect, deploy.db_name, bootstrap, owner, web, intake)
    migrate(owner)
    owner_workspaces(manifest["name"].replace("_", " ").title(), manifest)
    with connect(owner, "owner_password") as db:
        db.execute(web_grants(ROLE_SQL.read_text(), web))
        if deploy.sales:
            db.execute(mark_grants(web, deploy.lead_marks, deploy.lead_convert, deploy.deal_moves))
        if deploy.assistant:
            db.execute(assistant_grants(web))
        if deploy.calls:
            db.execute(calls_grants(web))
        if intake:
            db.execute(intake_grants(intake))
            # The first run makes the projects; a later one names the project that takes the leads. Until then the intake stores nothing.
            if inbox := os.environ.get("CRM_INTAKE_PROJECT_ID"):
                db.execute("INSERT INTO crm_sales_intakebinding (role, project_id) VALUES (%s, %s) "
                           "ON CONFLICT (role) DO UPDATE SET project_id = excluded.project_id", (intake, inbox))
    verify(connect, web, deploy.lead_marks, deploy.lead_convert, deploy.deal_moves)
    if intake:
        verify_intake(connect, intake)
    print(f"PASS {manifest['name']} schema and Web role{' and lead intake role' if intake else ''}")


if __name__ == "__main__":
    main()
