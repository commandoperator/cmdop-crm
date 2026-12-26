"""`erase_requested`: carry out what the business's own site asked to erase (see `EraseRequest` and `cmdop_crm.crm.erasure`).

    manage.py erase_requested --tenant T --project P            # shows what would go, then rolls back
    manage.py erase_requested --tenant T --project P --apply    # keeps it; there is no undo

A person runs it. One request that needs a decision stays open and the others go on. More than twenty at once are refused: that is more
likely a fault of the site than twenty people who left. `--limit` raises it. Prints keys and counts only.
"""
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from cmdop_crm.access.services import ALIAS
from cmdop_crm.crm.apps.sales.models import EraseRequest, Lead
from cmdop_crm.crm.erasure import PersonUnclear, erase_person


class Command(BaseCommand):
    help = "Erase the people whose accounts on the site are gone: a dry run unless --apply. There is no undo."

    def add_arguments(self, parser):
        parser.add_argument("--tenant", type=UUID, required=True)
        parser.add_argument("--project", type=UUID, required=True)
        parser.add_argument("--limit", type=int, default=20)
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, tenant, project, limit, apply, **options):
        waiting = list(EraseRequest.objects.using(ALIAS).filter(
            project_id=project, project__tenant_id=tenant, done_at__isnull=True).order_by("requested_at", "pk"))
        if len(waiting) > limit:
            raise CommandError(f"{len(waiting)} requests at once: ask the site first, then give --limit")
        say, left = self.stdout.write, 0
        for ask in waiting:
            if not Lead.objects.using(ALIAS).filter(tenant_id=tenant, project_id=project, intake_key=ask.intake_key).exists():
                say(f"{ask.intake_key}: no such lead came; the key stays closed")
                outcome = EraseRequest.Outcome.NO_LEAD
            else:
                try:
                    done = erase_person(tenant_id=tenant, project_id=project, intake_key=ask.intake_key, apply=apply)
                except PersonUnclear as error:
                    left += 1
                    say(f"{ask.intake_key}: a person has to decide: {error}")
                    continue
                say(f"{ask.intake_key}: {done.leads} leads, {done.contacts} contacts, {done.notes} notes emptied"
                    + (f"; by hand: {len(done.deal_ids)} deals" if done.deal_ids else "")
                    + (f"; by hand: {done.mail_threads} mail threads" if done.mail_threads else ""))
                outcome = EraseRequest.Outcome.ERASED
            if apply:
                ask.outcome, ask.done_at = outcome, timezone.now()
                ask.save(using=ALIAS, update_fields=("outcome", "done_at"))
        say(f"{len(waiting)} requests, {left} left open" if waiting else "nobody asked")
        say("carried out" if apply else "nothing was kept")
