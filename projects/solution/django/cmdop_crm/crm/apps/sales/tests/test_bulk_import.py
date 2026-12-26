"""Old records come in once, quietly, and only whole."""
from io import StringIO
import json
from pathlib import Path
import tempfile
from unittest import SkipTest

from django.apps import apps
from django.core.management import CommandError, call_command
from django.test import TestCase

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.models import Contact, ContactChannel
from cmdop_crm.crm.apps.sales.bulk_import import run
from cmdop_crm.crm.apps.sales.intake_actor import act_on_ready_leads, provision_intake_actor
from cmdop_crm.crm.apps.sales.models import Deal, EngineEvent, Lead
from cmdop_crm.crm.apps.sales.services import configure_lead_sources

from .test_services import SalesServiceFixture


def person(key="1", **values):
    return {"type": "contact", "source": "shop-user", "id": key, "name": "Avery Quinn",
            "emails": ["avery@example.invalid"], "phones": []} | values


def lead(key="shop-lead:1", **values):
    return {"type": "lead", "key": key, "source": "old_forms", "received_at": "2026-01-31T10:00:00+00:00",
            "status": "contacted", "name": "Avery Quinn", "email": "avery@example.invalid",
            "message": "A question"} | values


class BulkImportTests(SalesServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.place = dict(tenant_id=self.tenant.pk, project_id=self.project.pk)
        configure_lead_sources(**self.place, brands=[], sources=[
            {"key": "old_forms", "name": "Old forms", "sender": "arrived"},
            {"key": "live_forms", "name": "Live forms", "sender": "arrived", "pipeline_key": "buyers"}])
        provision_intake_actor(**self.place)
        self.before = self.state()

    def state(self):
        return tuple(m.objects.count() for m in (Contact, ContactChannel, Lead, EngineEvent, Deal))

    def go(self, *rows, apply=True):
        return run(**self.place, rows=rows, apply=apply)

    def test_do_not_contact_moves_with_the_person_and_no_later_run_takes_it_away(self):
        from cmdop_crm.crm.apps.contacts.models import ContactRestriction
        blocked = lambda: list(ContactRestriction.objects.values_list("flag", "blocked", "revision"))
        self.assertEqual(dict(self.go(person(do_not_contact=True), apply=False).counts), {"contact new, do not contact": 1})
        self.assertEqual(blocked(), [])
        self.go(person(do_not_contact=True))
        self.assertEqual(blocked(), [("contact", True, 1)])
        self.assertEqual(dict(self.go(person(do_not_contact=True)).counts), {"contact same, do not contact": 1})
        self.go(person())
        self.assertEqual(blocked(), [("contact", True, 1)])
        # Known here by the address already: the mark still lands, on the one contact.
        self.go(person("2", emails=["blair@example.invalid"]))
        self.assertEqual(dict(self.go(person("9", emails=["blair@example.invalid"], do_not_contact=True)).counts), {"contact joined, do not contact": 1})
        self.assertEqual(len(blocked()), 2)
        for wrong in (False, None, "yes", 1):
            with self.subTest(wrong=wrong):
                self.assertTrue(self.go(person("3", do_not_contact=wrong)).refused)

    def test_a_dry_run_counts_the_same_and_keeps_nothing(self):
        rows = [person(), lead()]
        dry = self.go(*rows, apply=False)
        self.assertFalse(dry.applied)
        self.assertEqual(self.state(), self.before)
        real = self.go(*rows)
        self.assertTrue(real.applied)
        self.assertEqual(real.counts, dry.counts)
        self.assertEqual(dict(real.counts), {"contact new": 1, "lead new, known person": 1})

    def test_the_wanted_channel_comes_along(self):
        extra = {"contact_channel": "whatsapp", "contact_handle": "+1 555 0100", "details": {"country": "DE"}}
        self.assertTrue(self.go(lead(**extra)).applied)
        row = Lead.objects.get(intake_key="shop-lead:1")
        self.assertEqual({k: getattr(row, k) for k in extra}, extra)
        self.assertEqual([n for n, _ in self.go(lead("shop-lead:2", contact_channel="fax")).refused], [1])

    def test_a_prepared_reply_is_replaced_only_while_the_lead_is_new(self):
        first, second = ({"reply_subject": "Re: access", "reply_text": f"Hello,\n\n{n}", "reply_author": "AI assistant"} for n in ("one", "two"))
        self.assertTrue(self.go(lead(status="new", **first)).applied)
        row = Lead.objects.get(intake_key="shop-lead:1")
        self.assertEqual((row.reply_subject, row.reply_text, row.version), ("Re: access", "Hello,\n\none", 1))
        self.assertEqual((row.reply_author, row.reply_prepared_at is None), ("AI assistant", False))
        self.assertEqual(dict(self.go(lead(status="new", **first)).counts), {"lead same": 1})
        self.assertEqual(dict(self.go(lead(status="new", **second)).counts), {"lead same, new prepared reply": 1})
        self.assertEqual(dict(self.go(lead(status="new")).counts), {"lead same": 1})
        Lead.objects.filter(pk=row.pk).update(status="contacted")
        self.assertEqual(dict(self.go(lead(status="new", **first)).counts), {"lead same": 1})
        row.refresh_from_db()
        self.assertEqual((row.reply_text, row.version), ("Hello,\n\ntwo", 1))
        for bad in (first | {"reply_subject": "a\nb"}, first | {"reply_text": "x" * 8001}, first | {"reply_text": 7},
                    first | {"reply_author": ""}, {"reply_subject": "Only a subject"}):
            self.assertEqual([n for n, _ in self.go(lead("shop-lead:3", **bad)).refused], [1])

    def test_a_repeat_changes_nothing_and_a_changed_row_is_refused(self):
        self.go(person(), lead())
        after = self.state()
        self.assertEqual(dict(self.go(person(), lead()).counts), {"contact same": 1, "lead same": 1})
        for rows in ([person(name="Someone Else")], [lead(message="Another question")]):
            again = self.go(*rows)
            self.assertEqual((again.applied, [n for n, _ in again.refused]), (False, [1]))
        self.assertEqual(self.state(), after)

    def test_the_same_email_from_a_second_source_joins_one_contact(self):
        result = self.go(person(), person("9", source="shop-order", name="A. Quinn"))
        self.assertEqual(dict(result.counts), {"contact new": 1, "contact joined": 1})
        self.assertEqual(Contact.objects.count(), self.before[0] + 1)

    def test_old_leads_are_quiet_keep_their_status_and_open_no_deal(self):
        self.go(person(), lead(), lead("shop-lead:2", status="new"))
        self.assertEqual(sorted(Lead.objects.filter(intake_key__startswith="shop-lead").values_list("status", flat=True)),
                         ["contacted", "new"])
        self.assertEqual(act_on_ready_leads(**self.place), 0)
        self.assertEqual(self.state()[3:], self.before[3:])

    def test_one_refused_row_stops_the_whole_run(self):
        bad = [person("2", emails=["not an address"]), person("3", name="", emails=[]), person("4", note="x"),
               lead("a", source="unknown"), lead("b", source="live_forms"), lead("c", status="converted"),
               lead("d", received_at="yesterday"), lead("e", received_at="2026-01-31T10:00:00"), lead(None),
               person("5"), {"type": "deal"}, "text"]
        result = self.go(person(), *bad)
        self.assertEqual([n for n, _ in result.refused], list(range(2, len(bad) + 2)))
        self.assertFalse(result.applied)
        self.assertEqual(self.state(), self.before)
        self.assertNotIn("avery", str(result.refused).lower())

    def test_a_project_without_the_account_is_refused(self):
        with self.assertRaises(AccessUnavailable):
            run(tenant_id=self.tenant.pk, project_id=self.sibling.pk, rows=[person()])

    def test_the_command_prints_no_personal_data(self):
        with tempfile.TemporaryDirectory() as folder:
            file, out = Path(folder, "rows.jsonl"), StringIO()
            file.write_text("\n".join(map(json.dumps, [person(), lead(source="unknown")])) + "\n")
            options = dict(tenant=str(self.tenant.pk), project=str(self.project.pk), file=file, stdout=out)
            call_command("import_records", **options)
            with self.assertRaises(CommandError):
                call_command("import_records", **options, apply=True)
            self.assertIn("row 2 refused", out.getvalue())
            self.assertNotIn("avery", out.getvalue().lower())
