"""The CRM listed in the config of another project (`cmdop_crm.extension`)."""
import os
import tempfile
from unittest import skipIf, skipUnless
from unittest.mock import patch
from urllib.parse import quote, urlencode
from uuid import uuid4

from django.apps import apps
from django.db import connection
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django_cfg.testing.embed import embed_extension
from pydantic import ValidationError

from cmdop_crm import conf, routes
from cmdop_crm.calls.conf import current as calls
from cmdop_crm.extension import CrmExtension

WRITES = {"lead_marks": True, "lead_convert": True, "deal_moves": True}
# Every combination of parts a project may choose, and how many routes and app labels it brings.
PARTS = (({"sales": False}, 32, 5), (WRITES, 45, 6), ({**WRITES, "calls": True}, 53, 7), ({**WRITES, "assistant": True}, 55, 7),
         ({**WRITES, "calls": True, "assistant": True}, 63, 8), ({"sales": False, "calls": True}, 40, 6))


class ExtensionSettingsTests(SimpleTestCase):
    def test_a_part_without_what_it_needs_is_refused(self):
        for wrong in ({"sales": False, "assistant": True}, {"sales": False, "lead_marks": True}, {"lead_convert": True}, {"deal_moves": True},
                      {"sales": False, "role": "intake"}, {"role": "intake"}, {"role": "send"}, {"unknown": True}):
            with self.subTest(wrong), self.assertRaises(ValidationError):
                CrmExtension(**wrong)

    def test_a_role_changes_the_routes_and_never_the_apps(self):
        web, place = CrmExtension(calls=True), {"intake_tenant": uuid4(), "intake_project": uuid4()}
        for role, urlconf in (("web", "cmdop_crm.urls_web"), ("intake", "cmdop_crm.urls_intake"), ("mail", None)):
            crm = CrmExtension(calls=True, role=role, **place)
            self.assertEqual(crm.apps(), web.apps(), role)
            self.assertEqual([r.urlconf for r in crm.routes()], [urlconf] if urlconf else [], role)

    def test_values_come_from_the_listing_or_else_from_djangos_settings(self):
        with override_settings(CRM_FILES_ORIGIN="https://files.example.com"):
            self.assertEqual(conf.setting("CRM_FILES_ORIGIN"), "https://files.example.com")
            with self.listed(CrmExtension()):
                self.assertIsNone(conf.setting("CRM_FILES_ORIGIN"))
        urls = {"livekit_url": "wss://rtc.example.com", "livekit_api_url": "http://media:7880", "meet_url": "https://meet.example.com"}
        with tempfile.TemporaryDirectory() as folder:
            for name in ("calls_livekit_key", "calls_livekit_secret"):
                with open(os.path.join(folder, name), "w") as file:
                    file.write("fixture-only-" + "x" * 32)
            for crm, on in ((CrmExtension(calls=True, secrets_dir=folder, **urls), True), (CrmExtension(secrets_dir=folder, **urls), False),
                            (CrmExtension(calls=True, secrets_dir=folder), False)):
                with self.listed(crm):
                    self.assertIs(calls().available, on)

    def test_a_process_asks_for_its_own_secrets_only(self):
        place = {"intake_tenant": uuid4(), "intake_project": uuid4()}
        with patch.dict(os.environ, {"CRM_INTAKE_KEYS": "site-1 " + "a" * 64}):
            for crm, missing in ((CrmExtension(), []), (CrmExtension(assistant=True), ["CRM_ASSISTANT_WORKER_KEY"]),
                                 (CrmExtension(role="mail", assistant=True), ["CRM_NYLAS_API_KEY"]), (CrmExtension(role="intake", **place), [])):
                self.assertEqual(crm.missing_secrets(), missing)
            with self.listed(crm):
                self.assertEqual(conf.setting("CRM_INTAKE_KEYS"), {"site-1": bytes.fromhex("a" * 64)})
                self.assertEqual(conf.setting("CRM_INTAKE_PROJECT_ID"), place["intake_project"])
                self.assertIs(conf.setting("CRM_INTAKE_DOOR"), True)

    @staticmethod
    def listed(crm):
        return patch.object(CrmExtension, "current_or_none", return_value=crm)

    def test_embedded_paths_leave_the_paths_of_the_host_alone(self):
        found = [str(r.pattern) for r in routes.embedded(routes.workspace())]
        self.assertIn("workspace/", found)
        self.assertEqual([p for p in found if p.startswith(("cfg/", "apix/"))], [])
        self.assertEqual(len(set(found)), len(routes.workspace()))


@skipIf(apps.is_installed("consumers.saas"), "The host of these tests is empty: once, without a consumer, is enough.")
@skipUnless(connection.vendor == "postgresql", "The CRM's migrations need PostgreSQL.")
class EmbedTests(TransactionTestCase):
    def run_sql(self, sql):
        with connection.cursor() as cursor:
            cursor.execute(sql)

    def embed(self, number, parts):
        at = connection.settings_dict
        user = quote(at["USER"]) + (f":{quote(at['PASSWORD'], safe='')}" if at["PASSWORD"] else "")
        url = f"postgresql://{user}@/crm_embed_{number}?{urlencode({'host': at['HOST'], 'port': at['PORT'] or 5432})}"
        with tempfile.TemporaryDirectory() as folder:
            return embed_extension("cmdop_crm.extension:CrmExtension", parts, workdir=folder, database_url=url)

    def test_every_combination_works_in_an_empty_project(self):
        # One database at a time: the disposable server of the release check is small.
        for number, (parts, paths, labels) in enumerate(PARTS):
            with self.subTest(parts):
                self.run_sql(f"DROP DATABASE IF EXISTS crm_embed_{number}")
                self.run_sql(f"CREATE DATABASE crm_embed_{number} TEMPLATE template0")
                try:
                    host = self.embed(number, parts)
                finally:
                    self.run_sql(f"DROP DATABASE IF EXISTS crm_embed_{number} WITH (FORCE)")
                self.assertEqual((len(host.routes), len(host.labels)), (paths, labels))
                self.assertTrue(all(r.startswith("crm/") for r in host.routes))
