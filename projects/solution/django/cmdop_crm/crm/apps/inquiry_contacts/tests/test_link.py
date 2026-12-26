"""Scoped assignment and lifecycle of an explicitly qualified native contact."""
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.db import IntegrityError, connection, transaction
from django.test import TestCase

if not apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts"):
    raise SkipTest("Requires the inquiry contact PostgreSQL profile.")

from cmdop_crm.access.directory import set_directory_access
from cmdop_crm.access.models import ProjectAccess
from cmdop_crm.communications.models import Mailbox, MailRoute, ReplySource
from cmdop_crm.communications.registry import (
    MailUnavailable, configure_binding, configure_sender, observe_source, register_mailbox, register_route, set_mail_grant,
)
from cmdop_crm.crm.apps.contacts.models import Contact, ContactProject
from cmdop_crm.crm.apps.contacts.tests.test_directory import DirectoryFixture
from cmdop_crm.crm.apps.inquiry_contacts.models import InquiryContact
from cmdop_crm.crm.apps.inquiry_contacts.services import bind_inquiry_contact, read_selected_contact


class InquiryContactTests(DirectoryFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.box = register_mailbox(tenant_id=self.tenant.pk, provider="fixture", physical_ref="fixture-box")
        self.rotate_box(replace=False)
        self.route = register_route(tenant_id=self.tenant.pk, mailbox_id=self.box.mailbox_id, project_id=self.project.pk)
        self.sender("fixture-sender")
        self.source = self.observe()
        self.access = ProjectAccess.objects.get(membership=self.member, project=self.project)
        self.mail_grant_generation = 0
        self.mail_access(True)
        self.person = self.create()
        self.binding = ContactProject.objects.get(project=self.project, contact_id=self.person.id)
        self.inquiry_scope = dict(tenant_id=self.tenant.pk, project_id=self.project.pk, source_id=self.source.source_id)

    def rotate_box(self, *, replace):
        self.box = configure_binding(
            tenant_id=self.tenant.pk, mailbox_id=self.box.mailbox_id, expected_generation=self.box.generation,
            enabled=True, replace_connection=replace,
        )

    def sender(self, ref):
        self.route = configure_sender(
            tenant_id=self.tenant.pk, mailbox_id=self.box.mailbox_id, route_id=self.route.route_id,
            expected_generation=self.route.generation, enabled=True, sender_ref=ref,
            sender_address="operator@example.invalid",
        )

    def observe(self, *, complete=True):
        return observe_source(
            tenant_id=self.tenant.pk, mailbox_id=self.box.mailbox_id, route_id=self.route.route_id,
            binding_generation=self.box.generation, route_generation=self.route.generation,
            expected_generation=self.source.generation if hasattr(self, "source") else 0,
            occurrence_ref="registered-inquiry", source_revision="revision", source_sha256="a" * 64,
            complete=complete, eligible=complete,
        )

    def mail_access(self, read):
        self.mail_grant_generation = set_mail_grant(
            tenant_id=self.tenant.pk, mailbox_id=self.box.mailbox_id, route_id=self.route.route_id,
            access_id=self.access.pk, expected_generation=self.mail_grant_generation,
            read=read, prepare=False, review=False,
        )

    def bind(self, **overrides):
        args = dict(**self.inquiry_scope, contact_binding_id=self.binding.pk, expected_contact_id=self.person.id,
                    expected_source_generation=self.source.generation)
        return bind_inquiry_contact(**(args | overrides))

    def read(self, **overrides):
        return read_selected_contact(user_id=self.user.pk, **(self.inquiry_scope | overrides))

    def expect_ready(self):
        self.assertEqual(self.read(), {
            "sourceId": str(self.source.source_id), "state": "ready",
            "contact": {"id": str(self.person.id), "name": self.person.name},
        })

    def expect_withheld(self):
        self.assertEqual(self.read(), {"sourceId": str(self.source.source_id), "state": "unavailable"})

    def test_exact_retry_preserves_one_binding_and_refuses_a_different_contact(self):
        self.expect_withheld()
        self.assertEqual(self.bind().pk, self.bind().pk)
        other = self.create(name=self.person.name)
        other_binding = ContactProject.objects.get(project=self.project, contact_id=other.id)
        with self.assertRaises(MailUnavailable):
            self.bind(contact_binding_id=other_binding.pk, expected_contact_id=other.id)
        self.assertEqual(InquiryContact.objects.count(), 1)
        self.expect_ready()

    def test_withdrawn_link_or_directory_binding_cannot_be_reopened_by_retry(self):
        self.bind()
        for rows in (ContactProject.objects.filter(pk=self.binding.pk),
                     InquiryContact.objects.filter(pk=self.source.source_id)):
            with self.subTest(model=rows.model.__name__):
                rows.update(enabled=False)
                self.expect_withheld()
                with self.assertRaises(MailUnavailable):
                    self.bind()
                rows.update(enabled=True)

    def test_mail_and_directory_permissions_are_independently_required_each_read(self):
        self.bind()
        self.expect_ready()
        self.mail_access(False)
        with self.assertRaises(MailUnavailable):
            self.read()
        self.mail_access(True)
        set_directory_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk,
                             read=False, create=False)
        with self.assertRaises(MailUnavailable):
            self.read()

    def test_incomplete_observation_preserves_qualified_contact(self):
        self.bind()
        self.source = self.observe(complete=False)
        self.expect_ready()
        self.source = self.observe()
        self.expect_ready()

    def check_old_assignment_after_rotation(self, rotate):
        before = self.source
        self.bind()
        rotate()
        self.expect_withheld()
        with self.assertRaises(MailUnavailable):
            self.bind()
        self.source = self.observe()
        self.assertEqual(self.source.source_id, before.source_id)
        self.assertGreater(self.source.generation, before.generation)
        self.expect_withheld()
        with self.assertRaises(MailUnavailable):
            self.bind()
        with self.assertRaises(MailUnavailable):
            self.bind(expected_source_generation=before.generation)

    def test_mailbox_replacement_and_complete_reobservation_never_restore_the_old_link(self):
        self.check_old_assignment_after_rotation(lambda: self.rotate_box(replace=True))

    def test_route_reuse_and_complete_reobservation_never_restore_the_old_link(self):
        self.check_old_assignment_after_rotation(lambda: self.sender("other-sender"))

    def test_delayed_initial_provision_refuses_a_superseded_observation(self):
        old_generation = self.source.generation
        self.rotate_box(replace=True)
        self.source = self.observe()
        with self.assertRaises(MailUnavailable):
            self.bind(expected_source_generation=old_generation)
        self.assertFalse(InquiryContact.objects.exists())

    def test_foreign_or_sibling_directory_binding_cannot_be_provisioned(self):
        for project in (self.sibling, self.foreign_project):
            with self.subTest(project=project.pk):
                person = Contact.objects.create(tenant_id=project.tenant_id, name="Scoped person")
                binding = ContactProject.objects.create(tenant_id=project.tenant_id, project=project, contact=person)
                with self.assertRaises(MailUnavailable):
                    self.bind(contact_binding_id=binding.pk, expected_contact_id=person.pk)
        self.assertFalse(InquiryContact.objects.exists())

    def assert_database_rejects(self, change):
        with self.assertRaises(IntegrityError), transaction.atomic():
            change()
            connection.check_constraints()

    def test_composite_keys_protect_scope_from_direct_orm_changes_on_both_sides(self):
        link = self.bind()
        assignments = InquiryContact.objects.filter(pk=link.pk)
        sibling_binding = ContactProject.objects.create(
            project=self.sibling, tenant=self.tenant, contact_id=self.person.id,
        )
        other_box = register_mailbox(tenant_id=self.tenant.pk, provider="fixture", physical_ref="other-box")
        other_route = register_route(tenant_id=self.tenant.pk, mailbox_id=other_box.mailbox_id,
                                     project_id=self.project.pk)
        changes = {
            "directory binding": lambda: assignments.update(contact_binding=sibling_binding),
            "route project": lambda: assignments.update(project=self.sibling, contact_binding=sibling_binding),
            "source route and mailbox": lambda: assignments.update(
                route_id=other_route.route_id, mailbox_id=other_box.mailbox_id),
            "tenant": lambda: assignments.update(tenant=self.foreign_tenant),
            "parent source route": lambda: ReplySource.objects.filter(pk=link.pk).update(route_id=other_route.route_id),
            "parent mailbox tenant": lambda: Mailbox.objects.filter(pk=self.box.mailbox_id).update(tenant=self.foreign_tenant),
            "parent route project": lambda: MailRoute.objects.filter(pk=self.route.route_id).update(project=self.sibling),
        }
        for key, change in changes.items():
            with self.subTest(change=key):
                self.assert_database_rejects(change)
        self.expect_ready()

    def test_verified_contact_cannot_be_substituted_inside_the_same_project(self):
        # These additional bindings have no creation receipt to prevent reparenting on its own.
        verified = Contact.objects.create(tenant=self.tenant, name="Verified")
        replacement = Contact.objects.create(tenant=self.tenant, name="Same project")
        binding = ContactProject.objects.create(project=self.project, tenant=self.tenant, contact=verified)
        with self.assertRaises(MailUnavailable):
            self.bind(contact_binding_id=binding.pk, expected_contact_id=replacement.pk)
        link = self.bind(contact_binding_id=binding.pk, expected_contact_id=verified.pk)
        self.assert_database_rejects(lambda: ContactProject.objects.filter(pk=binding.pk).update(contact=replacement))
        self.assert_database_rejects(lambda: InquiryContact.objects.filter(pk=link.pk).update(contact_id=replacement.pk))
        self.assertEqual(self.read()["contact"], {"id": str(verified.pk), "name": verified.name})

    def test_foreign_unknown_and_sibling_source_selectors_have_same_denial(self):
        self.bind()
        for overrides in ({"source_id": uuid4()}, {"project_id": self.sibling.pk},
                          {"project_id": self.foreign_project.pk, "tenant_id": self.foreign_tenant.pk}):
            with self.subTest(fields=sorted(overrides)), self.assertRaises(MailUnavailable):
                self.read(**overrides)
