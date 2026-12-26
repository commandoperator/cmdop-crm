"""Issue, switch off and list API keys.

A trusted operator step on the server, run by an operator: there is no form and no key
can issue another. `issue` prints the key once; it is never stored or shown again. `list` shows labels and kinds,
never a secret.

    manage.py api_keys issue --tenant T --project P --email casey@example.com --kind read --label "Claude on the Mac"
    manage.py api_keys revoke --key K
    manage.py api_keys list --project P
"""
from uuid import UUID

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from cmdop_crm.access.api_keys import issue_api_key, revoke_api_key
from cmdop_crm.access.models import ApiKey
from cmdop_crm.access.services import ALIAS, AccessUnavailable


class Command(BaseCommand):
    help = "Issue, switch off or list API keys. The key is printed once, when issued."

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="action", required=True)
        issue = sub.add_parser("issue")
        issue.add_argument("--tenant", type=UUID, required=True)
        issue.add_argument("--project", type=UUID, required=True)
        issue.add_argument("--email", required=True)
        issue.add_argument("--kind", choices=ApiKey.Kind.values, required=True)
        issue.add_argument("--label", required=True)
        revoke = sub.add_parser("revoke")
        revoke.add_argument("--key", type=UUID, required=True)
        listing = sub.add_parser("list")
        listing.add_argument("--project", type=UUID, required=True)

    def handle(self, *args, action, **options):
        if action == "issue":
            user = get_user_model()._base_manager.using(ALIAS).filter(email__iexact=options["email"]).first()
            if user is None:
                raise CommandError("No account with that address.")
            try:
                key_id, token = issue_api_key(tenant_id=options["tenant"], project_id=options["project"],
                                              user_id=user.pk, kind=options["kind"], label=options["label"])
            except (AccessUnavailable, ValueError) as error:
                raise CommandError(str(error)) from None
            self.stdout.write(f"key {key_id} ({options['kind']}): {token}")
            self.stdout.write("Shown once. Store it in the tool now; it cannot be read again.")
        elif action == "revoke":
            revoke_api_key(key_id=options["key"])
            self.stdout.write(f"key {options['key']} switched off")
        else:
            for key in ApiKey.objects.using(ALIAS).select_related("membership__user").filter(
                    project_id=options["project"]).order_by("created_at"):
                state = "on" if key.enabled else "off"
                used = key.last_used_at.isoformat() if key.last_used_at else "never"
                self.stdout.write(f"{key.pk} {key.kind} {state} {key.membership.user.email} \"{key.label}\" used {used}")
