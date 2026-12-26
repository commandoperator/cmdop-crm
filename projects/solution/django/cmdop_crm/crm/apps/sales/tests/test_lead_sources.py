"""Brands and the lead-source registry."""
from unittest import SkipTest

from django.apps import apps
from django.db import IntegrityError, transaction
from django.test import TestCase

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.crm.apps.sales.models import Brand, LeadSource
from cmdop_crm.crm.apps.sales.services import configure_lead_sources

from .test_services import SalesServiceFixture


class LeadSourceTests(SalesServiceFixture, TestCase):
    def configure(self, brands, sources, project=None):
        return configure_lead_sources(tenant_id=self.tenant.pk, project_id=(project or self.project).pk,
                                      brands=brands, sources=sources)

    BRANDS = [{"key": "studio", "name": "Studio"}]
    SOURCES = [{"key": "forms", "name": "Website forms", "brand": "studio"},
               {"key": "portals", "name": "Portals", "sender": "per_lead"},
               {"key": "chat", "name": "Chat", "sender": "arrived", "replies": "timeline", "enabled": False}]

    def test_sources_configure_once_with_autopilot_off_and_no_address(self):
        for _ in range(2):
            self.assertEqual(self.configure(self.BRANDS, self.SOURCES), len(self.SOURCES))
        rows = LeadSource.objects.filter(project=self.project)
        self.assertEqual(list(rows.order_by("position").values_list("key", flat=True)), ["forms", "portals", "chat"])
        self.assertFalse(rows.filter(autopilot=True).exists())
        self.assertEqual(Brand.objects.get(project=self.project).sending_address, "")
        self.assertEqual((rows.get(key="forms").brand.key, rows.get(key="portals").sender), ("studio", "per_lead"))
        self.assertEqual((rows.get(key="chat").replies, rows.get(key="chat").enabled), ("timeline", False))
        self.assertFalse(LeadSource.objects.filter(project=self.sibling).exists())

    def test_configuring_again_keeps_what_the_owner_set(self):
        self.configure(self.BRANDS, self.SOURCES)
        LeadSource.objects.filter(project=self.project, key="forms").update(
            reply_standard="Thank you for writing …", autopilot=True, bcc="desk@example.invalid")
        Brand.objects.filter(project=self.project).update(sending_address="sales@example.invalid")
        self.configure(self.BRANDS, self.SOURCES)
        forms = LeadSource.objects.get(project=self.project, key="forms")
        self.assertEqual((forms.reply_standard, forms.autopilot, forms.bcc),
                         ("Thank you for writing …", True, "desk@example.invalid"))
        self.assertEqual(forms.brand.sending_address, "sales@example.invalid")

    def test_a_source_needs_its_own_projects_brand(self):
        self.configure([{"key": "own", "name": "Own"}], [])
        with self.assertRaises(ValueError):
            self.configure([], [{"key": "x", "name": "X", "brand": "own"}], project=self.sibling)
        self.assertEqual(self.configure([], [{"key": "x", "name": "X", "brand": "own"}]), 1)

    def test_the_database_refuses_a_brand_mailbox_without_a_brand_and_autopilot_without_drafts(self):
        for fields in (dict(key="a", name="A", sender="brand", replies="draft"),
                       dict(key="b", name="B", sender="arrived", replies="timeline", autopilot=True),
                       dict(key="c", name="C", sender="arrived", replies="draft", autopilot=True, enabled=False)):
            with self.subTest(**fields), self.assertRaises(IntegrityError), transaction.atomic():
                LeadSource.objects.create(project=self.project, **fields)
        LeadSource.objects.create(project=self.project, key="d", name="D", sender="arrived", autopilot=True)
