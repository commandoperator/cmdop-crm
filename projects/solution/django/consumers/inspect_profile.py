"""Run with python -m consumers.inspect_profile in a configured development process."""
import json
import os
import sys

import django


def inspect_profile():
    if os.environ.get("DJANGO_SETTINGS_MODULE") != "api.settings.dev_composition":
        raise RuntimeError("This check requires api.settings.dev_composition")
    django.setup()

    from django.apps import apps
    from django.db.migrations.loader import MigrationLoader
    from cmdop_crm.crm import CRMConfig
    from cmdop_crm.crm.apps.contacts.models import Company, Contact

    profile = os.environ["CRM_DEV_PROFILE"]
    expected = {"core": None, "saas": "crm_saas"}[profile]
    active = [c for c in apps.get_app_configs() if c.name.startswith("consumers.")]
    if [c.label for c in active] != ([expected] if expected else []):
        raise RuntimeError("Unexpected consumer registration")
    for sibling in {"saas"} - {profile}:
        name = f"consumers.{sibling}"
        if any(m == name or m.startswith(name + ".") for m in sys.modules):
            raise RuntimeError("An unselected consumer was imported")

    if (not isinstance(apps.get_app_config("crm"), CRMConfig)
            or apps.get_model("crm_contacts.Contact") is not Contact
            or apps.get_model("crm_contacts.Company") is not Company):
        raise RuntimeError("Unexpected core directory registration")
    domains = ("crm_access", "crm", "crm_contacts", "crm_communications", "crm_inquiry_contacts")
    graph = MigrationLoader(None).graph
    common = {
        "models": sorted(m._meta.label for k in domains for m in apps.get_app_config(k).get_models()),
        "migrations": [
            {"node": [app, name],
             "parents": sorted(list(p.key) for p in graph.node_map[(app, name)].parents)}
            for app, name in sorted(graph.nodes) if app in domains
        ],
    }
    if not common["migrations"] or not any(node["node"][0] == "crm_contacts" for node in common["migrations"]):
        raise RuntimeError("Missing native directory migration")
    consumer = active[0] if active else None
    return {
        "profile": profile,
        "consumer": {
            "app": consumer.name, "label": consumer.label, "title": consumer.verbose_name,
            "project_kind": consumer.project_kind, "lead_label": consumer.lead_label,
        } if consumer else None,
        "common": common,
    }


if __name__ == "__main__":
    print(json.dumps(inspect_profile(), sort_keys=True))
