"""Sales commands on PostgreSQL: grants, idempotency, versions, convert, stage moves with evidence and undo."""
from datetime import date, datetime, timezone as tz
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.test import TestCase

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.access.models import Project, ProjectAccess
from cmdop_crm.access.sales import set_sales_access
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.models import Contact, ContactProject, ContactRestriction
from cmdop_crm.crm.apps.contacts.channels import retire_channel
from cmdop_crm.crm.apps.contacts.presence import set_presence
from cmdop_crm.crm.apps.contacts.services import CommandConflict, VersionConflict
from cmdop_crm.crm.apps.sales.models import Deal, DealParticipant, Lead, Pipeline, SalesCommand, Stage, StageChange
from cmdop_crm.crm.apps.sales.services import (
    APPLIED, REPLAY, DealInUse, FinalStageUnconfirmed, attach_lead, configure_pipelines, convert_lead, get_deal, move_stage, set_on_hold,
    record_intake, set_lead_status, set_next_follow_up, undo_convert, undo_stage_change,
)
from cmdop_crm.crm.apps.sales.reads import get_board, get_lead
from consumers.saas.sales import PIPELINES as SAAS_PIPELINES, seed_saas_sales

from .test_models import SalesFixture

RECEIVED = datetime(2026, 12, 8, 9, 12, tzinfo=tz.utc)


class SalesServiceFixture(SalesFixture):
    def setUp(self):
        super().setUp()
        self.sales(self.project, change=True)

    def sales(self, project, read=True, change=False, final=False):
        return set_sales_access(tenant_id=project.tenant_id, project_id=project.pk, user_id=self.user.pk,
                                read=read, change=change, final=final)

    def intake(self, key="form:1", **changes):
        fields = dict(tenant_id=self.tenant.pk, project_id=self.project.pk, intake_key=key, received_at=RECEIVED,
                      name="Morgan Lee", email="morgan@example.invalid", message="Viewing next week?") | changes
        return record_intake(**fields)

    def status(self, lead_id, status, version, key=None, **scope):
        return set_lead_status(**(self.scope | scope), lead_id=lead_id, status=status, expected_version=version,
                               command_id=key or uuid4())

    def convert(self, lead_id, version=1, key=None, contact=None, **changes):
        fields = dict(lead_id=lead_id, expected_version=version, command_id=key or uuid4(),
                      contact_id=(contact or self.person).contact_id, pipeline_key="buyers",
                      evidence="Inquiry received via the website form", follow_up_on=date(2026, 12, 11)) | changes
        return convert_lead(**self.scope, **fields)

    def move(self, deal_id, stage, version, key=None, evidence="Booked two viewings by phone", **changes):
        return move_stage(**self.scope, deal_id=deal_id, stage_key=stage, evidence=evidence,
                          expected_version=version, command_id=key or uuid4(), **changes)


class SalesServiceTests(SalesServiceFixture, TestCase):
    def test_grants_are_explicit_and_ordered(self):
        for read, change, final in ((False, True, False), (True, False, True), (False, False, True)):
            with self.subTest(read=read, change=change, final=final), self.assertRaises(ValueError):
                self.sales(self.project, read, change, final)
        lead, _ = self.intake()
        self.sales(self.project, read=True)
        with self.assertRaises(AccessUnavailable):
            self.status(lead, "not_now", 1)
        self.sales(self.project, read=False)
        with self.assertRaises(AccessUnavailable):
            self.status(lead, "not_now", 1)
        with self.assertRaises(AccessUnavailable):
            self.status(lead, "not_now", 1, project_id=self.sibling.pk)

    def test_the_saas_configuration_seeds_one_new_business_pipeline_once(self):
        # The fixture's own pipeline stays (configuration never deletes): two after seeding, still two after again.
        self.assertEqual(seed_saas_sales(tenant_id=self.tenant.pk, project_id=self.sibling.pk), 2)
        self.assertEqual(seed_saas_sales(tenant_id=self.tenant.pk, project_id=self.sibling.pk), 2)
        pipeline = Pipeline.objects.get(project=self.sibling, key=SAAS_PIPELINES[0]["key"])
        stages = list(pipeline.stages.order_by("position").values_list("key", "outcome"))
        self.assertEqual(stages[:3], [("new", "open"), ("contacted", "open"), ("qualified", "open")])
        self.assertEqual(stages[-2:], [("won", "won"), ("lost", "lost")])
        self.assertEqual(set(Pipeline.objects.filter(project=self.project).values_list("key", flat=True)), {"buyers", "sellers"})

    def test_a_pipeline_needs_an_open_stage(self):
        with self.assertRaises(ValueError):
            configure_pipelines(tenant_id=self.tenant.pk, project_id=self.project.pk,
                                pipelines=[{"key": "x", "name": "X", "stages": [{"key": "w", "name": "W", "outcome": "won"}]}])

    def test_intake_is_one_lead_per_submission(self):
        lead, result = self.intake()
        self.assertEqual(result, APPLIED)
        self.assertEqual(self.intake(), (lead, REPLAY))
        with self.assertRaises(CommandConflict):
            self.intake(message="Something else")
        self.assertEqual(self.intake(project_id=self.sibling.pk)[1], APPLIED)
        row = Lead.objects.get(pk=lead)
        self.assertEqual((row.status, row.intake_email, row.contact_binding_id), ("new", "morgan@example.invalid", None))
        with self.assertRaises(ValueError):
            self.intake(key="form:2", received_at=datetime(2026, 12, 8, 9, 12))

    def test_a_status_change_is_versioned_idempotent_and_audited(self):
        lead, _ = self.intake()
        key = uuid4()
        state = self.status(lead, "not_now", 1, key)
        self.assertEqual((state.status, state.version), ("not_now", 2))
        self.assertEqual(self.status(lead, "not_now", 1, key), state)
        with self.assertRaises(CommandConflict):
            self.status(lead, "spam", 1, key)
        with self.assertRaises(VersionConflict):
            self.status(lead, "spam", 1)
        self.assertEqual(self.status(lead, "new", 2).version, 3)
        for bad in ("converted", "anything"):
            with self.assertRaises(ValueError):
                self.status(lead, bad, 3)
        self.assertEqual(SalesCommand.objects.filter(lead_id=lead, kind="lead_status").count(), 2)

    def rights(self, **changes):
        ProjectAccess.objects.filter(project=self.project, membership__user=self.user).update(
            **{"directory_read": True, "directory_create": True, "channel_change": True} | changes)

    def test_convert_makes_a_new_person_from_the_inquiry_once(self):
        self.rights()
        lead, _ = self.intake(phone="+1 555 010 0177")
        key, people = uuid4(), ContactProject.objects.filter(project=self.project).count()
        state = self.convert(lead, key=key, contact_id=None)
        self.assertEqual(self.convert(lead, key=key, contact_id=None), state)
        self.assertEqual(ContactProject.objects.filter(project=self.project).count(), people + 1)
        client = DealParticipant.objects.get(deal_id=state.deal_id).contact_binding
        self.assertEqual((client.contact.name, set(client.contact.channels.values_list("value", flat=True))),
                         ("Morgan Lee", {"morgan@example.invalid", "+1 555 010 0177"}))
        other, _ = self.intake(key="form:2")
        with self.assertRaisesRegex(ValueError, "already has"):
            self.convert(other, contact_id=None)
        unnamed, _ = self.intake(key="form:3", name="", email="", phone="")
        with self.assertRaisesRegex(ValueError, "no name"):
            self.convert(unnamed, contact_id=None)
        self.assertEqual((Deal.objects.count(), ContactProject.objects.filter(project=self.project).count()), (1, people + 1))

    def test_the_inquiry_names_who_has_its_address_and_a_removed_person_comes_back(self):
        self.rights()
        first, _ = self.intake()
        plan = get_lead(**self.scope, lead_id=first)
        self.assertEqual((plan.match, [(p.key, p.first_stage) for p in plan.pipelines][:1]), (None, [("buyers", "New")]))
        self.convert(first, contact_id=None)
        self.assertEqual(get_lead(**self.scope, lead_id=first).pipelines, [])
        undo_convert(**self.scope, lead_id=first, expected_version=2, command_id=uuid4())
        match = get_lead(**self.scope, lead_id=first).match
        self.assertEqual((match.name, match.by, match.present), ("Morgan Lee", "email", True))
        present = lambda: ContactProject.objects.get(project=self.project, contact_id=match.contact_id).enabled  # noqa: E731
        set_presence(**self.scope, kind="contact", record_id=match.contact_id, present=False, command_id=uuid4())
        self.assertEqual((get_lead(**self.scope, lead_id=first).match.present, present()), (False, False))
        self.convert(first, version=3, contact_id=match.contact_id)
        self.assertTrue(present())
        # Somebody removed who does not have this address stays removed.
        set_presence(**self.scope, kind="contact", record_id=self.person.contact_id, present=False, command_id=uuid4())
        other, _ = self.intake(key="form:2", email="other@example.invalid")
        with self.assertRaises(AccessUnavailable):
            self.convert(other)

    def test_who_asked_not_to_be_contacted_is_named_even_after_their_address_was_taken_off(self):
        self.rights()
        first, _ = self.intake()
        self.convert(first, contact_id=None)
        marked = ContactProject.objects.get(project=self.project, contact__name="Morgan Lee")
        restriction = ContactRestriction.objects.create(tenant=self.tenant, contact_id=marked.contact_id, flag="contact", blocked=True, needs_review=False)
        channel = marked.contact.channels.get()
        retire_channel(**self.scope, contact_id=marked.contact_id, channel_id=channel.id, expected_revision=channel.revision, command_id=uuid4())
        again, _ = self.intake(key="form:2", email="Morgan@example.invalid")
        seen, people = get_lead(**self.scope, lead_id=again), Contact.objects.count()
        self.assertEqual((seen.do_not_contact, seen.match.contact_id), (True, marked.contact_id))
        with self.assertRaisesRegex(ValueError, "already has"):
            self.convert(again, contact_id=None)
        # Erased since, so nobody can be named: still no new card without the mark.
        Contact.objects.filter(pk=marked.contact_id).update(erased_at=RECEIVED)
        self.assertIsNone(get_lead(**self.scope, lead_id=again).match)
        with self.assertRaisesRegex(ValueError, "asked not to be contacted"):
            self.convert(again, contact_id=None)
        self.assertEqual(Contact.objects.count(), people)
        restriction.refresh_from_db()
        self.assertTrue(restriction.blocked)

    def test_a_new_person_needs_the_directory_rights_and_leaves_nothing_without_them(self):
        for missing in ("directory_create", "channel_change"):
            with self.subTest(missing=missing):
                self.rights(**{missing: False})
                lead, _ = self.intake(key="form:" + missing, email=missing.replace("_", "") + "@example.invalid")
                people = Contact.objects.count()
                with self.assertRaises(AccessUnavailable):
                    self.convert(lead, contact_id=None)
                self.assertEqual((Contact.objects.count(), Deal.objects.count(), Lead.objects.get(pk=lead).status), (people, 0, "new"))

    def test_a_conversion_is_taken_back_until_somebody_works_on_the_deal(self):
        lead, _ = self.intake()
        self.status(lead, "contacted", 1)
        opened, key = self.convert(lead, version=2), uuid4()
        undo = lambda version, key=None: undo_convert(**self.scope, lead_id=lead, expected_version=version, command_id=key or uuid4())  # noqa: E731
        with self.assertRaises(VersionConflict):
            undo(2)
        back = undo(3, key)
        self.assertEqual((back.status, back.version, back.deal_id), ("contacted", 4, None))
        self.assertEqual(undo(3, key), back)
        self.assertEqual((Deal.objects.count(), Deal.every.count(), DealParticipant.objects.filter(active=True).count()), (0, 1, 0))
        with self.assertRaises(AccessUnavailable):
            get_deal(**self.scope, deal_id=opened.deal_id)
        with self.assertRaises(AccessUnavailable):
            self.move(opened.deal_id, "viewing", 2)
        self.assertEqual(sum(stage.count for stage in get_board(**self.scope, pipeline_key="buyers").stages), 0)
        again = self.convert(lead, version=4)
        self.assertNotEqual(again.deal_id, opened.deal_id)
        self.move(again.deal_id, "viewing", 1)
        with self.assertRaises(DealInUse):
            undo(5)
        self.assertEqual((Lead.objects.get(pk=lead).status, Deal.objects.count()), ("converted", 1))

    def test_another_inquiry_joins_the_open_deal_and_leaves_it_again(self):
        self.rights()
        first, _ = self.intake()
        opened = self.convert(first, contact_id=None)
        second, _ = self.intake(key="form:2", message="And the parking?")
        match = get_lead(**self.scope, lead_id=second).match
        self.assertEqual((match.open_deal.id, match.open_deal.name, match.open_deal.stage), (opened.deal_id, "Morgan Lee", "New"))
        key = uuid4()

        def attach(lead=second, version=1, key=key, **changes):
            fields = dict(deal_id=opened.deal_id, contact_id=match.contact_id) | changes
            return attach_lead(**self.scope, lead_id=lead, expected_version=version, command_id=key or uuid4(), **fields)

        before = Deal.objects.values().get()
        # Somebody without this address, a deal that is not there, an old version: nothing is linked.
        with self.assertRaises(AccessUnavailable):
            attach(key=None, contact_id=self.person.contact_id)
        with self.assertRaises(AccessUnavailable):
            attach(key=None, deal_id=uuid4())
        with self.assertRaises(VersionConflict):
            attach(key=None, version=2)
        joined = attach()
        self.assertEqual((joined.status, joined.version, joined.deal_id), ("converted", 2, opened.deal_id))
        self.assertEqual(attach(), joined)
        self.assertEqual(Deal.objects.values().get(), before)  # one deal, untouched
        # While another inquiry stands on it, the deal is not taken back; the one that joined leaves even after work on the deal.
        with self.assertRaises(DealInUse):
            undo_convert(**self.scope, lead_id=first, expected_version=2, command_id=uuid4())
        self.move(opened.deal_id, "viewing", 1)
        back = undo_convert(**self.scope, lead_id=second, expected_version=2, command_id=uuid4())
        self.assertEqual((back.status, back.deal_id), ("new", None))
        self.assertEqual((get_deal(**self.scope, deal_id=opened.deal_id).version, DealParticipant.objects.filter(active=True).count()), (2, 1))
        # A closed deal takes no new inquiry and is not offered.
        Deal.objects.update(stage=self.buyers.stages.create(key="closed", name="Closed", outcome="won", weight=100, position=9))
        self.assertIsNone(get_lead(**self.scope, lead_id=second).match.open_deal)
        with self.assertRaises(VersionConflict):
            attach(version=3, key=None)

    def test_convert_opens_a_deal_at_the_first_open_stage_with_the_client(self):
        lead, _ = self.intake()
        key = uuid4()
        state = self.convert(lead, key=key)
        self.assertEqual((state.status, state.version), ("converted", 2))
        deal = Deal.objects.get(pk=state.deal_id)
        self.assertEqual((deal.pipeline_id, deal.stage_id, deal.name, deal.next_follow_up_on),
                         (self.buyers.pk, self.new.pk, "Morgan Lee", date(2026, 12, 11)))
        self.assertEqual(list(deal.participants.values_list("contact_binding_id", "role")), [(self.person.pk, "client")])
        self.assertEqual(self.convert(lead, key=key), state)
        with self.assertRaises(VersionConflict):
            self.convert(lead, version=2)
        with self.assertRaises(VersionConflict):
            self.status(lead, "new", 2)
        other, _ = self.intake(key="form:2")
        with self.assertRaises(AccessUnavailable):
            self.convert(other, contact=self.elsewhere)
        with self.assertRaises(AccessUnavailable):
            self.convert(other, pipeline_key="unknown")
        with self.assertRaises(ValueError):
            self.convert(other, evidence="  ")
        self.assertEqual((Deal.objects.count(), DealParticipant.objects.count()), (1, 1))

    def test_a_stage_move_needs_evidence_and_the_current_version(self):
        deal = Deal.objects.get(pk=self.convert(self.intake()[0]).deal_id)
        key = uuid4()
        state = self.move(deal.pk, "viewing", 1, key)
        self.assertEqual((state.stage, state.version), ("viewing", 2))
        self.assertEqual(self.move(deal.pk, "viewing", 1, key), state)
        with self.assertRaises(CommandConflict):
            self.move(deal.pk, "viewing", 1, key, evidence="Other words")
        with self.assertRaises(VersionConflict):
            self.move(deal.pk, "new", 1)
        with self.assertRaises(ValueError):
            self.move(deal.pk, "new", 2, evidence="")
        with self.assertRaises(ValueError):
            self.move(deal.pk, "viewing", 2)
        with self.assertRaises(AccessUnavailable):
            self.move(deal.pk, "listed", 2)  # no such stage in the deal's pipeline
        change = StageChange.objects.get(deal=deal)
        self.assertEqual((change.from_stage_id, change.to_stage_id, change.evidence),
                         (self.new.pk, self.viewing.pk, "Booked two viewings by phone"))

    def test_a_final_stage_needs_confirmation_and_the_final_grant(self):
        deal = Deal.objects.get(pk=self.convert(self.intake()[0]).deal_id)
        won = self.buyers.stages.create(key="closed", name="Closed", outcome="won", weight=100, position=9)
        with self.assertRaises(FinalStageUnconfirmed):
            self.move(deal.pk, won.key, 1)
        with self.assertRaises(AccessUnavailable):
            self.move(deal.pk, won.key, 1, confirm_final=True)
        self.sales(self.project, change=True, final=True)
        state = self.move(deal.pk, won.key, 1, confirm_final=True, evidence="Contract signed on Monday")
        self.assertEqual((state.stage, state.outcome), ("closed", "won"))
        self.assertIsNotNone(Deal.objects.get(pk=deal.pk).closed_at)
        with self.assertRaises(FinalStageUnconfirmed):
            self.move(deal.pk, "new", 2)

    def test_undo_is_a_new_change_and_happens_once(self):
        deal = Deal.objects.get(pk=self.convert(self.intake()[0]).deal_id)
        self.move(deal.pk, "viewing", 1)
        change = StageChange.objects.get(deal=deal)
        undo = dict(change_id=change.pk, evidence="Moved by mistake")
        state = undo_stage_change(**self.scope, **undo, expected_version=2, command_id=uuid4())
        self.assertEqual((state.stage, state.version), ("new", 3))
        self.assertEqual(StageChange.objects.get(reverses=change).to_stage_id, self.new.pk)
        with self.assertRaises(VersionConflict):
            undo_stage_change(**self.scope, **undo, expected_version=3, command_id=uuid4())

    def test_an_owner_only_stage_needs_the_owner_grant_but_no_second_confirmation(self):
        # Owner-only stages. Entering and leaving need the `sales_final` grant; only final stages ask twice.
        deal = Deal.objects.get(pk=self.convert(self.intake()[0]).deal_id)
        contract = self.buyers.stages.create(key="contract", name="Contract", weight=90, position=8, owner_only=True)
        with self.assertRaises(AccessUnavailable):
            self.move(deal.pk, contract.key, 1)
        self.assertEqual(Deal.objects.get(pk=deal.pk).stage_id, self.new.pk)
        self.sales(self.project, change=True, final=True)
        state = self.move(deal.pk, contract.key, 1, evidence="Signed the purchase contract on Monday")
        self.assertEqual((state.stage, state.outcome, state.version), ("contract", "open", 2))
        self.assertIsNone(Deal.objects.get(pk=deal.pk).closed_at)
        self.sales(self.project, change=True)
        with self.assertRaises(AccessUnavailable):
            self.move(deal.pk, "viewing", 2, evidence="Contract fell through")
        change = StageChange.objects.get(deal=deal)
        with self.assertRaises(AccessUnavailable):
            undo_stage_change(**self.scope, change_id=change.pk, evidence="Moved by mistake", expected_version=2,
                              command_id=uuid4())
        self.sales(self.project, change=True, final=True)
        self.assertEqual(self.move(deal.pk, "viewing", 2, evidence="Contract fell through").stage, "viewing")

    def test_on_hold_pauses_a_deal_on_its_stage_and_brings_it_back_on_its_day(self):
        deal = Deal.objects.get(pk=self.convert(self.intake()[0]).deal_id)
        hold = dict(deal_id=deal.pk, until=date(2027, 3, 1), reason="Waiting on prior agreement")
        key = uuid4()
        state = set_on_hold(**self.scope, **hold, expected_version=1, command_id=key)
        self.assertEqual((state.stage, state.version, state.next_follow_up_on), ("new", 2, date(2027, 3, 1)))
        row = Deal.objects.get(pk=deal.pk)
        self.assertEqual((row.on_hold_until, row.on_hold_reason), (date(2027, 3, 1), "Waiting on prior agreement"))
        self.assertEqual(set_on_hold(**self.scope, **hold, expected_version=1, command_id=key), state)
        with self.assertRaises(ValueError):
            set_on_hold(**self.scope, deal_id=deal.pk, until=None, reason="No date", expected_version=2,
                        command_id=uuid4())
        state = set_on_hold(**self.scope, deal_id=deal.pk, until=None, expected_version=2, command_id=uuid4())
        row = Deal.objects.get(pk=deal.pk)
        self.assertEqual((row.on_hold_until, row.on_hold_reason, row.next_follow_up_on), (None, "", date(2027, 3, 1)))
        self.assertEqual(SalesCommand.objects.filter(deal=deal, kind="on_hold").count(), 2)
        with self.assertRaises(VersionConflict):
            set_on_hold(**self.scope, **hold, expected_version=2, command_id=uuid4())
        self.sales(self.project, read=True)
        with self.assertRaises(AccessUnavailable):
            set_on_hold(**self.scope, **hold, expected_version=3, command_id=uuid4())

    def test_a_closed_deal_cannot_be_put_on_hold(self):
        deal = Deal.objects.get(pk=self.convert(self.intake()[0]).deal_id)
        self.buyers.stages.create(key="closed", name="Closed", outcome="won", weight=100, position=9)
        self.sales(self.project, change=True, final=True)
        self.move(deal.pk, "closed", 1, confirm_final=True, evidence="Contract signed on Monday")
        with self.assertRaises(ValueError):
            set_on_hold(**self.scope, deal_id=deal.pk, until=date(2027, 3, 1), expected_version=2,
                        command_id=uuid4())

    def test_next_follow_up_is_set_and_cleared_by_command(self):
        deal = Deal.objects.get(pk=self.convert(self.intake()[0]).deal_id)
        state = set_next_follow_up(**self.scope, deal_id=deal.pk, on=date(2026, 12, 15), expected_version=1,
                                   command_id=uuid4())
        self.assertEqual((state.next_follow_up_on, state.version), (date(2026, 12, 15), 2))
        state = set_next_follow_up(**self.scope, deal_id=deal.pk, on=None, expected_version=2, command_id=uuid4())
        self.assertIsNone(state.next_follow_up_on)
        with self.assertRaises(VersionConflict):
            set_next_follow_up(**self.scope, deal_id=deal.pk, on=None, expected_version=2, command_id=uuid4())
        self.assertEqual(get_deal(**self.scope, deal_id=deal.pk), state)
        self.sales(self.project, read=False)
        with self.assertRaises(AccessUnavailable):
            get_deal(**self.scope, deal_id=deal.pk)
