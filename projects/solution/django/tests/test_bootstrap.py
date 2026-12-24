from django.conf import settings
from django.core import mail
from django.test import SimpleTestCase, TestCase
from django.contrib.auth import get_user_model

from api.settings.config import config


class SyntheticBootstrapTests(SimpleTestCase):
    def test_isolation(self):
        self.assertFalse(settings.DEBUG)
        self.assertEqual(settings.DATABASES["default"]["ENGINE"], "django.db.backends.sqlite3")
        name = settings.DATABASES["default"]["NAME"]
        self.assertTrue(name == ":memory:" or (name.startswith("file:memorydb_") and "mode=memory" in name))
        self.assertEqual(config.project_apps, [])
        self.assertFalse(config.admin_access.enabled)
        self.assertIsNone(config.mcp)
        self.assertIsNone(config.notion)
        self.assertIsNone(config.payments)
        self.assertIsNone(config.telegram)

    def test_readiness_is_not_live_in_test_profile(self):
        response = self.client.get("/integration/health/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"ok": False})
        self.assertEqual(self.client.post("/integration/health/").status_code, 405)

    def test_mail_stays_in_memory(self):
        mail.send_mail("Synthetic test", "No external transport", "test@example.invalid", ["recipient@example.invalid"])
        self.assertEqual(len(mail.outbox), 1)


class FrameworkSchemaTests(TestCase):
    def test_synthetic_identity(self):
        User = get_user_model()
        user = User.objects.create_user(email="test@example.invalid", password="synthetic-test-only")
        self.assertTrue(user.check_password("synthetic-test-only"))
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
