"""Native directory contract tests with synthetic accounts and records."""

from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.utils import timezone

from django.apps import apps
from unittest import SkipTest

if not apps.is_installed("cmdop_crm.crm.apps.contacts"):
    raise SkipTest("Native directory requires its registered PostgreSQL profile.")

from cmdop_crm.access.directory import set_directory_access
from cmdop_crm.access.models import Membership, Project, ProjectAccess, Tenant
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.models import (
    Affiliation, Company, CompanyProject, Contact, ContactProject, DirectoryCreation,
)
from cmdop_crm.crm.apps.contacts.services import CommandConflict, create_record, get_record, list_records


class DirectoryFixture:
    def setUp(self):
        super().setUp()
        self.tenant = Tenant.objects.create(enabled=True)
        self.project = Project.objects.create(tenant=self.tenant, enabled=True)
        self.sibling = Project.objects.create(tenant=self.tenant, enabled=True)
        self.foreign_tenant = Tenant.objects.create(enabled=True)
        self.foreign_project = Project.objects.create(tenant=self.foreign_tenant, enabled=True)
        self.user = get_user_model().objects.create_user(email="operator@example.invalid", password=None)
        self.member = Membership.objects.create(tenant=self.tenant, user=self.user, enabled=True)
        self.scope = dict(actor_id=self.user.pk, tenant_id=self.tenant.pk, project_id=self.project.pk)
        self.grant(self.project)

    def grant(self, project, read=True, create=True):
        return set_directory_access(
            tenant_id=project.tenant_id, project_id=project.pk, user_id=self.user.pk,
            read=read, create=create,
        )

    def create(self, kind="contact", name="Alex Rivers", key=None, **scope_changes):
        return create_record(**(self.scope | scope_changes), kind=kind, name=name, command_id=key or uuid4())


class DirectoryContractTests(DirectoryFixture, TestCase):
    def test_create_detail_search_and_duplicate_names_for_each_family(self):
        for kind, name in (("contact", "Jamie Shore"), ("company", "South Coast")):
            with self.subTest(kind=kind):
                first, second = self.create(kind, name), self.create(kind, name)
                self.assertNotEqual(first.id, second.id)
                self.assertEqual((first.kind, first.name), (kind, name))
                self.assertEqual(get_record(**self.scope, kind=kind, record_id=first.id), first)
                matches = list_records(**self.scope, kind=kind, search=name.lower())
                self.assertCountEqual([card.id for card in matches], [first.id, second.id])
                self.assertEqual(list_records(**self.scope, kind=kind, search="no match"), [])
                self.assertEqual(len(list_records(**self.scope, kind=kind, limit=1)), 1)

    def test_same_command_returns_same_result_and_changed_payload_is_atomic(self):
        key = uuid4()
        first = self.create(key=key)
        self.assertEqual(self.create(key=key), first)
        self.assertEqual(self.create(key=key, name=" Alex Rivers "), first)
        with self.assertRaises(CommandConflict):
            self.create(name="Other name", key=key)
        self.assertEqual((Contact.objects.count(), ContactProject.objects.count(),
                          DirectoryCreation.objects.count()), (1, 1, 1))

    def test_key_is_scoped_to_project_principal_and_operation(self):
        self.grant(self.sibling)
        second_user = get_user_model().objects.create_user(email="second@example.invalid", password=None)
        Membership.objects.create(tenant=self.tenant, user=second_user, enabled=True)
        set_directory_access(**{k: self.scope[k] for k in ("project_id", "tenant_id")},
                             user_id=second_user.pk, read=True, create=True)
        key = uuid4()
        records = [self.create(key=key), self.create(key=key, project_id=self.sibling.pk),
                   self.create(key=key, actor_id=second_user.pk), self.create(kind="company", key=key)]
        self.assertEqual(len({r.id for r in records}), 4)
        self.assertEqual(DirectoryCreation.objects.count(), 4)

    def test_replay_after_withdrawing_visibility_or_create_grant(self):
        key = uuid4()
        record = self.create(key=key)
        binding = ContactProject.objects.get(project=self.project, contact_id=record.id)
        binding.enabled = False
        binding.save(update_fields=["enabled"])
        with self.assertRaises(AccessUnavailable):
            self.create(key=key)
        with self.assertRaises(AccessUnavailable):
            self.create(key=key, name="Different, hidden request")
        self.assertEqual(list_records(**self.scope, kind="contact"), [])
        binding.enabled = True
        binding.save(update_fields=["enabled"])
        self.grant(self.project, read=True, create=False)
        self.assertEqual(get_record(**self.scope, kind="contact", record_id=record.id), record)
        with self.assertRaises(AccessUnavailable):
            self.create(key=key)
        self.assertEqual(DirectoryCreation.objects.count(), 1)

    def test_missing_wrong_project_and_other_tenant_share_neutral_denial(self):
        self.grant(self.sibling)
        sibling = self.create(project_id=self.sibling.pk)
        Membership.objects.create(tenant=self.foreign_tenant, user=self.user, enabled=True)
        self.grant(self.foreign_project)
        foreign = self.create(project_id=self.foreign_project.pk, tenant_id=self.foreign_tenant.pk)
        errors = []
        for record_id in [uuid4(), sibling.id, foreign.id]:
            with self.assertRaises(AccessUnavailable) as err:
                get_record(**self.scope, kind="contact", record_id=record_id)
            errors.append(str(err.exception))
        self.assertEqual(len(set(errors)), 1)
        self.assertEqual(list_records(**self.scope, kind="contact"), [])

    def test_shared_identity_only_visible_through_current_project_binding(self):
        self.grant(self.sibling)
        record = self.create()
        ContactProject.objects.create(tenant=self.tenant, project=self.sibling,
                                      contact_id=record.id, enabled=True)
        other_scope = self.scope | {"project_id": self.sibling.pk}
        self.assertEqual(get_record(**other_scope, kind="contact", record_id=record.id).id, record.id)
        ContactProject.objects.filter(project=self.project, contact_id=record.id).update(enabled=False)
        with self.assertRaises(AccessUnavailable):
            get_record(**self.scope, kind="contact", record_id=record.id)
        self.assertEqual([r.id for r in list_records(**other_scope, kind="contact")], [record.id])

    def test_knowledge_staff_and_superuser_do_not_substitute_for_directory_rights(self):
        self.grant(self.project, read=False, create=False)
        ProjectAccess.objects.filter(project=self.project, membership=self.member).update(knowledge_read=True)
        get_user_model()._base_manager.filter(pk=self.user.pk).update(is_staff=True, is_superuser=True)
        with self.assertRaises(AccessUnavailable):
            list_records(**self.scope, kind="contact")
        with self.assertRaises(AccessUnavailable):
            self.create()
        self.assertEqual(DirectoryCreation.objects.count(), 0)

    def test_disabled_scope_and_soft_deleted_account_deny(self):
        user_row = get_user_model()._base_manager.filter(pk=self.user.pk)
        for row, attribute, value, restore in (
            (Tenant.objects.filter(pk=self.tenant.pk), "enabled", False, True),
            (Project.objects.filter(pk=self.project.pk), "enabled", False, True),
            (Membership.objects.filter(pk=self.member.pk), "enabled", False, True),
            (user_row, "is_active", False, True),
            (user_row, "deleted_at", timezone.now(), None),
        ):
            with self.subTest(attribute=attribute), transaction.atomic():
                row.update(**{attribute: value})
                with self.assertRaises(AccessUnavailable):
                    self.create()
                with self.assertRaises(AccessUnavailable):
                    list_records(**self.scope, kind="company")
                row.update(**{attribute: restore})
        self.assertEqual(DirectoryCreation.objects.count(), 0)

    def assert_database_rejects(self, write):
        with self.assertRaises(IntegrityError), transaction.atomic():
            write()
            connection.check_constraints()

    def test_db_rejects_cross_tenant_bindings_and_identity_reparent(self):
        for kind, model, binding in (("contact", Contact, ContactProject), ("company", Company, CompanyProject)):
            with self.subTest(kind=kind):
                record = self.create(kind=kind)
                self.assert_database_rejects(lambda: binding.objects.create(
                    tenant=self.foreign_tenant, project=self.foreign_project, **{kind + "_id": record.id}))
                self.assert_database_rejects(lambda: binding.objects.create(
                    tenant=self.tenant, project=self.foreign_project, **{kind + "_id": record.id}))
                self.assert_database_rejects(lambda: model.objects.filter(pk=record.id).update(tenant=self.foreign_tenant))

    def test_db_affiliation_requires_both_bindings_in_same_project(self):
        self.grant(self.sibling)
        first_contact = self.create()
        first_company = self.create(kind="company", name="Coast")
        second_company = self.create(kind="company", name="Coast", project_id=self.sibling.pk)
        contact = ContactProject.objects.get(contact_id=first_contact.id)
        local = CompanyProject.objects.get(company_id=first_company.id)
        other = CompanyProject.objects.get(company_id=second_company.id)
        edge = Affiliation.objects.create(project=self.project, contact_binding=contact, company_binding=local)
        self.assert_database_rejects(lambda: Affiliation.objects.filter(pk=edge.pk).update(company_binding=other))
        self.assert_database_rejects(lambda: Affiliation.objects.filter(pk=edge.pk).update(project=self.sibling))
        self.assert_database_rejects(lambda: Affiliation.objects.create(
            project=self.project, contact_binding=contact, company_binding=local))

    def test_failure_after_receipt_insert_rolls_back_identity_binding_and_command(self):
        from django.db.models.signals import post_save

        def abort(sender, **kwargs):
            raise RuntimeError("synthetic receipt failure")

        post_save.connect(abort, sender=DirectoryCreation, weak=False)
        try:
            with self.assertRaisesRegex(RuntimeError, "synthetic receipt failure"):
                self.create()
        finally:
            post_save.disconnect(abort, sender=DirectoryCreation)
        self.assertEqual((Contact.objects.count(), ContactProject.objects.count(),
                          DirectoryCreation.objects.count()), (0, 0, 0))

    def test_keyset_pagination_applies_same_search_and_scope_on_every_page(self):
        self.grant(self.sibling)
        visible = [self.create(name=f"Harbor {suffix}") for suffix in ("North", "East", "West")]
        self.create(name="Old Port")
        self.create(name="Harbor hidden", project_id=self.sibling.pk)
        first = list_records(**self.scope, kind="contact", search="harbor", limit=2)
        second = list_records(**self.scope, kind="contact", search="harbor", limit=2, after_id=first[-1].id)
        self.assertEqual([row.name for row in first + second], ["Harbor East", "Harbor North", "Harbor West"])
        self.assertEqual({row.id for row in first + second}, {card.id for card in visible})
        self.assertEqual(list_records(**self.scope, kind="contact", search="harbor", after_id=second[-1].id), [])

    def test_the_list_goes_by_name_whatever_its_case_and_pages_through_equal_names(self):
        names = ["anna", "Boris", "Anna", "boris", "Émile", "Zoe", "anna", "Борис", "Анна"]
        cards = [self.create(name=name) for name in names]
        seen, after = [], None
        for _ in range(len(names) + 1):
            page = list_records(**self.scope, kind="contact", limit=2, after_id=after)
            seen += page
            if len(page) < 2:
                break
            after = page[-1].id
        self.assertEqual(len({row.id for row in seen}), len(names))
        lowered = [row.name.lower() for row in seen]
        self.assertEqual(lowered[:5], ["anna", "anna", "anna", "boris", "boris"])
        self.assertLess(lowered.index("анна"), lowered.index("борис"))
        # The last record of a page was taken out meanwhile: the list goes on from its place.
        gone = seen[2]
        ContactProject.objects.filter(contact_id=gone.id).update(enabled=False)
        rest = list_records(**self.scope, kind="contact", after_id=gone.id)
        self.assertEqual([row.id for row in rest], [row.id for row in seen[3:]])
        # A record this project does not have is no place in its list, and says nothing more.
        with self.assertRaises(ValueError):
            list_records(**self.scope, kind="contact", after_id=uuid4())
        self.assertEqual(len(cards), len(names))

    def test_inputs_cannot_leave_partial_record_or_receipt(self):
        for name in ("", "  ", "x" * 256, "NUL\x00name"):
            with self.subTest(name_length=len(name)), self.assertRaises(ValueError):
                self.create(name=name)
        self.assertEqual((Contact.objects.count(), ContactProject.objects.count(),
                          DirectoryCreation.objects.count()), (0, 0, 0))

    def test_receipt_references_original_identity_and_its_project(self):
        self.grant(self.sibling)
        card = self.create()
        second = self.create()
        receipt = DirectoryCreation.objects.get(contact_id=card.id)
        self.assert_database_rejects(lambda: DirectoryCreation.objects.filter(pk=receipt.pk).update(project=self.sibling))
        self.assert_database_rejects(lambda: DirectoryCreation.objects.filter(pk=receipt.pk).update(kind="company"))
        replacement = Contact.objects.create(tenant=self.tenant, name="Different identity")
        self.assert_database_rejects(lambda: ContactProject.objects.filter(contact_id=second.id).update(contact=replacement))

    def test_existing_mismatched_project_grant_cannot_admit_cross_tenant_member(self):
        ProjectAccess.objects.create(project=self.foreign_project, membership=self.member,
                                     directory_read=True, directory_create=True)
        foreign = self.scope | {"project_id": self.foreign_project.pk, "tenant_id": self.foreign_tenant.pk}
        with self.assertRaises(AccessUnavailable):
            list_records(**foreign, kind="company")
        with self.assertRaises(AccessUnavailable):
            self.create(kind="company", project_id=self.foreign_project.pk, tenant_id=self.foreign_tenant.pk)
        self.assertEqual(DirectoryCreation.objects.count(), 0)
