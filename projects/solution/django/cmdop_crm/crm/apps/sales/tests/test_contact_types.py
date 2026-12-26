"""A person's sales type is worked out from the stages their opportunities reached."""
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.test import TestCase

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.access.models import Project
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.sales.models import Stage
from cmdop_crm.crm.apps.sales.reads import CONTACT_TYPE_LIMIT, contact_sales_types

from .test_services import SalesServiceFixture


class ContactSalesTypeTests(SalesServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        Stage.objects.filter(pk=self.new.pk).update(contact_type="lead")
        Stage.objects.filter(pk=self.viewing.pk).update(contact_type="prospect")
        self.buyers.stages.create(key="lost", name="Lost", outcome="lost", position=9)

    def types(self, *contacts, **scope):
        return contact_sales_types(**(self.scope | scope), contact_ids=[c.contact_id for c in contacts])

    def test_the_type_is_the_highest_stage_ever_reached_and_a_lost_deal_keeps_it(self):
        bystander = self.binding(self.project, "Rowan Hale")
        self.assertEqual(self.types(self.person, bystander), {})
        deal = self.convert(self.intake()[0]).deal_id
        self.assertEqual(self.types(self.person, bystander), {self.person.contact_id: "lead"})
        self.move(deal, "viewing", 1)
        self.assertEqual(self.types(self.person), {self.person.contact_id: "prospect"})
        self.sales(self.project, change=True, final=True)
        self.move(deal, "lost", 2, confirm_final=True, evidence="Bought elsewhere in March")
        # Lost earns nothing, but the history keeps what the person became.
        self.assertEqual(self.types(self.person), {self.person.contact_id: "prospect"})

    def test_only_this_project_and_a_read_grant_count(self):
        self.convert(self.intake()[0])
        with self.assertRaises(AccessUnavailable):
            self.types(self.person, project_id=self.sibling.pk)
        self.sales(self.sibling)
        self.assertEqual(self.types(self.person, project_id=self.sibling.pk), {})
        self.sales(self.project, read=False)
        with self.assertRaises(AccessUnavailable):
            self.types(self.person)

    def test_the_list_is_bounded_and_typed(self):
        with self.assertRaises(ValueError):
            contact_sales_types(**self.scope, contact_ids=[uuid4() for _ in range(CONTACT_TYPE_LIMIT + 1)])
        with self.assertRaises(ValueError):
            contact_sales_types(**self.scope, contact_ids=["not-an-id"])
        self.assertEqual(contact_sales_types(**self.scope, contact_ids=[]), {})
