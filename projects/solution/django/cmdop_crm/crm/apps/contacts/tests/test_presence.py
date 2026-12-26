"""Taking a person or a company out of one project's People, and back."""
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.test import TestCase
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

if not apps.is_installed("cmdop_crm.crm.apps.contacts"):
    raise SkipTest("Native directory requires its registered PostgreSQL profile.")

from cmdop_crm.access.models import ProjectAccess
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.models import Contact, ContactProject, DirectoryPresenceChange
from cmdop_crm.crm.apps.contacts.presence import RecordInUse, set_presence
from cmdop_crm.crm.apps.contacts.services import CommandConflict, get_record, list_affiliations, list_records, set_affiliation

from .test_directory import DirectoryFixture
from .test_http import DirectoryHTTPTests


class PresenceTests(DirectoryFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.person = self.create(name="Morgan Lee").id
        self.firm = self.create(name="Harbor Studio", kind="company").id

    def set(self, present, kind="contact", record=None, key=None, **scope):
        return set_presence(**(self.scope | scope), kind=kind, record_id=record or self.person, present=present, command_id=key or uuid4())

    def names(self, kind="contact"):
        return [r.name for r in list_records(**self.scope, kind=kind)]

    def test_a_removed_record_is_nowhere_and_comes_back_whole(self):
        ProjectAccess.objects.filter(membership__user=self.user, project=self.project).update(directory_relation_change=True)
        set_affiliation(**self.scope, contact_id=self.person, company_id=self.firm, active=True, expected_version=0, command_id=uuid4())
        for kind, record, other in (("contact", self.person, self.firm), ("company", self.firm, self.person)):
            with self.subTest(kind):
                before = self.names(kind)
                gone = self.set(False, kind, record)
                self.assertEqual((gone.present, gone.project_version), (False, 2))
                self.assertEqual(self.names(kind), [])
                with self.assertRaises(AccessUnavailable):
                    get_record(**self.scope, kind=kind, record_id=record)
                linked = lambda: list_affiliations(**self.scope, kind="company" if kind == "contact" else "contact", record_id=other)  # noqa: E731, B023
                self.assertEqual(linked(), [])
                self.assertTrue(self.set(True, kind, record).present)
                self.assertEqual((self.names(kind), len(linked())), (before, 1))

    def test_the_same_click_counts_once_and_the_same_state_changes_nothing(self):
        key = uuid4()
        self.assertEqual(self.set(False, key=key), self.set(False, key=key))
        self.assertEqual(self.set(False).project_version, 2)
        self.assertEqual(DirectoryPresenceChange.objects.count(), 1)
        with self.assertRaises(CommandConflict):
            self.set(True, key=key)

    def test_another_project_keeps_the_person(self):
        ContactProject.objects.create(tenant=self.tenant, project=self.sibling, contact_id=self.person)
        self.set(False)
        self.assertTrue(ContactProject.objects.get(project=self.sibling).enabled)

    def test_who_may_not_add_may_not_remove(self):
        ProjectAccess.objects.filter(membership__user=self.user, project=self.project).update(directory_create=False)
        with self.assertRaises(AccessUnavailable):
            self.set(False)
        self.assertTrue(ContactProject.objects.get(project=self.project).enabled)

    def test_a_foreign_an_erased_and_a_merged_record_are_refused(self):
        for scope in (dict(record=uuid4()), dict(project_id=self.sibling.pk), dict(tenant_id=self.foreign_tenant.pk)):
            with self.subTest(scope), self.assertRaises(AccessUnavailable):
                self.set(False, **scope)
        self.set(False)
        other = self.create(name="Dakota Reyes").id
        for change in (dict(erased_at=timezone.now()), dict(erased_at=None, merged_into_id=other)):
            Contact.objects.filter(pk=self.person).update(**change)
            with self.subTest(change), self.assertRaises(AccessUnavailable):
                self.set(True)

    def test_a_person_in_an_open_deal_stays(self):
        if not apps.is_installed("cmdop_crm.crm.apps.sales"):
            self.skipTest("No deals in this profile.")
        from cmdop_crm.crm.apps.sales.models import Deal, DealParticipant, Pipeline, Stage
        pipeline = Pipeline.objects.create(tenant=self.tenant, project=self.project, key="buyers", name="Buyers")
        stage = Stage.objects.create(pipeline=pipeline, key="new", name="New", position=0, weight=10)
        deal = Deal.objects.create(tenant=self.tenant, project=self.project, name="A plot", pipeline=pipeline, stage=stage)
        DealParticipant.objects.create(project=self.project, deal=deal, role="client",
                                       contact_binding=ContactProject.objects.get(project=self.project, contact_id=self.person))
        with self.assertRaisesRegex(RecordInUse, "open_deal"):
            self.set(False)
        Deal.objects.filter(pk=deal.pk).update(closed_at=timezone.now())
        self.assertFalse(self.set(False).present)


    def test_somebody_who_asked_not_to_be_contacted_stays(self):
        from cmdop_crm.crm.apps.contacts.restrictions import observe_restriction
        mark = lambda position, value: observe_restriction(tenant_id=self.tenant.pk, contact_id=self.person, flag="contact", position=position, value=value)  # noqa: E731
        self.set(False)
        mark(1, True)  # an import can mark somebody who was removed before; coming back they are marked
        self.set(True)
        with self.assertRaisesRegex(RecordInUse, "do_not_contact"):
            self.set(False)
        self.assertEqual(self.names(), ["Morgan Lee"])

    def test_a_removed_person_who_is_erased_leaves_only_a_receipt_without_words(self):
        if not apps.is_installed("cmdop_crm.crm.apps.sales"):
            self.skipTest("Erasure comes with the sales profile.")
        from cmdop_crm.crm.erasure import erase_person
        self.set(False)
        erase_person(tenant_id=self.tenant.pk, project_id=self.project.pk, contact_id=self.person, apply=True)
        receipt = DirectoryPresenceChange.objects.values().get()
        self.assertNotIn("Morgan", str(receipt))
        with self.assertRaises(AccessUnavailable):
            self.set(True)


class PresenceHTTPTests(DirectoryFixture, TestCase):
    url, request = DirectoryHTTPTests.url, DirectoryHTTPTests.request

    def setUp(self):
        super().setUp()
        self.token = str(AccessToken.for_user(self.user))
        self.card = self.create(name="Morgan Lee")

    def post(self, body, **changes):
        return self.request(url=self.url(record=self.card, **changes) + "presence/", method="post", body=body)[0]

    def test_the_answer_and_the_refusals(self):
        body = {"commandId": str(uuid4()), "present": False}
        answer = self.post(body)
        self.assertEqual((answer.status_code, answer.json()),
                         (200, {"id": str(self.card.id), "kind": "contact", "name": "Morgan Lee", "present": False, "projectVersion": 2}))
        self.assertEqual(self.post(body | {"present": True}).status_code, 409)
        for wrong in ({}, {"present": False}, body | {"present": 0}, body | {"present": "false"}, body | {"name": "x"}):
            self.assertEqual(self.post(wrong).status_code, 400, wrong)
        self.assertEqual(self.post(body, project=self.sibling).status_code, 403)
        self.assertEqual(self.request(url=self.url(record=self.card) + "presence/", method="post", token="", body=body)[0].status_code, 401)
