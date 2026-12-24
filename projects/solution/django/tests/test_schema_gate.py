"""Guard actual synthetic entrypoint without connecting to any database."""
import os
import subprocess
import sys

from django.test import SimpleTestCase


class SchemaGateEntryTests(SimpleTestCase):
    def test_cli_refuses_test_or_unselected_stage(self):
        for stage in ("test", "production", ""):
            env = {**os.environ, "CRM_STAGE": stage, "DJANGO_SETTINGS_MODULE": "api.settings.base"}
            result = subprocess.run([sys.executable, "-B", "-m", "api.schema_gate", "initialize"],
                                    env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 1)
            self.assertIn("explicit integration profile", result.stderr)

    def test_cli_refuses_alternate_settings_or_operation(self):
        for profile, mode in (("api.settings.test", "initialize"), ("api.settings.base", "migrate")):
            result = subprocess.run([sys.executable, "-B", "-m", "api.schema_gate", mode],
                env={**os.environ, "CRM_STAGE": "integration", "DJANGO_SETTINGS_MODULE": profile},
                capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 1)
            self.assertIn("explicit integration profile", result.stderr)
