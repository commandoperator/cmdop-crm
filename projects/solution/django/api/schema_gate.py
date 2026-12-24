"""Explicit initial schema bootstrap for the synthetic CRM integration only.

The ordinary server start checks migration history; it never applies migrations.
Existing databases with pending migrations require the separately reviewed
upgrade procedure. This lock serializes this bootstrap tool, not arbitrary
Django commands or a live production migration.
"""

from contextlib import contextmanager
import os
import sys

from django.core.management import call_command
from django.db import connections
from django.db.migrations.executor import MigrationExecutor

# Stable, CRM-owned PostgreSQL session advisory lock for initial schema work.
LOCK_KEY = 0x43524D534348454D


class SchemaGateError(RuntimeError):
    """A fixed, credential-free refusal at the bootstrap boundary."""


@contextmanager
def locked_schema():
    connection = connections["default"]
    if connection.vendor != "postgresql" or connection.in_atomic_block:
        raise SchemaGateError("Synthetic schema gate requires its own PostgreSQL session")
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), current_user, current_schema()")
        if cursor.fetchone() != ("crm_synthetic", "crm_synthetic", "public"):
            raise SchemaGateError("Unexpected synthetic database identity")
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [LOCK_KEY])
        if cursor.fetchone() != (True,):
            raise SchemaGateError("Another schema operation holds the CRM lock")
    session = connection.connection
    try:
        yield connection
        if connection.connection is not session:
            raise SchemaGateError("Schema connection changed; review required")
    finally:
        if connection.connection is session:
            # Closing the session also releases the advisory lock on failure.
            connection.close()
        else:
            session.close()
            connection.close()


def pending(connection):
    executor = MigrationExecutor(connection)
    loader = executor.loader
    loader.check_consistent_history(connection)
    if loader.detect_conflicts() or not loader.graph.leaf_nodes():
        raise SchemaGateError("Unexpected migration graph; review required")
    return bool(executor.migration_plan(loader.graph.leaf_nodes()))


def require_ready():
    """Read migration history only; never create a recorder or apply a migration."""
    with locked_schema() as connection:
        if pending(connection):
            raise SchemaGateError("Pending migrations; explicit schema operation required")


def initialize_empty():
    """Allow an initial bootstrap or an already-current no-op, never an upgrade."""
    with locked_schema() as connection:
        if not pending(connection):
            return "already_current"
        # Include user relations outside the search path, not merely the
        # expected app tables. A partial bootstrap is intentionally not empty.
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                    WHERE n.nspname <> 'information_schema' AND left(n.nspname,3) <> 'pg_'
                      AND c.relkind IN ('r','p','v','m','f','S')
                )
            """)
            if cursor.fetchone() != (False,):
                raise SchemaGateError("Nonempty database has pending migrations; reviewed upgrade required")
        session = connection.connection
        call_command("migrate", database="default", interactive=False, verbosity=0)
        if connection.connection is not session or pending(connection):
            raise SchemaGateError("Initial schema completion could not be verified")
        return "initialized"


def main():
    # No alternate settings profile or generic DB argument is accepted here.
    # Lower-level functions have disposable PostgreSQL tests, not a CLI bypass.
    if (len(sys.argv) != 2 or sys.argv[1] not in {"serve", "check", "initialize"}
            or os.environ.get("CRM_STAGE") != "integration"
            or os.environ.get("DJANGO_SETTINGS_MODULE", "api.settings.base") != "api.settings.base"):
        print("Synthetic schema gate requires the explicit integration profile and operation", file=sys.stderr)
        return 1
    os.environ["DJANGO_SETTINGS_MODULE"] = "api.settings.base"
    try:
        import django
        from django.conf import settings
        django.setup()
        db = settings.DATABASES["default"]
        if (db.get("HOST"), str(db.get("PORT")), db.get("NAME"), db.get("USER")) != (
                "postgres", "5432", "crm_synthetic", "crm_synthetic"):
            raise SchemaGateError("Unexpected configured synthetic database target")
        mode = sys.argv[1]
        if mode == "initialize":
            print("CRM schema:", initialize_empty(), flush=True)
        else:
            require_ready()
            print("CRM schema: migration history current", flush=True)
            if mode == "serve":
                os.execv("/opt/venv/bin/uvicorn", [
                    "/opt/venv/bin/uvicorn", "api.asgi:application", "--host", "0.0.0.0",
                    "--port", "8000", "--no-access-log",
                ])
    except SchemaGateError as exc:
        print("CRM schema gate refused:", str(exc), file=sys.stderr)
        return 1
    except Exception as exc:
        # CLI boundary: do not echo remote errors, database URLs or config
        # validation inputs. The operator can inspect an authorized redacted log.
        print("CRM schema gate failed:", type(exc).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
