"""`erase_person`: take one person out of this organization's CRM (see `cmdop_crm.crm.erasure`).

    manage.py erase_person --tenant T --project P --key site-lead:17            # does it all, then rolls back
    manage.py erase_person --tenant T --project P --key site-lead:17 --apply    # keeps it; there is no undo

`--contact ID` or `--email-file PATH` (one address in a private file, so that it stays out of the process list and the
shell history) name the person as well. Prints counts and ids only.
"""
from pathlib import Path
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from cmdop_crm.crm.erasure import PersonUnclear, erase_person


class Command(BaseCommand):
    help = "Erase one person: a dry run unless --apply. There is no undo."

    def add_arguments(self, parser):
        parser.add_argument("--tenant", type=UUID, required=True)
        parser.add_argument("--project", type=UUID, required=True)
        who = parser.add_mutually_exclusive_group(required=True)
        who.add_argument("--key", help="the intake key of one of their leads")
        who.add_argument("--contact", type=UUID)
        who.add_argument("--email-file", type=Path)
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, tenant, project, key, contact, email_file, apply, **options):
        email = email_file.read_text(encoding="utf-8").strip() if email_file else None
        if email_file and not email:
            raise CommandError("the file is empty")
        try:
            done = erase_person(tenant_id=tenant, project_id=project, email=email, contact_id=contact, intake_key=key,
                                apply=apply)
        except PersonUnclear as error:
            raise CommandError(str(error)) from None
        say = self.stdout.write
        say(f"{done.leads:6} leads emptied\n{done.contacts:6} contacts emptied")
        for name, count in sorted(done.calls.items()):
            say(f"{count:6} calls: {name}")
        if done.deal_ids:
            say("by hand: these deals may still name them: " + ", ".join(map(str, done.deal_ids)))
        say(f"{done.notes:6} notes emptied")
        if done.deal_notes:
            say(f"by hand: {done.deal_notes} notes on these deals, taken off ones included")
        if done.assistant_conversations:
            say(f"assistant: {done.assistant_conversations} conversations about them")
        if done.mail_threads:
            say(f"by hand: {done.mail_threads} mail threads; delete them in the mailbox")
        if done.mailbox_drafts:
            say(f"by hand: {done.mailbox_drafts} drafts in the mailbox")
        say("by hand: the system the person came from, and older backups")
        if done.contact_ids:
            say("after a restore erase again with --contact " + " / ".join(map(str, done.contact_ids)))
        say("erased" if apply else "nothing was kept")
