"""Where a value the CRM needs comes from: the one place that knows.

Listed as an extension of another project, the CRM takes it from that listing (`CrmExtension.setting`). In a deployment of its own, from
Django's settings, where `api/settings/` puts it.
"""
from django.conf import settings

from cmdop_crm.extension import CrmExtension


def setting(name, default=None):
    crm = CrmExtension.current_or_none()
    return getattr(settings, name, default) if crm is None else crm.setting(name, default)
