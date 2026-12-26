"""Contact channels: one project's exposure, steward commands with receipts, normalization and HTTP."""
import json
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework_simplejwt.tokens import AccessToken

if not apps.is_installed("cmdop_crm.crm.apps.contacts"):
    raise SkipTest("Native directory requires its registered PostgreSQL profile.")

from cmdop_crm.access.directory import set_directory_access
from cmdop_crm.access.models import Membership, ProjectAccess
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.channels import (
    PER_KIND_LIMIT, DuplicateChannel, add_channel, normalize, read_channels, retire_channel,
)
from cmdop_crm.crm.apps.contacts.models import ChannelCommand, Contact, ContactChannel, ContactProject
from cmdop_crm.crm.apps.contacts.services import CommandConflict, VersionConflict

from .test_directory import DirectoryFixture

EMAIL, PHONE = "email", "phone"
ADDRESS = "Morgan.Lee@Example.INVALID"


class ChannelFixture(DirectoryFixture):
    def setUp(self):
        super().setUp()
        self.person = self.create(name="Morgan Lee").id
        self.steward(self.project)

    def steward(self, project, change=True):
        return set_directory_access(tenant_id=project.tenant_id, project_id=project.pk, user_id=self.user.pk,
                                    read=True, create=True, channel_change=change)

    def add(self, kind=EMAIL, value=ADDRESS, contact=None, key=None, **scope_changes):
        return add_channel(**(self.scope | scope_changes), contact_id=contact or self.person, kind=kind, value=value,
                           command_id=key or uuid4())

    def retire(self, channel, revision=None, key=None, **scope_changes):
        return retire_channel(**(self.scope | scope_changes), contact_id=self.person, channel_id=channel.id,
                              expected_revision=revision or channel.revision, command_id=key or uuid4())

    def read(self, contact=None, **scope_changes):
        return read_channels(**(self.scope | scope_changes), contact_id=contact or self.person).items

    def share_with_sibling(self):
        ContactProject.objects.create(tenant=self.tenant, project=self.sibling, contact=Contact.objects.get(pk=self.person))
        self.steward(self.sibling)


class DoNotContactTests(ChannelFixture, TestCase):
    def test_the_mark_comes_with_the_addresses(self):
        from cmdop_crm.crm.apps.contacts.restrictions import observe_restriction
        read = lambda: read_channels(**self.scope, contact_id=self.person).do_not_contact
        self.assertFalse(read())
        observe_restriction(tenant_id=self.tenant.pk, contact_id=self.person, flag="contact", position=1, value=True)
        self.assertTrue(read())


class NormalizationTests(TestCase):
    def test_email_keeps_its_spelling_and_compares_by_lowercased_domain(self):
        self.assertEqual(normalize(EMAIL, f"  {ADDRESS} "), (ADDRESS, "Morgan.Lee@example.invalid"))
        for bad in ("", "   ", "not an address", "a@", "@example.invalid", "x" * 321):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                normalize(EMAIL, bad)

    def test_phone_resolves_only_an_explicit_international_number(self):
        self.assertEqual(normalize(PHONE, "+1 (555) 010-0199"), ("+1 (555) 010-0199", "+15550100199"))
        for unresolved in ("555 010 0199", "(555) 010-0199", "+0 555 0100", "+12 34"):
            with self.subTest(unresolved=unresolved):
                self.assertEqual(normalize(PHONE, unresolved), (unresolved, None))
        for bad in ("", "call me", "+1 555 0100 ext 9", "+", "1+2", "1" * 65):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                normalize(PHONE, bad)

    def test_unknown_kind_and_non_text_are_refused(self):
        for kind, value in (("telegram", "@morgan"), (EMAIL, None), (PHONE, 5550100)):
            with self.subTest(kind=kind, value=value), self.assertRaises(ValueError):
                normalize(kind, value)


class ChannelCommandTests(ChannelFixture, TestCase):
    def test_add_read_and_retire(self):
        added = self.add()
        self.add(PHONE, "555 010 0199")
        items = self.read()
        self.assertEqual([(c.kind, c.value, c.resolved, c.revision) for c in items],
                         [(EMAIL, ADDRESS, True, 1), (PHONE, "555 010 0199", False, 1)])
        self.assertEqual(added.items[0].value, ADDRESS)
        left = self.retire(items[0])
        self.assertEqual([c.kind for c in left.items], [PHONE])
        row = ContactChannel.objects.get(pk=items[0].id)
        self.assertEqual((row.enabled, row.revision, row.source), (False, 2, "operator"))
        self.assertEqual(list(ChannelCommand.objects.filter(channel=row).values_list("action", "to_revision")),
                         [("add", 1), ("retire", 2)])

    def test_two_people_may_share_an_address_and_nothing_merges(self):
        other = self.create(name="Morgan Lee").id
        self.add()
        self.add(contact=other, value=ADDRESS.lower())
        self.assertEqual(len(self.read()), 1)
        self.assertEqual(len(self.read(contact=other)), 1)
        self.assertEqual(Contact.objects.filter(pk__in=(self.person, other)).count(), 2)

    def test_the_same_channel_twice_for_one_contact_is_a_duplicate(self):
        self.add()
        with self.assertRaises(DuplicateChannel):
            self.add(value="Morgan.Lee@example.invalid")
        self.add(PHONE, "555 010 0199")
        with self.assertRaises(DuplicateChannel):
            self.add(PHONE, "555 010 0199")
        self.add(PHONE, "555-010-0199")  # an unresolved variant is retained, not guessed equal

    def test_retired_channel_can_be_added_again(self):
        first = self.add().items[0]
        self.retire(first)
        again = self.add().items[0]
        self.assertNotEqual(again.id, first.id)

    def test_the_same_command_replays_and_changed_input_conflicts(self):
        key = uuid4()
        first = self.add(key=key)
        self.assertEqual(self.add(key=key), first)
        self.assertEqual(ChannelCommand.objects.count(), 1)
        with self.assertRaises(CommandConflict):
            self.add(key=key, value="other@example.invalid")
        channel, retire_key = first.items[0], uuid4()
        done = self.retire(channel, key=retire_key)
        self.assertEqual(self.retire(channel, key=retire_key), done)
        with self.assertRaises(CommandConflict):
            self.retire(channel, revision=2, key=retire_key)

    def test_a_stale_or_retired_channel_conflicts(self):
        channel = self.add().items[0]
        self.retire(channel)
        with self.assertRaises(VersionConflict):
            self.retire(channel)
        with self.assertRaises(VersionConflict):
            self.retire(channel, revision=2)

    def test_per_kind_limit(self):
        for n in range(PER_KIND_LIMIT):
            self.add(value=f"person{n}@example.invalid")
        with self.assertRaises(ValueError):
            self.add(value="one.more@example.invalid")
        self.add(PHONE, "+1 555 010 0100")

    def test_an_editor_without_channel_authority_is_refused(self):
        self.steward(self.project, change=False)
        with self.assertRaises(AccessUnavailable):
            self.add()
        self.assertFalse(ContactChannel.objects.exists())
        self.assertEqual(self.read(), ())  # read stays

    def test_channels_stay_in_their_project(self):
        self.add()
        self.share_with_sibling()
        self.assertEqual(self.read(project_id=self.sibling.pk), ())
        self.add(PHONE, "+1 555 010 0199", project_id=self.sibling.pk)
        self.assertEqual([c.kind for c in self.read()], [EMAIL])
        channel = self.read()[0]
        with self.assertRaises(AccessUnavailable):
            self.retire(channel, project_id=self.sibling.pk)

    def test_foreign_missing_and_withdrawn_scope_are_unavailable(self):
        channel = self.add().items[0]
        for scope in ({"project_id": self.sibling.pk},
                      {"tenant_id": self.foreign_tenant.pk, "project_id": self.foreign_project.pk}):
            with self.subTest(scope=scope):
                with self.assertRaises(AccessUnavailable):
                    self.read(**scope)
                with self.assertRaises(AccessUnavailable):
                    self.add(**scope)
        with self.assertRaises(AccessUnavailable):
            self.read(contact=uuid4())
        with self.assertRaises(AccessUnavailable):
            retire_channel(**self.scope, contact_id=self.person, channel_id=uuid4(), expected_revision=1,
                           command_id=uuid4())
        self.grant(self.project, read=False, create=False)
        self.assertFalse(ProjectAccess.objects.get(project=self.project, membership=self.member).channel_change)
        with self.assertRaises(AccessUnavailable):
            self.read()
        with self.assertRaises(AccessUnavailable):
            self.retire(channel)

    def test_an_unbound_contact_is_unavailable(self):
        self.add()
        ContactProject.objects.filter(project=self.project).update(enabled=False)
        with self.assertRaises(AccessUnavailable):
            self.read()
        with self.assertRaises(AccessUnavailable):
            self.add(PHONE, "+1 555 010 0199")

    def test_invalid_input_writes_nothing(self):
        for kind, value in ((EMAIL, "nope"), (PHONE, "call me"), ("fax", "1")):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.add(kind, value)
        with self.assertRaises(ValueError):
            add_channel(**self.scope, contact_id=str(self.person), kind=EMAIL, value=ADDRESS, command_id=uuid4())
        self.assertFalse(ContactChannel.objects.exists())


class ChannelConstraintTests(ChannelFixture, TestCase):
    def test_database_keeps_a_channel_with_its_tenant_and_a_project_that_holds_the_contact(self):
        base = dict(tenant=self.tenant, contact_id=self.person, kind=EMAIL, value=ADDRESS, lookup=None,
                    source="operator")
        for change in ({"project": self.sibling}, {"tenant": self.foreign_tenant, "project": self.foreign_project}):
            with self.subTest(change=change), transaction.atomic(), self.assertRaises(IntegrityError):
                ContactChannel.objects.create(**(base | {"project": self.project} | change))

    def test_database_refuses_duplicates_and_invalid_rows(self):
        self.add()
        base = dict(tenant=self.tenant, project=self.project, contact_id=self.person, kind=EMAIL, value=ADDRESS,
                    lookup="Morgan.Lee@example.invalid", source="operator")
        for change in ({}, {"kind": "fax"}, {"value": ""}, {"lookup": ""}, {"source": "other"}, {"revision": 0}):
            with self.subTest(change=change), transaction.atomic(), self.assertRaises(IntegrityError):
                ContactChannel.objects.create(**(base | change))

    def test_authority_requires_read_in_the_database(self):
        with self.assertRaises(ValueError):
            set_directory_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk,
                                 read=False, create=False, channel_change=True)
        access = ProjectAccess.objects.get(project=self.project, membership=self.member)
        with transaction.atomic(), self.assertRaises(IntegrityError):
            ProjectAccess.objects.filter(pk=access.pk).update(directory_read=False, directory_create=False)


class ChannelHttpTests(ChannelFixture, TestCase):
    def url(self, contact=None, project=None, channel=None):
        base = (f"/apix/crm/tenants/{self.tenant.pk}/projects/{(project or self.project).pk}"
                f"/directory/contact/{contact or self.person}/channels/")
        return base + (f"{channel}/retire/" if channel else "")

    def call(self, method, url, body=None, user=None, token=True):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(user or self.user)}"} if token else {}
        if body is None:
            return getattr(self.client, method)(url, HTTP_HOST="localhost", **headers)
        return getattr(self.client, method)(url, data=json.dumps(body), content_type="application/json",
                                            HTTP_HOST="localhost", **headers)

    def test_read_add_and_retire(self):
        response = self.call("get", self.url())
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json(), {"contactId": str(self.person), "items": [], "doNotContact": False, "mayChange": True,
                                           "mayContactAgain": False})
        self.assertEqual(set(response["Cache-Control"].split(", ")), {"private", "no-store"})
        added = self.call("post", self.url(), {"commandId": str(uuid4()), "kind": "phone", "value": "+1 555 010 0199"})
        self.assertEqual(added.status_code, 200, added.content)
        item = added.json()["items"][0]
        self.assertEqual({k: item[k] for k in ("kind", "value", "resolved", "revision")},
                         {"kind": "phone", "value": "+1 555 010 0199", "resolved": True, "revision": 1})
        retired = self.call("post", self.url(channel=item["id"]), {"commandId": str(uuid4()), "expectedRevision": 1})
        self.assertEqual(retired.status_code, 200, retired.content)
        self.assertEqual(retired.json()["items"], [])

    def test_refusals_never_echo_the_value(self):
        body = {"commandId": str(uuid4()), "kind": "email", "value": ADDRESS}
        self.assertEqual(self.call("post", self.url(), body).status_code, 200)
        duplicate = self.call("post", self.url(), body | {"commandId": str(uuid4())})
        self.assertEqual(duplicate.status_code, 409)
        invalid = self.call("post", self.url(), body | {"commandId": str(uuid4()), "value": "secret-not-an-address"})
        self.assertEqual(invalid.status_code, 400)
        for response in (duplicate, invalid):
            self.assertNotIn(b"Morgan.Lee", response.content)
            self.assertNotIn(b"secret-not-an-address", response.content)
        self.assertEqual(self.call("post", self.url(), body | {"extra": 1}).status_code, 400)
        self.assertEqual(self.call("post", self.url(), body | {"kind": "fax"}).status_code, 400)
        self.assertEqual(self.call("get", self.url(), token=False).status_code, 401)
        self.assertEqual(self.call("get", self.url() + "?q=x").status_code, 400)
        self.assertEqual(self.call("get", self.url(contact=uuid4())).status_code, 403)
        self.assertEqual(self.call("get", self.url(project=self.sibling)).status_code, 403)
        stranger = get_user_model().objects.create_user(email="stranger@example.invalid", password=None)
        Membership.objects.create(tenant=self.tenant, user=stranger, enabled=True)
        self.assertEqual(self.call("get", self.url(), user=stranger).status_code, 403)
        channel = self.call("get", self.url()).json()["items"][0]["id"]
        self.assertEqual(self.call("post", self.url(channel=channel), {"commandId": str(uuid4()),
                                                                        "expectedRevision": 2}).status_code, 409)
        self.assertEqual(self.call("post", self.url(channel=channel), {"commandId": str(uuid4()),
                                                                        "expectedRevision": "1"}).status_code, 400)
        self.assertEqual(self.call("post", self.url(channel=uuid4()), {"commandId": str(uuid4()),
                                                                        "expectedRevision": 1}).status_code, 403)
        self.steward(self.project, change=False)
        self.assertEqual(self.call("post", self.url(), body | {"commandId": str(uuid4()),
                                                               "value": "new@example.invalid"}).status_code, 403)
        self.assertEqual(self.call("get", self.url()).status_code, 200)

    def test_retire_route_takes_only_post(self):
        self.assertEqual(self.call("get", self.url(channel=uuid4())).status_code, 405)
