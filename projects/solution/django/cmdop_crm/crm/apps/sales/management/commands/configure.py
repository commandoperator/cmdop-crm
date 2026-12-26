"""`configure`: the one way configuration changes.

    manage.py configure --tenant T --project P --dump > sales.json     # start from what is there
    manage.py configure --tenant T --project P --file sales.json       # the plan, nothing changes
    manage.py configure --tenant T --project P --file sales.json --apply [--overwrite]
    manage.py configure --tenant T --project P --undo 42

The file is JSON or TOML with `pipelines` and `choices` (see `cmdop_crm.crm.apps.sales.configure`). Drift (a row someone
else changed since) is skipped unless --overwrite; blocked steps (deals on a stage) never run.
"""
import json
import tomllib
from pathlib import Path
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from cmdop_crm.crm.apps.sales import configure


class Command(BaseCommand):
    help = "Plan, apply or undo the project's sales configuration (stages and field choices)."

    def add_arguments(self, parser):
        parser.add_argument("--tenant", type=UUID, required=True)
        parser.add_argument("--project", type=UUID, required=True)
        what = parser.add_mutually_exclusive_group(required=True)
        what.add_argument("--file", type=Path)
        what.add_argument("--dump", action="store_true")
        what.add_argument("--undo", type=int)
        what.add_argument("--provision", action="store_true", help="Create the project's configuration account.")
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--overwrite", action="store_true", help="Also apply steps whose rows drifted.")

    def handle(self, *args, tenant, project, file, dump, undo, provision, apply, overwrite, **options):
        scope = dict(tenant_id=tenant, project_id=project)
        if provision:
            self.stdout.write(f"configuration account {configure.provision_config_actor(**scope)}")
            return
        if dump:
            self.stdout.write(json.dumps(configure.dump(**scope), indent=2, ensure_ascii=False))
            return
        if undo is not None:
            self.stdout.write(f"undone as change {configure.undo(**scope, change_id=undo)}")
            return
        text = file.read_text(encoding="utf-8")
        try:
            document = tomllib.loads(text) if file.suffix == ".toml" else json.loads(text)
        except (ValueError, tomllib.TOMLDecodeError) as error:
            raise CommandError(f"{file}: {error}") from error
        if not apply:
            result = configure.plan(**scope, document=document)
            for line in result.lines() or ["nothing to change"]:
                self.stdout.write(line)
            return
        result, done, skipped = configure.apply(**scope, document=document, overwrite=overwrite)
        for step in done:
            self.stdout.write(f"applied: {step.says}")
        for step in skipped:
            self.stdout.write(f"skipped: {step.line()}")
        self.stdout.write(f"{len(result.new_pipelines)} new pipeline(s), {len(done)} applied, {len(skipped)} skipped")
