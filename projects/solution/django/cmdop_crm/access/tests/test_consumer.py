"""The deployment's consumer, read from the installed apps' AppConfigs."""
import sys
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.apps import AppConfig
from django.test import SimpleTestCase
from django.urls import resolve

from cmdop_crm.access.consumer import ConsumerMisconfigured, deployment_consumer, one_consumer
from consumers.registry import instance_apps
from consumers.saas.apps import SaaSConfig


def config(**attrs):
    return SimpleNamespace(**attrs)


class DeploymentConsumerTests(SimpleTestCase):
    def test_core_only_names_none_and_passes_the_check(self):
        self.assertIsNone(deployment_consumer([config(name="cmdop_crm.access")]))
        self.assertEqual(one_consumer(), [])

    def test_each_vertical_names_itself(self):
        fake = config(consumer_id=SaaSConfig.consumer_id, project_kind=SaaSConfig.project_kind, lead_label=SaaSConfig.lead_label)
        self.assertEqual(deployment_consumer([config(name="cmdop_crm.access"), fake]),
                         {"id": "saas", "projectKind": "software_product", "leadLabel": "Product inquiry"})

    def test_an_instance_owns_its_routes_and_draft_rules(self):
        package = "isolated_office_instance"
        entry = f"{package}.apps.OfficeConfig"
        files = {
            "__init__.py": "",
            "apps.py": f"""from django.apps import AppConfig


class OfficeConfig(AppConfig):
    name = "{package}"
    label = "crm_office"
    consumer_id = "office"
    ext_urls = "{package}.urls"
    from .drafts import DRAFT_RULES as draft_rules
""",
            "drafts.py": 'DRAFT_RULES = ("Be brief.",)\n',
            "views.py": "def rooms(request):\n    raise NotImplementedError\n",
            "urls.py": "from django.urls import path\n\nfrom .views import rooms\n\nurlpatterns = [path('rooms/', rooms)]\n",
        }
        self.assertIn(entry, instance_apps([entry]))
        with TemporaryDirectory() as tmp, patch.object(sys, "path", [tmp, *sys.path]):
            (Path(tmp) / package).mkdir()
            for name, text in files.items():
                (Path(tmp) / package / name).write_text(text)
            try:
                config = AppConfig.create(entry)
                self.assertEqual((config.name, config.label), (package, "crm_office"))
                self.assertEqual(deployment_consumer([config])["id"], "office")
                self.assertIs(config.draft_rules, import_module(f"{package}.drafts").DRAFT_RULES)
                match = resolve("/rooms/", urlconf=config.ext_urls)
                self.assertEqual(match.func.__module__, f"{package}.views")
            finally:
                for name in list(sys.modules):
                    if name == package or name.startswith(package + "."):
                        del sys.modules[name]

    def test_two_consumers_or_a_bad_declaration_are_refused(self):
        realty = config(consumer_id="realty", project_kind="real_estate", lead_label="x")
        saas = config(consumer_id="saas", project_kind="software_product", lead_label="y")
        for configs in ([realty, saas], [config(consumer_id="Realty Desk")], [config(consumer_id="realty", project_kind=3)],
                        [config(consumer_id=None)]):
            with self.assertRaises(ConsumerMisconfigured):
                deployment_consumer(configs)
