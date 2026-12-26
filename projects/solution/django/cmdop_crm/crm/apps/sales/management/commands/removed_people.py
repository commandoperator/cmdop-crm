"""`removed_people`: who was taken out of People here, and bring one back (see `cmdop_crm.crm.apps.contacts.presence`).

    manage.py removed_people --tenant T --project P                          # ids and days, newest first
    manage.py removed_people --tenant T --project P --name-file who.txt      # only those whose name holds the text in the private file
    manage.py removed_people --tenant T --project P --restore ID             # does it, then rolls back
    manage.py removed_people --tenant T --project P --restore ID --apply     # keeps it

The page offers Undo only until it is loaded again; this is the way back after that. The person returns with their addresses, notes and
history. Somebody erased or merged never comes back this way. Names are never printed: a name goes in by a private file.
"""
from pathlib import Path
from uuid import UUID, uuid4

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Max, Q

from cmdop_crm.access.services import ALIAS, AccessUnavailable
from cmdop_crm.crm.apps.contacts.models import ContactProject
from cmdop_crm.crm.apps.contacts.presence import set_presence
from cmdop_crm.crm.apps.sales.intake_actor import provision_intake_actor

SHOWN = 100


class Command(BaseCommand):
    help = "List people taken out of People, or bring one back; a dry run unless --apply."

    def add_arguments(self, parser):
        parser.add_argument("--tenant", type=UUID, required=True)
        parser.add_argument("--project", type=UUID, required=True)
        what = parser.add_mutually_exclusive_group()
        what.add_argument("--name-file", type=Path)
        what.add_argument("--restore", type=UUID, metavar="ID")
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, tenant, project, name_file, restore, apply, **options):
        if apply and not restore:
            raise CommandError("--apply goes with --restore")
        gone = ContactProject.objects.using(ALIAS).filter(
            tenant_id=tenant, project_id=project, enabled=False, contact__erased_at__isnull=True, contact__merged_into__isnull=True)
        if restore:
            if not gone.filter(contact_id=restore).exists():
                raise CommandError("nobody with this id was removed here")
            with transaction.atomic(using=ALIAS):
                actor = provision_intake_actor(tenant_id=tenant, project_id=project)
                try:
                    set_presence(actor_id=actor, tenant_id=tenant, project_id=project, kind="contact", record_id=restore,
                                 present=True, command_id=uuid4())
                except AccessUnavailable:
                    raise CommandError("this project or this person is not available") from None
                if not apply:
                    transaction.set_rollback(True, using=ALIAS)
            self.stdout.write(f"{restore} is back in People" if apply else f"{restore} would come back; nothing was kept")
            return
        if name_file:
            words = name_file.read_text(encoding="utf-8").strip()
            if not words:
                raise CommandError("the file is empty")
            gone = gone.filter(contact__name__icontains=words)
        rows = gone.annotate(since=Max("contact__directorypresencechange__created_at", filter=Q(
            contact__directorypresencechange__project_id=project, contact__directorypresencechange__present=False))).order_by("-since", "contact_id")
        for row in rows[:SHOWN]:
            self.stdout.write(f"{row.contact_id}  {row.since:%Y-%m-%d}" if row.since else f"{row.contact_id}  day unknown")
        self.stdout.write(f"{rows.count()} removed" + (" with this name" if name_file else ""))
