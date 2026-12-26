"""The source app must not silently activate in existing settings."""
from django.apps import apps
from django.test import SimpleTestCase


class AccessDefaultOffTests(SimpleTestCase):
    def test_no_access_or_knowledge_app_registered_by_default(self):
        self.assertFalse(apps.is_installed("cmdop_crm.access"))
        self.assertFalse(apps.is_installed("cmdop_crm.workflows"))
        self.assertFalse(apps.is_installed("cmdop_crm.communications"))
        self.assertFalse(apps.is_installed("apps.notion_tasks"))
        self.assertFalse(apps.is_installed("django_cfg.apps.tools.knowledge"))
