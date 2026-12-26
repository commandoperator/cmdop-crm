"""Duplicate review, merge with nothing lost, and undo."""
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.db import transaction
from django.test import TestCase

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.access.directory import set_directory_access
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.models import Contact, ContactChannel, ContactProject, ContactRestriction
from cmdop_crm.crm.apps.contacts.services import VersionConflict
from cmdop_crm.crm.apps.sales.models import Deal, DealParticipant, Lead
from cmdop_crm.crm.apps.sales.services import attach_lead, undo_convert
from cmdop_crm.crm.merge import MergeBlocked, list_duplicate_candidates, merge_contacts, person_duplicates, review_merge, undo_merge

from .test_services import SalesServiceFixture


class ContactMergeTests(SalesServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.owner(self.project)
        self.twin = self.binding(self.project, "Dakota R.")
        self.channel(self.person, "email", "dakota@example.invalid")
        self.channel(self.twin, "email", "dakota@example.invalid")
        self.channel(self.twin, "phone", "+1 555 0101", "+15550101")
        self.deal_row = self.deal()
        DealParticipant.objects.create(project=self.project, deal=self.deal_row, contact_binding=self.person,
                                       role="client")
        DealParticipant.objects.create(project=self.project, deal=self.deal_row, contact_binding=self.twin,
                                       role="client")
        other = self.deal(name="Dakota R. · villa")
        DealParticipant.objects.create(project=self.project, deal=other, contact_binding=self.twin, role="client")
        self.held = self.lead(match_binding=self.twin)

    def owner(self, project):
        set_directory_access(tenant_id=self.tenant.pk, project_id=project.pk, user_id=self.user.pk, read=True,
                             create=True, identity_change=True)

    def channel(self, binding, kind, value, lookup=None):
        return ContactChannel.objects.create(tenant=self.tenant, project=binding.project,
                                             contact_id=binding.contact_id, kind=kind, value=value,
                                             lookup=lookup or value, source="operator")

    def merge(self, **scope):
        return merge_contacts(**(self.scope | scope), survivor_id=self.person.contact_id,
                              merged_id=self.twin.contact_id, command_id=uuid4())

    def state(self):
        return (sorted(ContactChannel.objects.values_list("id", "contact_id", "enabled")),
                sorted(ContactProject.objects.values_list("id", "contact_id", "enabled")),
                sorted(DealParticipant.objects.values_list("id", "contact_binding_id", "active")),
                sorted(Lead.objects.values_list("id", "match_binding_id")),
                sorted(Contact.objects.values_list("id", "merged_into_id")))

    def test_the_review_list_pairs_people_who_share_an_address(self):
        pairs, truncated = list_duplicate_candidates(**self.scope)
        self.assertEqual(len(pairs), 1)
        self.assertEqual({pairs[0].first_id, pairs[0].second_id}, {self.person.contact_id, self.twin.contact_id})
        self.assertEqual((pairs[0].shared, truncated), ([("email", "dakota@example.invalid")], False))

    def test_an_inquiry_that_joined_leaves_its_deal_also_after_its_person_was_merged(self):
        lead_id, _ = self.intake(email="dakota@example.invalid", name="Dakota R.")
        joined = attach_lead(**self.scope, lead_id=lead_id, deal_id=self.deal_row.pk, contact_id=self.twin.contact_id,
                             expected_version=1, command_id=uuid4())
        self.merge()
        lead = Lead.objects.get(pk=lead_id)
        self.assertEqual((lead.contact_binding_id, lead.deal_id), (self.person.pk, joined.deal_id))
        deal = Deal.objects.values().get(pk=self.deal_row.pk)
        back = undo_convert(**self.scope, lead_id=lead_id, expected_version=lead.version, command_id=uuid4())
        self.assertEqual((back.status, back.deal_id, Lead.objects.get(pk=lead_id).contact_binding_id), ("new", None, None))
        self.assertEqual(Deal.objects.values().get(pk=self.deal_row.pk), deal)

    def test_a_merge_keeps_everything_on_the_survivor_and_undo_puts_it_back(self):
        before = self.state()
        result = self.merge()
        survivor = self.person.contact_id
        self.assertEqual(
            sorted(DealParticipant.objects.filter(active=True).values_list("deal__name", "contact_binding_id")),
            [("Dakota R. · villa", self.person.pk), ("Dakota Reyes · plot", self.person.pk)])
        self.assertEqual(set(ContactChannel.objects.filter(contact_id=survivor, enabled=True)
                             .values_list("kind", "lookup")),
                         {("email", "dakota@example.invalid"), ("phone", "+15550101")})
        self.assertEqual(Lead.objects.get(pk=self.held.pk).match_binding_id, self.person.pk)
        self.assertFalse(ContactProject.objects.get(pk=self.twin.pk).enabled)
        self.assertEqual(Contact.objects.get(pk=self.twin.contact_id).merged_into_id, survivor)
        self.assertEqual(list_duplicate_candidates(**self.scope)[0], [])
        undo_merge(**self.scope, merge_id=result.merge_id)
        self.assertEqual(self.state(), before)
        self.assertEqual(len(list_duplicate_candidates(**self.scope)[0]), 1)
        with self.assertRaises(VersionConflict):
            undo_merge(**self.scope, merge_id=result.merge_id)

    def test_a_later_change_to_a_merged_field_blocks_the_undo_and_others_survive_it(self):
        result = self.merge()
        phone = ContactChannel.objects.get(contact_id=self.person.contact_id, kind="phone")
        ContactChannel.objects.filter(pk=phone.pk).update(enabled=False)  # retired after the merge: kept
        Lead.objects.filter(pk=self.held.pk).update(match_binding=None)  # a field the merge set
        with self.assertRaises(VersionConflict):
            undo_merge(**self.scope, merge_id=result.merge_id)
        Lead.objects.filter(pk=self.held.pk).update(match_binding=self.person)
        undo_merge(**self.scope, merge_id=result.merge_id)
        phone.refresh_from_db()
        self.assertEqual((phone.contact_id, phone.enabled), (self.twin.contact_id, False))

    def test_another_projects_binding_moves_only_with_the_grant_there(self):
        there = ContactProject.objects.create(tenant=self.tenant, project=self.sibling, contact_id=self.twin.contact_id)
        with self.assertRaises(AccessUnavailable):
            self.merge()
        self.owner(self.sibling)
        self.merge()
        self.assertEqual(ContactProject.objects.get(pk=there.pk).contact_id, self.person.contact_id)

    def test_do_not_contact_never_weakens(self):
        blocked = ContactRestriction.objects.create(tenant=self.tenant, contact_id=self.twin.contact_id,
                                                    flag="contact", source_position=1, source_blocked=True,
                                                    blocked=True, revision=1)
        mine = ContactRestriction.objects.create(tenant=self.tenant, contact_id=self.person.contact_id,
                                                 flag="contact", source_position=1, source_blocked=False,
                                                 blocked=False, revision=1)
        with self.assertRaises(ValueError):
            self.merge()
        ContactRestriction.objects.filter(pk=mine.pk).update(flag="followup")
        self.merge()
        self.assertEqual(ContactRestriction.objects.get(pk=blocked.pk).contact_id, self.person.contact_id)

    def test_merging_is_the_owners(self):
        set_directory_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk, read=True,
                             create=True)
        with self.assertRaises(AccessUnavailable):
            self.merge()
        self.assertIsNone(Contact.objects.get(pk=self.twin.contact_id).merged_into_id)

    def card(self, binding=None):
        return person_duplicates(**self.scope, contact_id=(binding or self.person).contact_id)

    def pair(self):
        return dict(survivor_id=self.person.contact_id, merged_id=self.twin.contact_id)

    def test_the_card_names_who_may_be_the_same_and_what_was_merged(self):
        namesake = self.binding(self.project, self.person.contact.name.upper())
        page = self.card()
        self.assertEqual({p.id: [k for k, _ in p.shared] for p in page.people}, {self.twin.contact_id: ["email"], namesake.contact_id: ["name"]})
        self.assertTrue(page.may_merge)
        self.merge()
        page = self.card()
        self.assertEqual([p.id for p in page.people], [namesake.contact_id])
        self.assertEqual([(m.merged_id, m.undo) for m in page.merges], [(self.twin.contact_id, "ready")])
        with self.assertRaises(AccessUnavailable):
            self.card(self.twin)
        ContactChannel.objects.filter(contact_id=self.person.contact_id, kind="phone").update(enabled=False)
        self.assertEqual(self.card().merges[0].undo, "ready", "another field may change")
        DealParticipant.objects.filter(contact_binding=self.person, deal__name__contains="villa").update(contact_binding=self.twin)
        self.assertEqual(self.card().merges[0].undo, "changed")

    def test_the_review_says_what_moves_and_what_stops_it(self):
        review = review_merge(**self.scope, **self.pair())
        self.assertEqual((review.deals, review.leads, review.blocked, review.merged.phones), (2, 0, "none", ("+1 555 0101",)))
        for contact, blocked in ((self.twin.contact_id, True), (self.person.contact_id, False)):
            ContactRestriction.objects.create(tenant=self.tenant, contact_id=contact, flag="contact", blocked=blocked)
        self.assertEqual(review_merge(**self.scope, **self.pair()).blocked, "do_not_contact")
        with self.assertRaises(MergeBlocked):
            self.merge()
        set_directory_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk, read=True, create=True)
        self.assertEqual(review_merge(**self.scope, **self.pair()).blocked, "not_allowed")
        self.assertFalse(self.card().may_merge)

    def test_a_person_removed_under_one_record_and_present_under_the_other_stays_present(self):
        from cmdop_crm.access.models import Project
        elsewhere = Project.objects.create(tenant=self.tenant, enabled=True, display_name="Elsewhere")
        self.owner(elsewhere)
        gone = ContactProject.objects.create(tenant=self.tenant, project=elsewhere, contact_id=self.person.contact_id, enabled=False)
        ContactProject.objects.create(tenant=self.tenant, project=elsewhere, contact_id=self.twin.contact_id)
        result = self.merge()
        gone.refresh_from_db()
        self.assertTrue(gone.enabled)
        undo_merge(**self.scope, merge_id=result.merge_id)
        gone.refresh_from_db()
        self.assertFalse(gone.enabled)

    def test_notes_are_read_with_the_one_who_stays(self):
        from cmdop_crm.crm.apps.contacts.notes import add_note, read_notes
        add_note(**self.scope, kind="contact", record_id=self.twin.contact_id, text="Rang in May", command_id=uuid4())
        self.assertEqual(review_merge(**self.scope, **self.pair()).notes, 1)
        self.merge()
        self.assertEqual([n.text for n in read_notes(**self.scope, kind="contact", record_id=self.person.contact_id).items], ["Rang in May"])

    def test_http(self):
        from rest_framework_simplejwt.tokens import AccessToken
        auth = {"HTTP_HOST": "localhost", "HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(self.user)}"}
        base = f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/directory/contact/{self.person.contact_id}/"
        merge = f"{base}merge/{self.twin.contact_id}/"
        send = lambda path, body: self.client.post(path, body, content_type="application/json", **auth)
        self.assertEqual(self.client.get(base + "duplicates/", **auth).json()["people"][0]["shared"], [{"kind": "email", "value": "dakota@example.invalid"}])
        self.assertEqual(self.client.get(merge, **auth).json()["deals"], 2)
        for bad in ({}, {"commandId": "x"}, {"commandId": str(uuid4()), "x": 1}):
            self.assertEqual(send(merge, bad).status_code, 400)
        self.assertEqual(send(merge + "undo/", {"undo": True}).status_code, 403, "nothing was merged")
        done = send(merge, {"commandId": str(uuid4())})
        self.assertEqual((done.status_code, done.json()["undone"]), (200, False), done.content)
        self.assertEqual(self.client.get(merge, **auth).status_code, 403)
        self.assertEqual(send(merge + "undo/", {"undo": False}).status_code, 400)
        self.assertTrue(send(merge + "undo/", {"undo": True}).json()["undone"])
        self.assertEqual(send(merge + "undo/", {"undo": True}).status_code, 409)
        self.assertEqual(self.client.get(base + "duplicates/", HTTP_HOST="localhost").status_code, 401)

    # Each of these failed before the fix -----------------------------------------------------------

    def restriction(self, binding, blocked):
        return ContactRestriction.objects.create(tenant=self.tenant, contact_id=binding.contact_id, flag="contact", blocked=blocked)

    def blocked(self, binding):
        return ContactRestriction.objects.filter(contact_id=binding.contact_id, flag="contact", blocked=True).exists()

    def mark(self, binding):
        from cmdop_crm.crm.apps.contacts.channels import mark_contact
        set_directory_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk, read=True, create=True, identity_change=True,
                             channel_change=True)
        mark_contact(**self.scope, contact_id=binding.contact_id, blocked=True, command_id=uuid4())

    def refuses_undo(self, result):
        self.assertEqual(self.card().merges[0].undo, "changed", "the card says what the command does")
        with self.assertRaises(VersionConflict):
            undo_merge(**self.scope, merge_id=result.merge_id)
        self.assertTrue(self.blocked(self.person))

    def test_an_undo_never_takes_away_a_block_set_after_the_merge(self):
        self.restriction(self.twin, False)
        result = self.merge()
        self.mark(self.person)
        self.refuses_undo(result)

    def test_the_same_when_the_survivor_had_a_row_of_their_own(self):
        self.restriction(self.person, False)
        self.restriction(self.twin, False)
        result = self.merge()
        self.mark(self.person)
        self.refuses_undo(result)

    def test_the_same_when_nobody_had_one_before(self):
        result = self.merge()
        self.mark(self.person)
        self.refuses_undo(result)

    def test_a_merge_of_marked_people_is_undone_when_nothing_was_said_since(self):
        self.restriction(self.twin, True)
        result = self.merge()
        self.assertTrue(self.blocked(self.person))
        undo_merge(**self.scope, merge_id=result.merge_id)
        self.assertEqual((self.blocked(self.person), self.blocked(self.twin)), (False, True))

    def observe(self, binding, position, value):
        from cmdop_crm.crm.apps.contacts.restrictions import observe_restriction
        return observe_restriction(tenant_id=self.tenant.pk, contact_id=binding.contact_id, flag="contact", position=position, value=value)

    def test_a_source_that_still_names_the_merged_record_reaches_the_one_who_stays(self):
        for before in ("nothing", "a row that moved", "a row on both"):
            with self.subTest(before=before), transaction.atomic():
                if before != "nothing":
                    self.observe(self.twin, 1, False)
                if before == "a row on both":
                    self.observe(self.person, 5, False)
                result = self.merge()
                self.assertEqual(self.observe(self.twin, 2, True), "applied")
                self.assertTrue(self.blocked(self.person))
                self.assertEqual(self.observe(self.twin, 2, True), "replay")
                self.refuses_undo(result)
                transaction.set_rollback(True)

    def test_a_link_that_was_off_on_the_survivor_and_on_for_the_other_is_on(self):
        from cmdop_crm.crm.apps.contacts.models import Affiliation, Company, CompanyProject
        firm = CompanyProject.objects.create(tenant=self.tenant, project=self.project, company=Company.objects.create(tenant=self.tenant, name="Quill"))
        for binding, active in ((self.person, False), (self.twin, True)):
            Affiliation.objects.create(project=self.project, contact_binding=binding, company_binding=firm, active=active)
        DealParticipant.objects.filter(deal=self.deal_row, contact_binding=self.person).update(active=False)
        before = (self.state(), sorted(Affiliation.objects.values_list("contact_binding_id", "active")))
        result = self.merge()
        self.assertTrue(Affiliation.objects.get(contact_binding=self.person).active)
        self.assertTrue(DealParticipant.objects.get(deal=self.deal_row, contact_binding=self.person).active)
        undo_merge(**self.scope, merge_id=result.merge_id)
        self.assertEqual((self.state(), sorted(Affiliation.objects.values_list("contact_binding_id", "active"))), before)

    def test_an_undo_asks_for_the_same_rights_as_the_merge(self):
        from cmdop_crm.access.models import Project
        elsewhere = Project.objects.create(tenant=self.tenant, enabled=True, display_name="Elsewhere")
        self.owner(elsewhere)
        ContactProject.objects.create(tenant=self.tenant, project=elsewhere, contact_id=self.twin.contact_id)
        result = self.merge()
        self.assertEqual(self.card().merges[0].undo, "ready")
        set_directory_access(tenant_id=self.tenant.pk, project_id=elsewhere.pk, user_id=self.user.pk, read=True, create=True)
        self.assertEqual(self.card().merges[0].undo, "not_allowed")
        with self.assertRaises(AccessUnavailable):
            undo_merge(**self.scope, merge_id=result.merge_id)
        self.owner(elsewhere)
        undo_merge(**self.scope, merge_id=result.merge_id)
        self.assertEqual(ContactProject.objects.get(project=elsewhere).contact_id, self.twin.contact_id)
