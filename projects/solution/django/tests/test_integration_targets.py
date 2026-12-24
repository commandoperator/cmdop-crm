"""Guard the actual config import, not only the standalone validator."""

import os
import subprocess
import sys
from unittest import TestCase

from api.settings.integration import ORIGIN, REDIS_URL, validate_targets


DB = "postgresql://crm_synthetic:fixture-only@postgres:5432/crm_synthetic"


class IntegrationTargetTests(TestCase):
    def test_exact_synthetic_targets(self):
        validate_targets(DB, REDIS_URL, ORIGIN)

    def test_database_url_rejects_other_targets_and_ambiguous_credentials(self):
        for url in (
            DB.replace("@postgres:", "@external.invalid:"),
            DB.replace("/crm_synthetic", "/production"),
            DB.replace("crm_synthetic:", "other:"),
            DB.replace(":5432/", ":6432/"),
            DB.replace("fixture-only@", "secret@wrong@"),
            DB.replace("fixture-only@", "unsafe%2f@"),
            DB + "?options=-csearch_path=private",
            DB + "#fragment",
            DB + "\n",
            DB.replace("fixture-only", ""),
        ):
            with self.subTest(case=url.split("@")[-1]):
                with self.assertRaisesRegex(RuntimeError, "exact PostgreSQL target"):
                    validate_targets(url, REDIS_URL, ORIGIN)

    def test_other_cache_and_origin_denied(self):
        for url in ("redis://external.invalid:6379/0", "redis://redis:6379/1", REDIS_URL + "?x=1"):
            with self.assertRaisesRegex(RuntimeError, "exact Redis target"):
                validate_targets(DB, url, ORIGIN)
        for origin in ("https://crm.example.com", "http://localhost:29561", ORIGIN + "/"):
            with self.assertRaisesRegex(RuntimeError, "exact loopback origin"):
                validate_targets(DB, REDIS_URL, origin)

    def test_real_config_import_denies_short_secret_without_echo(self):
        env = {
            **os.environ, "CRM_STAGE": "integration", "CRM_SECRET_KEY": "DO_NOT_ECHO_SHORT_SECRET",
            "CRM_DATABASE_URL": DB, "CRM_REDIS_URL": REDIS_URL, "CRM_ORIGIN": ORIGIN,
        }
        result = subprocess.run([sys.executable, "-B", "-c", "from api.settings.config import config"],
                                env=env, text=True, capture_output=True, timeout=30)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("valid private secret", result.stderr)
        self.assertNotIn("DO_NOT_ECHO_SHORT_SECRET", result.stdout + result.stderr)

    def test_real_config_import_denies_bad_target_without_echoing_secret(self):
        code = "from api.settings.config import config; print('UNEXPECTED_CONFIG_ACCEPTANCE')"
        env = {
            **os.environ, "CRM_STAGE": "integration", "CRM_SECRET_KEY": "synthetic-guard-test-secret-only",
            "CRM_DATABASE_URL": DB.replace("fixture-only", "DO_NOT_ECHO_CREDENTIAL").replace("@postgres:", "@wrong.invalid:"),
            "CRM_REDIS_URL": REDIS_URL, "CRM_ORIGIN": ORIGIN,
        }
        result = subprocess.run([sys.executable, "-B", "-c", code], env=env, text=True,
                                capture_output=True, timeout=30)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("exact PostgreSQL target", result.stderr)
        self.assertNotIn("DO_NOT_ECHO_CREDENTIAL", result.stdout + result.stderr)
        self.assertNotIn("synthetic-guard-test-secret-only", result.stdout + result.stderr)
        self.assertNotIn("UNEXPECTED_CONFIG_ACCEPTANCE", result.stdout)
