"""Exercise the Django-CFG post-login signal offline with the hosted Web settings."""
from importlib.util import find_spec
import os
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
# The settings and Django-CFG both install process-wide state. Give each stage its own process.
CHECK = r"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import os
import django

read = Path.read_text
exists = Path.exists
def synthetic(path, *args, **kwargs):
    if path.parent == Path('/run/secrets'):
        return 'isolated-test-' + path.name * 12
    return read(path, *args, **kwargs)

with patch.object(Path, 'read_text', synthetic), patch.object(
        Path, 'exists', lambda p: p.name.startswith('google_oauth_') if p.parent == Path('/run/secrets') else exists(p)):
    django.setup()

from django.db import connections
from django.test import RequestFactory
from django_cfg.apps.system.accounts.services.oauth import enabled_providers
from django_cfg.apps.system.accounts.services.oauth.redirect import resolve_redirect_uri
from django_cfg.apps.system.accounts.signals import user_authenticated
from django_cfg.apps.tools.analytics.services import auth
from django_cfg.core import get_current_config

production = os.environ['CRM_STAGE'] == 'production'
config = get_current_config()
inner, domain = config.security_domains
request = RequestFactory().post('/', HTTP_HOST=inner, HTTP_ORIGIN='https://' + domain)
assert config.password_login is (not production)
if production:
    assert [p.id for p in enabled_providers()] == ['google']
    assert resolve_redirect_uri(request, 'google') == f'https://{domain}/auth?provider=google'
assert auth.claimed_domain(request) == domain

# Account alerts and analytics are separate receivers. Never send an alert or touch a real site.
with patch('django_cfg.apps.system.accounts.services.login_alert_service.send_login_alert') as alert, \
        patch.object(auth, 'resolve_site', return_value=None) as site, \
        patch.object(auth, 'ingest_batch') as ingest, \
        patch('django_cfg.apps.tools.analytics.signals.logger.exception') as error:
    user = SimpleNamespace(pk=1, email='viewer@example.invalid')
    user_authenticated.send(sender=type(user), user=user, request=request)
    alert.assert_called_once_with(user, request)
    site.assert_not_called()
    ingest.assert_not_called()
    error.assert_not_called()

assert config.analytics.store_user_id is False
assert all(c.connection is None for c in connections.all())
print('login signal checked')
"""


class WebLoginTests(unittest.TestCase):
    def check_login(self, stage, module):
        vendor = Path(find_spec("django_cfg").origin).resolve().parent.parent
        env = {
            "PATH": os.environ["PATH"], "PYTHONPATH": os.pathsep.join((str(vendor), str(ROOT))),
            "DJANGO_SETTINGS_MODULE": module, "CRM_STAGE": stage,
            "CRM_SMTP_HOST": "smtp.example.invalid", "CRM_EMAIL_FROM": "crm@example.invalid",
        }
        result = subprocess.run([sys.executable, "-B", "-c", CHECK], cwd=ROOT, env=env,
                                capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr[-1500:])
        self.assertIn("login signal checked", result.stdout)

    def test_google_login_without_analytics_writes(self):
        self.check_login("production", "api.settings.production_web")

    @unittest.skipUnless(find_spec("api.settings.rc"), "no candidate stage here")
    def test_preview_login_without_analytics_writes(self):
        self.check_login("rc", "api.settings.rc")
