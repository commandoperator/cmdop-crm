"""Which consumer this deployment's Django runs, read from the installed apps.

A consumer app (Realty, SaaS, or an instance's own) declares `consumer_id` on its AppConfig, with its `project_kind`
and `lead_label`. The core declares none and imports no consumer: it only looks for the attribute. At most one consumer
per deployment; two is a system-check error. A core-only deployment has none, and its
web profile supplies only words. The web compares its own profile with this answer and closes on a mismatch.
"""
from __future__ import annotations

import re

from django.apps import apps as registry
from django.core import checks

_ID = re.compile(r"^[a-z][a-z0-9-]{1,31}$")


class ConsumerMisconfigured(RuntimeError):
    pass


def deployment_consumer(configs=None) -> dict | None:
    """`{"id", "projectKind", "leadLabel"}` of the one installed consumer, or None for a core-only deployment."""
    found = [c for c in (registry.get_app_configs() if configs is None else configs) if hasattr(c, "consumer_id")]
    if not found:
        return None
    if len(found) > 1:
        raise ConsumerMisconfigured("more than one consumer app is installed")
    config = found[0]
    consumer_id, kind, label = config.consumer_id, getattr(config, "project_kind", ""), getattr(config, "lead_label", "")
    if type(consumer_id) is not str or not _ID.match(consumer_id) or type(kind) is not str or type(label) is not str:
        raise ConsumerMisconfigured("a consumer app declares a bad consumer_id, project_kind or lead_label")
    return {"id": consumer_id, "projectKind": kind[:64], "leadLabel": label[:80]}


@checks.register()
def one_consumer(app_configs=None, **kwargs):
    try:
        deployment_consumer()
    except ConsumerMisconfigured as error:
        return [checks.Error(str(error), id="crm_access.E101")]
    return []
