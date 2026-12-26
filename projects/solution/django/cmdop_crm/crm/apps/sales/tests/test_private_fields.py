"""The owner's private deal fields: commission, fees, private notes."""
from decimal import Decimal
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import TestCase

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.access.models import ProjectAccess
from cmdop_crm.access.services import OWNER_GRANTS, AccessUnavailable
from cmdop_crm.crm.apps.sales.intake_actor import provision_intake_actor
from cmdop_crm.crm.apps.sales.models import Deal, FieldChange
from cmdop_crm.crm.apps.sales.reads import get_deal_private, list_field_changes
from cmdop_crm.crm.apps.sales.services import get_deal, set_deal_fields, undo_field_change

from .test_services import SalesServiceFixture


class PrivateFieldTests(SalesServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        lead, _ = self.intake("a")
        self.deal_id = self.convert(lead).deal_id

    def owner(self, private=True):
        self.sales(self.project, change=True, final=True) if not private else \
            ProjectAccess.objects.filter(project=self.project, membership__user=self.user).update(
                sales_final=True, sales_private=True)

    def edit(self, actor=None, **values):
        scope = self.scope | ({"actor_id": actor} if actor else {})
        return set_deal_fields(**scope, deal_id=self.deal_id, values=values,
                               expected_version=Deal.objects.get(pk=self.deal_id).version, command_id=uuid4())

    def test_only_the_private_grant_reads_or_writes_them(self):
        for values in ({"commission": 12500}, {"fees": Decimal("300.5")}, {"private_notes": "Pays through trust"},
                       {"money_currency": "USD"}):
            with self.subTest(values=values), self.assertRaises(AccessUnavailable):
                self.edit(**values)
        with self.assertRaises(AccessUnavailable):
            get_deal_private(**self.scope, deal_id=self.deal_id)
        self.sales(self.project, change=True, final=True)  # final-stage authority alone is not enough
        with self.assertRaises(AccessUnavailable):
            self.edit(commission=12500)
        self.owner()
        self.edit(commission=12500, fees=Decimal("300.5"), money_currency="USD", private_notes="Pays through trust")
        row = get_deal_private(**self.scope, deal_id=self.deal_id)
        self.assertEqual((row.commission, row.fees, row.money_currency, row.private_notes),
                         (Decimal("12500.00"), Decimal("300.50"), "USD", "Pays through trust"))

    def test_the_history_hides_them_from_everyone_else_and_undo_needs_the_grant(self):
        self.owner()
        self.edit(commission=12500, money_currency="USD", area="North Bay")
        change = FieldChange.objects.filter(deal_id=self.deal_id).latest("id")
        self.assertEqual(list_field_changes(**self.scope, deal_id=self.deal_id)[0][0].changes["commission"],
                         [None, "12500.00"])
        self.sales(self.project, change=True)
        seen = list_field_changes(**self.scope, deal_id=self.deal_id)[0][0].changes
        self.assertEqual((seen["commission"], seen["money_currency"], seen["area"]),
                         (["hidden", "hidden"], ["hidden", "hidden"], ["", "North Bay"]))
        with self.assertRaises(AccessUnavailable):
            undo_field_change(**self.scope, change_id=change.pk,
                              expected_version=Deal.objects.get(pk=self.deal_id).version, command_id=uuid4())
        self.owner()
        undo_field_change(**self.scope, change_id=change.pk,
                          expected_version=Deal.objects.get(pk=self.deal_id).version, command_id=uuid4())
        self.assertIsNone(Deal.objects.get(pk=self.deal_id).commission)

    def test_the_ordinary_deal_read_never_carries_them(self):
        self.owner()
        self.edit(commission=12500, private_notes="Pays through trust")
        text = repr(get_deal(**self.scope, deal_id=self.deal_id))
        self.assertNotIn("12500", text)
        self.assertNotIn("Pays through trust", text)

    def test_bad_values_are_refused(self):
        self.owner()
        for values in ({"commission": -1}, {"commission": 1.5}, {"commission": True}, {"money_currency": "usd"},
                       {"money_currency": "DOLLARS"}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.edit(**values)

    def test_the_owner_has_it_and_the_intake_account_never_does(self):
        self.assertTrue(OWNER_GRANTS["sales_private"])
        actor = provision_intake_actor(tenant_id=self.tenant.pk, project_id=self.project.pk)
        self.assertFalse(ProjectAccess.objects.get(project=self.project,
                                                   membership__user=get_user_model().objects.get(pk=actor))
                         .sales_private)
        with self.assertRaises(AccessUnavailable):
            self.edit(actor=actor, commission=1)
