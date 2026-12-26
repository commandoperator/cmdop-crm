"""\"Do not contact\" by hand: set at once, taken back only by the one who set it."""
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps

if not apps.is_installed("cmdop_crm.crm.apps.contacts"):
    raise SkipTest("Native directory requires its registered PostgreSQL profile.")

from django.contrib.auth import get_user_model
from django.test import TestCase

from cmdop_crm.access.directory import set_directory_access
from cmdop_crm.access.models import Membership
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.channels import mark_contact, read_channels
from cmdop_crm.crm.apps.contacts.models import ContactRestriction, RestrictionMark
from cmdop_crm.crm.apps.contacts.presence import RecordInUse, set_presence
from cmdop_crm.crm.apps.contacts.restrictions import MarkStays, observe_restriction
from cmdop_crm.crm.apps.contacts.services import CommandConflict

from .test_channels import ChannelFixture


class MarkTests(ChannelFixture, TestCase):
    def mark(self, blocked=True, key=None, **changes):
        page = mark_contact(**(self.scope | changes), contact_id=self.person, blocked=blocked, command_id=key or uuid4())
        return page.do_not_contact, page.may_contact_again

    def observe(self, position, value):
        observe_restriction(tenant_id=self.tenant.pk, contact_id=self.person, flag=ContactRestriction.Flag.CONTACT, position=position, value=value)

    def test_a_mark_holds_until_its_own_author_takes_it_back(self):
        key = uuid4()
        for _ in range(2):
            self.assertEqual(self.mark(key=key), (True, True))
        self.assertEqual(self.mark(), (True, True), "already marked: nothing more is written")
        self.assertEqual(RestrictionMark.objects.count(), 1)
        with self.assertRaises(CommandConflict):
            self.mark(False, key=key)
        remove = dict(**self.scope, kind="contact", record_id=self.person, present=False)
        with self.assertRaises(RecordInUse):
            set_presence(**remove, command_id=uuid4())
        self.assertEqual(self.mark(False), (False, False))
        self.assertFalse(set_presence(**remove, command_id=uuid4()).present, "a cleared mark lets the card go")

    def test_a_block_from_elsewhere_or_from_somebody_else_stays(self):
        other = get_user_model().objects.create_user(email="other@example.invalid", password=None)
        Membership.objects.create(tenant=self.tenant, user=other, enabled=True)
        set_directory_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=other.pk, read=True, create=True, channel_change=True)
        self.mark()
        self.assertFalse(read_channels(**(self.scope | {"actor_id": other.pk}), contact_id=self.person).may_contact_again)
        with self.assertRaises(MarkStays):
            self.mark(False, actor_id=other.pk)
        self.observe(1, True)
        with self.assertRaises(MarkStays):
            self.mark(False)
        self.assertEqual(self.mark(), (True, False))

    def test_a_mark_outlives_a_source_that_says_nothing_or_no(self):
        self.mark()
        for position, value in ((1, None), (2, False)):
            self.observe(position, value)
            self.assertTrue(read_channels(**self.scope, contact_id=self.person).do_not_contact, value)

    def test_a_block_a_source_set_before_is_never_cleared_by_hand(self):
        self.observe(1, True)
        self.assertEqual(self.mark(), (True, False), "nothing to mark, so nothing to take back")
        with self.assertRaises(MarkStays):
            self.mark(False)
        self.assertTrue(ContactRestriction.objects.get().blocked)
        self.assertFalse(RestrictionMark.objects.exists())

    def test_taking_back_returns_to_what_the_source_said(self):
        self.observe(1, None)
        self.mark()
        self.mark(False)
        self.assertIsNone(ContactRestriction.objects.get().blocked, "unknown stays unknown")

    def test_only_who_may_change_the_card_marks_it(self):
        self.steward(self.project, change=False)
        with self.assertRaises(AccessUnavailable):
            self.mark()
        with self.assertRaises(AccessUnavailable):
            self.mark(project_id=self.sibling.pk)

    def test_http(self):
        def call(body, contact=None):
            url = self.url_of(contact or self.person)
            return self.client.post(url, body, content_type="application/json", **self.token())
        body = {"commandId": str(uuid4()), "blocked": True}
        done = call(body)
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual((done.json()["doNotContact"], done.json()["mayContactAgain"]), (True, True))
        for bad in ({"blocked": True}, body | {"blocked": "true"}, body | {"reason": "x"}):
            self.assertEqual(call(bad).status_code, 400)
        self.assertEqual(call(body, uuid4()).status_code, 403)
        self.observe(1, True)
        refused = call({"commandId": str(uuid4()), "blocked": False})
        self.assertEqual((refused.status_code, refused.json()["reason"]), (422, "not_yours"))

    def url_of(self, contact):
        return f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/directory/contact/{contact}/do-not-contact/"

    def token(self):
        from rest_framework_simplejwt.tokens import AccessToken
        return {"HTTP_HOST": "localhost", "HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(self.user)}"}
