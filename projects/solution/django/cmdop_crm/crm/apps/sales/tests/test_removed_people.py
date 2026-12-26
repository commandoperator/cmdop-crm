"""Somebody taken out of People by mistake comes back after the page's Undo is gone."""
from io import StringIO
from pathlib import Path
import tempfile
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.core.management import CommandError, call_command
from django.test import TestCase
from django.utils import timezone

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.crm.apps.contacts.models import Contact, ContactChannel, ContactProject, DirectoryPresenceChange
from cmdop_crm.crm.apps.contacts.presence import set_presence
from cmdop_crm.crm.apps.sales.bulk_import import run
from cmdop_crm.crm.apps.sales.intake_actor import provision_intake_actor

from .test_services import SalesServiceFixture


class RemovedPeopleTests(SalesServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.place = dict(tenant_id=self.tenant.pk, project_id=self.project.pk)
        self.actor = provision_intake_actor(**self.place)
        run(**self.place, apply=True, rows=[
            {"type": "contact", "source": "shop-user", "id": str(n), "name": name, "emails": [f"p{n}@example.invalid"], "phones": []}
            for n, name in enumerate(("Avery Quinn", "Blake Reed"))])
        self.avery, self.blake = (Contact.objects.get(tenant=self.tenant, name=n) for n in ("Avery Quinn", "Blake Reed"))
        for person in (self.avery, self.blake):
            set_presence(actor_id=self.actor, **self.place, kind="contact", record_id=person.pk, present=False, command_id=uuid4())

    def command(self, *more):
        out = StringIO()
        call_command("removed_people", "--tenant", str(self.tenant.pk), "--project", str(self.project.pk), *more, stdout=out)
        return out.getvalue()

    def present(self, person):
        return ContactProject.objects.get(project=self.project, contact=person).enabled

    def test_the_list_holds_ids_and_days_and_no_name(self):
        said = self.command()
        self.assertIn(f"{self.avery.pk}  {timezone.now():%Y-%m-%d}", said)
        self.assertIn("2 removed", said)
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "who"
            file.write_text("avery\n")
            found = self.command("--name-file", str(file))
        self.assertIn(str(self.avery.pk), found)
        self.assertNotIn(str(self.blake.pk), found)
        for private in ("Avery", "avery", "Quinn", "Blake", "@"):
            self.assertNotIn(private, said + found)

    def test_one_comes_back_whole_and_only_with_apply(self):
        self.assertIn("nothing was kept", self.command("--restore", str(self.avery.pk)))
        self.assertFalse(self.present(self.avery))
        self.assertIn("is back in People", self.command("--restore", str(self.avery.pk), "--apply"))
        self.assertTrue(self.present(self.avery))
        self.assertFalse(self.present(self.blake))
        self.assertTrue(ContactChannel.objects.get(contact=self.avery, project=self.project).enabled)
        self.assertEqual(DirectoryPresenceChange.objects.filter(contact=self.avery, present=True).count(), 1)
        with self.assertRaisesRegex(CommandError, "nobody with this id"):
            self.command("--restore", str(self.avery.pk), "--apply")

    def test_an_erased_or_foreign_person_never_comes_back_this_way(self):
        Contact.objects.filter(pk=self.avery.pk).update(erased_at=timezone.now())
        for person in (self.avery.pk, uuid4()):
            with self.assertRaisesRegex(CommandError, "nobody with this id"):
                self.command("--restore", str(person), "--apply")
        self.assertIn("1 removed", self.command())
        with self.assertRaises(CommandError):
            self.command("--apply")
