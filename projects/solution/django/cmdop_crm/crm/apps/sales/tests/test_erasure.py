"""A person who asks for it leaves the CRM, and an import does not bring them back."""
from io import StringIO
from pathlib import Path
import tempfile
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.core.management import CommandError, call_command
from django.db import connection
from django.test import TestCase

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.crm.apps.contacts.models import Contact, ContactChannel
from cmdop_crm.crm.apps.sales.bulk_import import run
from cmdop_crm.crm.apps.sales.intake_actor import provision_intake_actor
from cmdop_crm.crm.apps.sales.models import FieldChange, Lead
from cmdop_crm.crm.apps.sales.reads import get_lead, list_leads
from cmdop_crm.crm.apps.sales.services import configure_lead_sources
from cmdop_crm.crm.erasure import ERASED, PersonUnclear, erase_person

from .test_services import SalesServiceFixture

SECRETS = ("Avery", "Quinn", "avery@", "+15550100", "Quinn Cars", "Private question", "@avery", "Prepared words", "Ask Avery")


class ErasureTests(SalesServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.place = dict(tenant_id=self.tenant.pk, project_id=self.project.pk)
        configure_lead_sources(**self.place, brands=[], sources=[{"key": "old_forms", "name": "Old forms", "sender": "arrived"}])
        provision_intake_actor(**self.place)
        self.rows = [
            {"type": "contact", "source": "shop-user", "id": "1", "name": "Avery Quinn", "emails": ["avery@example.invalid"],
             "phones": ["+15550100"]},
            {"type": "contact", "source": "shop-user", "id": "2", "name": "Blake Reed", "emails": ["blake@example.invalid"], "phones": []},
            self.row("1", "avery@example.invalid", status="contacted"), self.row("2", "Avery@Example.invalid"),
            self.row("3", "blake@example.invalid", name="Blake Reed", message="Another question", company="", phone="",
                     contact_handle="", details={}, reply_text="Other words")]
        self.assertTrue(run(**self.place, rows=self.rows, apply=True).applied)
        self.lead = Lead.objects.get(intake_key="shop-lead:1")
        Lead.objects.filter(pk=self.lead.pk).update(notes="Ask Avery again")

    def row(self, key, email, **values):
        return {"type": "lead", "key": f"shop-lead:{key}", "source": "old_forms", "received_at": "2026-01-31T10:00:00+00:00",
                "status": "new", "name": "Avery Quinn", "email": email, "phone": "+15550100", "company": "Quinn Cars",
                "message": "Private question", "contact_channel": "telegram", "contact_handle": "@avery",
                "details": {"city": "Avery town"}, "reply_text": "Prepared words", "reply_author": "AI assistant"} | values

    def erase(self, apply=True, **who):
        return erase_person(**self.place, apply=apply, **(who or {"intake_key": "shop-lead:1"}))

    def everything(self):
        """Every text of every table, so that a field added later cannot be forgotten."""
        with connection.cursor() as cursor:
            cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            found = []
            for (table,) in cursor.fetchall():
                cursor.execute(f'SELECT t::text FROM "{table}" t')
                found += [f"{table} {row}" for (row,) in cursor.fetchall()]
        return "\n".join(found)

    def assertGone(self):
        rows = self.everything().split("\n")
        self.assertEqual([row[:300] for row in rows if any(secret in row for secret in SECRETS)], [])

    def test_nothing_of_the_person_is_left_in_any_table_and_others_stay(self):
        before = self.everything()
        for secret in SECRETS:
            self.assertIn(secret, before)
        done = self.erase()
        self.assertEqual((done.contacts, done.leads), (1, 2))
        after = self.everything()
        self.assertGone()
        for kept in ("Blake Reed", "blake@example.invalid", "Another question", "Other words"):
            self.assertIn(kept, after)
        self.assertEqual(Contact.objects.get(pk=done.contact_ids[0]).name, ERASED)

    def test_a_dry_run_keeps_everything_and_a_repeat_changes_nothing(self):
        before = self.everything()
        self.assertEqual(self.erase(apply=False).leads, 2)
        self.assertEqual(self.everything(), before)
        contact = self.erase().contact_ids[0]
        after = self.everything()
        for who in ({"intake_key": "shop-lead:1"}, {"contact_id": contact}):
            again = self.erase(**who)
            self.assertEqual((again.contacts, again.leads), (0, 0))
        self.assertEqual(self.everything(), after)

    def test_the_same_person_by_address_by_id_and_by_key(self):
        contact = ContactChannel.objects.get(lookup="avery@example.invalid").contact_id
        for who in ({"email": " AVERY@example.invalid"}, {"contact_id": contact}, {"intake_key": "shop-lead:2"}):
            with self.subTest(who=list(who)):
                done = self.erase(apply=False, **who)
                self.assertEqual((done.contacts, done.leads, done.contact_ids), (1, 2, (contact,)))

    def test_a_repeated_import_does_not_bring_them_back(self):
        self.erase()
        after = self.everything()
        again = run(**self.place, rows=self.rows, apply=True)
        self.assertEqual((again.applied, dict(again.counts)),
                         (True, {"contact erased, left out": 1, "contact same": 1, "lead same": 3}))
        self.assertGone()
        self.assertEqual(self.everything().count("\n"), after.count("\n"))
        fresh = run(**self.place, rows=[self.row("9", "avery@example.invalid")], apply=True)
        self.assertEqual(dict(fresh.counts), {"lead new, unknown person": 1})

    def test_the_erased_leads_leave_every_list(self):
        scope = self.scope
        self.erase()
        self.assertEqual([card.name for card in list_leads(**scope)], ["Blake Reed"])
        with self.assertRaises(Exception) as refused:
            get_lead(**scope, lead_id=self.lead.pk)
        self.assertEqual(type(refused.exception).__name__, "AccessUnavailable")
        with self.assertRaises(Exception):
            self.status(self.lead.pk, "contacted", 3)
        self.assertFalse(FieldChange.objects.filter(lead=self.lead, changes__icontains="avery").exists())

    def test_an_address_two_people_hold_needs_an_id_and_the_other_person_stays(self):
        blake = ContactChannel.objects.get(lookup="blake@example.invalid")
        ContactChannel.objects.create(tenant=self.tenant, project=self.project, contact_id=blake.contact_id, kind="email",
                                      value="avery@example.invalid", lookup="avery@example.invalid", source="operator")
        with self.assertRaisesRegex(PersonUnclear, str(blake.contact_id)):
            self.erase(email="avery@example.invalid")
        done = self.erase(contact_id=blake.contact_id)
        self.assertEqual((done.contacts, done.leads), (1, 1))
        self.assertIn("Avery Quinn", self.everything())

    def test_a_deal_is_left_for_a_person_and_named_by_its_id(self):
        lead, _ = self.intake("form:deal")
        deal = self.convert(lead).deal_id
        self.assertEqual(self.erase(contact_id=self.person.contact_id).deal_ids, (deal,))

    def test_nobody_and_another_organization(self):
        for who in ({"email": "nobody@example.invalid"}, {"intake_key": "none"}, {"contact_id": uuid4()}, {"email": "no address"}):
            with self.subTest(who=who), self.assertRaises(PersonUnclear):
                self.erase(**who)
        with self.assertRaises(PersonUnclear):
            erase_person(tenant_id=uuid4(), project_id=self.project.pk, email="avery@example.invalid", apply=True)
        with self.assertRaises(ValueError):
            self.erase(email="a@example.invalid", intake_key="b")

    def test_the_command_says_ids_and_counts_only(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "who"
            file.write_text("avery@example.invalid\n")
            for extra, end in (([], "nothing was kept"), (["--apply"], "erased")):
                out = StringIO()
                call_command("erase_person", "--tenant", str(self.tenant.pk), "--project", str(self.project.pk),
                             "--email-file", str(file), *extra, stdout=out)
                self.assertEqual(out.getvalue().strip().splitlines()[-1], end)
                self.assertNotIn("avery", out.getvalue().lower())
            with self.assertRaises(CommandError):
                call_command("erase_person", "--tenant", str(self.tenant.pk), "--project", str(self.project.pk),
                             "--email-file", str(file), "--apply", stdout=StringIO())

    def test_the_assistants_conversations_about_the_person_go_and_others_stay(self):
        if not apps.is_installed("cmdop_crm.crm.apps.assistant"):
            self.skipTest("This profile has no assistant.")
        from datetime import timedelta
        from django.utils import timezone
        from cmdop_crm.crm.apps.assistant.models import Approval, Command, Event, Proposal, Run, RunRead, Thread

        def talk(title, pieces=(), focus=None, read=None, note=None, question="What now?"):
            scope = dict(tenant=self.tenant, project=self.project, owner=self.user)
            thread = Thread.objects.create(**scope, engine="claude", title=title)
            run = Run.objects.create(**scope, thread=thread, question=question, state="answered", finished_at=timezone.now(),
                                     deadline=timezone.now() + timedelta(minutes=1), focus_kind=focus[0] if focus else "",
                                     focus_id=focus[1] if focus else None)
            for seq, text in enumerate(pieces, 1):
                Event.objects.create(run=run, seq=seq, kind="text.delta", data={"text": text})
            Command.objects.create(project=self.project, actor=self.user, command_id=uuid4(), action="ask", payload_digest="0" * 64, run=run)
            Approval.objects.create(run=run, key="a1", title="read a record")
            if read:
                RunRead.objects.create(run=run, kind=read[0], record_id=read[1], contacts=read[2])
            if note:
                Proposal.objects.create(run=run, kind="note", target_kind="contact", target_id=uuid4(), title="Note", payload={"text": note})
            return thread.pk

        avery, blake = (Contact.objects.get(name=n).pk for n in ("Avery Quinn", "Blake Reed"))
        gone = [talk("Open lead", focus=("lead", self.lead.pk)), talk("Read", read=("contact", avery, [str(avery)])),
                talk("Their deal", read=("deal", uuid4(), [str(avery), str(blake)])), talk("Cut in two", pieces=("Write to Ave", "ry\nQuinn first.")),
                talk("Asked", question="Where is avery@example.invalid?"), talk("Noted", note="Call avery quinn back")]
        kept = [talk("Blake", focus=("contact", blake), pieces=("Blake Reed waits.",)), talk("Duties", read=("obligations", None, []), pieces=("Averyquinnia is a town.",))]
        self.assertEqual(self.erase(apply=False).assistant_conversations, len(gone))
        self.assertEqual(Thread.objects.count(), len(gone) + len(kept), "a dry run keeps them")
        self.assertEqual(self.erase().assistant_conversations, len(gone))
        self.assertEqual(set(Thread.objects.values_list("pk", flat=True)), set(kept))
        Event.objects.filter(run__thread=kept[1]).delete()  # the town whose name only begins like the person's
        self.assertGone()
        self.assertEqual(self.erase().assistant_conversations, 0)
