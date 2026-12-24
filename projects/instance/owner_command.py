"""Run one reviewed configuration, import or erase command as the instance's schema owner, then end.

The Web role cannot write Sales, so these commands cannot run in the serving container. They run in the one-off
`provision` service of `crm_core.py compose --provision`, the only one that mounts the owner password:

    docker compose -p PROJECT -f PLAN run --rm --no-deps -v /private/rows.jsonl:/tmp-in/rows.jsonl:ro provision \\
        /opt/venv/bin/python -B /opt/crm/owner_command.py import_records --tenant T --project P --file /tmp-in/rows.jsonl
"""
import json
from pathlib import Path
import sys

import deploy_facts  # chooses this instance's deployment

COMMANDS = ("configure", "import_records", "erase_person", "erase_requested", "removed_people")


def main(argv):
    if not argv or argv[0] not in COMMANDS or any(a.split("=")[0] in ("--settings", "--pythonpath") for a in argv):
        raise SystemExit("usage: owner_command.py " + "|".join(COMMANDS) + " [arguments]")
    manifest = json.loads((Path(deploy_facts.__file__).resolve().parent.parent / "crm-instance.json").read_text())

    import django
    from django.conf import settings
    from django.core.management import execute_from_command_line

    secret = Path("/run/secrets/owner_password").read_text().rstrip("\n")
    settings.DATABASES["default"].update(USER=f"{manifest['django_package']}_owner", PASSWORD=secret)
    django.setup()
    execute_from_command_line(["manage.py", *argv])


if __name__ == "__main__":
    main(sys.argv[1:])
