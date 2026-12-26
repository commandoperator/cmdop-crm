"""`import_records`: people and old leads from another system, as JSON lines (see `cmdop_crm.crm.apps.sales.bulk_import`).

    manage.py import_records --tenant T --project P --provision                  # once: the intake account
    manage.py import_records --tenant T --project P --file rows.jsonl            # does it all, then rolls back
    manage.py import_records --tenant T --project P --file rows.jsonl --apply    # keeps it, unless a row is refused

Prints counts and row numbers only. Keep the file private: it holds client data and never belongs in Git.
"""
import json
from pathlib import Path
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from cmdop_crm.crm.apps.sales.bulk_import import run
from cmdop_crm.crm.apps.sales.intake_actor import provision_intake_actor


class Command(BaseCommand):
    help = "Import contacts and old leads; a dry run unless --apply."

    def add_arguments(self, parser):
        parser.add_argument("--tenant", type=UUID, required=True)
        parser.add_argument("--project", type=UUID, required=True)
        what = parser.add_mutually_exclusive_group(required=True)
        what.add_argument("--file", type=Path)
        what.add_argument("--provision", action="store_true", help="Create or confirm the project's intake account.")
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, tenant, project, file, provision, apply, **options):
        if provision:
            provision_intake_actor(tenant_id=tenant, project_id=project)
            self.stdout.write("intake account ready")
            return
        rows = []
        for number, line in enumerate(file.read_text(encoding="utf-8").split("\n"), 1):
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    raise CommandError(f"line {number} is not JSON") from None
        result = run(tenant_id=tenant, project_id=project, rows=rows, apply=apply)
        for outcome, count in sorted(result.counts.items()):
            self.stdout.write(f"{count:6} {outcome}")
        for number, reason in result.refused:
            self.stdout.write(f"row {number} refused: {reason}")
        self.stdout.write("imported" if result.applied else "nothing was kept")
        if apply and not result.applied:
            raise CommandError(f"{len(result.refused)} rows refused")
