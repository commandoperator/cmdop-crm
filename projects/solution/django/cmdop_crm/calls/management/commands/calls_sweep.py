"""Daily calls sweep: erase guest seats never tied to a person after the guest retention, and forget webhook
event ids past any redelivery. Prints one line of counts."""
from django.core.management.base import BaseCommand

from cmdop_crm.calls.erasure import sweep_guests
from cmdop_crm.calls.webhooks import sweep_events


class Command(BaseCommand):
    help = "Erase old unlinked guest seats of calls; forget old webhook event ids."

    def handle(self, *args, **options):
        self.stdout.write(f"calls sweep: {sweep_guests()} guest seat(s) erased, {sweep_events()} event id(s) forgotten")
