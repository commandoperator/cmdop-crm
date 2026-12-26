"""Production settings take the deployment's facts from `api.settings.deploy`."""
import json
import os
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from api.settings import deploy as deploy_module
from api.settings.deploy import CORE_APPS, SALES_APP, Deploy

DJANGO_ROOT = Path(__file__).resolve().parents[1]
# The child loads the same Django-CFG as this process, also where the gate puts another one in front.
CFG = Path(find_spec("django_cfg").origin).resolve().parent.parent

# The production settings run in a child process (they set the global Django-CFG config) with every secret file
# read as a dummy value; the child prints the settings a deployment decides.
PROBE = r"""
import json, pathlib, runpy, sys
_read = pathlib.Path.read_text
pathlib.Path.read_text = lambda self, *a, **k: ("x" * 64) if str(self).startswith("/run/secrets/") else _read(self, *a, **k)
_exists, _google = pathlib.Path.exists, sys.argv[3].split(",")
pathlib.Path.exists = lambda self, *a, **k: self.name in _google or _exists(self, *a, **k)
if sys.argv[2]:
    from api.settings.deploy import Deploy, use
    use(Deploy(**json.loads(sys.argv[2]) | {"consumer_apps": tuple(json.loads(sys.argv[2])["consumer_apps"])}))
s = runpy.run_module(sys.argv[1], run_name="probe")
from django_cfg.startup.refreshed import check_production_cache
db = s["DATABASES"]["default"]
print(json.dumps({"hosts": s["ALLOWED_HOSTS"], "edge": s["config"].edge.trust, "registration": s["config"].registration.mode,
                  "google": s["config"].google_oauth is not None,
                  "session": [s["SIMPLE_JWT"][k].total_seconds() / 3600 for k in ("ACCESS_TOKEN_LIFETIME", "REFRESH_TOKEN_LIFETIME")] + [s["SIMPLE_JWT"]["ROTATE_REFRESH_TOKENS"]] if "SIMPLE_JWT" in s else None,
                  "second factor": [getattr(getattr(s["config"], "two_factor", None), "enforcement", None), s.get("OTP_CODE_LENGTH"), s.get("OTP_DAILY_WRONG_TRIES")],
                  "cache": [s["CACHES"]["default"]["BACKEND"].rsplit(".", 1)[-1], [w.id for w in check_production_cache(None)]],
                  "calls": s.get("CRM_CALLS"),
                  "db": [db["HOST"], db["NAME"], db["USER"]],
                  "apps": [a for a in s["INSTALLED_APPS"] if a.startswith(("cmdop_crm.", "consumers."))]}))
"""


def probe(module, deploy=None, files=()):
    env = {**os.environ, "CRM_STAGE": "production", "CRM_SMTP_HOST": "mail.example.invalid",
           "CRM_EMAIL_FROM": "crm@example.invalid", "PYTHONPATH": os.pathsep.join((str(CFG), str(DJANGO_ROOT))), "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("DJANGO_SETTINGS_MODULE", None)
    env["EDGE__TRUST"] = "cloudflare"
    arg = json.dumps(deploy) if deploy else ""
    done = subprocess.run([sys.executable, "-c", PROBE, module, arg, ",".join(files)], cwd=DJANGO_ROOT, env=env,
                          capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise AssertionError(done.stderr[-2000:])
    return json.loads(done.stdout.strip().splitlines()[-1])


class DeployFactsTests(SimpleTestCase):
    def test_no_business_is_a_default(self):
        with patch.object(deploy_module, "_chosen", None), patch.object(deploy_module, "find_spec", return_value=None), \
                self.assertRaisesMessage(RuntimeError, "No deployment was chosen"):
            deploy_module.current()

    def test_a_deployment_is_refused_when_incomplete_or_reusing_core_names(self):
        good = dict(host="crm.example.com", project_name="Example CRM", django_service="ex-django", db_host="ex-pg",
                    db_name="ex_crm", db_users={"web": "ex_web", "mail": "ex_mail", "send": "ex_send"},
                    redis_url="redis://ex-cache:6379/0", consumer_apps=("ex_crm.apps.ConsumerConfig",))
        Deploy(**good)
        Deploy(**good, sales=True, lead_marks=True)
        Deploy(**good, sales=True, lead_marks=True, lead_convert=True)
        Deploy(**good, sales=True, lead_marks=True, lead_convert=True, deal_moves=True)
        for change in ({"host": "https://crm.example.com"}, {"host": "CRM.example.com"},
                       {"db_users": {"web": "ex_web", "mail": "ex_web", "send": "ex_send"}},
                       {"db_users": {"web": "ex_web", "mail": "ex_mail"}},
                       {"consumer_apps": ("cmdop_crm.crm.CRMConfig",)}, {"consumer_apps": ["ex_crm.apps.ConsumerConfig"]},
                       {"redis_url": "http://ex-cache"}, {"project_name": " "}, {"sales": 1}, {"sales": "yes"},
                       {"lead_marks": True}, {"sales": True, "lead_marks": 1}, {"sales": True, "lead_convert": True}, {"sales": True, "lead_marks": True, "deal_moves": True}, {"second_factor": "no"}):
            with self.assertRaises(ValueError, msg=change):
                Deploy(**{**good, **change})


class SecondFactorTests(SimpleTestCase):
    def test_a_deployment_requires_it_unless_it_says_otherwise(self):
        other = dict(host="crm.example.com", project_name="Example CRM", django_service="ex-django", db_host="ex-pg",
                     db_name="ex_crm", db_users={"web": "ex_web", "mail": "ex_mail", "send": "ex_send"},
                     redis_url="redis://ex-cache:6379/0", consumer_apps=())
        found = probe("api.settings.production_web", other)
        self.assertEqual((found["second factor"], found["session"]), (["required", 6, 100], [0.5, 14 * 24, False]))
        found = probe("api.settings.production_web", other | {"second_factor": False})
        self.assertEqual((found["second factor"], found["session"]), (["optional", None, None], None))


class CallsSwitchTests(SimpleTestCase):
    def test_the_app_comes_with_the_switch_and_the_section_opens_with_its_addresses(self):
        other = dict(host="crm.example.com", project_name="Example CRM", django_service="ex-django", db_host="ex-pg",
                     db_name="ex_crm", db_users={"web": "ex_web", "mail": "ex_mail", "send": "ex_send"},
                     redis_url="redis://ex-cache:6379/0", consumer_apps=())
        self.assertNotIn("cmdop_crm.calls.apps.CallsConfig", Deploy(**other).project_apps())
        self.assertIn("cmdop_crm.calls.apps.CallsConfig", Deploy(**other, calls=True).project_apps())
        with self.assertRaises(ValueError):
            Deploy(**other, calls="yes")
        self.assertIsNone(probe("api.settings.production_web", other)["calls"])
        self.assertFalse(probe("api.settings.production_web", other | {"calls": True})["calls"]["enabled"])


class AssistantSwitchTests(SimpleTestCase):
    def test_it_is_off_by_default_and_needs_the_workers_key(self):
        other = dict(host="crm.example.com", project_name="Example CRM", django_service="ex-django", db_host="ex-pg",
                     db_name="ex_crm", db_users={"web": "ex_web", "mail": "ex_mail", "send": "ex_send"},
                     redis_url="redis://ex-cache:6379/0", consumer_apps=(), sales=True)
        self.assertFalse(Deploy(**other).assistant)
        self.assertNotIn("assistant", " ".join(Deploy(**other).project_apps()))
        self.assertIn("cmdop_crm.crm.apps.assistant.apps.AssistantConfig", Deploy(**other, assistant=True).project_apps())
        for wrong in ({"assistant": "yes"}, {"assistant": True, "sales": False}):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                Deploy(**other | wrong)


class LeadIntakeTests(SimpleTestCase):
    def test_the_intake_process_exists_only_where_the_deployment_names_its_role(self):
        other = dict(host="crm.example.com", project_name="Example CRM", django_service="ex-django", db_host="ex-pg",
                     db_name="ex_crm", db_users={"web": "ex_web", "mail": "ex_mail", "send": "ex_send"},
                     redis_url="redis://ex-cache:6379/0", consumer_apps=(), sales=True)
        place = {"CRM_INTAKE_HOST": "ex-intake", "CRM_INTAKE_TENANT_ID": "11111111-1111-4111-8111-111111111111",
                 "CRM_INTAKE_PROJECT_ID": "22222222-2222-4222-8222-222222222222"}
        with patch.dict(os.environ, place):
            with self.assertRaisesRegex(AssertionError, "no lead intake"):
                probe("api.settings.production_intake", other)
            # The probe's dummy key file is malformed, and that stops the start as well.
            with self.assertRaisesRegex(AssertionError, "lead intake keys are malformed"):
                probe("api.settings.production_intake", other | {"intake_db_user": "ex_intake"})
        for wrong in ({"intake_db_user": "ex_web"}, {"intake_db_user": "Bad"}, {"intake_db_user": "ex_intake", "sales": False}):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                Deploy(**other | wrong)


class GoogleSignInTests(SimpleTestCase):
    def test_google_exists_only_with_both_client_files(self):
        both = ("google_oauth_client_id", "google_oauth_client_secret")
        self.assertFalse(probe("api.settings.production_web")["google"])
        self.assertTrue(probe("api.settings.production_web", files=both)["google"])


class InvitationTests(SimpleTestCase):
    def test_only_a_named_address_is_invited(self):
        from hashlib import sha256
        from unittest.mock import patch

        from cmdop_crm.access.registration import invited_hashes, is_invited

        named = sha256(b"avery@example.invalid").hexdigest()
        with patch.dict(os.environ, {"CRM_INVITED_SHA256": f"{'0' * 64},{named}"}):
            self.assertTrue(is_invited(" Avery@Example.invalid ", "site"))
            self.assertFalse(is_invited("other@example.invalid", None))
        with patch.dict(os.environ):
            os.environ.pop("CRM_INVITED_SHA256", None)
            self.assertFalse(is_invited("avery@example.invalid"))
        with self.assertRaises(ValueError):
            invited_hashes("avery@example.invalid")


class VisitorAddressTests(SimpleTestCase):
    def test_the_web_hops_name_the_visitor_and_a_forged_one_is_not_believed(self):
        """The Web's sign-in transport forwards the two edge headers; its own address is the last, private hop."""
        from django_cfg import EdgeConfig
        from django_cfg.core.edge import resolve_edge

        def client(hops="", claimed=""):
            meta = {"REMOTE_ADDR": "10.0.0.5", "HTTP_X_FORWARDED_FOR": hops, "HTTP_CF_CONNECTING_IP": claimed}
            return resolve_edge(meta, EdgeConfig(trust="cloudflare")).client_ip

        self.assertEqual(client("173.245.48.7", "203.0.113.9"), "203.0.113.9")
        self.assertEqual(client("1.1.1.1, 203.0.113.9, 173.245.48.7", "203.0.113.9"), "203.0.113.9")
        self.assertEqual(client("198.51.100.4", "203.0.113.9"), "198.51.100.4")
        self.assertEqual(client(), "10.0.0.5")


class ProductionSettingsTests(SimpleTestCase):
    def test_an_instance_deployment_replaces_every_saas_fact(self):
        chosen = dict(host="crm.example.com", project_name="Example CRM", django_service="ex-django",
                      db_host="ex-pg", db_name="ex_crm", db_users={"web": "ex_web", "mail": "ex_mail", "send": "ex_send"},
                      redis_url="redis://ex-cache:6379/0", consumer_apps=["consumers.saas.apps.SaaSConfig"])
        for module, user in (("api.settings.production_web", "ex_web"), ("api.settings.production_mail", "ex_mail"),
                             ("api.settings.production_send", "ex_send")):
            facts = probe(module, chosen)
            self.assertEqual(facts["edge"], "none" if module == "api.settings.production_mail" else "cloudflare", module)
            self.assertEqual(facts["db"], ["ex-pg", "ex_crm", user], module)
            # Only the Web shares its cache. A mail process without a stated one stops at the next django-cfg release.
            self.assertEqual(facts["cache"], ["RedisCache" if module == "api.settings.production_web" else "LocMemCache", []], module)
            # In a container Django-CFG adds the private network patterns (`^10\.…`, `.svc`); they name no business.
            self.assertEqual({h for h in facts["hosts"] if "." in h and h[0] not in "^." and not h[0].isdigit()} - {"crm.example.com", "ex-django"}, set(), module)
            self.assertEqual(sorted(facts["apps"]), sorted([*CORE_APPS, "consumers.saas.apps.SaaSConfig"]), module)
        facts = probe("api.settings.production_web", chosen | {"sales": True})
        self.assertIn(SALES_APP, facts["apps"])
